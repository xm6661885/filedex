"""Tags, virtual folders, rules, LLM suggestions."""
from .. import db, tags, util
from .server import S, ro, route, rw


def _ids(req):
    ids = req.b("ids")
    if ids is None and req.b("id") is not None:
        ids = [req.b("id")]
    ids = [int(i) for i in util.as_list(ids)]
    if not ids:
        raise ValueError("需要 ids")
    if len(ids) > 20000:
        raise ValueError("一次最多 20000 个文件")
    return ids


def _names(v):
    return [db.norm_tag(t) for t in util.as_list(v) if str(t).strip()]


@route("GET", "/api/tags/tree")
def tree(req):
    """One level of the virtual folder tree: ?parent=人物 (empty = dimensions), counted
    within the current search (?q= and the usual filters, incl. tag=)."""
    con = ro()
    try:
        return tags.tree(con, req.q("parent"), req.q("q", ""), **util.search_filters(req.query))
    finally:
        con.close()


@route("GET", "/api/tags")
def listing(req):
    con = ro()
    try:
        return tags.listing(con, req.q("prefix", ""), req.qint("limit", 200, 1, 5000))
    finally:
        con.close()


@route("GET", "/api/tags/file")
def of_file(req):
    con = ro()
    try:
        return tags.of_file(con, int(req.q("id")))
    finally:
        con.close()


@route("POST", "/api/tags/add")
def add(req):
    """{ids:[..] | id, tags:[..]} -> manual tags."""
    con = rw()
    try:
        n = tags.add(con, _ids(req), _names(req.b("tags")))
        con.commit()
        return {"ok": True, "added": n}
    finally:
        con.close()


@route("POST", "/api/tags/remove")
def remove(req):
    con = rw()
    try:
        r = tags.remove(con, _ids(req), _names(req.b("tags")))
        con.commit()
        return {"ok": True, **r}
    finally:
        con.close()


@route("POST", "/api/tags/set")
def set_(req):
    """Make a file's manual tags exactly `tags` (rule/import/llm tags untouched unless listed in remove)."""
    fid = int(req.b("id"))
    want = _names(req.b("tags"))
    con = rw()
    try:
        cur = [t["tag"] for t in tags.of_file(con, fid) if "manual" in t["sources"]]
        low = {w.lower() for w in want}
        tags.remove(con, [fid], [c for c in cur if c.lower() not in low], sources=("manual",))
        tags.add(con, [fid], want)
        con.commit()
        return {"ok": True, "tags": tags.of_file(con, fid)}
    finally:
        con.close()


@route("POST", "/api/tags/bulk")
def bulk(req):
    """Tag every file matching a search: {q, filters:{...}, add:[..], remove:[..]}."""
    con = rw()
    try:
        r = tags.bulk(con, req.b("q", ""), req.b("filters") or {}, _names(req.b("add")), _names(req.b("remove")))
        con.commit()
        S.say(f"[tags] bulk {r}")
        return {"ok": True, **r}
    finally:
        con.close()


@route("POST", "/api/tags/rename")
def rename(req):
    con = rw()
    try:
        tags.rename(con, req.b("from"), req.b("to"))
        con.commit()
        return {"ok": True}
    finally:
        con.close()


@route("POST", "/api/tags/delete")
def delete(req):
    con = rw()
    try:
        r = tags.delete(con, req.b("name"))
        con.commit()
        S.say(f"[tags] deleted {req.b('name')} {r}")
        return {"ok": True, **r}
    finally:
        con.close()


@route("POST", "/api/tags/meta")
def meta(req):
    """{name, color?, icon?, description?, pinned?} — also creates an (empty) pinned tag."""
    con = rw()
    try:
        tags.set_meta(con, req.b("name"), **{k: req.b(k) for k in ("color", "icon", "description", "pinned")
                                            if k in req.body()})
        con.commit()
        return {"ok": True}
    finally:
        con.close()


@route("GET", "/api/tags/export")
def export(req):
    con = ro()
    try:
        return tags.export(con)
    finally:
        con.close()


@route("POST", "/api/tags/import")
def import_(req):
    con = rw()
    try:
        r = tags.import_(con, req.body(), with_rules=req.q("rules", "1") != "0")
        con.commit()
        return {"ok": True, **r}
    finally:
        con.close()


# ---------------------------------------------------------------- rules
@route("GET", "/api/rules")
def rules(req):
    con = ro()
    try:
        return {"rules": tags.rules_list(con), "placeholders": tags.PLACEHOLDER_HELP,
                "filters": list(tags.RULE_FILTER_KEYS)}
    finally:
        con.close()


@route("POST", "/api/rules/preview")
def rule_preview(req):
    con = ro()
    try:
        return tags.preview_rule(con, req.body())
    finally:
        con.close()


@route("POST", "/api/rules/save")
def rule_save(req):
    """Create or update ({id}) a rule, then run it."""
    con = rw()
    try:
        rid = tags.save_rule(con, req.body())
        con.commit()
        res = tags.run_rules(con, [rid])
        return {"ok": True, "id": rid, "run": res}
    finally:
        con.close()


@route("POST", "/api/rules/delete")
def rule_delete(req):
    con = rw()
    try:
        n = tags.delete_rule(con, req.b("id"))
        con.commit()
        return {"ok": True, "removed_links": n}
    finally:
        con.close()


@route("POST", "/api/rules/order")
def rule_order(req):
    """{ids:[...]} in the desired run order."""
    con = rw()
    try:
        for i, rid in enumerate(req.b("ids") or []):
            con.execute("UPDATE rules SET ord=? WHERE id=?", ((i + 1) * 10, int(rid)))
        con.commit()
        return {"ok": True}
    finally:
        con.close()


@route("POST", "/api/rules/run")
def rule_run(req):
    con = rw()
    try:
        ids = [int(i) for i in util.as_list(req.b("ids"))] or None
        return {"ok": True, "run": tags.run_rules(con, ids)}
    finally:
        con.close()


# ---------------------------------------------------------------- suggestions
@route("GET", "/api/suggest")
def suggestions(req):
    con = ro()
    try:
        return tags.pending(con, req.qint("limit", 30, 1, 200), req.qint("offset", 0, 0))
    finally:
        con.close()


@route("POST", "/api/suggest/run")
def suggest_run(req):
    """{ids:[..]} or {q, filters, limit} or {untagged:true, limit} -> background job."""
    cfg = S.reload()
    limit = max(1, min(int(req.b("limit") or 50), 1000))
    if req.b("ids"):
        ids = _ids(req)[:limit]
    elif req.b("q") or req.b("filters"):
        con = ro()
        try:
            ids = [r[0] for r in db.match_rows(con, req.b("q", ""), "f.id", limit=limit,
                                                **util.search_filters(req.b("filters") or {}))]
        finally:
            con.close()
    else:
        con = ro()
        try:
            ids = tags.suggest_candidates(con, limit, untagged_only=req.b("untagged", True))
        finally:
            con.close()
    if not ids:
        return {"ok": True, "files": 0}
    S.start_job("suggest", lambda stop, log: tags.suggest(cfg, ids, log=log, cancel=stop), needs_lock=False)
    return {"ok": True, "files": len(ids), "job": "suggest"}


@route("POST", "/api/suggest/resolve")
def suggest_resolve(req):
    """{accept: bool, file_id?, tags?:[..]}"""
    con = rw()
    try:
        n = tags.resolve_suggestions(con, bool(req.b("accept")), req.b("file_id"), req.b("tags"))
        con.commit()
        return {"ok": True, "resolved": n}
    finally:
        con.close()
