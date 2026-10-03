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
  status TEXT NOT NULL DEFAULT 'pending',  -- pending|done|error|skip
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


def parse_terms(query):
    """Split on whitespace; "double quoted" parts stay one literal substring."""
    out, buf, inq = [], "", False
    for ch in query:
        if ch == '"':
            if inq and buf: out.append(buf)
            elif buf.strip(): out += buf.split()
            buf, inq = "", not inq
        else:
            buf += ch
    out += [buf] if inq and buf else buf.split()
    return [t for t in out if t]


def _fts_query(terms):
    # quote each term -> phrase; AND them together. Trigram matches substrings.
    return " AND ".join('"' + t.replace('"', '""') + '"' for t in terms)


def search(con, query="", *, ext=None, under=None, min_size=None, max_size=None,
           after=None, before=None, field="all", plugin=None, include_dirs=False,
           limit=20, offset=0, snippet_len=24, sort="rank"):
    """Return list of dict rows. field: all|name|path|content."""
    terms = parse_terms(query)
    where, args = [], []
    if not include_dirs:
        where.append("f.is_dir=0")
    if ext:
        exts = [e.lower() if e.startswith(".") else "." + e.lower() for e in ext]
        where.append("f.ext IN (%s)" % ",".join("?" * len(exts))); args += exts
    if under:
        u = os.path.abspath(os.path.expanduser(under)).rstrip("/")
        where.append("(f.path = ? OR f.path LIKE ? ESCAPE '\\')")
        args += [u, u.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"]
    for col, op, val in (("size", ">=", min_size), ("size", "<=", max_size),
                         ("mtime", ">=", after), ("mtime", "<", before)):
        if val is not None:
            where.append(f"f.{col} {op} ?"); args.append(val)
    if plugin:
        where.append("f.plugin=?"); args.append(plugin)

    cols = {"all": None, "name": "name", "path": "path", "content": "body"}[field]
    long_terms = [t for t in terms if len(t) >= 3]
    short_terms = [t for t in terms if len(t) < 3]
    order = {"rank": None, "mtime": "f.mtime DESC", "size": "f.size DESC", "name": "f.name"}[sort]
    sel = ("f.id, f.path, f.name, f.ext, f.size, f.mtime, f.is_dir, f.plugin, f.status")

    if long_terms:
        q = _fts_query(long_terms)
        if cols:
            q = "{%s} : (%s)" % (cols, q)
        w = ["fts MATCH ?"] + where
        a = [q] + args
        for t in short_terms:  # still honour short terms via LIKE on the fts row
            like = f"%{t}%"
            if cols:
                w.append(f"fts.{cols} LIKE ?"); a.append(like)
            else:
                w.append("(fts.name LIKE ? OR fts.path LIKE ? OR fts.body LIKE ?)"); a += [like] * 3
        sql = (f"SELECT {sel}, bm25(fts, 10.0, 3.0, 1.0) AS score, "
               f"snippet(fts, 2, '[', ']', '…', {int(snippet_len)}) AS snip "
               f"FROM fts JOIN files f ON f.id = fts.rowid WHERE {' AND '.join(w)} "
               f"ORDER BY {order or 'score'} LIMIT ? OFFSET ?")
        rows = con.execute(sql, a + [limit, offset]).fetchall()
    else:
        w = list(where); a = list(args)
        join = ""
        for t in short_terms:
            like = f"%{t}%"
            if cols in ("name", "path"):
                w.append(f"f.{cols} LIKE ?"); a.append(like)
            elif cols == "body":
                join = "JOIN fts ON fts.rowid=f.id"; w.append("fts.body LIKE ?"); a.append(like)
            else:
                # name/path first (cheap); body LIKE is a full scan but correct
                join = "LEFT JOIN fts ON fts.rowid=f.id"
                w.append("(f.name LIKE ? OR f.path LIKE ? OR fts.body LIKE ?)"); a += [like] * 3
        # name hits rank above path hits above body hits
        score = "0"
        if short_terms:
            score = "(CASE WHEN f.name LIKE ? THEN 0 WHEN f.path LIKE ? THEN 1 ELSE 2 END)"
        sql = (f"SELECT {sel}, {score} AS score, NULL AS snip FROM files f {join} "
               f"{'WHERE ' + ' AND '.join(w) if w else ''} "
               f"ORDER BY {order or 'score, f.mtime DESC'} LIMIT ? OFFSET ?")
        sa = [f"%{short_terms[0]}%"] * 2 if short_terms else []
        rows = con.execute(sql, sa + a + [limit, offset]).fetchall()
    return [dict(r) for r in rows]


def stats(con):
    r = {}
    r["files"] = con.execute("SELECT count(*) FROM files WHERE is_dir=0").fetchone()[0]
    r["dirs"] = con.execute("SELECT count(*) FROM files WHERE is_dir=1").fetchone()[0]
    r["by_status"] = {k: v for k, v in con.execute(
        "SELECT status, count(*) FROM files WHERE is_dir=0 GROUP BY status")}
    r["by_plugin"] = {(k or "-"): v for k, v in con.execute(
        "SELECT plugin, count(*) FROM files WHERE is_dir=0 GROUP BY plugin ORDER BY 2 DESC")}
    r["total_size"] = con.execute("SELECT coalesce(sum(size),0) FROM files WHERE is_dir=0").fetchone()[0]
    for k in ("last_scan_start", "last_scan_end", "last_scan_summary", "scan_state"):
        r[k] = get_meta(con, k)
    return r


def now():
    return time.time()
