"""Read-only WebDAV view of the tag tree at /dav/ (Finder, Windows Explorer, iOS Files, rclone...).

Login: HTTP Basic, any user name, password = an API token with `dav` on. The token's
allow/deny scope applies. Layout:
  /dav/                     top-level tags (or the token's allowed tags), not hidden/denied
  /dav/<tag>/               sub-tags + files and folders carrying the tag itself
                            (dav_flat: + everything carrying a sub-tag)
  /dav/<tag>/<folder>/...   a tagged folder's real contents
  /dav/_Untagged/, /dav/_Categories/<cat>/...   only with dav_extra
Same-named entries in one folder become "name (id123).ext". Every write verb answers 403.
"""
import base64, email.utils, html, os, time, urllib.parse
from xml.sax.saxutils import escape

from .. import db, storage, tokens
from .server import NOT_JSON, S, resolve, ro

READ = "OPTIONS, GET, HEAD, PROPFIND"
UNTAGGED, CATS = "_Untagged", "_Categories"
LIMIT = 20000  # entries per folder


class Ctx:
    def __init__(self, con, acc):
        self.con, self.acc = con, acc
        self.scope = (acc["allow"], acc["deny"]) if acc["allow"] or acc["deny"] else None
        self.idx = db.tag_index(con)
        meta = {r[0]: (r[1], r[2]) for r in con.execute("SELECT id, hidden, ord FROM tags")}
        deny = {i for t in acc["deny"] for i in self.idx.subtree(t)}
        hidden = {i for i, (h, _) in meta.items() if h}
        self.off = set(deny)  # hidden tags and their sub-tags, denied tags
        for i in hidden:
            self.off.update(self.idx.subtree(i))
        self.ord = {i: o for i, (_, o) in meta.items()}

    def visible(self, ids):
        return db.in_scope(self.con, ids, self.scope)

    def rows(self, sql, args=()):
        rows = self.con.execute(sql + f" LIMIT {LIMIT}", args).fetchall()
        ok = self.visible([r[0] for r in rows])
        return [r for r in rows if r[0] in ok]


FILE_COLS = "f.id, f.path, f.name, f.is_dir, f.size, f.mtime, f.ctime"


def _named(entries):
    """[(name, node)] with duplicate names (case-insensitive) made unique."""
    seen, out = set(), []
    for name, node in entries:
        n = name
        if n.lower() in seen and node[0] in ("file", "dir"):
            stem, ext = os.path.splitext(name) if node[0] == "file" else (name, "")
            n = f"{stem} (id{node[1][0]}){ext}"
        seen.add(n.lower())
        out.append((n, node))
    return out


def _file_nodes(rows):
    return [(r[2], ("dir" if r[3] else "file", r)) for r in sorted(rows, key=lambda r: r[2].lower())]


def children(c, node):
    kind = node[0]
    if kind == "root":
        if c.acc["allow"]:
            tops = [i for i in (c.idx.id(t) for t in c.acc["allow"]) if i is not None]
        else:
            tops = c.idx.children.get(None, [])
        out = [(c.idx.by_id[i][0].rsplit("/", 1)[-1], ("tag", i)) for i in _sort(c, tops)]
        if c.acc["dav_extra"]:
            out += [(UNTAGGED, ("untagged",)), (CATS, ("cats",))]
        return _named(out)
    if kind == "tag":
        tid = node[1]
        kids = [(c.idx.by_id[i][0].rsplit("/", 1)[-1], ("tag", i)) for i in _sort(c, c.idx.children.get(tid, []))]
        ids = [tid] + ([i for i in c.idx.subtree(tid)[1:] if i not in c.off] if c.acc["dav_flat"] else [])
        rows = c.rows(f"SELECT DISTINCT {FILE_COLS} FROM file_tags ft JOIN files f ON f.id=ft.file_id "
                      f"WHERE ft.tag_id IN ({db._ids(ids)}) AND f.trashed IS NULL")
        return _named(kids + _file_nodes(rows))
    if kind == "dir":
        return _named(_file_nodes(c.rows(f"SELECT {FILE_COLS} FROM files f WHERE f.dir=? AND f.trashed IS NULL", (node[1][1],))))
    if kind == "untagged":
        b = db._build(c.con, "", tagged=False, scope=c.scope)
        rows = c.con.execute(f"SELECT {FILE_COLS} {b['frm']} WHERE {' AND '.join(b['where'])} LIMIT {LIMIT}", b["args"]).fetchall()
        return _named(_file_nodes(rows))
    if kind == "cats":
        r = storage.root(S.cfg)
        out = []
        for cat in [S.cfg["storage"]["inbox"]] + [x["name"] for x in storage.categories(S.cfg)]:
            row = c.con.execute(f"SELECT {FILE_COLS} FROM files f WHERE f.path=?", (os.path.join(r, cat),)).fetchone()
            out.append((cat, ("dir", row or (0, os.path.join(r, cat), cat, 1, 0, 0, 0))))
        return _named(out)
    return []


def _sort(c, ids):
    ids = [i for i in ids if i not in c.off]
    return sorted(ids, key=lambda i: (c.ord.get(i, 0) == 0, c.ord.get(i, 0), c.idx.by_id[i][0].lower()))


def walk(c, segs):
    node = ("root",)
    for s in segs:
        if node[0] == "file":
            return None
        node = next((n for name, n in children(c, node) if name == s), None)
        if node is None:
            return None
    return node


# ---------------------------------------------------------------- HTTP
def _account(req):
    """Access dict of the DAV-enabled token in the Basic (or Bearer) header, else None."""
    h = req.headers.get("Authorization", "")
    tok = None
    if h.startswith("Basic "):
        try:
            tok = base64.b64decode(h[6:].strip()).decode().partition(":")[2]
        except ValueError:
            return None
    elif h.startswith("Bearer "):
        tok = h[7:].strip()
    tid = tokens.verify(tok.strip()) if tok else None
    acc = tokens.access(tid) if tid else None
    return acc if acc and acc["dav"] else None


def handle(req, method, path):
    hdr = [("DAV", "1"), ("MS-Author-Via", "DAV"), ("Allow", READ)]
    if method == "OPTIONS":
        return req.send(200, b"", "text/plain", headers=hdr)
    ip = req.ip()
    cnt, first = S.fails.get(ip, [0, time.time()])
    if cnt >= 10 and time.time() - first < 900:
        return req.send(429, b"Too many failed logins, wait 15 minutes", "text/plain")
    acc = _account(req)
    if acc is None:
        if req.headers.get("Authorization"):
            S.fails[ip] = [cnt + 1, first] if time.time() - first < 900 else [1, time.time()]
        return req.send(401, b"Login: any user name, password = a filedex API token with WebDAV on", "text/plain",
                        headers=[("WWW-Authenticate", 'Basic realm="filedex", charset="UTF-8"')])
    if method not in ("GET", "HEAD", "PROPFIND"):
        return req.send(403 if method in ("PUT", "DELETE", "MKCOL", "MOVE", "COPY", "PROPPATCH") else 405,
                        b"filedex WebDAV is read-only", "text/plain", headers=hdr)
    segs = [urllib.parse.unquote(s) for s in path[len("/dav"):].split("/") if s]
    if any(s in (".", "..") for s in segs):
        return req.send(400, b"bad path", "text/plain")
    con = ro()
    try:
        c = Ctx(con, acc)
        node = walk(c, segs)
        if node is None:
            return req.send(404, b"Not found", "text/plain", headers=hdr)
        base = "/dav/" + "".join(urllib.parse.quote(s) + "/" for s in segs)
        if node[0] == "file":
            base = base[:-1]
        if method == "PROPFIND":
            depth = req.headers.get("Depth", "1")
            n = int(req.headers.get("Content-Length") or 0)
            if n:
                req.rfile.read(min(n, 1 << 20))  # props requested: we always answer the common set
            items = [(base, segs[-1] if segs else "filedex", node)]
            if depth != "0" and node[0] != "file":
                items += [(base + urllib.parse.quote(name) + ("" if k[0] == "file" else "/"), name, k)
                          for name, k in children(c, node)]
            body = ['<?xml version="1.0" encoding="utf-8"?>\n<D:multistatus xmlns:D="DAV:">']
            body += [_prop(h, name, k) for h, name, k in items]
            body.append("</D:multistatus>")
            return req.send(207, "".join(body).encode(), "application/xml; charset=utf-8", headers=hdr)
        if node[0] == "file":
            from .api_files import send_file
            p = resolve(node[1][1])
            if not os.path.isfile(p):
                return req.send(404, b"Not found", "text/plain")
            send_file(req, p)
            return NOT_JSON
        # a folder opened in a browser: plain link list
        li = "".join(f'<li><a href="{html.escape(urllib.parse.quote(name))}{"" if k[0] == "file" else "/"}">'
                     f'{html.escape(name)}{"" if k[0] == "file" else "/"}</a></li>' for name, k in children(c, node))
        return req.send(200, f"<!doctype html><meta charset=utf-8><title>filedex</title><ul>{li}</ul>".encode(),
                        "text/html; charset=utf-8", headers=hdr + [("Content-Security-Policy", "default-src 'none'")])
    finally:
        con.close()


def _date(ts):
    return email.utils.formatdate(ts or 0, usegmt=True)


def _prop(href, name, node):
    is_file = node[0] == "file"
    r = node[1] if node[0] in ("file", "dir") else None
    mt, ct = (r[5], r[6]) if r else (0, 0)
    p = [f"<D:displayname>{escape(name)}</D:displayname>",
         f"<D:getlastmodified>{_date(mt)}</D:getlastmodified>",
         f"<D:creationdate>{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(ct or mt or 0))}</D:creationdate>"]
    if is_file:
        import mimetypes
        p += ["<D:resourcetype/>", f"<D:getcontentlength>{int(r[4])}</D:getcontentlength>",
              f"<D:getcontenttype>{escape(mimetypes.guess_type(r[2])[0] or 'application/octet-stream')}</D:getcontenttype>",
              f'<D:getetag>"{r[0]}-{int(r[4])}-{int(mt)}"</D:getetag>']
    else:
        p.append("<D:resourcetype><D:collection/></D:resourcetype>")
    return (f"<D:response><D:href>{escape(href)}</D:href><D:propstat><D:prop>{''.join(p)}</D:prop>"
            "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")
