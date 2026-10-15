"""Tags: the logical structure of the library (physical folders are only file types).

A tag is a '/'-separated path; the first segment is a *dimension* (人物, 主题, 来源...).
Any depth is allowed and new dimensions need no code or schema change. A file may carry
any number of tags; tagging "人物/永雏塔菲" makes the file visible under "人物" too.

file_tags.source records why a tag is there:
  manual  - set by a user (web/CLI/API)        import - set when the library imported it
  llm     - accepted LLM suggestion            rule:N - maintained by rule N (recomputed)
Rules are saved searches: after every scan the matching files get the rule's tags and
files that stopped matching lose them, so classification stays in sync without upkeep.
"""
import datetime, json, os, re, time

from . import db, llm, util

NON_RULE_SOURCES = ("manual", "import", "llm")
RULE_FILTER_KEYS = ("ext", "not_ext", "under", "exclude", "tag", "not_tag", "plugin", "status",
                    "min_size", "max_size", "after", "before", "regex", "field", "tagged", "has_content", "category")
_PH = re.compile(r"\{(\w+)\}")


# ---------------------------------------------------------------- tag tree
def ensure(con, name, pinned=False, _cache=None):
    """Id of tag `name`, creating it and any missing ancestors."""
    name = db.norm_tag(name)
    key = name.lower()
    if _cache is not None and key in _cache:
        return _cache[key]
    r = con.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()
    if r:
        tid = r[0]
        if pinned:
            con.execute("UPDATE tags SET pinned=1 WHERE id=?", (tid,))
    else:
        parent = name.rsplit("/", 1)[0] if "/" in name else None
        pid = ensure(con, parent, _cache=_cache) if parent else None
        tid = con.execute("INSERT INTO tags(name,parent_id,pinned,created) VALUES(?,?,?,?) RETURNING id",
                          (name, pid, int(pinned), time.time())).fetchone()[0]
    if _cache is not None:
        _cache[key] = tid
    return tid


def _existing_files(con, fids):
    fids = [int(f) for f in fids]
    out = set()
    for i in range(0, len(fids), 500):
        out |= {r[0] for r in con.execute(f"SELECT id FROM files WHERE trashed IS NULL AND id IN ({db._ids(fids[i:i + 500])})")}
    return [f for f in fids if f in out]


def add(con, fids, names, source="manual"):
    """Tag files. Returns number of new (file, tag, source) links."""
    if source not in NON_RULE_SOURCES:
        raise ValueError("source must be manual/import/llm")
    fids = _existing_files(con, fids)
    cache = {}
    tids = [ensure(con, n, _cache=cache) for n in names]
    now = time.time()
    before = con.total_changes
    con.executemany("INSERT OR IGNORE INTO file_tags(file_id,tag_id,source,created) VALUES(?,?,?,?)",
                    [(f, t, source, now) for f in fids for t in tids])
    return con.total_changes - before


def remove(con, fids, names, sources=NON_RULE_SOURCES):
    """Untag files (exact tags, not descendants). Rule-maintained links are kept: change
    or disable the rule instead. Returns {"removed": n, "kept_by_rules": n}."""
    idx = db.tag_index(con)
    tids = [t for t in (idx.id(n) for n in names) if t is not None]
    fids = [int(f) for f in fids]
    if not tids or not fids:
        return {"removed": 0, "kept_by_rules": 0}
    srcs = ",".join("?" * len(sources))
    where = f"file_id IN ({db._ids(fids)}) AND tag_id IN ({db._ids(tids)})"
    n = con.execute(f"DELETE FROM file_tags WHERE {where} AND source IN ({srcs})", list(sources)).rowcount
    kept = con.execute(f"SELECT count(*) FROM file_tags WHERE {where} AND source LIKE 'rule:%'").fetchone()[0]
    prune(con)
    return {"removed": n, "kept_by_rules": kept}


def of_file(con, fid):
    """[{tag, sources, rules:[{id,name}]}] for one file."""
    rows = db.file_tags(con, [int(fid)]).get(int(fid), [])
    names = {r[0]: r[1] for r in con.execute("SELECT id, name FROM rules")}
    for r in rows:
        r["rules"] = [{"id": int(s[5:]), "name": names.get(int(s[5:]), "?")}
                      for s in r["sources"] if s.startswith("rule:")]
    return rows


def prune(con):
    """Drop unpinned tags that have no files and no children (bottom-up)."""
    total = 0
    while True:
        n = con.execute("DELETE FROM tags WHERE pinned=0 AND NOT EXISTS(SELECT 1 FROM file_tags ft "
                        "WHERE ft.tag_id=tags.id) AND NOT EXISTS(SELECT 1 FROM tags c WHERE c.parent_id=tags.id)"
                        ).rowcount
        total += n
        if not n:
            return total


def _row(r):
    return {k: r[k] for k in ("id", "name", "color", "icon", "description", "pinned")} | {
        "label": r["name"].rsplit("/", 1)[-1]}


def tree(con, parent=None, query="", **flt):
    """One level of the virtual folder tree, counted against the current search.
    -> {tag, path (breadcrumbs), children:[{..., count, size, has_children}], total, direct, untagged}
    count = distinct matching files carrying the child tag or any descendant."""
    idx = db.tag_index(con)
    pid = None
    if parent:
        pid = idx.id(parent)
        if pid is None:
            raise KeyError(f"标签不存在: {parent}")
    kids = idx.children.get(pid, [])
    owner = {d: k for k in kids for d in idx.subtree(k)}
    counts = {}
    b = db._build(con, query, **flt)
    w = " AND ".join(b["where"])
    if owner:
        values = ",".join(f"({d},{k})" for d, k in owner.items())
        sql = (f"WITH o(d,c) AS (VALUES {values}) SELECT c, count(*), coalesce(sum(sz),0) FROM ("
               f"SELECT DISTINCT o.c AS c, f.id AS id, f.size AS sz {b['frm']} "
               f"JOIN file_tags ft ON ft.file_id=f.id JOIN o ON o.d=ft.tag_id {'WHERE ' + w if w else ''}) GROUP BY c")
        counts = {r[0]: (r[1], r[2]) for r in con.execute(sql, b["args"])}
    meta = {r["id"]: r for r in con.execute(f"SELECT * FROM tags WHERE id IN ({db._ids(kids + ([pid] if pid else []))})")}
    children = [{**_row(meta[k]), "count": counts.get(k, (0, 0))[0], "size": counts.get(k, (0, 0))[1],
                 "has_children": bool(idx.children.get(k))} for k in kids]
    children.sort(key=lambda c: (-c["count"], c["name"].lower()))

    def count(**extra):
        bb = db._build(con, query, **{**flt, **extra})
        ww = " AND ".join(bb["where"])
        return con.execute(f"SELECT count(*) {bb['frm']} {'WHERE ' + ww if ww else ''}", bb["args"]).fetchone()[0]

    out = {"tag": _row(meta[pid]) if pid else None, "children": children,
           "path": _crumbs(parent) if parent else []}
    if pid:
        tags_f = list(flt.get("tags") or []) + [idx.by_id[pid][0]]
        out["total"] = count(tags=tags_f)
        bb = db._build(con, query, **flt)
        ww = " AND ".join(bb["where"] + [f"EXISTS(SELECT 1 FROM file_tags ft WHERE ft.file_id=f.id AND ft.tag_id={pid})"])
        out["direct"] = con.execute(f"SELECT count(*) {bb['frm']} WHERE {ww}", bb["args"]).fetchone()[0]
    else:
        out["total"] = count()
        out["untagged"] = count(tagged=False)
    return out


def _crumbs(name):
    parts = db.norm_tag(name).split("/")
    return [{"name": "/".join(parts[:i + 1]), "label": p} for i, p in enumerate(parts)]


def listing(con, prefix="", limit=200):
    """Flat list for autocomplete: [{name, count, pinned}] (count = direct links)."""
    like = db._esc(prefix)[1:] if prefix else "%"
    rows = con.execute("SELECT t.name, t.pinned, (SELECT count(DISTINCT file_id) FROM file_tags ft JOIN files f ON f.id=ft.file_id WHERE f.trashed IS NULL AND ft.tag_id=t.id) n "
                       "FROM tags t WHERE t.name LIKE ? ESCAPE '\\' OR t.name LIKE ? ESCAPE '\\' "
                       "ORDER BY n DESC, t.name LIMIT ?", (like, "%/" + like, int(limit))).fetchall()
    return [{"name": r[0], "pinned": bool(r[1]), "count": r[2]} for r in rows]


def set_meta(con, name, **kw):
    """color/icon/description/pinned. Setting any metadata pins the tag (keeps it when empty)."""
    tid = ensure(con, name, pinned=True)
    allowed = {k: kw[k] for k in ("color", "icon", "description", "pinned") if k in kw}
    if "color" in allowed and allowed["color"] and not re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(allowed["color"])):
        raise ValueError("color 须为 #RRGGBB")
    for k, v in allowed.items():
        con.execute(f"UPDATE tags SET {k}=? WHERE id=?", (int(bool(v)) if k == "pinned" else (v or None), tid))
    if not allowed.get("pinned", True):
        prune(con)
    return tid


def _replace_prefix(s, old, new):
    if s.lower() == old.lower():
        return new
    if s.lower().startswith(old.lower() + "/"):
        return new + s[len(old):]
    return s


def rename(con, old, new):
    """Rename/move a tag subtree ('人物/塔菲' -> '人物/永雏塔菲', or '收藏' -> '状态/收藏').
    Merges into the target if it already exists. Rules referencing the tag are updated."""
    old, new = db.norm_tag(old), db.norm_tag(new)
    idx = db.tag_index(con)
    oid = idx.id(old)
    if oid is None:
        raise KeyError(f"标签不存在: {old}")
    old = idx.by_id[oid][0]
    if new.lower().startswith(old.lower() + "/"):
        raise ValueError("不能移动到自己的子标签下")
    _rename(con, oid, old, new)
    for r in con.execute("SELECT id, tags, filters FROM rules").fetchall():
        tg = [_replace_prefix(t, old, new) for t in json.loads(r[1])]
        fl = json.loads(r[2])
        for k in ("tag", "not_tag"):
            if k in fl:
                fl[k] = [_replace_prefix(t, old, new) for t in util.as_list(fl[k])]
        con.execute("UPDATE rules SET tags=?, filters=? WHERE id=?",
                    (json.dumps(tg, ensure_ascii=False), json.dumps(fl, ensure_ascii=False), r[0]))
    for r in con.execute("SELECT file_id, tag FROM tag_suggestions").fetchall():
        nt = _replace_prefix(r[1], old, new)
        if nt != r[1]:
            con.execute("UPDATE OR IGNORE tag_suggestions SET tag=? WHERE file_id=? AND tag=?", (nt, r[0], r[1]))
    prune(con)
    return ensure(con, new)


def _rename(con, oid, old, new):
    target = con.execute("SELECT id FROM tags WHERE name=?", (new,)).fetchone()
    if target is None or target[0] == oid:
        parent = new.rsplit("/", 1)[0] if "/" in new else None
        pid = ensure(con, parent) if parent else None
        con.execute("UPDATE tags SET name=?, parent_id=? WHERE id=?", (new, pid, oid))
        sub = db.tag_index(con).subtree(oid)[1:]
        for tid in sub:
            con.execute("UPDATE tags SET name=? || substr(name, ?) WHERE id=?", (new, len(old) + 1, tid))
        return
    tid = target[0]
    for (cid, cname) in con.execute("SELECT id, name FROM tags WHERE parent_id=?", (oid,)).fetchall():
        _rename(con, cid, cname, new + cname[len(old):])
    con.execute("UPDATE OR IGNORE file_tags SET tag_id=? WHERE tag_id=?", (tid, oid))
    con.execute("DELETE FROM file_tags WHERE tag_id=?", (oid,))
    con.execute("UPDATE tags SET pinned=max(pinned,(SELECT pinned FROM tags WHERE id=?)), "
                "color=coalesce(color,(SELECT color FROM tags WHERE id=?)), icon=coalesce(icon,(SELECT icon FROM tags WHERE id=?)), "
                "description=coalesce(description,(SELECT description FROM tags WHERE id=?)) WHERE id=?",
                (oid, oid, oid, oid, tid))
    con.execute("DELETE FROM tags WHERE id=?", (oid,))


def delete(con, name):
    """Delete a tag and its subtree from every file; rules stop producing it."""
    idx = db.tag_index(con)
    tid = idx.id(name)
    if tid is None:
        raise KeyError(f"标签不存在: {name}")
    full = idx.by_id[tid][0]
    ids = idx.subtree(tid)
    n = con.execute(f"SELECT count(DISTINCT file_id) FROM file_tags WHERE tag_id IN ({db._ids(ids)})").fetchone()[0]
    con.execute(f"DELETE FROM file_tags WHERE tag_id IN ({db._ids(ids)})")
    con.execute(f"DELETE FROM tags WHERE id IN ({db._ids(ids)})")
    for r in con.execute("SELECT id, tags FROM rules").fetchall():
        tg = json.loads(r[1])
        keep = [t for t in tg if _replace_prefix(t, full, "\0") == t]
        if keep != tg:
            con.execute("UPDATE rules SET tags=?, enabled=CASE WHEN ?='[]' THEN 0 ELSE enabled END WHERE id=?",
                        (json.dumps(keep, ensure_ascii=False), json.dumps(keep), r[0]))
    prune(con)
    return {"files": n, "tags": len(ids)}


def bulk(con, query="", filters=None, add_tags=(), remove_tags=(), cap=20000):
    """Apply manual tag changes to every file matching a search (web "tag all results")."""
    flt = util.search_filters(filters or {})
    ids = [r[0] for r in db.match_rows(con, query, "f.id", limit=cap + 1, **flt)]
    if len(ids) > cap:
        raise ValueError(f"匹配超过 {cap} 个文件，请缩小范围")
    added = add(con, ids, add_tags) if add_tags else 0
    rem = remove(con, ids, remove_tags) if remove_tags else {"removed": 0, "kept_by_rules": 0}
    return {"files": len(ids), "added": added, **rem}


# ---------------------------------------------------------------- rules
PLACEHOLDERS = ("name", "stem", "ext", "parent", "dir", "year", "month")
PLACEHOLDER_HELP = ("{1}..{9} = base 下第 N 层文件夹名，{dir} = base 下的整段相对目录，{parent} = 所在文件夹名，"
                    "{name} {stem} {ext} = 文件名/去后缀名/后缀，{year} {month} = 修改时间")


def _rule_dict(r):
    return {"id": r["id"], "name": r["name"], "query": r["query"], "filters": json.loads(r["filters"]),
            "tags": json.loads(r["tags"]), "enabled": bool(r["enabled"]), "ord": r["ord"],
            "last_run": r["last_run"], "last_count": r["last_count"],
            "links": None}


def rules_list(con):
    out = [_rule_dict(r) for r in con.execute("SELECT * FROM rules ORDER BY ord, id")]
    links = dict(con.execute("SELECT source, count(*) FROM file_tags WHERE source LIKE 'rule:%' GROUP BY source").fetchall())
    for r in out:
        r["links"] = links.get(f"rule:{r['id']}", 0)
    return out


def _clean_rule(con, data):
    name = str(data.get("name") or "").strip()[:120]
    if not name:
        raise ValueError("规则名不能为空")
    raw_f = data.get("filters") or {}
    if not isinstance(raw_f, dict):
        raise ValueError("filters 必须是对象")
    unknown = set(raw_f) - set(RULE_FILTER_KEYS)
    if unknown:
        raise ValueError(f"未知筛选项: {', '.join(sorted(unknown))}")
    filters = {k: v for k, v in raw_f.items() if v not in (None, "", [], False)}
    if "under" in filters:  # store absolute paths so the rule doesn't depend on cwd
        filters["under"] = [os.path.abspath(os.path.expanduser(u)) for u in util.as_list(filters["under"])]
    tg = []
    for t in util.as_list(data.get("tags")):
        t = str(t).strip()
        if not t:
            continue
        for ph in _PH.findall(t):
            if ph not in PLACEHOLDERS and not (ph.isdigit() and 1 <= int(ph) <= 9):
                raise ValueError(f"未知占位符 {{{ph}}}（{PLACEHOLDER_HELP}）")
        tg.append(db.norm_tag(t))
    if not tg:
        raise ValueError("规则至少要有一个标签")
    query = str(data.get("query") or "").strip()
    flt = util.search_filters(filters)  # validates sizes/times
    narrowing = ("ext", "under", "tag", "not_tag", "plugin", "regex", "min_size", "max_size", "after", "before",
                 "status", "exclude", "tagged", "has_content", "not_ext", "category")
    if not query and not any(k in filters for k in narrowing):
        raise ValueError("规则需要搜索词或至少一个筛选条件（否则会匹配所有文件）")
    if any(ph.isdigit() or ph == "dir" for t in tg for ph in _PH.findall(t)) and not filters.get("under"):
        raise ValueError("{1}..{9} / {dir} 相对于 under 的第一个目录，需要设置 under")
    db.match_rows(con, query, "f.id", limit=1, **flt)  # syntax check
    return {"name": name, "query": query, "filters": filters, "tags": tg,
            "enabled": bool(data.get("enabled", True))}


def save_rule(con, data):
    """Create (no id) or update a rule; returns its id. Caller runs run_rules([id])."""
    r = _clean_rule(con, data)
    fj, tj = json.dumps(r["filters"], ensure_ascii=False), json.dumps(r["tags"], ensure_ascii=False)
    if data.get("id"):
        n = con.execute("UPDATE rules SET name=?, query=?, filters=?, tags=?, enabled=? WHERE id=?",
                        (r["name"], r["query"], fj, tj, int(r["enabled"]), int(data["id"]))).rowcount
        if not n:
            raise KeyError("规则不存在")
        return int(data["id"])
    ord_ = data.get("ord")
    if ord_ is None:
        ord_ = (con.execute("SELECT max(ord) FROM rules").fetchone()[0] or 0) + 10
    return con.execute("INSERT INTO rules(name,query,filters,tags,enabled,ord,created) VALUES(?,?,?,?,?,?,?) RETURNING id",
                       (r["name"], r["query"], fj, tj, int(r["enabled"]), int(ord_), time.time())).fetchone()[0]


def delete_rule(con, rid):
    con.execute("DELETE FROM rules WHERE id=?", (int(rid),))
    n = con.execute("DELETE FROM file_tags WHERE source=?", (f"rule:{int(rid)}",)).rowcount
    prune(con)
    return n


def render(tpl, row, base):
    """Fill placeholders for one file (row needs dir, name, ext, mtime); None if one can't
    be filled (that tag is skipped). Shared by rules and library import specs."""
    if not _PH.search(tpl):
        return db.norm_tag(tpl)

    def val(m):
        k = m.group(1)
        if k.isdigit() or k == "dir":
            if not base:
                raise LookupError
            rel = os.path.relpath(row["dir"], base)
            parts = [] if rel == "." else rel.split(os.sep)
            if rel.startswith(".."):
                raise LookupError
            if k == "dir":
                if not parts:
                    raise LookupError
                return "/".join(parts)
            if int(k) > len(parts):
                raise LookupError
            return parts[int(k) - 1]
        if k == "name": return row["name"]
        if k == "stem": return os.path.splitext(row["name"])[0] or row["name"]
        if k == "ext":
            if not row["ext"]: raise LookupError
            return row["ext"].lstrip(".")
        if k == "parent": return os.path.basename(row["dir"]) or None
        t = datetime.datetime.fromtimestamp(row["mtime"])
        return f"{t.year}" if k == "year" else f"{t.month:02d}"
    try:
        out = _PH.sub(lambda m: val(m) or "", tpl)
        return db.norm_tag(out)
    except (LookupError, ValueError):
        return None


def _rule_targets(con, r, cache, limit=None):
    """Matching rows and the (file_id, tag_id or name) pairs a rule wants."""
    raw_f = r["filters"] if isinstance(r["filters"], dict) else json.loads(r["filters"])
    tpls = r["tags"] if isinstance(r["tags"], list) else json.loads(r["tags"])
    flt = util.search_filters(raw_f)
    unders = [os.path.abspath(os.path.expanduser(u)) for u in util.as_list(raw_f.get("under"))]
    base = unders[0] if unders else None
    rows = db.match_rows(con, r["query"], "f.id, f.path, f.dir, f.name, f.ext, f.mtime", limit=limit, **flt)
    want = []
    for row in rows:
        for tpl in tpls:
            name = render(tpl, row, base)
            if name:
                want.append((row, name if cache is None else ensure(con, name, _cache=cache)))
    return rows, want


def preview_rule(con, data, sample=20):
    """Validate a rule without saving: match count + sample files with rendered tags."""
    r = _clean_rule(con, data)
    rows, _ = _rule_targets(con, r, None, limit=None)
    _, want = _rule_targets(con, r, None, limit=sample)
    per = {}
    for row, name in want:
        per.setdefault(row["id"], {"id": row["id"], "path": row["path"], "tags": []})["tags"].append(name)
    return {"count": len(rows), "sample": list(per.values())}


def run_rules(con, ids=None):
    """Recompute rule-maintained tags. ids=None runs every enabled rule. Commits per rule."""
    rules = con.execute("SELECT * FROM rules ORDER BY ord, id").fetchall()
    live = {f"rule:{r['id']}" for r in rules if r["enabled"]}
    for (s,) in con.execute("SELECT DISTINCT source FROM file_tags WHERE source LIKE 'rule:%'").fetchall():
        if s not in live:  # deleted/disabled rule: its tags go away
            con.execute("DELETE FROM file_tags WHERE source=? AND file_id IN (SELECT id FROM files WHERE trashed IS NULL)", (s,))
    con.commit()
    out, cache = [], {}
    for r in rules:
        if not r["enabled"] or (ids and r["id"] not in ids):
            continue
        t0 = time.time()
        try:
            rows, want = _rule_targets(con, r, cache)
            want = {(row["id"], tid) for row, tid in want}
            src = f"rule:{r['id']}"
            have = {tuple(x) for x in con.execute("SELECT file_id, tag_id FROM file_tags JOIN files f ON f.id=file_id WHERE f.trashed IS NULL AND source=?", (src,))}
            now = time.time()
            con.executemany("INSERT OR IGNORE INTO file_tags(file_id,tag_id,source,created) VALUES(?,?,?,?)",
                            [(f, t, src, now) for f, t in want - have])
            con.executemany("DELETE FROM file_tags WHERE file_id=? AND tag_id=? AND source=?",
                            [(f, t, src) for f, t in have - want])
            con.execute("UPDATE rules SET last_run=?, last_count=? WHERE id=?", (now, len(rows), r["id"]))
            con.commit()
            out.append({"id": r["id"], "name": r["name"], "matched": len(rows), "added": len(want - have),
                        "removed": len(have - want), "seconds": round(time.time() - t0, 2)})
        except Exception as e:
            con.rollback()
            out.append({"id": r["id"], "name": r["name"], "error": f"{type(e).__name__}: {e}"})
    prune(con)
    con.commit()
    return out


# ---------------------------------------------------------------- LLM suggestions
SUGGEST_PROMPT = """你在为个人文件库打标签。标签是用 / 分隔的层级路径，第一段是维度，例如：
人物/<人名或角色>  主题/<话题>/<子话题>  来源/<平台或渠道>  项目/<项目名>  类型/<内容语义类型>  机构/<单位>  时间/<事件或时期>  状态/<处理状态>
规则：
- 优先复用已有标签（见下），确有必要时才新建；可以新建维度，但要克制。
- 不要重复文件格式、扩展名、所在大类文件夹或年份月份这类可从元数据得到的信息。
- 只给出有把握的标签，最多 {max_tags} 个；没有合适的就输出 []。
- 只输出一个 JSON 字符串数组，不要解释。

已有标签（按使用次数）：
{vocab}

文件：{path}
大小：{size}  修改时间：{mtime}{origin}
已有的标签：{have}
索引内容（可能是摘要、描述或全文节选）：
{body}"""


def _vocab(con, n=150):
    rows = con.execute("SELECT t.name, count(DISTINCT ft.file_id) c FROM tags t LEFT JOIN file_tags ft ON ft.tag_id=t.id AND ft.file_id IN (SELECT id FROM files WHERE trashed IS NULL) "
                       "GROUP BY t.id ORDER BY c DESC, t.name LIMIT ?", (n,)).fetchall()
    return ", ".join(r[0] for r in rows) or "（暂无）"


def _parse_tags(text):
    s = (text or "").strip()
    i, j = s.find("["), s.rfind("]")
    items = None
    if i >= 0 and j > i:
        try:
            items = json.loads(s[i:j + 1])
        except ValueError:
            items = None
    if not isinstance(items, list):
        items = re.split(r"[,\n，、]", s.strip("[]"))
    out = []
    for x in items:
        if not isinstance(x, str):
            continue
        x = x.strip().strip("\"'`#").strip()
        try:
            n = db.norm_tag(x)
        except ValueError:
            continue
        if n.lower() not in (o.lower() for o in out):
            out.append(n)
    return out


def suggest(cfg, fids, log=None, cancel=None):
    """Ask the configured LLM (cfg.suggest -> provider) for tags; store as pending.
    Slow (one call per file); no transaction is held during calls. Returns stats."""
    scfg = cfg.get("suggest") or {}
    settings = llm.resolve(cfg, {k: scfg.get(k) for k in ("provider", "model", "extra_body", "temperature")})
    msg = llm.check(settings)
    if msg:
        raise RuntimeError(msg)
    max_tags = int(scfg.get("max_tags") or 6)
    con = db.connect(cfg["db_path"])
    stats = {"files": 0, "suggested": 0, "errors": 0}
    try:
        vocab = _vocab(con)
        for fid in fids:
            if cancel is not None and cancel.is_set():
                break
            r = con.execute("SELECT f.id, f.path, f.size, f.mtime, f.origin, fts.body FROM files f "
                            "LEFT JOIN fts ON fts.rowid=f.id WHERE f.trashed IS NULL AND f.id=? AND f.is_dir=0", (int(fid),)).fetchone()
            if not r:
                continue
            have = [t["tag"] for t in db.file_tags(con, [r["id"]]).get(r["id"], [])]
            prompt = SUGGEST_PROMPT.format(
                max_tags=max_tags, vocab=vocab, path=r["path"], size=util.human(r["size"]),
                mtime=datetime.datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d"),
                origin=f"\n原始位置：{r['origin']}" if r["origin"] and r["origin"] != r["path"] else "",
                have=", ".join(have) or "无", body=(r["body"] or "（无）")[:int(scfg.get("body_chars") or 3000)])
            try:
                text = llm.chat(settings, prompt, max_tokens=int(scfg.get("max_output_tokens") or 400))
            except Exception as e:
                stats["errors"] += 1
                if log: log(f"[suggest] {r['path']} ERROR {e}")
                continue
            low = {h.lower() for h in have}
            names = [n for n in _parse_tags(text) if n.lower() not in low][:max_tags]
            now = time.time()
            before = con.total_changes
            con.executemany("INSERT OR IGNORE INTO tag_suggestions(file_id,tag,state,created) VALUES(?,?,'pending',?)",
                            [(r["id"], n, now) for n in names])
            con.commit()
            stats["files"] += 1
            stats["suggested"] += con.total_changes - before
            if log: log(f"[suggest] {r['path']} -> {', '.join(names) or '(无)'}")
    finally:
        con.close()
    return stats


def pending(con, limit=50, offset=0):
    """Files with pending suggestions: {total, files:[{id, path, name, tags:[{tag, exists}]}]}."""
    total = con.execute("SELECT count(DISTINCT file_id) FROM tag_suggestions JOIN files f ON f.id=file_id WHERE f.trashed IS NULL AND state='pending'").fetchone()[0]
    fids = [r[0] for r in con.execute("SELECT DISTINCT file_id FROM tag_suggestions JOIN files f ON f.id=file_id WHERE f.trashed IS NULL AND state='pending' "
                                      "ORDER BY file_id DESC LIMIT ? OFFSET ?", (int(limit), int(offset)))]
    idx = db.tag_index(con)
    files = []
    for fid in fids:
        f = con.execute("SELECT id, path, name, ext, size, mtime FROM files WHERE id=?", (fid,)).fetchone()
        if not f:
            continue
        tg = [{"tag": t[0], "exists": idx.id(t[0]) is not None} for t in con.execute(
            "SELECT tag FROM tag_suggestions WHERE file_id=? AND state='pending' ORDER BY tag", (fid,))]
        files.append({**dict(f), "tags": tg, "current": [t["tag"] for t in db.file_tags(con, [fid]).get(fid, [])]})
    return {"total": total, "files": files}


def resolve_suggestions(con, accept, file_id=None, tags=None):
    """Accept (tag with source=llm) or reject pending suggestions. file_id=None + tags =
    apply to that tag on every file. Returns number resolved."""
    where, args = ["state='pending'", "file_id IN (SELECT id FROM files WHERE trashed IS NULL)"], []
    if file_id is not None:
        where.append("file_id=?"); args.append(int(file_id))
    if tags:
        names = [db.norm_tag(t) for t in tags]
        where.append(f"tag IN ({','.join('?' * len(names))})"); args += names
    if file_id is None and not tags:
        raise ValueError("需要 file_id 或 tags")
    rows = con.execute(f"SELECT file_id, tag FROM tag_suggestions WHERE {' AND '.join(where)}", args).fetchall()
    if accept:
        by_tag = {}
        for fid, t in rows:
            by_tag.setdefault(t, []).append(fid)
        for t, fids in by_tag.items():
            add(con, fids, [t], "llm")
    con.executemany("UPDATE tag_suggestions SET state=? WHERE file_id=? AND tag=?",
                    [("accepted" if accept else "rejected", fid, t) for fid, t in rows])
    return len(rows)


def suggest_candidates(con, limit=50, untagged_only=True):
    """File ids worth sending to the LLM: has content, no pending suggestions."""
    cond = "AND NOT EXISTS(SELECT 1 FROM file_tags ft WHERE ft.file_id=f.id)" if untagged_only else ""
    return [r[0] for r in con.execute(
        f"SELECT f.id FROM files f WHERE f.trashed IS NULL AND f.is_dir=0 AND f.status IN ('done','manual') {cond} "
        "AND NOT EXISTS(SELECT 1 FROM tag_suggestions s WHERE s.file_id=f.id) ORDER BY f.mtime DESC LIMIT ?",
        (int(limit),))]


# ---------------------------------------------------------------- export / import / backup
def export(con):
    """Everything that can't be recomputed: tag metadata, non-rule links (by path+origin), rules."""
    meta = [dict(r) for r in con.execute("SELECT name, color, icon, description, pinned FROM tags "
                                         "WHERE pinned=1 OR color IS NOT NULL OR icon IS NOT NULL OR description IS NOT NULL")]
    files = {}
    for r in con.execute("SELECT f.path, f.origin, t.name, ft.source FROM file_tags ft JOIN files f ON f.id=ft.file_id "
                         "JOIN tags t ON t.id=ft.tag_id WHERE ft.source NOT LIKE 'rule:%' ORDER BY f.path"):
        files.setdefault(r[0], {"path": r[0], "origin": r[1], "tags": []})["tags"].append([r[2], r[3]])
    rules = [{k: v for k, v in r.items() if k in ("name", "query", "filters", "tags", "enabled", "ord")}
             for r in rules_list(con)]
    return {"format": "filedex-tags", "version": 1, "exported": time.time(),
            "tags": meta, "files": list(files.values()), "rules": rules}


def import_(con, data, with_rules=True):
    """Merge an export. Files are matched by current path, then by origin."""
    if data.get("format") != "filedex-tags":
        raise ValueError("不是 filedex 标签导出文件")
    for t in data.get("tags", []):
        set_meta(con, t["name"], **{k: t.get(k) for k in ("color", "icon", "description", "pinned")})
    linked = missing = 0
    for e in data.get("files", []):
        r = con.execute("SELECT id FROM files WHERE path=?", (e["path"],)).fetchone()
        if not r and e.get("origin"):
            r = con.execute("SELECT id FROM files WHERE origin=? OR path=?", (e["origin"], e["origin"])).fetchone()
        if not r:
            missing += 1; continue
        for name, src in e["tags"]:
            linked += add(con, [r[0]], [name], src if src in NON_RULE_SOURCES else "manual")
    rules_n = 0
    if with_rules:
        existing = {r["name"]: r["id"] for r in rules_list(con)}
        for r in data.get("rules", []):
            save_rule(con, {**r, "id": existing.get(r["name"])}); rules_n += 1
    return {"linked": linked, "missing_files": missing, "rules": rules_n}


def backup(cfg, con, max_age=86400):
    """Write <db dir>/tags-backup.json at most once per max_age seconds (cheap insurance)."""
    path = os.path.join(os.path.dirname(cfg["db_path"]), "tags-backup.json")
    try:
        if time.time() - os.path.getmtime(path) < max_age:
            return None
    except FileNotFoundError:
        pass
    data = export(con)
    if not data["files"] and not data["rules"] and not data["tags"]:
        return None
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)
    return path
