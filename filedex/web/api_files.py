"""Search, file details, directory listing, file streaming (Range), thumbnails, signed
links, manual edits, single-file reindex, uploads."""
import email.utils, hashlib, hmac, json, mimetypes, os, secrets, shutil, threading, time, urllib.parse

from .. import db, keywords, storage, tags, thumbs, util
from ..indexer import Indexer
from .server import NOT_JSON, HttpError, S, resolve, ro, route, rw

RISKY = ("text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/xml",
         "text/javascript", "application/javascript")
THUMB_SLOTS = threading.BoundedSemaphore(2)  # decoding is memory/CPU heavy on this host
LINK_TTL = 6 * 3600
UPLOAD_LOCK_WAIT = 20  # seconds an upload waits for the bulk lock before answering 409


def _row(con, fid=None, path=None):
    if fid:
        return con.execute("SELECT f.*, fts.body, fts.kw FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.id=?",
                           (int(fid),)).fetchone()
    return con.execute("SELECT f.*, fts.body, fts.kw FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.path=?",
                       (os.path.abspath(path),)).fetchone()


def _file_path(req):
    """Resolve ?id= or ?path= to a confined realpath of an existing regular file (inside the
    token scope, if any)."""
    if req.q("id") or req.scope:
        con = ro()
        try:
            r = (con.execute("SELECT id, path FROM files WHERE id=? AND is_dir=0", (int(req.q("id")),)) if req.q("id")
                 else con.execute("SELECT id, path FROM files WHERE path=? AND is_dir=0", (os.path.abspath(req.q("path") or ""),))).fetchone()
            if r:
                req.check_ids(con, [r[0]])
        finally:
            con.close()
        if not r:
            raise KeyError("not found")
        p = resolve(r[1])
    else:
        p = resolve(req.q("path"))
    if not os.path.isfile(p):
        raise KeyError("File not found")
    return p


# ---------------------------------------------------------------- search
@route("GET", "/api/search", scoped=True)
def search(req):
    flt = req.filters(req.query)
    default_mode = (S.cfg.get("search") or {}).get("default_mode") or "text"
    mode = req.q("mode", default_mode)
    q_text = req.q("q", "")
    sort = req.q("sort", "rank")
    limit = req.qint("limit", 50, 1, 500)
    offset = req.qint("offset", 0, 0)
    count_cap = req.qint("count", 0, 0, 100000)
    with_tags = req.q("tags", "1") != "0"
    with_kw = req.q("keywords", "1") != "0"
    if req.q("stream") == "1":
        req.send_response(200)
        req.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        req.send_header("Cache-Control", "no-store")
        req.send_header("X-Accel-Buffering", "no")
        req.send_header("X-Content-Type-Options", "nosniff")
        req.end_headers()
        req.close_connection = True

        def emit(ev):
            req.wfile.write((json.dumps(ev, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
            req.wfile.flush()

        con = ro()
        try:
            res = db.search(con, q_text, sort=sort, limit=limit, offset=offset, count_cap=count_cap,
                            with_tags=with_tags, with_keywords=with_kw, mode=mode, cfg=S.cfg,
                            on_stage=lambda stage, label: emit({"stage": stage, "label": label}), **flt)
            rows = res[0] if isinstance(res, tuple) else res
            for row in rows:
                row["category"] = storage.category_of_path(S.cfg, row["path"])
            payload = {"done": True, "rows": rows}
            if isinstance(res, tuple):
                payload["total"] = res[1]
            emit(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                emit({"error": str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"})
            except OSError:
                pass
        finally:
            con.close()
        return NOT_JSON
    con = ro()
    try:
        res = db.search(con, q_text, sort=sort, limit=limit, offset=offset, count_cap=count_cap,
                        with_tags=with_tags, with_keywords=with_kw, mode=mode, cfg=S.cfg, **flt)
    finally:
        con.close()
    rows = res[0] if isinstance(res, tuple) else res
    for row in rows:
        row["category"] = storage.category_of_path(S.cfg, row["path"])
    if isinstance(res, tuple):
        return {"rows": res[0], "total": res[1]}
    return {"rows": res}


@route("GET", "/api/facets", scoped=True)
def facets(req):
    by = req.q("by", "ext")
    if by not in db.FACETS:
        raise ValueError(f"by must be one of {', '.join(db.FACETS)}")
    con = ro()
    try:
        return db.facets(con, req.q("q", ""), by=by, limit=req.qint("limit", 30, 1, 500),
                         depth=int(req.q("depth")) if req.q("depth") else None, **req.filters(req.query))
    finally:
        con.close()


@route("GET", "/api/show", scoped=True)
def show(req):
    con = ro()
    try:
        r = _row(con, req.q("id"), req.q("path"))
        if not r:
            raise KeyError("Not indexed")
        req.check_ids(con, [r["id"]])
        storage.confined(S.cfg, r["path"], internal=r["trashed"] is not None)
        d = dict(r); d["body"] = d["body"] or ""
        d["body_chars"] = len(d["body"])
        d["keywords"] = keywords.split(d.pop("kw"))
        d["exists"] = os.path.exists(d["path"])
        d["tags"] = tags.of_file(con, d["id"])
        d["suggestions"] = [x[0] for x in con.execute(
            "SELECT tag FROM tag_suggestions WHERE file_id=? AND state='pending' ORDER BY tag", (d["id"],))]
        d["category"] = storage.category_of_path(S.cfg, d["path"])
        return d
    finally:
        con.close()


@route("GET", "/api/ls", scoped=True)
def ls(req):
    d = resolve(req.q("path", storage.root(S.cfg)))
    if not os.path.isdir(d):
        raise ValueError("Not a directory")
    ents = []
    with os.scandir(d) as it:
        for e in it:
            if e.name.startswith(".fdx-") or e.is_symlink():
                continue
            if d == storage.root(S.cfg) and (not e.is_dir(follow_symlinks=False) or e.name not in [c["name"] for c in storage.categories(S.cfg)] + [S.cfg["storage"]["inbox"]]):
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
        raise ValueError("sort must be name, mtime or size")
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
                f"SELECT id, path, status, plugin, (thumb_ok=1 AND thumb_mtime=mtime) AS thumb FROM files WHERE path IN ({','.join('?' * len(chunk))})", chunk)})
        if req.scope:  # limited key: only entries inside its tags
            vis = db.in_scope(con, [i["id"] for i in idx.values()], req.scope)
            idx = {k: v for k, v in idx.items() if v["id"] in vis}
            page = [e for e in page if e["path"] in idx]
        ft = db.file_tags(con, [i["id"] for i in idx.values()])
    finally:
        con.close()
    for e in page:
        i = idx.get(e["path"])
        e.update({"id": i["id"], "status": i["status"], "plugin": i["plugin"], "thumb": i["thumb"], "tags": ft.get(i["id"], [])}
                 if i else {"id": None, "tags": []})
    parent = None if d == storage.root(S.cfg) else os.path.dirname(d)
    return {"path": d, "parent": parent, "entries": page, "total": len(ents), "offset": off}


# ---------------------------------------------------------------- streaming
def _link_sig(kind, fid, exp):
    return hmac.new(S.cfg["web"]["secret"].encode(), f"{kind}:{fid}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def _link_ok(req, kind):
    fid, exp, sig = req.q("id"), req.q("exp"), req.q("sig")
    if not (fid and exp and sig and exp.isdigit()) or int(exp) < time.time():
        return False
    return hmac.compare_digest(sig, _link_sig(kind, fid, exp))


@route("GET", "/api/link", scoped=True)
def link(req):
    """Short-lived signed URLs for one file (for players/image views that can't send
    headers, e.g. AVPlayer, AsyncImage, <video>)."""
    fid = int(req.q("id"))
    con = ro()
    try:
        req.check_ids(con, [fid])
    finally:
        con.close()
    exp = int(time.time()) + req.qint("ttl", LINK_TTL, 60, 7 * 86400)
    mk = lambda kind, path: f"{path}?id={fid}&exp={exp}&sig={_link_sig(kind, fid, exp)}"
    return {"file": mk("file", "/api/file") + "&inline=1", "download": mk("file", "/api/file"),
            "thumb": mk("thumb", "/api/thumb"), "expires": exp}


def send_file(req, p, inline=False):
    st = os.stat(p)
    size = st.st_size
    ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
    svg = ctype == "image/svg+xml"
    if inline and ctype.split(";")[0] in RISKY and not svg:
        ctype = "text/plain; charset=utf-8"  # never render stored HTML/JS as active content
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
    if svg:  # an image when inline, never a document: sandbox = no scripts even if opened directly
        req.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:")
    elif inline and not ctype.startswith("application/pdf"):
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


@route("GET", "/api/thumb", auth=False)
def thumb(req):
    """?id=&size= JPEG thumbnail of an image or video. Grid sizes (<=320) come from the cache
    filled by `filedex thumbs`; larger ones (and not-yet-cached files) are made on demand."""
    if not req.authed() and not _link_ok(req, "thumb"):
        raise HttpError(401, "login required")
    size = req.qint("size", 320, 64, 1024)
    size = thumbs.GRID if size <= thumbs.GRID else thumbs.snap(size)
    con = ro()
    try:
        r = con.execute("SELECT id, path, ext, mtime, thumb_mtime, thumb_ok FROM files WHERE id=? AND is_dir=0",
                        (int(req.q("id")),)).fetchone()
        if not r:
            raise KeyError("not found")
        if req.scope:
            req.check_ids(con, [r["id"]])
    finally:
        con.close()
    p = resolve(r["path"])
    ext = os.path.splitext(p)[1].lower()
    if not thumbs.has_thumb(ext):
        raise HttpError(415, "no preview for this type")
    if size == thumbs.GRID and r["thumb_mtime"] == r["mtime"] and not r["thumb_ok"]:
        raise HttpError(415, "no preview (thumbnail failed)")
    try:
        if thumbs.cached(S.cfg, r["id"], size, r["mtime"]):
            data = thumbs.get(S.cfg, r["id"], p, r["mtime"], size)
        else:
            with THUMB_SLOTS:  # decode in a child so PIL/HEIF and image buffers never stay in this process
                data = thumbs.get_child(S.cfg, r["id"], p, r["mtime"], size)
    except thumbs.ThumbError as e:
        raise HttpError(e.code, str(e))
    req.send(200, data, "image/jpeg", headers=[("Cache-Control", "private, max-age=604800")])
    return NOT_JSON


# ---------------------------------------------------------------- edits / indexing
def _check_path(req, p):
    if not req.scope:
        return
    con = ro()
    try:
        r = con.execute("SELECT id FROM files WHERE path=?", (p,)).fetchone()
        if not r:
            raise HttpError(403, "Outside this API key's tags")
        req.check_ids(con, [r[0]])
    finally:
        con.close()

@route("POST", "/api/edit", scoped=True)
def edit(req):
    """Manual body edit; status becomes 'manual' and is never overwritten by extraction."""
    p = resolve(req.b("path"))
    _check_path(req, p)
    r = Indexer(S.cfg, log=lambda m: None).manual_edit(p, str(req.b("body", "")))
    if not r["unchanged"]:
        S.say(f"[manual] {p}")
    return {"ok": True, **r}


@route("POST", "/api/index_file", scoped=True)
def index_file(req):
    """Re-extract one file now (clears a manual edit)."""
    fd = util.acquire_lock(S.cfg)
    if fd is None:
        raise HttpError(409, "Indexing is running; try later or stop it first")
    try:
        p = resolve(req.b("path"))
        _check_path(req, p)
        r = Indexer(S.cfg, log=S.say).index_one(p)
        S.say(f"[index now] {p} -> {r['status']}{' ' + r['error'] if r.get('error') else ''}")
        return {"ok": True, **r}
    finally:
        os.close(fd)


@route("POST", "/api/upload", scoped=True)
def upload(req):
    cfg = S.cfg
    name = storage.valid_name(req.q("name"))
    rel = req.q("dir", "")
    parts = rel.split("/") if rel else []
    for part in parts:
        storage.valid_name(part)
    directory = os.path.join(storage.inbox(cfg), *parts)
    storage.confined(cfg, directory)
    n = int(req.headers.get("Content-Length") or -1)
    if n < 0: raise HttpError(411, "Content-Length required")
    if n > int(cfg["storage"]["upload_max_mb"]) * 1024 * 1024:
        raise HttpError(413, "File exceeds upload_max_mb")
    disk_path = storage.root(cfg)
    while not os.path.exists(disk_path): disk_path = os.path.dirname(disk_path)
    if n > shutil.disk_usage(disk_path).free - int(cfg["storage"]["reserve_mb"]) * 1024 * 1024:
        raise HttpError(507, "Not enough disk space")
    tag_names = [db.norm_tag(t) for t in req.query.get("tag", []) if t.strip()]
    if req.scope:  # otherwise the key could write files it can't see
        allow, deny = req.scope
        under = lambda t, xs: any(t.lower() == x.lower() or t.lower().startswith(x.lower() + "/") for x in xs)
        if (allow and not any(under(t, allow) for t in tag_names)) or any(under(t, deny) for t in tag_names):
            raise HttpError(403, "This API key must tag uploads with one of its tags: " + ", ".join(allow))
    tmp = fd = None
    try:
        # Receive into a private .fdx- temp file without the bulk lock (scans and moves skip
        # .fdx- names), so parallel uploads and background extraction don't block the transfer.
        os.makedirs(storage.inbox(cfg), exist_ok=True)
        tmp = os.path.join(storage.inbox(cfg), ".fdx-up-" + secrets.token_hex(8))
        with open(tmp, "xb") as f:
            left = n
            while left:
                chunk = req.rfile.read(min(256 * 1024, left))
                if not chunk: raise HttpError(400, "upload truncated")
                f.write(chunk); left -= len(chunk)
        # Placing is quick; wait a little for another writer (Inbox poll, organize, sync scan).
        fd = util.wait_lock(cfg, UPLOAD_LOCK_WAIT)
        if fd is None: raise HttpError(409, "Another job is running")
        con = rw()
        try:
            out = storage.place(cfg, con, tmp, name, directory, tag_names, locked=True)
        finally:
            con.close()
    finally:
        if tmp and os.path.exists(tmp): os.unlink(tmp)
        if fd is not None: os.close(fd)
    S.wake.set()
    out["renamed"] = os.path.basename(out.get("path") or name) != name
    return out


# ---------------------------------------------------------------- keywords
@route("GET", "/api/keywords", scoped=True)
def keywords_get(req):
    """?id= -> {keywords, status, error} of one file; without id: ?q=&filters -> most common
    keywords among matches [{key, count, size}] (limit)."""
    con = ro()
    try:
        if req.q("id"):
            req.check_ids(con, [int(req.q("id"))])
            return keywords.of_file(con, int(req.q("id")))
        return keywords.top(con, req.q("q", ""), limit=req.qint("limit", 50, 1, 1000), **req.filters(req.query))
    finally:
        con.close()


@route("POST", "/api/keywords", scoped=True)
def keywords_set(req):
    """{id, keywords:[..]} sets them by hand (kept until regenerated); [] = back to automatic."""
    con = rw()
    try:
        req.check_ids(con, [int(req.b("id"))])
        words = keywords.set_manual(con, int(req.b("id")), [str(x) for x in util.as_list(req.b("keywords"))])
        con.commit()
    finally:
        con.close()
    S.wake.set()
    return {"ok": True, "keywords": words}


@route("POST", "/api/keywords/generate", scoped=True)
def keywords_generate(req):
    """{id} -> generate keywords for one file now (LLM call; works even when the background
    phase is off). {scope: errors|all|todo} instead re-queues files and starts background
    keyword batches (todo = only resume/run now, nothing re-queued)."""
    if req.b("id") is not None:
        con = ro()
        try:
            req.check_ids(con, [int(req.b("id"))])
        finally:
            con.close()
        return {"ok": True, "keywords": keywords.regenerate(S.cfg, int(req.b("id")))}
    if req.scope:
        raise HttpError(403, "Not available for API keys limited to tags")
    con = rw()
    try:
        scope = req.b("scope") or "errors"
        n = keywords.todo(con) if scope == "todo" else keywords.requeue(con, scope)
        con.commit()
    finally:
        con.close()
    S.keywords_paused = False
    S.keywords_requested = True  # run batches even when automatic generation is off
    S.phase_backoff.pop("keywords", None)
    S.wake.set()
    return {"ok": True, "count": n}


@route("POST", "/api/embeddings/generate")
def embeddings_generate(req):
    """{scope: todo|errors|all} re-queues files (todo re-queues nothing) and starts background
    embedding batches even when automatic generation is off."""
    from .. import embeddings
    con = rw()
    try:
        scope = req.b("scope") or "errors"
        n = embeddings.todo(con, S.cfg) if scope == "todo" else embeddings.requeue(con, scope)
        con.commit()
    finally:
        con.close()
    S.embeddings_paused = False
    S.embeddings_requested = True
    S.phase_backoff.pop("embeddings", None)
    S.wake.set()
    return {"ok": True, "count": n}


# ---------------------------------------------------------------- multi-file download
ZIP_MAX_FILES = 50000


@route("GET", "/api/zip", scoped=True)
def zip_download(req):
    """?ids=1,2,3[&name=] -> one stored ZIP (folders included recursively). Exact
    Content-Length, so the browser shows real progress; streamed in constant memory."""
    from .. import zipstream
    ids = [int(x) for x in req.q("ids", "").split(",") if x.strip().isdigit()][:5000]
    if not ids:
        raise ValueError("ids required")
    con = ro()
    try:
        rows = con.execute(f"SELECT id, path, is_dir FROM files WHERE trashed IS NULL AND id IN ({','.join('?' * len(ids))})", ids).fetchall()
        req.check_ids(con, [r["id"] for r in rows])
    finally:
        con.close()
    entries, seen = [], set()
    for r in sorted(rows, key=lambda r: ids.index(r["id"])):
        p = resolve(r["path"])
        if not os.path.isdir(p):
            if os.path.isfile(p):
                st = os.stat(p)
                entries.append((zipstream.unique(os.path.basename(p), seen), p, st.st_size, st.st_mtime))
            continue
        top = zipstream.unique(os.path.basename(p), seen)
        for d, dirs, files in os.walk(p):
            dirs[:] = sorted(x for x in dirs if not x.startswith(".fdx-") and not os.path.islink(os.path.join(d, x)))
            for fn in sorted(files):
                fp = os.path.join(d, fn)
                if fn.startswith(".fdx-") or os.path.islink(fp):
                    continue
                st = os.stat(fp)
                entries.append(("/".join([top, os.path.relpath(fp, p)]), fp, st.st_size, st.st_mtime))
                if len(entries) > ZIP_MAX_FILES:
                    raise ValueError(f"More than {ZIP_MAX_FILES} files; download fewer at once")
    if req.scope and entries:  # limited key: inside allowed folders, still drop denied/unindexed files
        con = ro()
        try:
            ids_of = {}
            ps = [e[1] for e in entries]
            for i in range(0, len(ps), 500):
                chunk = ps[i:i + 500]
                ids_of.update(con.execute(f"SELECT path, id FROM files WHERE path IN ({','.join('?' * len(chunk))})", chunk).fetchall())
            vis = db.in_scope(con, list(ids_of.values()), req.scope)
        finally:
            con.close()
        entries = [e for e in entries if ids_of.get(e[1]) in vis]
    if not entries:
        raise KeyError("Nothing to download")
    z = zipstream.Zip(entries)
    name = (req.q("name") or (os.path.basename(rows[0]["path"]) if len(rows) == 1 else f"filedex-{len(entries)}-files")) + ".zip"
    req.send_response(200)
    req.send_header("Content-Type", "application/zip")
    req.send_header("Content-Length", str(len(z)))
    req.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}")
    req.send_header("X-Content-Type-Options", "nosniff")
    req.send_header("Cache-Control", "no-store")
    req.send_header("X-Accel-Buffering", "no")  # nginx: stream through, don't spool to temp files
    req.end_headers()
    if req.command != "HEAD":
        for chunk in z:
            req.wfile.write(chunk)
    return NOT_JSON
