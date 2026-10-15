"""Web UI + JSON API + periodic indexer, all stdlib (one small process)."""
import collections, datetime, hashlib, hmac, http.server, io, json, os, socket, socketserver, threading, time, urllib.parse

from . import agent, config, db, plugins
from .cli import acquire_lock, parse_size, parse_time
from .indexer import Indexer

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
COOKIE = "filedex_session"
SESSION_TTL = 30 * 86400
PREVIEW_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"})
AGENT_SLOTS = threading.BoundedSemaphore(2)


class State:
    def __init__(self):
        self.cfg = config.load()
        self.proc = None
        self.stopping = False
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.last_error = None
        self.console = collections.deque(maxlen=500)  # (seq, ts, line)
        self.seq = 0
        self.fails = {}  # ip -> [count, first_ts] for login throttling

    def say(self, m):
        with self.lock:
            self.seq += 1
            self.console.append((self.seq, time.time(), m))

    def run_index(self, retry_errors=False):
        """Run `filedex index` in a child process (own session) so stop can kill it instantly."""
        import subprocess, sys
        cmd = [sys.executable, "-m", "filedex.cli", "index", "--trace"] + (["--retry-errors"] if retry_errors else [])
        self.say("— 开始索引 —")
        self.stopping = False
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     text=True, bufsize=1, start_new_session=True,
                                     cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        last = ""
        for line in self.proc.stdout:
            line = line.rstrip("\n")
            print(line, flush=True); self.say(line); last = line
        rc = self.proc.wait()
        self.proc = None
        if self.stopping:
            # killed mid-run: no in-flight row was committed, so they are still 'pending'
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
        p = getattr(self, "proc", None)
        if p and p.poll() is None:
            self.stopping = True
            import signal
            try:
                os.killpg(p.pid, signal.SIGKILL)  # whole group: plugin subprocesses too
            except ProcessLookupError:
                pass

    @property
    def running(self):
        p = getattr(self, "proc", None)
        return p is not None and p.poll() is None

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


def resolve(path):
    """Realpath of `path` if it lies inside a configured root, else raise (no escaping via .. or symlinks)."""
    if not path:
        raise ValueError("path required")
    rp = os.path.realpath(os.path.expanduser(path))
    for root in S.cfg["roots"]:
        r = os.path.realpath(root)
        if rp == r or rp.startswith(r.rstrip("/") + "/"):
            return rp
    raise PermissionError("不在已配置的索引目录内")


def row_by(con, id=None, path=None):
    if id:
        return con.execute("SELECT f.*, fts.body FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.id=?",
                           (int(id),)).fetchone()
    return con.execute("SELECT f.*, fts.body FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.path=?",
                       (os.path.abspath(path),)).fetchone()


def next_scan():
    interval = float(S.cfg.get("scan_interval_minutes") or 0)
    if interval <= 0:
        return None
    con = db.connect(S.cfg["db_path"], readonly=True)
    last = float(db.get_meta(con, "last_scan_end", "0") or 0); con.close()
    # scheduler polls every 60s
    return max(last + interval * 60, time.time())


def redact(cfg):
    c = json.loads(json.dumps(cfg))
    for name, keys in plugins.secret_keys(cfg).items():
        p = c.get("plugins", {}).get(name, {})
        for k in keys:
            if p.get(k):
                p[k] = "__unchanged__"
    c["web"]["password"] = "__unchanged__"
    c["web"].pop("secret", None)
    return c


def unredact(new):
    raw = json.load(open(config.CONFIG_PATH, encoding="utf-8")) if os.path.exists(config.CONFIG_PATH) else {}
    old = config._merge(config.DEFAULT, raw)
    for name, p in new.get("plugins", {}).items():
        for k, v in p.items():
            if v == "__unchanged__":
                p[k] = old.get("plugins", {}).get(name, {}).get(k, "")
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

    def _file(self, p):
        size = os.path.getsize(p)
        name = urllib.parse.quote(os.path.basename(p))
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{name}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(p, "rb") as f:
            while chunk := f.read(256 * 1024):  # stream; never load whole file
                self.wfile.write(chunk)

    def _preview(self, p):
        from PIL import Image, ImageOps
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        with Image.open(p) as img:
            if img.width * img.height > 100_000_000:
                return self._send(413, {"error": "image too large for preview"})
            img.draft("RGB", (320, 320))
            img = ImageOps.exif_transpose(img)
            img.thumbnail((320, 320), Image.Resampling.LANCZOS)
            if img.mode not in ("RGB", "L"):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, "white")
                bg.paste(rgba, mask=rgba.getchannel("A"))
                img = bg
            out = io.BytesIO()
            img.convert("RGB").save(out, "JPEG", quality=78)
        return self._send(200, out.getvalue(), "image/jpeg")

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
                                     under=g("under"), field="fast" if g("fast") in ("1", "true") else g("field", "all"), sort=g("sort", "rank"),
                                     min_size=parse_size(g("min_size")), max_size=parse_size(g("max_size")),
                                     after=parse_time(g("after")), before=parse_time(g("before")),
                                     limit=min(int(g("limit", 50)), 500), offset=int(g("offset", 0)),
                                     count_cap=min(int(g("count", 0)), 100000))
                finally:
                    con.close()
                if isinstance(rows, tuple):
                    return self._send(200, {"rows": rows[0], "total": rows[1]})
                return self._send(200, rows)
            if u.path == "/api/show":
                con = db.connect(S.cfg["db_path"], readonly=True)
                r = row_by(con, g("id"), g("path")); con.close()
                if not r:
                    return self._send(404, {"error": "未索引"})
                d = dict(r); d["body"] = d["body"] or ""
                d["body_chars"] = len(d["body"])
                d["exists"] = os.path.exists(d["path"])
                return self._send(200, d)
            if u.path == "/api/roots":
                return self._send(200, [{"path": r, "exists": os.path.isdir(r)} for r in S.cfg["roots"]])
            if u.path == "/api/ls":
                d = resolve(g("path"))
                if not os.path.isdir(d):
                    raise ValueError("不是目录")
                ents = []
                with os.scandir(d) as it:
                    for e in it:
                        try:
                            st = e.stat(follow_symlinks=False); isd = e.is_dir()
                        except OSError:
                            continue
                        ents.append({"name": e.name, "path": e.path, "is_dir": isd,
                                     "size": 0 if isd else st.st_size, "mtime": st.st_mtime})
                con = db.connect(S.cfg["db_path"], readonly=True)
                idx = {r["path"]: dict(r) for r in con.execute(
                    "SELECT id, path, status, plugin FROM files WHERE dir=?", (d,))}
                con.close()
                for e in ents:
                    i = idx.get(e["path"])
                    e.update({"id": i["id"], "status": i["status"], "plugin": i["plugin"]} if i else {"id": None})
                ents.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
                parent = None if d in [os.path.realpath(r) for r in S.cfg["roots"]] else os.path.dirname(d)
                return self._send(200, {"path": d, "parent": parent, "entries": ents[:5000],
                                        "truncated": len(ents) > 5000})
            if u.path == "/api/download":
                if g("id"):
                    con = db.connect(S.cfg["db_path"], readonly=True)
                    r = con.execute("SELECT path FROM files WHERE id=?", (int(g("id")),)).fetchone(); con.close()
                    if not r:
                        return self._send(404, {"error": "not found"})
                    p = resolve(r[0])
                else:
                    p = resolve(g("path"))
                if not os.path.isfile(p):
                    return self._send(404, {"error": "文件不存在"})
                return self._file(p)
            if u.path == "/api/preview":
                con = db.connect(S.cfg["db_path"], readonly=True)
                try:
                    r = con.execute("SELECT path FROM files WHERE id=? AND is_dir=0", (int(g("id")),)).fetchone()
                finally:
                    con.close()
                if not r:
                    return self._send(404, {"error": "not found"})
                p = resolve(r[0])
                if os.path.splitext(p)[1].lower() not in PREVIEW_EXTS:
                    return self._send(415, {"error": "not an image"})
                if not os.path.isfile(p):
                    return self._send(404, {"error": "文件不存在"})
                return self._preview(p)
            if u.path == "/api/next_scan":
                return self._send(200, {"next_scan": next_scan()})
            if u.path == "/api/status":
                con = db.connect(S.cfg["db_path"], readonly=True)
                st = db.stats(con); con.close()
                st["running"] = S.running
                st["last_error"] = S.last_error
                st["db_bytes"] = os.path.getsize(S.cfg["db_path"])
                st["next_scan"] = None if S.running else next_scan()
                st["scan_interval_minutes"] = S.cfg.get("scan_interval_minutes")
                return self._send(200, st)
            if u.path == "/api/log":
                since = int(g("since", 0) or 0)
                with S.lock:
                    rows = [r for r in S.console if r[0] > since]
                return self._send(200, {"seq": S.seq, "lines": rows})
            if u.path == "/api/errors":
                con = db.connect(S.cfg["db_path"], readonly=True)
                rows = [dict(r) for r in con.execute(
                    "SELECT id,path,plugin,error FROM files WHERE status='error' ORDER BY id DESC LIMIT 200")]
                con.close()
                return self._send(200, rows)
            if u.path == "/api/skipped":
                con = db.connect(S.cfg["db_path"], readonly=True)
                try:
                    rows = [dict(r) for r in con.execute(
                        "SELECT id,path,ext FROM files WHERE status='skip' AND is_dir=0 ORDER BY id DESC LIMIT 200")]
                    extensions = [dict(r) for r in con.execute(
                        "SELECT ext, count(*) AS count FROM files WHERE status='skip' AND is_dir=0 "
                        "GROUP BY ext ORDER BY count DESC, ext")]
                finally:
                    con.close()
                return self._send(200, {"files": rows, "extensions": extensions})
            if u.path == "/api/config":
                return self._send(200, redact(config.load()))
            if u.path == "/api/agent/files":
                session = agent.get_session(g("session"))
                offset = max(0, int(g("offset", 0)))
                limit = max(1, min(int(g("limit", 30)), 100))
                return self._send(200, agent.file_rows(S.cfg, session, offset, limit))
            if u.path == "/api/agent/session":
                session = agent.get_session(g("session"))
                return self._send(200, agent.session_snapshot(S.cfg, session))
            if u.path == "/api/plugins":
                found, ext_map = plugins.discover(config.load())
                out = []
                for name, p in found.items():
                    try:
                        chk = p.check() if p.enabled else None
                    except Exception as e:
                        chk = f"{type(e).__name__}: {e}"
                    out.append({"name": name, "description": p.manifest.get("description", ""),
                                "enabled": p.enabled, "extensions": p.extensions,
                                "active": sorted(e for e, x in ext_map.items() if x is p),
                                "defaults": p.default_options, "folder": p.folder, "check": chk, "secrets": p.secrets,
                                "priority": p.priority})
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
        if u.path == "/api/agent/cancel":
            try:
                agent.get_session(body.get("session")).cancel.set()
                return self._send(200, {"ok": True})
            except Exception as e:
                return self._send(400, {"error": str(e)})
        if u.path == "/api/agent/clear":
            if body.get("session"):
                agent.clear_session(body["session"])
            return self._send(200, {"ok": True})
        if u.path == "/api/agent/run":
            question = str(body.get("question", "")).strip()
            if not question or len(question) > 4000:
                return self._send(400, {"error": "请输入 1–4000 字的问题"})
            cfg = config.load()
            if not all(cfg.get("agent", {}).get(k) for k in ("base_url", "api_key", "model")):
                return self._send(400, {"error": "请先在设置中填写 Agent 的 Base URL、API Key 和模型"})
            if not AGENT_SLOTS.acquire(blocking=False):
                return self._send(429, {"error": "Agent 正在处理其他请求，请稍后重试"})
            try:
                session = agent.get_session(body["session"]) if body.get("session") else agent.new_session()
                if not session.run_lock.acquire(blocking=False):
                    AGENT_SLOTS.release()
                    return self._send(409, {"error": "该 Agent 会话正在回答，请稍后"})
                session.cancel.clear()
            except Exception as e:
                AGENT_SLOTS.release()
                return self._send(400, {"error": str(e)})
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.close_connection = True
            def emit(event):
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()
            try:
                emit({"type": "session", "id": session.id})
                agent.run(question, cfg, session, emit, resolve)
            except (BrokenPipeError, ConnectionResetError):
                session.cancel.set()
            except InterruptedError:
                try: emit({"type": "cancelled"})
                except OSError: pass
            except Exception as e:
                try: emit({"type": "error", "message": f"{type(e).__name__}: {e}"})
                except OSError: pass
            finally:
                session.run_lock.release()
                AGENT_SLOTS.release()
            return
        if u.path == "/api/reindex":
            S._retry = bool(body.get("retry_errors"))
            S.wake.set()
            return self._send(200, {"ok": True, "running": S.running})
        if u.path == "/api/edit":
            # manual edit: body replaced, status='manual' so scans/extraction never overwrite it
            try:
                p = resolve(body.get("path"))
                if not os.path.isfile(p):
                    raise ValueError("文件不存在（不能为不存在的文件创建记录）")
                ix = Indexer(S.cfg, log=lambda m: None)
                if not ix.in_scope(p):
                    raise ValueError("文件被排除规则排除，扫描时会被删除")
                text = str(body.get("body", ""))
                st = os.stat(p); name = os.path.basename(p)
                con = db.connect(S.cfg["db_path"])
                try:
                    # unchanged body: don't flip the row to manual
                    old = con.execute("SELECT f.id, fts.body FROM files f JOIN fts ON fts.rowid=f.id"
                                      " WHERE f.path=?", (p,)).fetchone()
                    if old is not None and (old[1] or "") == text:
                        return self._send(200, {"ok": True, "id": old[0], "unchanged": True})
                    gen = db.live_generation(con)
                    fid = con.execute(
                        "INSERT INTO files(path,dir,name,ext,size,mtime,ctime,is_dir,plugin,status,indexed_at,seen)"
                        " VALUES(?,?,?,?,?,?,?,0,NULL,'manual',?,?) ON CONFLICT(path) DO UPDATE SET"
                        " status='manual', error=NULL, indexed_at=excluded.indexed_at,"
                        " seen=excluded.seen RETURNING id",
                        (p, os.path.dirname(p), name, ix._ext(name), st.st_size, st.st_mtime, st.st_ctime,
                         time.time(), gen)).fetchone()[0]
                    con.execute("DELETE FROM fts WHERE rowid=?", (fid,))
                    con.execute("INSERT INTO fts(rowid,name,path,body) VALUES(?,?,?,?)", (fid, name, p, text))
                    con.commit()
                finally:
                    con.close()
                S.say(f"[manual] {p} ({len(text)} chars)")
                return self._send(200, {"ok": True, "id": fid})
            except Exception as e:
                return self._send(400, {"error": f"{e}"})
        if u.path == "/api/index_file":
            # re-extract one file now; also clears a manual edit
            fd = acquire_lock(S.cfg)
            if fd is None:
                return self._send(409, {"error": "索引任务正在运行，请稍后或先停止"})
            try:
                p = resolve(body.get("path"))
                r = Indexer(S.cfg, log=S.say).index_one(p)
                S.say(f"[index now] {p} -> {r['status']}{' ' + r['error'] if r.get('error') else ''}")
                return self._send(200, {"ok": True, **r})
            except Exception as e:
                return self._send(400, {"error": f"{type(e).__name__}: {e}"})
            finally:
                os.close(fd)
        if u.path == "/api/stop":
            S.stop()
            return self._send(200, {"ok": True})
        if u.path == "/api/clear":
            fd = acquire_lock(S.cfg)
            if fd is None:
                return self._send(409, {"error": "索引任务正在运行，请先停止"})
            try:
                # unlinking is instant; DELETE+VACUUM on a large FTS db takes minutes
                for suf in ("", "-wal", "-shm"):
                    try:
                        os.remove(S.cfg["db_path"] + suf)
                    except FileNotFoundError:
                        pass
                db.connect(S.cfg["db_path"]).close()
                S.say("— 已清除全部索引 —")
            finally:
                os.close(fd)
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
