"""SQLite schema and search.

files           : one row per file, metadata + extraction status (+ origin = where it was imported from)
fts             : FTS5 (trigram) over name / path / body / kw, rowid == files.id
                  (kw = LLM keywords generated from body, one per line; files.kw_status tracks them)
emb             : optional dense embeddings per file chunk (float32 BLOB; files.emb_status tracks them)
tags            : hierarchical tag tree ("人物/永雛塔菲" has parent "人物"); name is the full path
file_tags       : (file, tag, source) — source = manual | import | llm | rule:<id>
rules           : saved searches that keep tags in sync (filedex/tags.py)
tag_suggestions : LLM-proposed tags waiting for review
Trigram tokenization gives substring matching for any language (incl. CJK);
queries shorter than 3 chars fall back to LIKE so nothing is silently missed.
"""
import os, sqlite3

SCHEMA_VERSION = 7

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
  seen INTEGER NOT NULL DEFAULT 0,         -- scan generation marker
  origin TEXT, trashed REAL, trash_from TEXT, thumb_mtime REAL, thumb_ok INTEGER,
  kw_status TEXT,                          -- NULL = to do (if body) | done | error | manual
  kw_error TEXT,
  emb_status TEXT,                         -- NULL = to do (if body/kw) | done | error
  emb_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_files_status ON files(status);
CREATE INDEX IF NOT EXISTS idx_files_dir ON files(dir);
CREATE INDEX IF NOT EXISTS idx_files_ext ON files(ext);
CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime);
CREATE INDEX IF NOT EXISTS idx_files_size ON files(size);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
  name, path, body, kw, tokenize='trigram case_sensitive 0'
);
CREATE TABLE IF NOT EXISTS emb(
  file_id INTEGER NOT NULL,
  chunk   INTEGER NOT NULL,        -- 0..n-1 within the file
  v       BLOB NOT NULL,           -- float32 little-endian, L2-normalized, length = dim*4
  PRIMARY KEY(file_id, chunk)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS tags(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- full path, '/'-separated
  parent_id INTEGER,                         -- NULL = top-level dimension
  color TEXT, icon TEXT, description TEXT,
  pinned INTEGER NOT NULL DEFAULT 0,         -- keep even when no file uses it
  created REAL NOT NULL,
  ord INTEGER NOT NULL DEFAULT 0,            -- manual order among siblings (0 = by count)
  hidden INTEGER NOT NULL DEFAULT 0,         -- folded away in the sidebar
  fav INTEGER NOT NULL DEFAULT 0             -- favorites list position (0 = not a favorite)
);
CREATE INDEX IF NOT EXISTS idx_tags_parent ON tags(parent_id);
CREATE TABLE IF NOT EXISTS file_tags(
  file_id INTEGER NOT NULL,
  tag_id INTEGER NOT NULL,
  source TEXT NOT NULL,                      -- manual | import | llm | rule:<id>
  created REAL NOT NULL,
  PRIMARY KEY(file_id, tag_id, source)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_ft_tag ON file_tags(tag_id, file_id);
CREATE INDEX IF NOT EXISTS idx_ft_source ON file_tags(source);
CREATE INDEX IF NOT EXISTS idx_ft_created ON file_tags(created DESC);
CREATE TABLE IF NOT EXISTS rules(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  query TEXT NOT NULL DEFAULT '',            -- search syntax, same as `filedex search`
  filters TEXT NOT NULL DEFAULT '{}',        -- JSON: ext/under/tag/after/... (see tags.RULE_FILTERS)
  tags TEXT NOT NULL,                        -- JSON list; templates {1}..{9} {name} {stem} {ext} {year} {month}
  enabled INTEGER NOT NULL DEFAULT 1,
  ord INTEGER NOT NULL DEFAULT 0,            -- run order (later rules may filter on earlier rules' tags)
  last_run REAL, last_count INTEGER,
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tag_suggestions(
  file_id INTEGER NOT NULL,
  tag TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending',     -- pending | accepted | rejected
  created REAL NOT NULL,
  PRIMARY KEY(file_id, tag)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_sugg_state ON tag_suggestions(state);
"""


def _migrate(con):
    if get_meta(con, "schema_version") == str(SCHEMA_VERSION):
        return
    cols = {r[1] for r in con.execute("PRAGMA table_info(files)")}
    if "origin" not in cols:
        con.execute("ALTER TABLE files ADD COLUMN origin TEXT")  # import source path
    for name, typ in (("trashed", "REAL"), ("trash_from", "TEXT")):
        if name not in cols:
            con.execute(f"ALTER TABLE files ADD COLUMN {name} {typ}")
    for name, typ in (("thumb_mtime", "REAL"), ("thumb_ok", "INTEGER")):  # pre-generated thumbnail state
        if name not in cols:
            con.execute(f"ALTER TABLE files ADD COLUMN {name} {typ}")
    for name in ("kw_status", "kw_error", "emb_status", "emb_error"):
        if name not in cols:
            con.execute(f"ALTER TABLE files ADD COLUMN {name} TEXT")
    tcols = {r[1] for r in con.execute("PRAGMA table_info(tags)")}
    for name in ("ord", "hidden", "fav"):
        if name not in tcols:
            con.execute(f"ALTER TABLE tags ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
    if "kw" not in {r[1] for r in con.execute("PRAGMA table_info(fts)")}:
        # FTS5 can't ALTER: rebuild with the keyword column (rowids kept)
        con.execute("CREATE VIRTUAL TABLE fts_new USING fts5(name, path, body, kw, tokenize='trigram case_sensitive 0')")
        con.execute("INSERT INTO fts_new(rowid,name,path,body,kw) SELECT rowid,name,path,body,'' FROM fts")
        con.execute("DROP TABLE fts")
        con.execute("ALTER TABLE fts_new RENAME TO fts")
    con.execute("CREATE INDEX IF NOT EXISTS idx_files_trashed ON files(trashed)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_files_origin ON files(origin)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_files_live_status ON files(trashed, is_dir, status)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_files_live_ext ON files(trashed, is_dir, ext)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_files_live_dir ON files(trashed, is_dir, dir)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_ft_created ON file_tags(created DESC)")
    set_meta(con, "schema_version", SCHEMA_VERSION)
    con.commit()
    try:
        con.execute("PRAGMA optimize")
    except sqlite3.Error:
        pass


_INIT_KEYS = set()  # (abspath, dev, ino) of DBs already initialized/migrated in this process


def _db_key(path):
    try:
        st = os.stat(path)
        return (os.path.abspath(path), st.st_dev, st.st_ino)
    except OSError:
        return None


def connect(path, readonly=False):
    if readonly:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        con = sqlite3.connect(path, timeout=60, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=60000")
    # per-connection page cache; the kernel page cache holds the hot DB anyway (1.8GB host)
    con.execute(f"PRAGMA cache_size={-2000 if readonly else -4000}")
    con.execute("PRAGMA mmap_size=0")  # mmap'd pages count toward the service's RSS/cgroup
    if not readonly:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        key = _db_key(path)
        if key not in _INIT_KEYS:
            con.executescript(SCHEMA)
            _migrate(con)
            key = _db_key(path)
            if key:
                _INIT_KEYS.add(key)
    return con


def init(path):
    """Create/migrate the database if needed (call before read-only connections)."""
    if os.path.exists(path):
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
            try:
                r = con.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()
            finally:
                con.close()
            if r and r[0] == str(SCHEMA_VERSION):
                key = _db_key(path)
                if key:
                    _INIT_KEYS.add(key)
                return
        except sqlite3.Error:
            pass
    connect(path).close()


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


def _esc(t):
    return "%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


_COLS = {"all": ["name", "path", "body", "kw"], "name": ["name"], "path": ["path"],
         "content": ["body", "kw"], "fast": ["name", "path"], "keywords": ["kw"]}
FIELDS = tuple(_COLS)
SORTS = {"rank": None, "mtime": "f.mtime DESC", "mtime_asc": "f.mtime",
         "size": "f.size DESC", "size_asc": "f.size", "name": "f.name", "name_desc": "f.name DESC",
         "path": "f.path", "ctime": "f.ctime DESC"}


def _build(con, query, *, ext=None, not_ext=None, under=None, exclude=None, min_size=None,
           max_size=None, after=None, before=None, field="all", plugin=None, status=None,
           include_dirs=False, dirs_only=False, regex=None, has_content=None,
           tags=None, not_tags=None, direct=None, tagged=None, trashed=False, category=None, storage_root=None,
           keyword=None, fold=False, scope=None, text=True):
    """Shared FROM/WHERE for search(), facets() and tag tree/rules. Returns dict.
    scope: (allow, deny) tag lists of a limited API token. allow non-empty = the row must match
    one of them; deny = it must match none (deny wins). Same matching as tags/not_tags.
    tags: every listed tag must match (a tag matches its descendants too); not_tags: none
    may match; direct: carries the tag itself but none of its sub-tags; tagged: True = has
    any tag, False = untagged. A folder's tags count for everything inside it. fold: with tag
    filters, list a matching folder once instead of its contents (rows whose parent folder
    already matches are hidden; folders are included). keyword: each listed keyword must be
    one of the file's keywords exactly (case-insensitive). text=False skips query-term
    predicates (used by semantic search so only structural filters apply)."""
    groups = parse_query(query) if text else []
    # folding needs the folder row itself to pass every filter, so only plain tag/category views fold
    fold = fold and not (groups or (not text and (query or "").strip()) or ext or not_ext or keyword or regex
                         or plugin or status or has_content is not None
                         or any(v is not None for v in (min_size, max_size, after, before)) or dirs_only)
    where, args = ["f.trashed IS NOT NULL" if trashed else "f.trashed IS NULL"], []
    if category:
        if storage_root is None:
            from . import config
            storage_root = config.load()["storage"]["root"]
        cats = [category] if isinstance(category, str) else category
        paths = [os.path.join(storage_root, c) for c in cats if c and not c.startswith(".") and "/" not in c and "\\" not in c]
        where.append("(" + " OR ".join("f.path LIKE ? ESCAPE '\\'" for _ in paths) + ")" if paths else "0")
        args.extend(_esc(p)[1:-1] + "/%" for p in paths)
    allow, deny = scope or ((), ())
    tree = None
    anc_cache = {}
    own = lambda ids: f"EXISTS(SELECT 1 FROM file_tags ft WHERE ft.file_id=f.id{'' if ids is None else ' AND ft.tag_id IN (' + _ids(ids) + ')'})"

    def anc(ids):
        key = None if ids is None else tuple(ids)
        if key not in anc_cache:
            ranges = _tagged_dirs(con, ids)
            if not ranges:
                anc_cache[key] = ("0", [])
            else:
                a = []
                for lo, hi in ranges:
                    a += [lo, hi]
                anc_cache[key] = ("(" + " OR ".join("(f.path>=? AND f.path<?)" for _ in ranges) + ")", a)
        sql, a = anc_cache[key]
        return sql, list(a)

    def match(ids):
        sql, a = anc(ids)
        return (f"({own(ids)} OR {sql})" if sql != "0" else own(ids)), a

    if tags or not_tags or direct or tagged is not None or allow or deny:
        # A tag on a folder applies to everything below it: own(ids) = the row carries one of
        # the tags, anc(ids) = the row sits strictly inside a folder that does.
        tree = tag_index(con)

        pos, folds = [], []  # positive conditions, and their inherited-only halves for fold
        for t in direct or []:
            tid = tree.id(t)
            ids = [tid] if tid is not None else []
            pos.append(match(ids)); folds.append(anc(ids))
            sub = tree.subtree(tid)[1:] if tid is not None else []
            if sub:
                sql, a = match(sub); where.append("NOT " + sql); args.extend(a)
        for t in tags or []:
            ids = tree.subtree(t)  # unknown tag: [] -> matches nothing (not silently ignored)
            pos.append(match(ids)); folds.append(anc(ids))
        for t in not_tags or []:
            ids = tree.subtree(t)
            if ids:
                sql, a = match(ids); where.append("NOT " + sql); args.extend(a)
        if tagged is not None:
            sql, a = match(None)
            if tagged:
                pos.append((sql, a)); folds.append(anc(None))
            else:
                where.append("NOT " + sql); args.extend(a)
        if allow:  # any one of them (OR), unlike tags (AND)
            sql, a = match(sorted({i for t in allow for i in tree.subtree(t)}))
            where.append(sql); args.extend(a)
        deny_ids = sorted({i for t in deny for i in tree.subtree(t)})
        if deny_ids:
            sql, a = match(deny_ids); where.append("NOT " + sql); args.extend(a)
        for sql, a in pos:
            where.append(sql); args.extend(a)
        if fold and folds:
            # one row per match: hide rows whose parent folder already matches every condition
            where.append("NOT (" + " AND ".join(sql for sql, _ in folds) + ")")
            for _, a in folds: args.extend(a)
    if fold and (tags or direct or tagged):
        include_dirs = True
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
    kws = [keyword] if isinstance(keyword, str) else [k for k in (keyword or []) if k]
    for k in kws:
        # kw is one keyword per line: wrap both sides in newlines for an exact-line match
        where.append("(char(10)||coalesce(fts.kw,'')||char(10)) LIKE ? ESCAPE '\\'")
        args.append("%" + _esc("\n" + " ".join(str(k).split()) + "\n")[1:-1] + "%")
        need_body = True

    def _matching_tags(alts):
        if field != "all":
            return []
        nonlocal tree
        if tree is None:
            tree = tag_index(con)
        lows = [x.lower() for x in alts if x]
        return sorted({tid for tid, (tn, _) in tree.by_id.items() if any(xl in tn.lower() for xl in lows)})

    fts_groups, mixed_groups, like_groups = [], [], []
    all_tag_ids = set()
    for neg, alts in groups:
        tids = _matching_tags(alts)
        if not neg:
            all_tag_ids.update(tids)
        if not neg and all(len(x) >= 3 for x in alts):
            if tids:
                mixed_groups.append((alts, tids))
            else:
                fts_groups.append(alts)
        else:
            like_groups.append((neg, alts, tids))
    use_fts = bool(fts_groups)
    src = (lambda c: f"fts.{c}") if use_fts else (lambda c: f"coalesce(fts.{c},'')" if c in ("body", "kw") else f"f.{c}")
    for alts, tids in mixed_groups:
        fq = "(" + " OR ".join('"' + x.replace('"', '""') + '"' for x in alts) + ")"
        tsql, ta = match(tids)
        where.append(f"(f.id IN (SELECT rowid FROM fts WHERE fts MATCH ?) OR {tsql})")
        args.append(fq)
        args.extend(ta)
    for neg, alts, tids in like_groups:
        parts = []
        for x in alts:
            for c in cols:
                parts.append(f"{src(c)} LIKE ? ESCAPE '\\'"); args.append(_esc(x))
                need_body |= c in ("body", "kw")
        if tids:
            tsql, ta = match(tids)
            parts.append(tsql)
            args.extend(ta)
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
        if groups and ("body" in cols or "kw" in cols):
            need_body = True
        frm = "FROM files f" + (" LEFT JOIN fts ON fts.rowid=f.id" if need_body else "")
    return {"groups": groups, "frm": frm, "where": where, "args": args, "use_fts": use_fts,
            "tree": tree, "tag_ids": sorted(all_tag_ids)}


def in_scope(con, ids, scope):
    """Subset of file/folder ids visible under scope (None = no limit). Trashed rows count
    as out of scope for limited tokens."""
    ids = [int(i) for i in ids]
    if not scope or not (scope[0] or scope[1]):
        return set(ids)
    if not ids:
        return set()
    b = _build(con, "", include_dirs=True, scope=scope)
    sql = f"SELECT f.id {b['frm']} WHERE {' AND '.join(b['where'])} AND f.id IN ({_ids(ids)})"
    return {r[0] for r in con.execute(sql, b["args"])}


def _tagged_dirs(con, ids):
    """[(lo, hi)] path ranges strictly inside folders carrying one of tag ids (None = any
    tag); nested folders are merged into their outermost tagged ancestor."""
    sql = "SELECT DISTINCT d.path FROM file_tags ft JOIN files d ON d.id=ft.file_id WHERE d.is_dir=1 AND d.trashed IS NULL"
    if ids is not None:
        if not ids: return []
        sql += f" AND ft.tag_id IN ({_ids(ids)})"
    out = []
    for (p,) in sorted(tuple(r) for r in con.execute(sql).fetchall()):
        if out and p.startswith(out[-1][0]): continue  # inside the previous tagged folder
        out.append((p + "/", p + "0"))  # '0' sorts right after '/'
    return out


def _ids(ids):
    return ",".join(str(int(i)) for i in ids) or "NULL"


def norm_tag(name):
    """'  人物 / 永雛塔菲/ ' -> '人物/永雛塔菲'. Raises ValueError on empty/invalid names."""
    parts = [p.strip() for p in str(name or "").replace("\\", "/").split("/")]
    parts = [p for p in parts if p]
    if not parts:
        raise ValueError("Tag name is empty")
    for p in parts:
        if len(p) > 120 or any(ord(c) < 32 for c in p):
            raise ValueError(f"Invalid tag name: {p[:40]}")
    return "/".join(parts)


class TagIndex:
    """In-memory snapshot of the tag tree (small: one row per tag)."""

    def __init__(self, rows):
        self.by_id = {r[0]: (r[1], r[2]) for r in rows}           # id -> (name, parent)
        self.by_name = {r[1].lower(): r[0] for r in rows}
        self.children = {}
        for i, (_, par) in self.by_id.items():
            self.children.setdefault(par, []).append(i)

    def id(self, name):
        try:
            return self.by_name.get(norm_tag(name).lower())
        except ValueError:
            return None

    def subtree(self, name_or_id):
        root = name_or_id if isinstance(name_or_id, int) else self.id(name_or_id)
        if root is None:
            return []
        out, stack = [], [root]
        while stack:
            i = stack.pop(); out.append(i); stack += self.children.get(i, [])
        return out


def tag_index(con):
    return TagIndex(con.execute("SELECT id, name, parent_id FROM tags").fetchall())


def file_tags(con, ids):
    """{file_id: [{"tag", "sources": [...]}, ...]} for the given file ids."""
    out = {}
    ids = list(ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in con.execute(f"SELECT ft.file_id, t.name, group_concat(ft.source) FROM file_tags ft "
                             f"JOIN tags t ON t.id=ft.tag_id WHERE ft.file_id IN ({_ids(chunk)}) "
                             f"GROUP BY ft.file_id, t.id ORDER BY t.name", ()):
            out.setdefault(r[0], []).append({"tag": r[1], "sources": sorted(set(r[2].split(",")))})
    return out


_SEARCH_SEL = ("f.id, f.path, f.name, f.ext, f.size, f.mtime, f.ctime, f.is_dir, f.plugin, f.status, f.origin, "
               "(f.thumb_ok=1 AND f.thumb_mtime=f.mtime) AS thumb")
MODES = ("text", "semantic", "hybrid")


def _rrf(lists, k=60, weights=None):
    """Reciprocal Rank Fusion over ranked id lists -> [(id, score)] sorted desc."""
    scores = {}
    for idx, lst in enumerate(lists):
        w = weights[idx] if weights else 1.0
        for rank, fid in enumerate(lst, 1):
            scores[fid] = scores.get(fid, 0.0) + w / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


def _attach_meta(con, out, with_tags, with_keywords):
    if with_tags and out:
        ft = file_tags(con, [r["id"] for r in out])
        for r in out:
            r["tags"] = ft.get(r["id"], [])
    if with_keywords and out:
        from . import keywords
        keywords.attach(con, out)
    return out


def _fetch_by_ids(con, ids, order=None, limit=None, offset=0):
    if not ids:
        return []
    if order:
        rows = con.execute(f"SELECT {_SEARCH_SEL} FROM files f WHERE f.id IN ({_ids(ids)}) "
                           f"ORDER BY {order} LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return [dict(r) for r in rows]
    by_id = {r["id"]: dict(r) for r in con.execute(f"SELECT {_SEARCH_SEL} FROM files f WHERE f.id IN ({_ids(ids)})")}
    return [by_id[i] for i in ids if i in by_id]


def _search_semantic(con, query, *, mode, limit, offset, snippet_len, sort, count_cap,
                     with_tags, with_keywords, cfg, on_stage=None, **flt):
    from . import config, embeddings
    cfg = cfg or config.load()
    order = SORTS[sort]
    cand = max(limit + offset, 50)
    cand = min(cand, 200 if limit + offset <= 200 else 500)
    b_sem = _build(con, query, text=False, **flt)
    terms = parse_terms(query)
    if mode == "semantic":
        ranked = embeddings.rank(con, query, cfg, b_sem, limit=cand, on_stage=on_stage)
        scores = {fid: dist for fid, dist, _ in ranked}
        sem_info = {fid: (dist, ch) for fid, dist, ch in ranked}
        snips = {}
        text_matches = {}
        all_ids = [fid for fid, _, _ in ranked]
    else:
        if on_stage:
            on_stage("text", "Searching text index")
        text_rows = search(con, query, limit=cand, offset=0, snippet_len=snippet_len, sort="rank",
                           count_cap=0, with_tags=False, with_keywords=False, mode="text", **flt)
        sem_ranked = embeddings.rank(con, query, cfg, b_sem, limit=cand, on_stage=on_stage)
        if on_stage:
            on_stage("merge", "Combining text & semantic results")
        k_rrf = max(1, int(embeddings.opts(cfg).get("hybrid_k") or 60))
        fused = _rrf([[r["id"] for r in text_rows], [fid for fid, _, _ in sem_ranked]],
                     k=k_rrf, weights=[1.25, 1.0])
        scores = dict(fused)
        sem_info = {fid: (dist, ch) for fid, dist, ch in sem_ranked}
        snips = {r["id"]: r.get("snip") for r in text_rows if r.get("snip")}
        text_matches = {r["id"]: r.get("match") for r in text_rows if r.get("match")}
        all_ids = [fid for fid, _ in fused]
    if on_stage and mode == "semantic":
        on_stage("fetch", "Preparing matched results")
    if limit <= 0:
        out = []
    elif order:
        out = _fetch_by_ids(con, all_ids, order=order, limit=limit, offset=offset)
    else:
        out = _fetch_by_ids(con, all_ids[offset:offset + limit])
    for r in out:
        r["score"] = scores.get(r["id"], 0)
        r["snip"] = snips.get(r["id"])
        if r["id"] in text_matches:
            r["match"] = text_matches[r["id"]]
    _fill_snips_and_matches(con, out, terms, snippet_len, field=flt.get("field", "all"),
                            sem_info=sem_info, cfg=cfg)
    _attach_meta(con, out, with_tags, with_keywords)
    if count_cap:
        return out, min(len(all_ids), count_cap)
    return out


def _esc_lit(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _rank_sql(con, b, terms, field):
    """Build SQL score expression (lower/more negative = better) and bound args."""
    if not terms:
        return ("bm25(fts, 10.0, 3.0, 1.0, 4.0)" if b["use_fts"] else "0"), []
    cols = set(_COLS.get(field, _COLS["all"]))
    parts, args = [], []
    if b["use_fts"]:
        parts.append("bm25(fts, 10.0, 3.0, 1.0, 4.0)")
        if "name" in cols:
            for t in terms[:4]:
                tl = t.lower()
                parts.append("-(CASE WHEN lower(f.name)=? OR lower(f.name) LIKE ? ESCAPE '\\' THEN 12.0 ELSE 0.0 END)")
                args.extend([tl, _esc_lit(tl) + ".%"])
        if field == "all" and b.get("tag_ids"):
            tids = _ids(b["tag_ids"])
            parts.append(
                f"-(CASE WHEN EXISTS(SELECT 1 FROM file_tags ft WHERE ft.file_id=f.id AND ft.tag_id IN ({tids}) AND ft.source='manual') THEN 10.0 "
                f"WHEN EXISTS(SELECT 1 FROM file_tags ft WHERE ft.file_id=f.id AND ft.tag_id IN ({tids})) THEN 6.0 ELSE 0.0 END)"
            )
        return "(" + " + ".join(parts) + ")", args

    tree = b.get("tree")
    for t in terms[:6]:
        tl = t.lower()
        if "name" in cols:
            parts.append("CASE WHEN lower(f.name)=? OR lower(f.name) LIKE ? ESCAPE '\\' THEN -30.0 "
                         "WHEN f.name LIKE ? ESCAPE '\\' THEN -18.0 ELSE 0.0 END")
            args.extend([tl, _esc_lit(tl) + ".%", _esc(t)])
        if field == "all" and tree is not None:
            all_tids = [tid for tid, (tn, _) in tree.by_id.items() if tl in tn.lower()]
            if all_tids:
                exact_tids = [tid for tid in all_tids
                              if tl == tree.by_id[tid][0].lower() or tl == tree.by_id[tid][0].rsplit("/", 1)[-1].lower()]
                cases = []
                if exact_tids:
                    cases.append(f"WHEN EXISTS(SELECT 1 FROM file_tags ft WHERE ft.file_id=f.id AND ft.tag_id IN ({_ids(exact_tids)}) AND ft.source='manual') THEN -28.0")
                cases.append(f"WHEN EXISTS(SELECT 1 FROM file_tags ft WHERE ft.file_id=f.id AND ft.tag_id IN ({_ids(all_tids)}) AND ft.source='manual') THEN -24.0")
                cases.append(f"WHEN EXISTS(SELECT 1 FROM file_tags ft WHERE ft.file_id=f.id AND ft.tag_id IN ({_ids(all_tids)})) THEN -14.0")
                ranges = _tagged_dirs(con, all_tids)
                if ranges:
                    anc_sql = "(" + " OR ".join("(f.path>=? AND f.path<?)" for _ in ranges) + ")"
                    cases.append(f"WHEN {anc_sql} THEN -9.0")
                    for lo, hi in ranges:
                        args.extend([lo, hi])
                parts.append("CASE " + " ".join(cases) + " ELSE 0.0 END")
        if "kw" in cols:
            parts.append("CASE WHEN coalesce(fts.kw,'') LIKE ? ESCAPE '\\' THEN -8.0 ELSE 0.0 END")
            args.append(_esc(t))
        if "path" in cols:
            parts.append("CASE WHEN f.path LIKE ? ESCAPE '\\' THEN -5.0 ELSE 0.0 END")
            args.append(_esc(t))
        if "body" in cols:
            parts.append("CASE WHEN coalesce(fts.body,'') LIKE ? ESCAPE '\\' THEN -2.0 ELSE 0.0 END")
            args.append(_esc(t))
    return ("(" + " + ".join(parts) + ")" if parts else "0"), args


def search(con, query="", *, limit=20, offset=0, snippet_len=24, sort="rank", count_cap=0,
           with_tags=False, with_keywords=False, mode="text", cfg=None, on_stage=None, **flt):
    """Return list of dict rows. field: all|name|path|content|fast|keywords (fast = name+path
    only; content = body + keywords; all = everything). mode: text|semantic|hybrid.
    Query syntax: terms ANDed, `-term` excludes, `a|b` either, "quoted" literal.
    count_cap>0: return (rows, total) where total counts matches up to count_cap."""
    if mode not in MODES:
        raise ValueError("mode must be text, semantic or hybrid")
    if mode != "text" and (query or "").strip():
        return _search_semantic(con, query, mode=mode, limit=limit, offset=offset, snippet_len=snippet_len,
                                sort=sort, count_cap=count_cap, with_tags=with_tags,
                                with_keywords=with_keywords, cfg=cfg, on_stage=on_stage, **flt)
    field = flt.get("field", "all")
    b = _build(con, query, **flt)
    w = " AND ".join(b["where"])
    wsql = f"{b['frm']} {'WHERE ' + w if w else ''}"
    order = SORTS[sort]
    sel = _SEARCH_SEL
    terms = [x for neg, alts in b["groups"] if not neg for x in alts]
    score, sa = ("0", []) if order else _rank_sql(con, b, terms, field)
    if b["use_fts"]:
        snip = "NULL" if field == "fast" else f"snippet(fts, 2, '[', ']', '…', {int(snippet_len)})"
        sql = (f"SELECT {sel}, {score} AS score, {snip} AS snip {wsql} "
               f"ORDER BY {order or 'score, f.mtime DESC'} LIMIT ? OFFSET ?")
        rows = con.execute(sql, sa + b["args"] + [limit, offset]).fetchall()
    else:
        sql = (f"SELECT {sel}, {score} AS score, NULL AS snip {wsql} "
               f"ORDER BY {order or 'score, f.mtime DESC'} LIMIT ? OFFSET ?")
        rows = con.execute(sql, sa + b["args"] + [limit, offset]).fetchall()
    out = [dict(r) for r in rows]
    if terms:
        _fill_snips_and_matches(con, out, terms, snippet_len, field=field)
    _attach_meta(con, out, with_tags, with_keywords)
    if count_cap:
        if len(out) < limit and (offset == 0 or out):
            total = min(offset + len(out), count_cap)
        else:
            total = con.execute(f"SELECT count(*) FROM (SELECT 1 {wsql} LIMIT ?)", b["args"] + [count_cap]).fetchone()[0]
        return out, total
    return out


def match_rows(con, query="", cols="f.id", limit=None, **flt):
    """All rows matching query+filters (no ranking/snippets). For rules and bulk actions."""
    b = _build(con, query, **flt)
    w = " AND ".join(b["where"])
    sql = f"SELECT {cols} {b['frm']} {'WHERE ' + w if w else ''}" + (f" LIMIT {int(limit)}" if limit else "")
    return con.execute(sql, b["args"]).fetchall()


FACETS = {"ext": "f.ext", "plugin": "coalesce(f.plugin,'-')", "status": "f.status", "dir": "f.dir",
          "year": "strftime('%Y', f.mtime, 'unixepoch', 'localtime')",
          "month": "strftime('%Y-%m', f.mtime, 'unixepoch', 'localtime')",
          "tag": "t.name",  # flat per-tag counts; use tags.tree() for the rolled-up hierarchy
          "keyword": None}  # per-keyword counts (keywords.top; no size)


def facets(con, query="", *, by="ext", limit=30, depth=None, **flt):
    """Aggregate matches: [{key, count, size}] sorted by count. by=dir with depth=N groups
    by the first N path components."""
    if by == "keyword":
        from . import keywords
        return keywords.top(con, query, limit=limit, **flt)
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
    frm = b["frm"]
    if by == "tag":
        frm += " JOIN (SELECT DISTINCT file_id, tag_id FROM file_tags) ftx ON ftx.file_id=f.id JOIN tags t ON t.id=ftx.tag_id"
    sql = (f"SELECT {key} AS k, count(*) AS n, coalesce(sum(f.size),0) AS sz {frm} "
           f"{'WHERE ' + w if w else ''} GROUP BY k ORDER BY n DESC LIMIT ?")
    return [{"key": r["k"], "count": r["n"], "size": r["sz"]}
            for r in con.execute(sql, kargs + b["args"] + [limit])]


def _highlight_text(text, low_terms, max_window=None):
    """Wrap all occurrences of `low_terms` in `text` with `[` `]`. If `max_window` is set,
    slice around the first match (returns None if no term occurs)."""
    if not text:
        return None
    lt = text.lower()
    hits = [(lt.find(t), t) for t in low_terms if t]
    hits = [h for h in hits if h[0] >= 0]
    if not hits:
        return None
    if max_window is not None:
        i, t = min(hits)
        a, z = max(0, i - max_window), min(len(text), i + len(t) + max_window)
        seg = text[a:z]
    else:
        a, z, seg = 0, len(text), text
    ls, spans = seg.lower(), []
    for t in low_terms:
        if not t:
            continue
        j = ls.find(t)
        while j >= 0:
            spans.append((j, j + len(t)))
            j = ls.find(t, j + len(t))
    spans.sort()
    merged = []
    for x, y in spans:
        if merged and x <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], y)
        else:
            merged.append([x, y])
    res, k = [], 0
    for x, y in merged:
        res += [seg[k:x], "[", seg[x:y], "]"]
        k = y
    res.append(seg[k:])
    return ("…" if a else "") + "".join(res) + ("…" if z < len(text) else "")


def _fill_snips_and_matches(con, rows, terms, snippet_len, *, field="all", sem_info=None, cfg=None):
    """Attach `match` (why each row matched) and highlighted `snip` in one batched FTS fetch."""
    if not rows:
        return
    low = [t.lower() for t in terms if t]
    cols = set(_COLS.get(field, _COLS["all"]))
    need_fts = field != "fast" or bool(sem_info)
    fts_rows = {}
    ids = [r["id"] for r in rows]
    if need_fts:
        # Read capped prefix in one batch so 5 MB files don't stall Python on Atom CPU.
        for i in range(0, len(ids), 500):
            for rid, body, blen, kw in con.execute(
                f"SELECT rowid, substr(body, 1, 200000), length(body), kw FROM fts WHERE rowid IN ({_ids(ids[i:i + 500])})"
            ):
                fts_rows[rid] = (body or "", blen or 0, kw or "")
    ft_rows, tagged_dir_ranges = {}, []
    if field == "all" and low:
        ft_rows = file_tags(con, ids)
        tree = tag_index(con)
        match_tids = [tid for tid, (tn, _) in tree.by_id.items() if any(q in tn.lower() for q in low)]
        if match_tids:
            tagged_dir_ranges = _tagged_dirs(con, match_tids)
    emb_mod = None
    if sem_info:
        from . import embeddings as emb_mod
    win = max(48, int(snippet_len) * 3)
    for r in rows:
        fid = r["id"]
        prev = r.get("match") or {}
        reasons = list(prev.get("reasons") or [])
        add_reason = lambda x: reasons.append(x) if x not in reasons else None
        body, blen, kw = fts_rows.get(fid, ("", 0, ""))
        has_fts_snip = bool(r.get("snip") and "[" in r["snip"])
        if low:
            name_l = (r.get("name") or "").lower()
            path_l = (r.get("path") or "").lower()
            if "name" in cols and any(t in name_l for t in low):
                add_reason("name")
            elif "path" in cols and any(t in path_l for t in low):
                add_reason("path")
            if field == "all":
                hit_tags = [t["tag"] for t in ft_rows.get(fid, []) if any(q in t["tag"].lower() for q in low)]
                if hit_tags or any(lo <= (r.get("path") or "") < hi for lo, hi in tagged_dir_ranges):
                    add_reason("tag")
                    if hit_tags and not has_fts_snip:
                        r["_tag_snip"] = "Tags: " + ", ".join(_highlight_text(t, low) or t for t in hit_tags[:4])
            if "kw" in cols and kw:
                kw_lines = [k for k in kw.split("\n") if k]
                hit_kws = [k for k in kw_lines if any(t in k.lower() for t in low)]
                if hit_kws:
                    add_reason("keyword")
                    if not has_fts_snip:
                        r["_kw_snip"] = "Keywords: " + ", ".join(_highlight_text(k, low) or k for k in hit_kws[:6])
            if "body" in cols:
                if has_fts_snip:
                    add_reason("content")
                elif body:
                    seg = _highlight_text(body, low, max_window=win)
                    if seg is None and blen > 200000:
                        full = con.execute("SELECT body FROM fts WHERE rowid=?", (fid,)).fetchone()
                        if full and full[0]:
                            seg = _highlight_text(full[0], low, max_window=win)
                    if seg:
                        r["snip"] = seg
                        has_fts_snip = True
                        add_reason("content")
            kw_snip = r.pop("_kw_snip", None)
            tag_snip = r.pop("_tag_snip", None)
            if not has_fts_snip:
                r["snip"] = kw_snip or tag_snip or r.get("snip")
        sim = prev.get("sim")
        if sem_info and fid in sem_info:
            dist, ch_idx = sem_info[fid]
            sim = max(0, min(100, round((1.0 - float(dist)) * 100)))
            text_chunks = emb_mod.doc_chunks(r.get("name") or "", body, kw, cfg) if cfg else []
            if ch_idx >= len(text_chunks) and (not text_chunks or emb_mod.image_input_enabled(cfg)):
                add_reason("visual")
            else:
                add_reason("semantic")
            if not r.get("snip"):
                # Pick an excerpt from the winning chunk (strip repeated filename header line).
                piece = text_chunks[ch_idx] if 0 <= ch_idx < len(text_chunks) else (body or kw)
                if piece and r.get("name") and piece.startswith(r["name"] + "\n"):
                    piece = piece[len(r["name"]) + 1:]
                piece = " ".join((piece or "").split())
                if piece:
                    hl_piece = _highlight_text(piece, low, max_window=win) if low else None
                    r["snip"] = hl_piece or (piece[:220] + ("…" if len(piece) > 220 else ""))
        match_obj = {"reasons": reasons}
        if sim is not None:
            match_obj["sim"] = sim
        r["match"] = match_obj


def stats(con):
    r = {}
    files_n, dirs_n, total_sz = con.execute(
        "SELECT coalesce(sum(is_dir=0),0), coalesce(sum(is_dir=1),0), coalesce(sum(CASE WHEN is_dir=0 THEN size ELSE 0 END),0) "
        "FROM files WHERE trashed IS NULL").fetchone()
    r["files"] = files_n
    r["dirs"] = dirs_n
    r["total_size"] = total_sz
    r["by_status"] = {k: v for k, v in con.execute(
        "SELECT status, count(*) FROM files WHERE trashed IS NULL AND is_dir=0 GROUP BY status")}
    r["by_plugin"] = {(k or "-"): v for k, v in con.execute(
        "SELECT plugin, count(*) FROM files WHERE trashed IS NULL AND is_dir=0 GROUP BY plugin ORDER BY 2 DESC")}
    r["manual"] = r["by_status"].get("manual", 0)
    for k in ("last_scan_start", "last_scan_end", "last_scan_summary", "scan_state"):
        r[k] = get_meta(con, k)
    return r
