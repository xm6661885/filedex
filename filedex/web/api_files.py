"""Search, file details, directory listing, file streaming (Range), thumbnails, signed
links, manual edits, single-file reindex, uploads."""
import email.utils, hashlib, hmac, io, mimetypes, os, secrets, shutil, subprocess, threading, time, urllib.parse

from .. import db, library, tags, util
from ..indexer import Indexer
from .server import NOT_JSON, HttpError, S, resolve, ro, route, rw

IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"})
VIDEO_EXTS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".avi", ".flv", ".webm", ".wmv", ".ts", ".mts", ".3gp"})
RISKY = ("text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/xml",
         "text/javascript", "application/javascript")
THUMB_SLOTS = threading.BoundedSemaphore(2)  # decoding is memory/CPU heavy on this host
LINK_TTL = 6 * 3600


def _row(con, fid=None, path=None):
    if fid:
        return con.execute("SELECT f.*, fts.body FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.id=?",
                           (int(fid),)).fetchone()
    return con.execute("SELECT f.*, fts.body FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.path=?",
                       (os.path.abspath(path),)).fetchone()


def _file_path(req):
    """Resolve ?id= or ?path= to a confined realpath of an existing regular file."""
    if req.q("id"):
        con = ro()
        try:
            r = con.execute("SELECT path FROM files WHERE id=? AND is_dir=0", (int(req.q("id")),)).fetchone()
        finally:
            con.close()
        if not r:
            raise KeyError("not found")
        p = resolve(r[0])
    else:
        p = resolve(req.q("path"))
    if not os.path.isfile(p):
        raise KeyError("文件不存在")
    return p


# ---------------------------------------------------------------- search
@route("GET", "/api/search")
def search(req):
    flt = util.search_filters(req.query)
    con = ro()
    try:
        res = db.search(con, req.q("q", ""), sort=req.q("sort", "rank"), limit=req.qint("limit", 50, 1, 500),
                        offset=req.qint("offset", 0, 0), count_cap=req.qint("count", 0, 0, 100000),
                        with_tags=req.q("tags", "1") != "0", **flt)
    finally:
        con.close()
    if isinstance(res, tuple):
        return {"rows": res[0], "total": res[1]}
    return {"rows": res}


@route("GET", "/api/facets")
def facets(req):
    by = req.q("by", "ext")
    if by not in db.FACETS:
        raise ValueError(f"by 可选 {', '.join(db.FACETS)}")
    con = ro()
    try:
        return db.facets(con, req.q("q", ""), by=by, limit=req.qint("limit", 30, 1, 500),
                         depth=int(req.q("depth")) if req.q("depth") else None, **util.search_filters(req.query))
    finally:
        con.close()


@route("GET", "/api/show")
def show(req):
    con = ro()
    try:
        r = _row(con, req.q("id"), req.q("path"))
        if not r:
            raise KeyError("未索引")
        d = dict(r); d["body"] = d["body"] or ""
        d["body_chars"] = len(d["body"])
        d["exists"] = os.path.exists(d["path"])
        d["tags"] = tags.of_file(con, d["id"])
        d["suggestions"] = [x[0] for x in con.execute(
            "SELECT tag FROM tag_suggestions WHERE file_id=? AND state='pending' ORDER BY tag", (d["id"],))]
        d["category"] = _category_of(d["path"])
        return d
    finally:
        con.close()


def _category_of(path):
    root = S.cfg["library"].get("root")
    if root and path.startswith(root + "/"):
        return path[len(root) + 1:].split("/", 1)[0]
    return None


# ---------------------------------------------------------------- file manager
@route("GET", "/api/roots")
def roots(req):
    out = [{"path": r, "exists": os.path.isdir(r)} for r in S.cfg["roots"]]
    root = S.cfg["library"].get("root")
    return {"roots": out, "library": library.status(S.cfg)["categories"] if root else []}


@route("GET", "/api/ls")
def ls(req):
    d = resolve(req.q("path"))
    if not os.path.isdir(d):
        raise ValueError("不是目录")
    ents = []
    with os.scandir(d) as it:
        for e in it:
            if e.name.startswith(".fdx-"):
                continue
            try:
                st = e.stat(follow_symlinks=False); isd = e.is_dir()
            except OSError:
                continue
            ents.append({"name": e.name, "path": e.path, "is_dir": isd,
                         "size": 0 if isd else st.st_size, "mtime": st.st_mtime})
    sort = req.q("sort", "name")
    keyf = {"name": lambda e: (not e["is_dir"], e["name"].lower()),
            "mtime": lambda e: (not e["is_dir"], -e["mtime"]),
            "size": lambda e: (not e["is_dir"], -e["size"])}.get(sort)
    if not keyf:
        raise ValueError("sort 可选 name/mtime/size")
    ents.sort(key=keyf)
    off, lim = req.qint("offset", 0, 0), req.qint("limit", 500, 1, 5000)
    page = ents[off:off + lim]
    con = ro()
    try:
        idx = {}
        paths = [e["path"] for e in page]
        for i in range(0, len(paths), 500):
            chunk = paths[i:i + 500]
            idx.update({r["path"]: dict(r) for r in con.execute(
                f"SELECT id, path, status, plugin FROM files WHERE path IN ({','.join('?' * len(chunk))})", chunk)})
        ft = db.file_tags(con, [i["id"] for i in idx.values()])
    finally:
        con.close()
    for e in page:
        i = idx.get(e["path"])
        e.update({"id": i["id"], "status": i["status"], "plugin": i["plugin"], "tags": ft.get(i["id"], [])}
                 if i else {"id": None, "tags": []})
    parent = None if d in [os.path.realpath(r) for r in S.cfg["roots"]] else os.path.dirname(d)
    return {"path": d, "parent": parent, "entries": page, "total": len(ents), "offset": off}


# ---------------------------------------------------------------- streaming
def _link_sig(kind, fid, exp):
    return hmac.new(S.cfg["web"]["secret"].encode(), f"{kind}:{fid}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def _link_ok(req, kind):
    fid, exp, sig = req.q("id"), req.q("exp"), req.q("sig")
    if not (fid and exp and sig and exp.isdigit()) or int(exp) < time.time():
        return False
    return hmac.compare_digest(sig, _link_sig(kind, fid, exp))


@route("GET", "/api/link")
def link(req):
    """Short-lived signed URLs for one file (for players/image views that can't send
    headers, e.g. AVPlayer, AsyncImage, <video>)."""
    fid = int(req.q("id"))
    exp = int(time.time()) + req.qint("ttl", LINK_TTL, 60, 7 * 86400)
    mk = lambda kind, path: f"{path}?id={fid}&exp={exp}&sig={_link_sig(kind, fid, exp)}"
    return {"file": mk("file", "/api/file") + "&inline=1", "download": mk("file", "/api/file"),
            "thumb": mk("thumb", "/api/thumb"), "expires": exp}


def send_file(req, p, inline=False):
    st = os.stat(p)
    size = st.st_size
    ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
    if inline and ctype.split(";")[0] in RISKY:
        ctype = "text/plain; charset=utf-8"  # never render stored HTML/SVG/JS as active content
    start, end, code = 0, size - 1, 200
    rng = req.headers.get("Range", "")
    if rng.startswith("bytes=") and "," not in rng and size:
        a, _, z = rng[6:].strip().partition("-")
        try:
            if a == "":
                start, end = max(0, size - int(z)), size - 1
            else:
                start, end = int(a), min(int(z) if z else size - 1, size - 1)
        except ValueError:
            start, end = 0, size - 1
        else:
            if start > end or start >= size:
                req.send_response(416)
                req.send_header("Content-Range", f"bytes */{size}")
                req.send_header("Content-Length", "0")
                req.end_headers()
                return NOT_JSON
            code = 206
    name = os.path.basename(p)
    req.send_response(code)
    req.send_header("Content-Type", ctype)
    req.send_header("Content-Length", str(end - start + 1))
    req.send_header("Accept-Ranges", "bytes")
    req.send_header("Last-Modified", email.utils.formatdate(st.st_mtime, usegmt=True))
    req.send_header("Content-Disposition", ("inline" if inline else "attachment") +
                    f"; filename*=UTF-8''{urllib.parse.quote(name)}")
    req.send_header("X-Content-Type-Options", "nosniff")
    req.send_header("Cache-Control", "private, max-age=0")
    if inline and not ctype.startswith("application/pdf"):
        req.send_header("Content-Security-Policy", "sandbox; default-src 'none'; img-src 'self'; media-src 'self'")
    if code == 206:
        req.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    req.end_headers()
    if req.command == "HEAD":
        return NOT_JSON
    with open(p, "rb") as f:
        f.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = f.read(min(256 * 1024, left))  # stream; never load whole file
            if not chunk:
                break
            req.wfile.write(chunk); left -= len(chunk)
    return NOT_JSON


@route("GET", "/api/file", auth=False)
def file(req):
    """?id= | ?path=  [&inline=1]. Auth: session/token, or a signed link from /api/link."""
    if not req.authed() and not _link_ok(req, "file"):
        raise HttpError(401, "login required")
    return send_file(req, _file_path(req), inline=req.q("inline") in ("1", "true"))


def _thumb_cache(fid, size, mtime):
    d = os.path.join(os.path.dirname(S.cfg["db_path"]), "thumbs", str(fid % 256))
    return d, os.path.join(d, f"{fid}-{size}-{int(mtime)}.jpg")


def _make_thumb(p, ext, size):
    if ext in VIDEO_EXTS:
        if not shutil.which("ffmpeg"):
            raise HttpError(415, "ffmpeg not installed")
        for ss in ("3", "0"):  # keyframes only: 4K HEVC is slow to decode on this CPU
            r = subprocess.run(["ffmpeg", "-v", "error", "-threads", "1", "-skip_frame", "nokey", "-ss", ss, "-i", p,
                                "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale='min({size},iw)':-2",
                                "-f", "image2", "-c:v", "mjpeg", "-q:v", "5", "-"], capture_output=True, timeout=90)
            if r.returncode == 0 and r.stdout:
                return r.stdout
        raise HttpError(415, "no video frame")
    from PIL import Image, ImageOps
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    with Image.open(p) as img:
        if img.width * img.height > 100_000_000:
            raise HttpError(413, "image too large for preview")
        img.draft("RGB", (size, size))
        img = ImageOps.exif_transpose(img)
        img.thumbnail((size, size), Image.Resampling.LANCZOS)
        if img.mode not in ("RGB", "L"):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, "white")
            bg.paste(rgba, mask=rgba.getchannel("A"))
            img = bg
        out = io.BytesIO()
        img.convert("RGB").save(out, "JPEG", quality=78)
        return out.getvalue()


@route("GET", "/api/thumb", auth=False)
def thumb(req):
    """?id=&size=160..1024 JPEG thumbnail of an image or video (cached on disk)."""
    if not req.authed() and not _link_ok(req, "thumb"):
        raise HttpError(401, "login required")
    size = req.qint("size", 320, 64, 1024)
    size = min((160, 320, 640, 1024), key=lambda s: abs(s - size))  # few cache variants
    con = ro()
    try:
        r = con.execute("SELECT id, path, ext, mtime FROM files WHERE id=? AND is_dir=0", (int(req.q("id")),)).fetchone()
    finally:
        con.close()
    if not r:
        raise KeyError("not found")
    p = resolve(r["path"])
    ext = os.path.splitext(p)[1].lower()
    if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
        raise HttpError(415, "no preview for this type")
    d, cp = _thumb_cache(r["id"], size, r["mtime"])
    data = None
    if os.path.exists(cp):
        data = open(cp, "rb").read()
    else:
        with THUMB_SLOTS:
            data = _make_thumb(p, ext, size)
        os.makedirs(d, exist_ok=True)
        tmp = cp + f".{secrets.token_hex(3)}"
        open(tmp, "wb").write(data); os.replace(tmp, cp)
    req.send(200, data, "image/jpeg", headers=[("Cache-Control", "private, max-age=86400")])
    return NOT_JSON


# ---------------------------------------------------------------- edits / indexing
@route("POST", "/api/edit")
def edit(req):
    """Manual body edit; status becomes 'manual' and is never overwritten by extraction."""
    p = resolve(req.b("path"))
    r = Indexer(S.cfg, log=lambda m: None).manual_edit(p, str(req.b("body", "")))
    if not r["unchanged"]:
        S.say(f"[manual] {p}")
    return {"ok": True, **r}


@route("POST", "/api/index_file")
def index_file(req):
    """Re-extract one file now (clears a manual edit)."""
    fd = util.acquire_lock(S.cfg)
    if fd is None:
        raise HttpError(409, "索引任务正在运行，请稍后或先停止")
    try:
        p = resolve(req.b("path"))
        r = Indexer(S.cfg, log=S.say).index_one(p)
        S.say(f"[index now] {p} -> {r['status']}{' ' + r['error'] if r.get('error') else ''}")
        return {"ok": True, **r}
    finally:
        os.close(fd)


@route("POST", "/api/upload")
def upload(req):
    """Raw body upload into the Inbox: POST /api/upload?name=a.jpg[&tag=x&tag=y][&organize=1]
    Content-Length required. organize=1 files it by type right away (else on the next
    auto-organize / `filedex library apply --inbox`)."""
    cfg = S.cfg
    inbox = library.inbox(cfg)
    library.check_roots(cfg)
    name = os.path.basename(str(req.q("name") or "").replace("\\", "/")).strip()
    if not name or name.startswith(".") or "\0" in name or len(name.encode()) > 240:
        raise ValueError("name 无效")
    n = int(req.headers.get("Content-Length") or -1)
    if n < 0:
        raise HttpError(411, "Content-Length required")
    if n > int(cfg["library"].get("upload_max_mb", 4096)) * 1024 * 1024:
        raise HttpError(413, "文件超过 upload_max_mb")
    if n > shutil.disk_usage(library.root(cfg)).free - int(cfg["library"].get("reserve_mb", 2048)) * 1024 * 1024:
        raise HttpError(507, "磁盘空间不足")
    tag_names = [db.norm_tag(t) for t in req.query.get("tag", []) if t.strip()]
    os.makedirs(inbox, exist_ok=True)
    tmp = os.path.join(inbox, f".fdx-up-{secrets.token_hex(6)}")
    try:
        with open(tmp, "wb") as f:
            left = n
            while left > 0:
                chunk = req.rfile.read(min(256 * 1024, left))
                if not chunk:
                    raise HttpError(400, "upload truncated")
                f.write(chunk); left -= len(chunk)
        stem, ext = os.path.splitext(name)
        dst, i = os.path.join(inbox, name), 2
        while os.path.exists(dst):
            dst = os.path.join(inbox, f"{stem} ({i}){ext}"); i += 1
        os.rename(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    con = rw()
    try:
        fid = Indexer(cfg, log=lambda m: None).register(con, dst)
        if tag_names:
            tags.add(con, [fid], tag_names, "manual")
        con.commit()
    finally:
        con.close()
    S.say(f"[upload] {dst} ({util.human(n)})")
    out = {"ok": True, "id": fid, "path": dst}
    if req.q("organize") in ("1", "true"):
        fd = util.acquire_lock(cfg)
        if fd is not None:
            try:
                spec = {**library.inbox_spec(cfg), "path": dst, "settle_minutes": 0}
                p = library.plan(cfg, [spec])
                if p["ops"]:
                    library.apply(cfg, p["ops"], log=S.say)
                    out["path"] = p["ops"][0]["dst"]
            finally:
                os.close(fd)
            out["organized"] = True
        else:
            out["organized"] = False
    S.wake.set()  # extract it on the next scheduler tick
    return out
