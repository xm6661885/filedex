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
        self.thumbs_requested = False   # Generate now: run batches even with auto_thumbs off
        self.keywords_paused = False
        self.keywords_requested = False  # Generate now: run batches even with keywords.enabled off
        self.embeddings_paused = False
        self.embeddings_requested = False  # Generate now: run batches even with embeddings.enabled off
        self.phase_backoff = {}         # kind -> retry-after timestamp (unreachable / stuck)
        self.proc_kind = "index"
        self.proc_auto = False          # self.proc is background filler (yields on user writes/jobs)
        self.active_at = 0.0            # last user write request; background work waits IDLE_SECONDS
        self.yielding = False

    def _run_phase(self, kind, cmd, *, auto=True, log_prefix=None):
        """Run one bounded background phase batch in self.proc (only one child at a time)."""
        self.stopping = self.yielding = False
        self.proc_kind = kind
        self.proc_auto = auto
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             text=True, bufsize=1, start_new_session=True, cwd=REPO)
        self.proc = p
        last = ""
        for line in p.stdout:
            line = line.rstrip("\n"); last = line
            if log_prefix:
                if line.startswith(log_prefix):
                    self.say(line)
            elif not line.startswith("{"):
                self.say(line)
        p.wait(); p.stdout.close(); self.proc = None
        if self.yielding and not self.stopping:
            self.yielding = False
            self.say(f"— {kind}: paused while you work; resumes when idle —")
            return None
        try:
            return json.loads(last)
        except ValueError:
            return None

    def run_thumbs(self):
        """One bounded thumbnail batch in a child process (PIL/ffmpeg memory goes away with it)."""
        n = max(1, int(self.cfg["storage"]["thumb_batch"]))
        return self._run_phase("thumbs", [sys.executable, "-m", "filedex.cli", "thumbs", "-v", "--limit", str(n)], log_prefix="[thumb]")

    def run_keywords(self):
        n = max(1, int((self.cfg.get("keywords") or {}).get("batch") or 20))
        return self._run_phase("keywords", [sys.executable, "-m", "filedex.cli", "keywords", "run", "-v", "--force", "--limit", str(n)])

    def run_embeddings(self):
        n = max(1, int((self.cfg.get("embeddings") or {}).get("batch") or 8))
        return self._run_phase("embeddings", [sys.executable, "-m", "filedex.cli", "embed", "run", "-v", "--force", "--limit", str(n)])

    @property
    def keywords_running(self):
        p = self.proc
        return p is not None and p.poll() is None and self.proc_kind == "keywords"

    @property
    def embeddings_running(self):
        p = self.proc
        return p is not None and p.poll() is None and self.proc_kind == "embeddings"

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

    def yield_bg(self, kinds=None):
        """Kill running background filler (auto extraction / thumbs / keywords / embeddings) so
        a user write, job, sync, or higher-priority phase can run immediately."""
        p = self.proc
        if self.proc_auto and p is not None and p.poll() is None and (kinds is None or self.proc_kind in kinds):
            self.yielding = True
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            for _ in range(50):
                if self.proc is None:
                    break
                time.sleep(0.1)

    def touch(self):
        """A user write request: kill background filler so it can't hold the database;
        the scheduler resumes once the user is idle."""
        self.active_at = time.time()
        self.yield_bg()

    def start_job(self, kind, fn, *, needs_lock=True):
        """Run fn(stop_event, log) in a thread; result/exception kept in self.job."""
        from ..util import acquire_lock
        self.yield_bg()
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
            self.thumbs_requested = False
        own = {"extract": "index", "thumbs": "thumbs", "keywords": "keywords", "embeddings": "embeddings"}.get(kind)
        p = self.proc
        if p and p.poll() is None and (own is None or self.proc_kind == own):
            self.stopping = True
            try:
                os.killpg(p.pid, signal.SIGKILL)  # whole group: plugin subprocesses too
            except ProcessLookupError:
                pass
        if kind is None and self.job and self.job["thread"].is_alive():
            self.job["stop"].set()
        if kind is not None:
            self.wake.set()  # let the next eligible phase run once this one pauses

    def request_sync(self):
        from ..util import acquire_lock
        self.yield_bg()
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

    def _run_bg_phase(self, kind, todo_fn, run_fn, count_key, err_key):
        """Run one batch of a lower-priority phase (thumbs / keywords / embeddings) if enabled
        or requested, not paused, and not backed off. Returns True if the scheduler should loop
        immediately for the next batch (re-checking higher-priority work first)."""
        cfg = self.cfg
        req_k, paused_k = f"{kind}_requested", f"{kind}_paused"
        enabled = cfg["storage"]["auto_thumbs"] if kind == "thumbs" else bool((cfg.get(kind) or {}).get("enabled"))
        if not ((enabled or getattr(self, req_k)) and not getattr(self, paused_k)):
            return False
        if time.time() < self.phase_backoff.get(kind, 0):
            return False
        con = db.connect(cfg["db_path"], readonly=True)
        try:
            todo = todo_fn(con, cfg)
        finally:
            con.close()
        if not todo:
            setattr(self, req_k, False)
            return False
        r = run_fn()
        if r is None:  # interrupted by user activity or crash
            return False
        if r.get(f"{kind}_skipped"):
            setattr(self, req_k, False)
            self.say(f"{kind}: " + r[f"{kind}_skipped"])
            return False
        if r.get(f"{kind}_unreachable"):
            self.phase_backoff[kind] = time.time() + 120
            self.say(f"{kind}: model unreachable, retrying later: " + r[f"{kind}_unreachable"])
            return False
        if not r.get("left"):
            setattr(self, req_k, False)
            return False
        if r.get(count_key, 0) + r.get(err_key, 0) > 0:
            return not getattr(self, paused_k)
        self.phase_backoff[kind] = time.time() + 120
        return False

    def scheduler(self):
        """Single sequential background pipeline: Inbox poll -> Sync/Extraction -> Thumbnails
        -> Keywords -> Embeddings. Never runs two phases concurrently; lower-priority phases only
        run when extraction is finished, disabled, or paused."""
        from .. import storage
        last_poll = last_purge = 0
        dirs_ensured = False
        was_unavailable = False
        while True:
            self.wake.clear()
            cfg = self.reload()
            try:
                avail = storage.is_available(cfg)
                if not avail:
                    dirs_ensured = False
                    if not was_unavailable:
                        self.say(f"storage root unavailable: {storage.root(cfg)}")
                        was_unavailable = True
                    if self.sync_requested:
                        self.sync_requested = False
                        self.say("storage root unavailable; skipping sync")
                elif was_unavailable:
                    self.say(f"storage root available: {storage.root(cfg)}")
                    was_unavailable = False
                if self.busy() in (None, "sync"):
                    con = db.connect(cfg["db_path"])
                    try:
                        if avail and not dirs_ensured:
                            if not os.path.isdir(storage.inbox(cfg)):
                                storage.ensure_dirs(cfg, con)
                            dirs_ensured = True
                        now = time.time()
                        if avail and now - last_poll >= max(1, float(cfg["storage"]["inbox_poll_seconds"])):
                            storage.poll_inbox(cfg, con); last_poll = now
                        if avail and now - last_purge >= 86400:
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
                    can_extract = ((cfg["storage"]["auto_extract"] or self.extract_requested)
                                   and not self.extract_paused and pending and self.idle()
                                   and time.time() >= self.phase_backoff.get("extract", 0))
                    if avail and (scan or can_extract):
                        self.run_index(scan=scan, auto=not scan)
                        con = db.connect(cfg["db_path"], readonly=True)
                        try:
                            remaining = self.work(cfg, con)
                        finally:
                            con.close()
                        if not remaining:
                            self.extract_requested = False
                        elif (scan or remaining < pending) and (cfg["storage"]["auto_extract"] or self.extract_requested) \
                                and not self.extract_paused and self.idle():
                            continue  # keep draining extraction before starting lower-priority phases
                        elif not scan and remaining >= pending and not self.extract_paused and self.idle() and not self.stopping:
                            self.phase_backoff["extract"] = time.time() + 120
                    if self.busy() is None and self.idle():
                        from .. import thumbs, keywords as kw_mod, embeddings as emb_mod
                        if avail and self._run_bg_phase("thumbs", lambda c, _: thumbs.pending(c), self.run_thumbs, "thumbs", "failed"):
                            continue
                        if self.busy() is None and self.idle() and self._run_bg_phase(
                                "keywords", lambda c, _: kw_mod.todo(c), self.run_keywords, "keywords", "keyword_errors"):
                            continue
                        if self.busy() is None and self.idle() and self._run_bg_phase(
                                "embeddings", lambda c, cf: emb_mod.todo(c, cf), self.run_embeddings, "embedded", "embed_errors"):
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
    except OSError as e:
        print(f"filedex: storage root unavailable at startup ({e}); waiting for mount", flush=True)
    finally:
        con.close()
    host, port = cfg["web"]["host"], int(cfg["web"]["port"])
    Server.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
    httpd = Server((host, port), Req)
    threading.Thread(target=S.scheduler, daemon=True).start()
    print(f"filedex web on [{host}]:{port}", flush=True)
    httpd.serve_forever()
