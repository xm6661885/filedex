"""Rich previews: Office documents rendered to HTML (officecli, cached) and archive listings /
single-entry reads (zip/tar via stdlib, never extracted to disk)."""
import mimetypes, os, shutil, subprocess, tarfile, threading, urllib.parse, zipfile

from .api_files import RISKY, _file_path
from .server import NOT_JSON, HttpError, S, route

OFFICE = (".docx", ".xlsx", ".pptx")
MAX_OFFICE = 40 << 20
MAX_ENTRY = 64 << 20
MAX_LIST = 5000
_conv = threading.Lock()  # one officecli at a time: RAM is tight


def _officecli():
    extra = os.pathsep.join([os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    return shutil.which("officecli") or shutil.which("officecli", path=extra)


def _send(req, data, ctype, name, inline=True, csp="sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'"):
    req.send_response(200)
    req.send_header("Content-Type", ctype)
    req.send_header("Content-Length", str(len(data) if isinstance(data, bytes) else os.path.getsize(data)))
    req.send_header("Content-Disposition", ("inline" if inline else "attachment") +
                    f"; filename*=UTF-8''{urllib.parse.quote(name)}")
    req.send_header("X-Content-Type-Options", "nosniff")
    req.send_header("Cache-Control", "private, max-age=0")
    if inline:
        req.send_header("Content-Security-Policy", csp)
    req.end_headers()
    if req.command != "HEAD":
        if isinstance(data, bytes):
            req.wfile.write(data)
        else:  # a cached file path: stream it
            with open(data, "rb") as f:
                shutil.copyfileobj(f, req.wfile, 256 * 1024)
    return NOT_JSON


@route("GET", "/api/preview/office", scoped=True)
def office(req):
    """?id= -> the document as static HTML (scripts blocked by a sandbox CSP). Cached per mtime."""
    p = _file_path(req)
    ext = os.path.splitext(p)[1].lower()
    if ext not in OFFICE:
        raise HttpError(415, "only .docx/.xlsx/.pptx can be previewed")
    st = os.stat(p)
    if st.st_size > MAX_OFFICE:
        raise HttpError(413, "document too large to preview")
    d = os.path.join(os.path.dirname(S.cfg["db_path"]), "preview")
    out = os.path.join(d, f"{req.q('id') or abs(hash(p))}-{int(st.st_mtime)}-{st.st_size}.html")
    if not os.path.exists(out):
        exe = _officecli()
        if not exe:
            raise HttpError(501, "officecli not installed")
        with _conv:
            if not os.path.exists(out):
                os.makedirs(d, exist_ok=True)
                for f in os.listdir(d):  # drop stale renders of this file
                    if f.startswith(f"{req.q('id')}-") and req.q("id"):
                        os.unlink(os.path.join(d, f))
                r = subprocess.run([exe, "view", p, "html"], capture_output=True, timeout=180, stdin=subprocess.DEVNULL)
                if r.returncode != 0 or not r.stdout:
                    raise HttpError(500, (r.stderr or r.stdout).decode(errors="replace").strip()[:300] or "conversion failed")
                with open(out + ".tmp", "wb") as f:
                    f.write(r.stdout)
                os.replace(out + ".tmp", out)
    return _send(req, out, "text/html; charset=utf-8", os.path.basename(p) + ".html",
                 csp="sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data: 'self'; font-src data:")


def _zipname(i):
    if i.flag_bits & 0x800:
        return i.filename
    try:  # unflagged names: UTF-8 (macOS) or GBK (Windows), which Python decoded as cp437
        raw = i.filename.encode("cp437")
    except UnicodeEncodeError:
        return i.filename
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return i.filename


def _junk(name):
    return name.startswith("__MACOSX/") or os.path.basename(name.rstrip("/")) in (".DS_Store", "Thumbs.db")


def _open(p):
    if zipfile.is_zipfile(p):
        return "zip", zipfile.ZipFile(p)
    if tarfile.is_tarfile(p):
        return "tar", tarfile.open(p)
    raise HttpError(415, "unsupported archive (zip and tar[.gz/.bz2/.xz] only)")


@route("GET", "/api/archive", scoped=True)
def archive(req):
    """?id= -> {entries: [{i, name, size, dir}], total, truncated}. Index i addresses /api/archive/entry."""
    kind, a = _open(_file_path(req))
    out = []
    with a:
        items = a.infolist() if kind == "zip" else a.getmembers()
        for i, m in enumerate(items):
            if len(out) >= MAX_LIST:
                break
            if kind == "zip":
                if _junk(_zipname(m)):
                    continue
                out.append({"i": i, "name": _zipname(m), "size": m.file_size, "dir": m.is_dir()})
            elif m.isfile() or m.isdir():
                out.append({"i": i, "name": m.name, "size": m.size, "dir": m.isdir()})
    return {"kind": kind, "entries": out, "total": len(items), "truncated": len(items) > MAX_LIST}


@route("GET", "/api/archive/entry", scoped=True)
def entry(req):
    """?id=&i= [&inline=1] -> one member's bytes, read straight from the archive."""
    kind, a = _open(_file_path(req))
    i = req.qint("i", 0, 0)
    inline = req.q("inline") in ("1", "true")
    with a:
        items = a.infolist() if kind == "zip" else a.getmembers()
        if i >= len(items):
            raise KeyError("no such entry")
        m = items[i]
        name = _zipname(m) if kind == "zip" else m.name
        size = m.file_size if kind == "zip" else m.size
        if (m.is_dir() if kind == "zip" else not m.isfile()):
            raise HttpError(400, "not a file")
        if size > MAX_ENTRY:
            raise HttpError(413, "entry too large; download the archive")
        f = a.open(m) if kind == "zip" else a.extractfile(m)
        data = f.read(MAX_ENTRY + 1)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if inline and ctype in RISKY:
        ctype = "text/plain; charset=utf-8"
    return _send(req, data, ctype, os.path.basename(name.rstrip("/")) or "entry", inline)
