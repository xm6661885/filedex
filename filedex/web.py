"""Web UI + JSON API + periodic indexer, all stdlib (one small process)."""
import datetime, hashlib, hmac, http.server, json, os, socket, socketserver, threading, time, urllib.parse

from . import config, db, plugins
from .cli import acquire_lock, parse_size, parse_time
from .indexer import Indexer

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
COOKIE = "filedex_session"
SESSION_TTL = 30 * 86400


class State:
    def __init__(self):
        self.cfg = config.load()
        self.ix = None
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.last_error = None
        self.fails = {}  # ip -> [count, first_ts] for login throttling

    def run_index(self, retry_errors=False):
        fd = acquire_lock(self.cfg)
        if fd is None:
            return False
        try:
            self.ix = Indexer(self.cfg, log=lambda m: print(m, flush=True))
            s = self.ix.run(retry_errors=retry_errors)
            print("index run:", json.dumps(s, ensure_ascii=False), flush=True)
            self.last_error = None
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            print("index failed:", self.last_error, flush=True)
        finally:
            self.ix = None
            os.close(fd)
        return True

    def scheduler(self):
        time.sleep(5)
        while True:
            self.cfg = config.load()
            interval = float(self.cfg.get("scan_interval_minutes") or 0)
            retry = getattr(self, "_retry", False); self._retry = False
            con = db.connect(self.cfg["db_path"])
            last = float(db.get_meta(con, "last_scan_end", "0") or 0)
            con.close()
            due = interval > 0 and time.time() - last >= interval * 60
            if due or self.wake.is_set():
                self.wake.clear()
                self.run_index(retry_errors=retry)
            self.wake.wait(60)


S = State()


def sign(ts):
    return hmac.new(S.cfg["web"]["secret"].encode(), str(ts).encode(), hashlib.sha256).hexdigest()


def authed(handler):
    c = handler.headers.get("Cookie", "")
    for part in c.split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE and "." in v:
            ts, sig = v.split(".", 1)
            if ts.isdigit() and time.time() - int(ts) < SESSION_TTL and hmac.compare_digest(sig, sign(ts)):
                return True
    return False


def redact(cfg):
    c = json.loads(json.dumps(cfg))
    for p in c.get("plugins", {}).values():
        if p.get("api_key"):
            p["api_key"] = "__unchanged__"
    c["web"]["password"] = "__unchanged__"
    c["web"].pop("secret", None)
    return c


def unredact(new):
    raw = json.load(open(config.CONFIG_PATH, encoding="utf-8")) if os.path.exists(config.CONFIG_PATH) else {}
    old = config._merge(config.DEFAULT, raw)
    for name, p in new.get("plugins", {}).items():
        if p.get("api_key") == "__unchanged__":
            p["api_key"] = old.get("plugins", {}).get(name, {}).get("api_key", "")
    w = new.setdefault("web", {})
    if w.get("password") in (None, "", "__unchanged__"):
        w["password"] = old["web"]["password"]
    w["secret"] = old["web"].get("secret") or os.urandom(24).hex()
    return new


class H(http.server.BaseHTTPRequestHandler):
    server_version = "filedex"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def _ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v for k, v in urllib.parse.parse_qs(u.query).items()}
        g = lambda k, d=None: q.get(k, [d])[0] or d
        if u.path in ("/", "/index.html"):
            return self._send(200, open(os.path.join(STATIC, "index.html"), "rb").read(), "text/html; charset=utf-8")
        if u.path == "/api/me":
            return self._send(200, {"authed": authed(self)})
        if not authed(self):
            return self._send(401, {"error": "login required"})
        try:
            if u.path == "/api/search":
                con = db.connect(S.cfg["db_path"], readonly=True)
                try:
                    rows = db.search(con, g("q", ""), ext=[e for e in g("ext", "").replace(",", " ").split() if e] or None,
                                     under=g("under"), field=g("field", "all"), sort=g("sort", "rank"),
                                     min_size=parse_size(g("min_size")), max_size=parse_size(g("max_size")),
                                     after=parse_time(g("after")), before=parse_time(g("before")),
                                     limit=min(int(g("limit", 50)), 500), offset=int(g("offset", 0)))
                finally:
                    con.close()
                return self._send(200, rows)
            if u.path == "/api/show":
                con = db.connect(S.cfg["db_path"], readonly=True)
                r = con.execute("SELECT f.*, substr(fts.body,1,20000) AS body FROM files f "
                                "LEFT JOIN fts ON fts.rowid=f.id WHERE f.id=?", (int(g("id", 0)),)).fetchone()
                con.close()
                return self._send(200 if r else 404, dict(r) if r else {"error": "not found"})
            if u.path == "/api/status":
                con = db.connect(S.cfg["db_path"], readonly=True)
                st = db.stats(con); con.close()
                st["running"] = S.ix is not None
                st["last_error"] = S.last_error
                st["db_bytes"] = os.path.getsize(S.cfg["db_path"])
                return self._send(200, st)
            if u.path == "/api/errors":
                con = db.connect(S.cfg["db_path"], readonly=True)
                rows = [dict(r) for r in con.execute(
                    "SELECT id,path,plugin,error FROM files WHERE status='error' ORDER BY id DESC LIMIT 200")]
                con.close()
                return self._send(200, rows)
            if u.path == "/api/config":
                return self._send(200, redact(config.load()))
            if u.path == "/api/plugins":
                found, ext_map = plugins.discover(config.load())
                out = []
                for name, p in found.items():
                    out.append({"name": name, "description": p.manifest.get("description", ""),
                                "enabled": p.enabled, "extensions": p.extensions,
                                "active": sorted(e for e, x in ext_map.items() if x is p),
                                "defaults": p.default_options, "folder": p.folder})
                return self._send(200, out)
        except Exception as e:
            return self._send(400, {"error": f"{type(e).__name__}: {e}"})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            body = self._body()
        except Exception as e:
            return self._send(400, {"error": str(e)})
        if u.path == "/api/login":
            ip = self._ip()
            cnt, first = S.fails.get(ip, [0, time.time()])
            if time.time() - first > 900:
                cnt, first = 0, time.time()
            if cnt >= 10:
                return self._send(429, {"error": "too many attempts, wait 15 minutes"})
            if hmac.compare_digest(str(body.get("password", "")).encode(), str(S.cfg["web"]["password"]).encode()):
                S.fails.pop(ip, None)
                ts = str(int(time.time()))
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self._send(200, {"ok": True}, headers=[(
                    "Set-Cookie", f"{COOKIE}={ts}.{sign(ts)}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_TTL}{secure}")])
            S.fails[ip] = [cnt + 1, first]
            return self._send(403, {"error": "wrong password"})
        if u.path == "/api/logout":
            return self._send(200, {"ok": True}, headers=[("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0")])
        if not authed(self):
            return self._send(401, {"error": "login required"})
        if u.path == "/api/reindex":
            S._retry = bool(body.get("retry_errors"))
            S.wake.set()
            return self._send(200, {"ok": True, "running": S.ix is not None})
        if u.path == "/api/stop":
            if S.ix:
                S.ix.stop.set()
            return self._send(200, {"ok": True})
        if u.path == "/api/config":
            try:
                new = unredact(body)
                config._merge(config.DEFAULT, new)  # shape check
                config.save(new)
                S.cfg = config.load()
            except Exception as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)  # dual-stack
        super().server_bind()


def serve(cfg):
    S.cfg = cfg
    host, port = cfg["web"]["host"], int(cfg["web"]["port"])
    Server.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
    httpd = Server((host, port), H)
    threading.Thread(target=S.scheduler, daemon=True).start()
    print(f"filedex web on [{host}]:{port}", flush=True)
    httpd.serve_forever()
