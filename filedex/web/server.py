"""Web server: stdlib HTTP, route registry, auth (cookie or Bearer token), background
jobs (indexing child process, tag suggestions, library apply) and the scheduler.

Routes live in filedex/web/api_*.py and register themselves with @route. A handler gets
(req) and returns a JSON-able value, or calls req.send_* itself and returns NOT_JSON.
"""
import collections, hashlib, hmac, http.server, json, os, re, signal, socket, socketserver, \
    shutil, subprocess, sys, threading, time, urllib.parse

from .. import config, db, tokens

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIST = os.path.join(REPO, "web", "dist")  # built frontend (cd web && npm run build)
COOKIE = "filedex_session"
SESSION_TTL = 30 * 86400
API_VERSION = 3
NOT_JSON = object()
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".webmanifest": "application/manifest+json",
                ".woff2": "font/woff2", ".json": "application/json"}
ROUTES = {}  # (method, path) -> (fn, auth)


class HttpError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def route(method, path, auth=True, scoped=False, write=None):
    """auth: False = public, True = cookie or Bearer token, "session" = browser login only
    (config, tokens, destructive admin actions: a leaked app token can't change them).
    scoped: the handler applies req.scope (tag-limited tokens may call it; others get 403).
    write: needs a read/write token (default: POST routes do)."""
    def deco(fn):
        ROUTES[(method, path)] = (fn, auth, scoped, method == "POST" if write is None else write)
        return fn
    return deco


IDLE_SECONDS = 30  # background extraction/thumbnails/keywords/embeddings wait this long after a user write
# background controls themselves: they must not pause what they start
CONTROL_ROUTES = {"/api/sync", "/api/extract", "/api/reextract", "/api/thumbs", "/api/stop",
                  "/api/keywords/generate", "/api/embeddings/generate"}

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
        self.extract_requested = False  # manual Resume: run batches even with auto_extract off
        self.sync_requested = False
        self.thumbs_paused = False
        self.keywords_paused = False
        self.keywords_requested = False  # Generate now: run batches even with keywords.enabled off
        self.kw_proc = None             # keyword batch child (own slot, see keyword_loop)
        self.kw_wake = threading.Event()
        self.embeddings_paused = False
        self.embeddings_requested = False  # Generate now: run batches even with embeddings.enabled off
        self.emb_proc = None               # embedding batch child (own slot, see embed_loop)
        self.emb_wake = threading.Event()
        self.proc_kind = "index"
        self.proc_auto = False          # self.proc is background filler (auto extraction / thumbs)
        self.active_at = 0.0            # last user write request; background work waits IDLE_SECONDS
        self.yielding = False

    def rw_con(self):
        return db.connect(self.cfg["db_path"])

    def run_thumbs(self):
        """One bounded thumbnail batch in a child process (PIL/ffmpeg memory goes away with it)."""
        cmd = [sys.executable, "-m", "filedex.cli", "thumbs", "-v", "--limit", str(max(1, int(self.cfg["storage"]["thumb_batch"])))]
        self.stopping = False
        self.proc_kind = "thumbs"
        self.proc_auto = True
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     text=True, bufsize=1, start_new_session=True, cwd=REPO)
        last = ""
        for line in self.proc.stdout:
            line = line.rstrip("\n"); last = line
            if line.startswith("[thumb]"):
                self.say(line)
        self.proc.wait(); self.proc.stdout.close(); self.proc = None
        try:
            return json.loads(last)
        except ValueError:
            return None

    def _run_phase(self, proc_attr, cmd):
        """Run one bounded model-phase batch in its own child process slot (lightweight,
        runs alongside extraction/thumbnails and frees memory on exit)."""
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             text=True, bufsize=1, start_new_session=True, cwd=REPO)
        setattr(self, proc_attr, p)
        last = ""
        for line in p.stdout:
            line = line.rstrip("\n"); last = line
            if not line.startswith("{"):
                self.say(line)
        p.wait(); p.stdout.close(); setattr(self, proc_attr, None)
        try:
            return json.loads(last)
        except ValueError:
            return None

    def run_keywords(self):
        n = max(1, int((self.cfg.get("keywords") or {}).get("batch") or 20))
        return self._run_phase("kw_proc", [sys.executable, "-m", "filedex.cli", "keywords", "run", "-v", "--force", "--limit", str(n)])

    def run_embeddings(self):
        n = max(1, int((self.cfg.get("embeddings") or {}).get("batch") or 8))
        return self._run_phase("emb_proc", [sys.executable, "-m", "filedex.cli", "embed", "run", "-v", "--force", "--limit", str(n)])

    @property
    def keywords_running(self):
        p = self.kw_proc
        return p is not None and p.poll() is None

    @property
    def embeddings_running(self):
        p = self.emb_proc
        return p is not None and p.poll() is None

    def _phase_loop(self, kind, wake, run_fn, count_key, err_key):
        """Shared background loop for optional model phases (keywords, embeddings).
        Imports the phase module lazily so disabled phases add zero startup memory."""
        paused_k, req_k = f"{kind}_paused", f"{kind}_requested"
        while True:
            wake.clear()
            cfg = self.cfg
            more = False
            try:
                if ((cfg.get(kind) or {}).get("enabled") or getattr(self, req_k)) and not getattr(self, paused_k) \
                        and self.idle():
                    mod = __import__(f"filedex.{kind}", fromlist=[kind])
                    con = db.connect(cfg["db_path"], readonly=True)
                    try:
                        todo = mod.todo(con)
                    finally:
                        con.close()
                    if not todo:
                        setattr(self, req_k, False)
                    else:
                        r = run_fn() or {}
                        if r.get(f"{kind}_skipped"):
                            setattr(self, req_k, False)
                            self.say(f"{kind}: " + r[f"{kind}_skipped"])
                        elif r.get(f"{kind}_unreachable"):  # back off; next tick tries again
                            self.say(f"{kind}: model unreachable, retrying later: " + r[f"{kind}_unreachable"])
                        elif not r.get("left"):
                            setattr(self, req_k, False)
                        else:  # keep going while batches make progress
                            more = bool(r.get(count_key, 0) + r.get(err_key, 0)) and not getattr(self, paused_k)
            except Exception as e:
                self.say(f"{kind}: {type(e).__name__}: {e}")
            if not more:
                wake.wait(min(60, max(5, float(cfg["storage"]["inbox_poll_seconds"]))))

    def keyword_loop(self):
        """Background keyword batches: automatic when keywords.enabled, or after Generate now."""
        self._phase_loop("keywords", self.kw_wake, self.run_keywords, "keywords", "keyword_errors")

    def embed_loop(self):
        """Background embedding batches: automatic when embeddings.enabled, or after Generate now."""
        self._phase_loop("embeddings", self.emb_wake, self.run_embeddings, "embedded", "embed_errors")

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
            return self.proc_kind
        if self.job and self.job["thread"].is_alive():
            return self.job["kind"]
        return None

    def idle(self):
        return time.time() - self.active_at >= IDLE_SECONDS

    def touch(self):
        """A user write request: kill background filler (auto extraction, thumbnails, keywords,
        embeddings) so it can't hold the database; the scheduler resumes once the user is idle."""
        self.active_at = time.time()
        for label, attr in (("keywords", "kw_proc"), ("embeddings", "emb_proc")):
            cp = getattr(self, attr)
            if cp is not None and cp.poll() is None:
                self.say(f"— {label}: paused while you work —")
                try:
                    os.killpg(cp.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        p = self.proc
        if self.proc_auto and p is not None and p.poll() is None:
            self.yielding = True
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            for _ in range(50):
                if self.proc is None:
                    break
                time.sleep(0.1)

    def yield_thumbs(self):
        """Thumbnail batches are background filler: kill one so a user action can start."""
        p = self.proc
        if self.proc_kind == "thumbs" and p is not None and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            for _ in range(50):
                if self.proc is None:
                    break
                time.sleep(0.1)

    def start_job(self, kind, fn, *, needs_lock=True):
        """Run fn(stop_event, log) in a thread; result/exception kept in self.job."""
        from ..util import acquire_lock
        self.yield_thumbs()
        if self.busy():
            raise HttpError(409, f"Another job is running ({self.busy()})")
        fd = acquire_lock(self.cfg) if needs_lock else None
        if needs_lock and fd is None:
            raise HttpError(409, "Indexing is running (maybe from the CLI); try later")
        stop = threading.Event()
        job = {"kind": kind, "stop": stop, "started": time.time(), "result": None, "error": None, "ended": None}

        def run():
            self.say(f"— start: {kind} —")
            try:
                job["result"] = fn(stop, self.say)
                self.say(f"— done: {kind} — " + json.dumps(job["result"], ensure_ascii=False, default=str)[:600])
            except Exception as e:
                job["error"] = f"{type(e).__name__}: {e}"
                self.say(f"— failed: {kind} — {job['error']}")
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

    def run_index(self, retry_errors=False, scan=False, auto=False):
        """Run `filedex index` in a child process (own session) so stop can kill it instantly.
        auto: background batch that user activity may interrupt (see touch)."""
        cmd = [sys.executable, "-m", "filedex.cli", "index", "--trace"] + (["--retry-errors"] if retry_errors else [])
        cmd += ["--limit", str(max(1, int(self.cfg["storage"]["extract_batch"]))), "--no-thumbs", "--no-keywords", "--no-embed"]
        self.proc_kind = "index"
        self.proc_auto = auto and not scan
        if not scan:
            cmd += ["--no-scan", "--newest-first"]
        self.say("— indexing started —")
        self.stopping = self.yielding = False
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     text=True, bufsize=1, start_new_session=True, cwd=REPO)
        last = ""
        for line in self.proc.stdout:
            line = line.rstrip("\n")
            self.say(line); last = line
        rc = self.proc.wait()
        self.proc.stdout.close()
        self.proc = None
        self.kw_wake.set()  # fresh bodies may need keywords
        self.emb_wake.set()  # fresh bodies may need embeddings
        if self.yielding and not self.stopping:
            self.yielding = False
            self.say("— extraction paused while you work; resumes when idle —")
        elif self.stopping:
            con = db.connect(self.cfg["db_path"])
            db.set_meta(con, "scan_state", "interrupted")
            db.set_meta(con, "last_scan_end", time.time())
            con.commit(); con.close()
            self.say("— stopped — unfinished files stay pending for next run")
            self.last_error = None
        elif rc == 0:
            self.say("— done — " + last)
            self.last_error = None
        else:
            self.last_error = last or f"exit {rc}"
            self.say("— failed — " + self.last_error)

    def stop(self, kind=None):
        """Pause background work: kind = extract | keywords | embeddings | thumbs, None = everything (and jobs)."""
        if kind in (None, "extract"):
            self.extract_paused = True
            self.extract_requested = False
            self.sync_requested = False
        if kind in (None, "keywords"):
            self.keywords_paused = True
            self.keywords_requested = False
        if kind in (None, "embeddings"):
            self.embeddings_paused = True
            self.embeddings_requested = False
        if kind in (None, "thumbs"):
            self.thumbs_paused = True
        if kind in (None, "keywords") and self.keywords_running:
            try:
                os.killpg(self.kw_proc.pid, signal.SIGKILL)
            except (ProcessLookupError, AttributeError):
                pass
        if kind in (None, "embeddings") and self.embeddings_running:
            try:
                os.killpg(self.emb_proc.pid, signal.SIGKILL)
            except (ProcessLookupError, AttributeError):
                pass
        own = {"extract": "index", "thumbs": "thumbs"}.get(kind)
        p = self.proc
        if kind not in ("keywords", "embeddings") and p and p.poll() is None and (own is None or self.proc_kind == own):
            self.stopping = True
            try:
                os.killpg(p.pid, signal.SIGKILL)  # whole group: plugin subprocesses too
            except ProcessLookupError:
                pass
        if kind is None and self.job and self.job["thread"].is_alive():
            self.job["stop"].set()

    def request_sync(self):
        from ..util import acquire_lock
        self.yield_thumbs()
        with self.lock:
            if self.running or self.sync_requested:
                raise HttpError(409, "Another job is running")
            fd = acquire_lock(self.cfg)
            if fd is None:
                raise HttpError(409, "Another job is running")
            os.close(fd)
            self.sync_requested = True
            self.wake.set()

    @staticmethod
    def work(cfg, con):
        """Files the extraction child can still make progress on."""
        return con.execute("SELECT count(*) FROM files WHERE trashed IS NULL AND status='pending' AND is_dir=0").fetchone()[0]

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
                        pending = self.work(cfg, con)
                        if self.retry:
                            from ..util import acquire_lock
                            fd = acquire_lock(cfg)
                            if fd is None: raise BlockingIOError('Another job is running')
                            try:
                                from ..indexer import requeue
                                requeue(cfg, con, "errors")
                                con.commit(); self.retry = False
                                pending = max(pending, 1)
                            finally:
                                os.close(fd)
                    finally:
                        con.close()
                    scan, self.sync_requested = self.sync_requested, False
                    if scan or ((cfg["storage"]["auto_extract"] or self.extract_requested) and not self.extract_paused
                                and pending and self.idle()):
                        self.run_index(scan=scan, auto=True)
                        # Continue batches promptly; back off when plugins cannot make progress.
                        con = db.connect(cfg["db_path"], readonly=True)
                        try:
                            remaining = self.work(cfg, con)
                        finally:
                            con.close()
                        if remaining and remaining < pending and not self.extract_paused:
                            continue
                        if not remaining:
                            self.extract_requested = False
                    if cfg["storage"]["auto_thumbs"] and not self.thumbs_paused and self.busy() is None and self.idle():
                        from .. import thumbs
                        con = db.connect(cfg["db_path"], readonly=True)
                        try:
                            todo = thumbs.pending(con)
                        finally:
                            con.close()
                        if todo:
                            r = self.run_thumbs()
                            if r and r.get("left") and r.get("thumbs", 0) + r.get("failed", 0) and not self.thumbs_paused:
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
            raise PermissionError("Internal directories are off limits")
        return rp
    raise PermissionError("Outside the storage root")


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
            self.token_id = tokens.verify(h[7:].strip())
            return not session_only and self.token_id is not None
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and "." in v:
                ts, sig = v.split(".", 1)
                if ts.isdigit() and time.time() - int(ts) < SESSION_TTL and hmac.compare_digest(sig, sign(ts)):
                    return True
        return False

    @property
    def access(self):
        """{write, allow, deny} of the API token in use; None for web sessions/full tokens."""
        tid = getattr(self, "token_id", None)
        a = tokens.access(tid) if tid else None
        return a if a and (not a["write"] or a["allow"] or a["deny"]) else None

    @property
    def scope(self):
        """(allow, deny) for db._build(scope=) / db.in_scope, or None = everything."""
        a = self.access
        return (a["allow"], a["deny"]) if a and (a["allow"] or a["deny"]) else None

    def filters(self, src):
        """util.search_filters(src) with this request's token scope applied."""
        from .. import util
        f = util.search_filters(src)
        if self.scope:
            f["scope"] = self.scope
        return f

    def check_ids(self, con, ids):
        """403 unless every id is inside this request's token scope."""
        if self.scope and db.in_scope(con, ids, self.scope) != {int(i) for i in ids}:
            raise HttpError(403, "Outside this API key's tags")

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
        if u.path == "/dav" or u.path.startswith("/dav/"):
            from . import api_dav
            return api_dav.handle(self, method, u.path)
        if method not in ("GET", "HEAD", "POST"):
            return self.send(405, {"error": "method not allowed"}, headers=[("Allow", "GET, HEAD, POST, OPTIONS")])
        if method in ("GET", "HEAD") and not u.path.startswith("/api/"):
            return self._static(u.path)
        ent = ROUTES.get(("GET" if method == "HEAD" else method, u.path))
        if not ent:
            m = re.match(r"^/api/v1(/.*)$", u.path)  # versioned alias for app clients
            ent = ROUTES.get(("GET" if method == "HEAD" else method, "/api" + m.group(1))) if m else None
        if not ent:
            return self.send(404, {"error": "not found"})
        fn, need_auth, scoped, writes = ent
        self.token_id = None
        if need_auth and not self.authed(session_only=need_auth == "session"):
            if need_auth == "session" and self.authed():
                return self.send(403, {"error": "This action needs a web login (API tokens are not allowed)"})
            return self.send(401, {"error": "login required"})
        if not need_auth and self.headers.get("Authorization", "").startswith("Bearer "):
            self.authed()  # public routes (file/thumb) still apply a token's limits
        acc = self.access
        if acc and writes and not acc["write"]:
            return self.send(403, {"error": "This API key is read-only"})
        if acc and (acc["allow"] or acc["deny"]) and not scoped and need_auth:
            return self.send(403, {"error": "Not available for API keys limited to tags"})
        if method == "POST" and need_auth and not self._csrf_ok():
            return self.send(403, {"error": "cross-origin request refused"})
        if writes and re.sub(r"^/api/v1/", "/api/", u.path) not in CONTROL_ROUTES:
            S.touch()  # user activity first: background work steps aside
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

    def _static(self, path):
        """web/dist: hashed /assets/* are cached forever, everything else falls back to index.html."""
        rel = os.path.normpath(path.lstrip("/")) if path not in ("", "/") else "index.html"
        p = os.path.join(DIST, rel)
        if rel.startswith("..") or not os.path.isfile(p):
            p = os.path.join(DIST, "index.html")
            if not os.path.isfile(p):
                return self.send(503, b"frontend not built: cd web && npm install && npm run build", "text/plain; charset=utf-8")
        ctype = STATIC_TYPES.get(os.path.splitext(p)[1], "application/octet-stream")
        cache = "public, max-age=31536000, immutable" if rel.startswith("assets/") else "no-cache"
        self.send_response(200)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(os.path.getsize(p))), ("X-Content-Type-Options", "nosniff"),
                     ("X-Frame-Options", "DENY"), ("Referrer-Policy", "same-origin"), ("Cache-Control", cache)):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            with open(p, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 256 * 1024)  # stream, never hold whole bundles


    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def do_OPTIONS(self):
        if self.path.startswith("/dav"):
            return self._dispatch("OPTIONS")
        self.send(204, b"", headers=[("Allow", "GET, HEAD, POST, OPTIONS"), ("DAV", "1")])  # Windows probes /

    def __getattr__(self, name):  # WebDAV verbs (PROPFIND, LOCK, PUT...) -> _dispatch
        if name.startswith("do_") and name[3:].isupper():
            return lambda: self._dispatch(name[3:])
        raise AttributeError(name)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)  # dual-stack
        super().server_bind()


def serve(cfg):
    from . import api_auth, api_files, api_tags, api_storage, api_admin, api_agent, api_preview, api_advanced  # noqa: F401 (register routes)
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
    threading.Thread(target=S.keyword_loop, daemon=True).start()
    threading.Thread(target=S.embed_loop, daemon=True).start()
    print(f"filedex web on [{host}]:{port}", flush=True)
    httpd.serve_forever()
