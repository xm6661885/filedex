"""SQLite schema and search.

files      : one row per file, metadata + extraction status
fts        : FTS5 (trigram) over name / path / body, rowid == files.id
Trigram tokenization gives substring matching for any language (incl. CJK);
queries shorter than 3 chars fall back to LIKE so nothing is silently missed.
"""
import os, sqlite3, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL UNIQUE,
  dir TEXT NOT NULL,
  name TEXT NOT NULL,
  ext TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime REAL NOT NULL,
  ctime REAL NOT NULL,
  is_dir INTEGER NOT NULL DEFAULT 0,
  plugin TEXT,
  status TEXT NOT NULL DEFAULT 'pending',  -- pending|done|error|skip|manual (manual = user-edited body, never overwritten by the indexer)
  error TEXT,
  indexed_at REAL,
  seen INTEGER NOT NULL DEFAULT 0          -- scan generation marker
);
CREATE INDEX IF NOT EXISTS idx_files_status ON files(status);
CREATE INDEX IF NOT EXISTS idx_files_dir ON files(dir);
CREATE INDEX IF NOT EXISTS idx_files_ext ON files(ext);
CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime);
CREATE INDEX IF NOT EXISTS idx_files_size ON files(size);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
  name, path, body, tokenize='trigram case_sensitive 0'
);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def connect(path, readonly=False):
    if readonly:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        con = sqlite3.connect(path, timeout=60, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=60000")
    con.execute("PRAGMA cache_size=-16000")      # ~16MB, modest for 1.8GB RAM
    con.execute("PRAGMA mmap_size=134217728")
    if not readonly:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.executescript(SCHEMA)
    return con


def get_meta(con, k, default=None):
    r = con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r[0] if r else default


def set_meta(con, k, v):
    con.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def live_generation(con):
    """Generation to stamp on rows written outside a scan: the running scan's if one is
    in progress (so it won't delete them as unseen), else the last completed one (so the
    next scan still deletes them if the file disappears)."""
    g = int(get_meta(con, "generation", "0"))
    return g + 1 if get_meta(con, "scan_state") == "scanning" else g


def _tokens(query):
    """Split on whitespace -> [(text, quoted)]; "double quoted" parts stay one literal."""
    out, buf, inq = [], "", False
    for ch in query:
        if ch == '"':
            if inq and buf: out.append((buf, True))
            elif buf.strip(): out += [(t, False) for t in buf.split()]
            buf, inq = "", not inq
        else:
            buf += ch
    out += [(buf, True)] if inq and buf else [(t, False) for t in buf.split()]
    return [t for t in out if t[0]]


def parse_query(query):
    """-> [(negated, [alternatives])]. Unquoted `-x` excludes, `a|b` matches either.
    Quoted terms are always literal."""
    groups = []
    for t, quoted in _tokens(query):
        neg = False
        if not quoted and len(t) > 1 and t[0] == "-":
            neg, t = True, t[1:]
        alts = [t] if quoted else [x for x in t.split("|") if x]
        if alts:
            groups.append((neg, alts))
    return groups


def parse_terms(query):
    """Positive literal terms (for snippets/highlighting)."""
    return [x for neg, alts in parse_query(query) if not neg for x in alts]


def _fts_query(terms):
    # quote each term -> phrase; AND them together. Trigram matches substrings.
    return " AND ".join('"' + t.replace('"', '""') + '"' for t in terms)


def _esc(t):
    return "%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


_COLS = {"all": ["name", "path", "body"], "name": ["name"], "path": ["path"],
         "content": ["body"], "fast": ["name", "path"]}
SORTS = {"rank": None, "mtime": "f.mtime DESC", "mtime_asc": "f.mtime",
         "size": "f.size DESC", "size_asc": "f.size", "name": "f.name", "name_desc": "f.name DESC",
         "path": "f.path", "ctime": "f.ctime DESC"}


def _build(con, query, *, ext=None, not_ext=None, under=None, exclude=None, min_size=None,
           max_size=None, after=None, before=None, field="all", plugin=None, status=None,
           include_dirs=False, dirs_only=False, regex=None, has_content=None):
    """Shared FROM/WHERE for search() and facets(). Returns dict."""
    groups = parse_query(query)
    where, args = [], []
    if dirs_only:
        where.append("f.is_dir=1")
    elif not include_dirs:
        where.append("f.is_dir=0")
    norm = lambda es: [e.lower() if e.startswith(".") or not e else "." + e.lower() for e in es]
    if ext:
        exts = norm(ext)
        where.append("f.ext IN (%s)" % ",".join("?" * len(exts))); args += exts
    if not_ext:
        exts = norm(not_ext)
        where.append("f.ext NOT IN (%s)" % ",".join("?" * len(exts))); args += exts
    unders = [under] if isinstance(under, str) else list(under or [])
    if unders:
        ors = []
        for u in unders:
            u = os.path.abspath(os.path.expanduser(u)).rstrip("/") or "/"
            ors.append("(f.path = ? OR f.path LIKE ? ESCAPE '\\')")
            args += [u, _esc(u.rstrip("/"))[1:-1] + "/%"]
        where.append("(" + " OR ".join(ors) + ")")
    for x in exclude or []:  # path substring to exclude
        where.append("f.path NOT LIKE ? ESCAPE '\\'"); args.append(_esc(x))
    for col, op, val in (("size", ">=", min_size), ("size", "<=", max_size),
                         ("mtime", ">=", after), ("mtime", "<", before)):
        if val is not None:
            where.append(f"f.{col} {op} ?"); args.append(val)
    if plugin:
        pl = [plugin] if isinstance(plugin, str) else list(plugin)
        where.append("coalesce(f.plugin,'') IN (%s)" % ",".join("?" * len(pl))); args += pl
    if status:
        st = [status] if isinstance(status, str) else list(status)
        where.append("f.status IN (%s)" % ",".join("?" * len(st))); args += st
    if regex:
        import re
        rx = re.compile(regex, re.I)
        con.create_function("fdx_re", 1, lambda s: 1 if s and rx.search(s) else 0, deterministic=True)
        where.append("fdx_re(f.path)")

    cols = _COLS[field]
    need_body = has_content is not None
    fts_groups = [alts for neg, alts in groups if not neg and all(len(x) >= 3 for x in alts)]
    like_groups = [(neg, alts) for neg, alts in groups if neg or any(len(x) < 3 for x in alts)]
    use_fts = bool(fts_groups)
    src = (lambda c: f"fts.{c}") if use_fts else (lambda c: "coalesce(fts.body,'')" if c == "body" else f"f.{c}")
    for neg, alts in like_groups:
        parts = []
        for x in alts:
            for c in cols:
                parts.append(f"{src(c)} LIKE ? ESCAPE '\\'"); args.append(_esc(x))
                need_body |= c == "body"
        where.append(("NOT " if neg else "") + "(" + " OR ".join(parts) + ")")
    if has_content is not None:
        where.append(("" if has_content else "NOT ") + "(length(coalesce(fts.body,''))>0)")
    fts_q = None
    if use_fts:
        fts_q = " AND ".join("(" + " OR ".join('"' + x.replace('"', '""') + '"' for x in alts) + ")"
                             for alts in fts_groups)
        if field != "all":
            fts_q = "{%s} : (%s)" % (" ".join(cols), fts_q)
        frm = "FROM fts JOIN files f ON f.id = fts.rowid"
        where.insert(0, "fts MATCH ?"); args.insert(0, fts_q)
    else:
        frm = "FROM files f" + (" LEFT JOIN fts ON fts.rowid=f.id" if need_body else "")
    return {"groups": groups, "frm": frm, "where": where, "args": args, "use_fts": use_fts}


def search(con, query="", *, limit=20, offset=0, snippet_len=24, sort="rank", count_cap=0, **flt):
    """Return list of dict rows. field: all|name|path|content|fast (fast = name+path only).
    Query syntax: terms ANDed, `-term` excludes, `a|b` either, "quoted" literal.
    count_cap>0: return (rows, total) where total counts matches up to count_cap."""
    field = flt.get("field", "all")
    b = _build(con, query, **flt)
    w = " AND ".join(b["where"])
    wsql = f"{b['frm']} {'WHERE ' + w if w else ''}"
    order = SORTS[sort]
    sel = "f.id, f.path, f.name, f.ext, f.size, f.mtime, f.ctime, f.is_dir, f.plugin, f.status"
    terms = [x for neg, alts in b["groups"] if not neg for x in alts]
    if b["use_fts"]:
        snip = "NULL" if field == "fast" else f"snippet(fts, 2, '[', ']', '…', {int(snippet_len)})"
        sql = (f"SELECT {sel}, bm25(fts, 10.0, 3.0, 1.0) AS score, {snip} AS snip {wsql} "
               f"ORDER BY {order or 'score'} LIMIT ? OFFSET ?")
        rows = con.execute(sql, b["args"] + [limit, offset]).fetchall()
    else:
        # name hits rank above path hits above body hits
        score, sa = "0", []
        if terms:
            score = "(CASE WHEN f.name LIKE ? ESCAPE '\\' THEN 0 WHEN f.path LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END)"
            sa = [_esc(terms[0])] * 2
        sql = (f"SELECT {sel}, {score} AS score, NULL AS snip {wsql} "
               f"ORDER BY {order or 'score, f.mtime DESC'} LIMIT ? OFFSET ?")
        rows = con.execute(sql, sa + b["args"] + [limit, offset]).fetchall()
    out = [dict(r) for r in rows]
    if field != "fast" and terms:
        _fill_snips(con, out, terms, snippet_len)
    if count_cap:
        total = con.execute(f"SELECT count(*) FROM (SELECT 1 {wsql} LIMIT ?)", b["args"] + [count_cap]).fetchone()[0]
        return out, total
    return out


FACETS = {"ext": "f.ext", "plugin": "coalesce(f.plugin,'-')", "status": "f.status", "dir": "f.dir",
          "year": "strftime('%Y', f.mtime, 'unixepoch', 'localtime')",
          "month": "strftime('%Y-%m', f.mtime, 'unixepoch', 'localtime')"}


def facets(con, query="", *, by="ext", limit=30, depth=None, **flt):
    """Aggregate matches: [{key, count, size}] sorted by count. by=dir with depth=N groups
    by the first N path components."""
    b = _build(con, query, **flt)
    key = FACETS[by]
    kargs = []
    if by == "dir" and depth:
        # cut path after the (depth+1)-th '/' (leading '/' counts as first)
        key = "f.dir"
        rows = con.execute(f"SELECT f.dir AS k, count(*) AS n, sum(f.size) AS sz {b['frm']} "
                           f"{'WHERE ' + ' AND '.join(b['where']) if b['where'] else ''} GROUP BY f.dir",
                           b["args"]).fetchall()
        agg = {}
        for r in rows:
            k = "/" + "/".join(r["k"].strip("/").split("/")[:depth])
            a = agg.setdefault(k, [0, 0]); a[0] += r["n"]; a[1] += r["sz"] or 0
        res = sorted(({"key": k, "count": n, "size": s} for k, (n, s) in agg.items()),
                     key=lambda d: -d["count"])
        return res[:limit]
    w = " AND ".join(b["where"])
    sql = (f"SELECT {key} AS k, count(*) AS n, coalesce(sum(f.size),0) AS sz {b['frm']} "
           f"{'WHERE ' + w if w else ''} GROUP BY k ORDER BY n DESC LIMIT ?")
    return [{"key": r["k"], "count": r["n"], "size": r["sz"]}
            for r in con.execute(sql, kargs + b["args"] + [limit])]


def _fill_snips(con, rows, terms, snippet_len):
    """Rows without a highlighted body snippet (short terms, or hit only in name/path):
    build one in Python around the first body occurrence of any term."""
    low = [t.lower() for t in terms]
    for r in rows:
        if r.get("snip") and "[" in r["snip"]:
            continue
        r["snip"] = None
        b = con.execute("SELECT body FROM fts WHERE rowid=?", (r["id"],)).fetchone()
        body = (b[0] if b else "") or ""
        lb = body.lower()
        hits = [(lb.find(t), t) for t in low]
        hits = [h for h in hits if h[0] >= 0]
        if not hits:
            continue
        i, t = min(hits)
        w = snippet_len * 2
        a, z = max(0, i - w), min(len(body), i + len(t) + w)
        seg = body[a:z]
        ls, spans = seg.lower(), []
        for t in low:
            j = ls.find(t)
            while j >= 0:
                spans.append((j, j + len(t))); j = ls.find(t, j + len(t))
        spans.sort(); merged = []
        for x, y in spans:
            if merged and x <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], y)
            else:
                merged.append([x, y])
        res, k = [], 0
        for x, y in merged:
            res += [seg[k:x], "[", seg[x:y], "]"]; k = y
        res.append(seg[k:])
        r["snip"] = ("…" if a else "") + "".join(res) + ("…" if z < len(body) else "")


def stats(con):
    r = {}
    r["files"] = con.execute("SELECT count(*) FROM files WHERE is_dir=0").fetchone()[0]
    r["dirs"] = con.execute("SELECT count(*) FROM files WHERE is_dir=1").fetchone()[0]
    r["by_status"] = {k: v for k, v in con.execute(
        "SELECT status, count(*) FROM files WHERE is_dir=0 GROUP BY status")}
    r["by_plugin"] = {(k or "-"): v for k, v in con.execute(
        "SELECT plugin, count(*) FROM files WHERE is_dir=0 GROUP BY plugin ORDER BY 2 DESC")}
    r["manual"] = r["by_status"].get("manual", 0)
    r["total_size"] = con.execute("SELECT coalesce(sum(size),0) FROM files WHERE is_dir=0").fetchone()[0]
    for k in ("last_scan_start", "last_scan_end", "last_scan_summary", "scan_state"):
        r[k] = get_meta(con, k)
    return r


def now():
    return time.time()
