"""Web server: stdlib HTTP, route registry, auth (cookie or Bearer token), background
jobs (indexing child process, tag suggestions, library apply) and the scheduler.

Routes live in filedex/web/api_*.py and register themselves with @route. A handler gets
(req) and returns a JSON-able value, or calls req.send_* itself and returns NOT_JSON.
"""
import collections, hashlib, hmac, http.server, json, os, re, signal, socket, socketserver, \
    subprocess, sys, threading, time, urllib.parse

from .. import config, db, tokens

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COOKIE = "filedex_session"
SESSION_TTL = 30 * 86400
API_VERSION = 3
NOT_JSON = object()
STATIC_FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
                "/app.css": ("app.css", "text/css; charset=utf-8"),
                **{f"/{n}.js": (f"{n}.js", "text/javascript; charset=utf-8") for n in ("app", "files", "agent", "manage", "settings")}}
ROUTES = {}  # (method, path) -> (fn, auth)


class HttpError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def route(method, path, auth=True):
    """auth: False = public, True = cookie or Bearer token, "session" = browser login only
    (config, tokens, destructive admin actions: a leaked app token can't change them)."""
    def deco(fn):
        ROUTES[(method, path)] = (fn, auth)
        return fn
    return deco


# ---------------------------------------------------------------- state / jobs
class State:
    def __init__(self):
        self.cfg = config.load()
        self.proc = None            # indexing child process
        self.job = None             # {"kind", "thread", "stop", "started", "result"} in-process job
        self.stopping = False
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.last_error = None
        self.console = collections.deque(maxlen=800)  # (seq, ts, line)
        self.seq = 0
        self.fails = {}  # ip -> [count, first_ts] login throttling
        self.retry = False
        self.extract_paused = False
        self.sync_requested = False

    def say(self, m):
        print(m, flush=True)
        with self.lock:
            self.seq += 1
            self.console.append((self.seq, time.time(), m))

    def reload(self):
        self.cfg = config.load()
        return self.cfg

    # --- jobs. One bulk writer at a time (the flock in util.acquire_lock is the real guard).
    @property
    def running(self):
        p = self.proc
        return (p is not None and p.poll() is None) or bool(self.job and self.job["thread"].is_alive())

    def busy(self):
        if self.sync_requested:
            return "sync"
        if self.proc is not None and self.proc.poll() is None:
            return "index"
        if self.job and self.job["thread"].is_alive():
            return self.job["kind"]
        return None

    def start_job(self, kind, fn, *, needs_lock=True):
        """Run fn(stop_event, log) in a thread; result/exception kept in self.job."""
        from ..util import acquire_lock
        if self.busy():
            raise HttpError(409, f"已有任务在运行（{self.busy()}）")
        fd = acquire_lock(self.cfg) if needs_lock else None
        if needs_lock and fd is None:
            raise HttpError(409, "索引任务正在运行（可能是命令行），请稍后")
        stop = threading.Event()
        job = {"kind": kind, "stop": stop, "started": time.time(), "result": None, "error": None, "ended": None}

        def run():
            self.say(f"— 开始：{kind} —")
            try:
                job["result"] = fn(stop, self.say)
                self.say(f"— 完成：{kind} — " + json.dumps(job["result"], ensure_ascii=False, default=str)[:600])
            except Exception as e:
                job["error"] = f"{type(e).__name__}: {e}"
                self.say(f"— 失败：{kind} — {job['error']}")
            finally:
                job["ended"] = time.time()
                if fd is not None:
                    os.close(fd)
        job["thread"] = threading.Thread(target=run, daemon=True)
        self.job = job
        job["thread"].start()
        return job

    def job_info(self):
        j = self.job
        if not j:
            return None
        return {"kind": j["kind"], "running": j["thread"].is_alive(), "started": j["started"], "ended": j["ended"],
                "result": j["result"], "error": j["error"]}

    def run_index(self, retry_errors=False, scan=False):
        """Run `filedex index` in a child process (own session) so stop can kill it instantly."""
        cmd = [sys.executable, "-m", "filedex.cli", "index", "--trace"] + (["--retry-errors"] if retry_errors else [])
        cmd += ["--limit", str(max(1, int(self.cfg["storage"]["extract_batch"])))]
        if not scan:
            cmd += ["--no-scan", "--newest-first"]
        self.say("— 开始索引 —")
        self.stopping = False
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     text=True, bufsize=1, start_new_session=True, cwd=REPO)
        last = ""
        for line in self.proc.stdout:
            line = line.rstrip("\n")
            self.say(line); last = line
        rc = self.proc.wait()
        self.proc.stdout.close()
        self.proc = None
        if self.stopping:
            con = db.connect(self.cfg["db_path"])
            db.set_meta(con, "scan_state", "interrupted")
            db.set_meta(con, "last_scan_end", time.time())
            con.commit(); con.close()
            self.say("— 已停止 — 未完成的文件保持 pending，下次继续")
            self.last_error = None
        elif rc == 0:
            self.say("— 完成 — " + last)
            self.last_error = None
        else:
            self.last_error = last or f"exit {rc}"
            self.say("— 失败 — " + self.last_error)

    def stop(self):
        self.extract_paused = True
        self.sync_requested = False
        p = self.proc
        if p and p.poll() is None:
            self.stopping = True
            try:
                os.killpg(p.pid, signal.SIGKILL)  # whole group: plugin subprocesses too
            except ProcessLookupError:
                pass
        if self.job and self.job["thread"].is_alive():
            self.job["stop"].set()

    def request_sync(self):
        from ..util import acquire_lock
        with self.lock:
            if self.running or self.sync_requested:
                raise HttpError(409, "已有任务在运行")
            fd = acquire_lock(self.cfg)
            if fd is None:
                raise HttpError(409, "已有任务在运行")
            os.close(fd)
            self.sync_requested = True
            self.wake.set()

    def scheduler(self):
        from .. import storage
        last_poll = last_purge = 0
        while True:
            self.wake.clear()
            cfg = self.reload()
            try:
                if self.busy() in (None, "sync"):
                    con = db.connect(cfg["db_path"])
                    try:
                        now = time.time()
                        if now - last_poll >= max(1, float(cfg["storage"]["inbox_poll_seconds"])):
                            storage.poll_inbox(cfg, con); last_poll = now
                        if now - last_purge >= 86400:
                            storage.purge_trash(cfg, con); last_purge = now
                        pending = con.execute("SELECT count(*) FROM files WHERE trashed IS NULL AND status='pending' AND is_dir=0").fetchone()[0]
                        if self.retry:
                            from ..util import acquire_lock
                            fd = acquire_lock(cfg)
                            if fd is None: raise BlockingIOError('已有任务正在运行')
                            try:
                                con.execute("UPDATE files SET status='pending' WHERE status='error' AND trashed IS NULL")
                                con.commit(); self.retry = False
                                pending = max(pending, 1)
                            finally:
                                os.close(fd)
                    finally:
                        con.close()
                    scan, self.sync_requested = self.sync_requested, False
                    if scan or (cfg["storage"]["auto_extract"] and not self.extract_paused and pending):
                        self.run_index(scan=scan)
                        # Continue batches promptly; back off when plugins cannot make progress.
                        con = db.connect(cfg["db_path"], readonly=True)
                        try:
                            remaining = con.execute("SELECT count(*) FROM files WHERE trashed IS NULL AND status='pending' AND is_dir=0").fetchone()[0]
                        finally:
                            con.close()
                        if remaining and remaining < pending and not self.extract_paused:
                            continue
            except BlockingIOError:
                pass
            except Exception as e:
                self.say(f"scheduler: {type(e).__name__}: {e}")
            self.wake.wait(min(60, max(1, float(cfg["storage"]["inbox_poll_seconds"]))))


S = State()


# ---------------------------------------------------------------- auth helpers
def sign(ts):
    return hmac.new(S.cfg["web"]["secret"].encode(), str(ts).encode(), hashlib.sha256).hexdigest()


def resolve(path):
    """Realpath of `path` if it lies inside a configured root, else raise (no escaping via .. or symlinks)."""
    if not path:
        raise ValueError("path required")
    rp = os.path.realpath(os.path.expanduser(path))
    from ..storage import root
    r = root(S.cfg)
    if rp == r or rp.startswith(r + "/"):
        if any(x.startswith(".fdx-") for x in os.path.relpath(rp, r).split("/")):
            raise PermissionError("内部目录不可访问")
        return rp
    raise PermissionError("不在存储目录内")


def ro():
    return db.connect(S.cfg["db_path"], readonly=True)


def rw():
    return db.connect(S.cfg["db_path"])


# ---------------------------------------------------------------- request handler
class Req(http.server.BaseHTTPRequestHandler):
    server_version = "filedex"  # HTTP/1.0: one request per connection (unread bodies can't leak)

    def log_message(self, fmt, *args):
        pass

    # --- helpers for handlers
    def q(self, k, d=None):
        return self.query.get(k, [d])[0] or d

    def qint(self, k, d, lo=None, hi=None):
        v = int(self.q(k, d))
        if lo is not None: v = max(lo, v)
        if hi is not None: v = min(hi, v)
        return v

    def body(self):
        if self._body is None:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 4_000_000:
                raise HttpError(413, "body too large")
            raw = self.rfile.read(n) if n else b""
            try:
                self._body = json.loads(raw or b"{}")
            except ValueError:
                raise HttpError(400, "invalid JSON body")
            if not isinstance(self._body, dict):
                raise HttpError(400, "JSON body must be an object")
        return self._body

    def b(self, k, d=None):
        return self.body().get(k, d)

    def ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def send(self, code, body, ctype="application/json; charset=utf-8", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if not any(k == "Cache-Control" for k, _ in headers):
            self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def authed(self, session_only=False):
        h = self.headers.get("Authorization", "")
        if h.startswith("Bearer "):
            return not session_only and tokens.verify(h[7:].strip()) is not None
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and "." in v:
                ts, sig = v.split(".", 1)
                if ts.isdigit() and time.time() - int(ts) < SESSION_TTL and hmac.compare_digest(sig, sign(ts)):
                    return True
        return False

    def _csrf_ok(self):
        """Cookie-authenticated writes must come from our own page (SameSite=Strict covers
        browsers; this also blocks cross-site form posts). Bearer clients are exempt."""
        if self.headers.get("Authorization", "").startswith("Bearer "):
            return True
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or ""
        return urllib.parse.urlparse(origin).netloc == host

    def _dispatch(self, method):
        self._body = None
        u = urllib.parse.urlparse(self.path)
        self.path_only = u.path
        self.query = urllib.parse.parse_qs(u.query)
        if method in ("GET", "HEAD") and u.path in STATIC_FILES:
            name, ctype = STATIC_FILES[u.path]
            return self.send(200, open(os.path.join(STATIC, name), "rb").read(), ctype,
                             headers=[("Referrer-Policy", "same-origin")])
        ent = ROUTES.get(("GET" if method == "HEAD" else method, u.path))
        if not ent:
            m = re.match(r"^/api/v1(/.*)$", u.path)  # versioned alias for app clients
            ent = ROUTES.get(("GET" if method == "HEAD" else method, "/api" + m.group(1))) if m else None
        if not ent:
            return self.send(404, {"error": "not found"})
        fn, need_auth = ent
        if need_auth and not self.authed(session_only=need_auth == "session"):
            if need_auth == "session" and self.authed():
                return self.send(403, {"error": "此操作需要网页登录（API token 无权限）"})
            return self.send(401, {"error": "login required"})
        if method == "POST" and need_auth and not self._csrf_ok():
            return self.send(403, {"error": "cross-origin request refused"})
        try:
            res = fn(self)
        except HttpError as e:
            return self.send(e.code, {"error": str(e)})
        except (FileExistsError, BlockingIOError) as e:
            return self.send(409, {"error": str(e)})
        except (PermissionError,) as e:
            return self.send(403, {"error": str(e)})
        except (KeyError, FileNotFoundError) as e:
            return self.send(404, {"error": str(e).strip("'\"")})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            return self.send(400, {"error": f"{e}" if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"})
        if res is not NOT_JSON:
            self.send(200, res)

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def do_OPTIONS(self):
        self.send(204, b"", headers=[("Allow", "GET, HEAD, POST, OPTIONS")])


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)  # dual-stack
        super().server_bind()


def serve(cfg):
    from . import api_auth, api_files, api_tags, api_storage, api_admin, api_agent  # noqa: F401 (register routes)
    S.cfg = cfg
    db.init(cfg["db_path"])
    from .. import storage
    con = db.connect(cfg["db_path"])
    try:
        storage.ensure_dirs(cfg, con)
    finally:
        con.close()
    host, port = cfg["web"]["host"], int(cfg["web"]["port"])
    Server.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
    httpd = Server((host, port), Req)
    threading.Thread(target=S.scheduler, daemon=True).start()
    print(f"filedex web on [{host}]:{port}", flush=True)
    httpd.serve_forever()
