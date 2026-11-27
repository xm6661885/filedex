"""Advanced query: read-only custom SQL over the index, plus an LLM that writes the SQL
from a description (cfg.query: provider/model/prompt like the other LLM users)."""
import re, sqlite3, time

from .. import db, llm, util
from .server import S, HttpError, ro, route

SQL_START = re.compile(r"^\s*(SELECT|WITH|VALUES)\b", re.I)
TIME_LIMIT = 15  # seconds per query; this host is slow, a runaway LIKE over bodies must not stick
MAX_ROWS = 2000


def _schema(con):
    out = []
    for name, sql in con.execute("SELECT name, sql FROM sqlite_master WHERE type IN ('table','view') "
                                 "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'fts_%' AND name!='emb' ORDER BY name"):
        out.append((sql or name).strip() + ";")
    return "\n".join(out)


@route("GET", "/api/query/schema")
def schema(req):
    con = ro()
    try:
        return {"schema": _schema(con)}
    finally:
        con.close()


@route("POST", "/api/query/sql", write=False)
def run_sql(req):
    """{sql, limit?, filters?} -> {columns, rows, truncated, ms}. One statement, read-only
    connection (writes fail in SQLite itself), stopped after TIME_LIMIT seconds. filters (the
    Library view's tag/category/... filters, same keys as /api/search) keep only result rows
    whose `id` column is a file or folder matching them."""
    sql = str(req.b("sql") or "").strip().rstrip(";").strip()
    if not SQL_START.match(sql):
        raise ValueError("Only SELECT / WITH queries are allowed")
    if ";" in re.sub(r"'[^']*'|\"[^\"]*\"", "", sql):
        raise ValueError("One statement at a time")
    limit = max(1, min(MAX_ROWS, int(req.b("limit") or 500)))
    flt = {k: v for k, v in util.search_filters(req.b("filters") or {}).items() if k not in ("field", "fold")}
    args = []
    if flt:
        con = ro()
        try:
            b = db._build(con, "", include_dirs=True, **flt)
        finally:
            con.close()
        sql = f"SELECT * FROM ({sql}) AS q WHERE q.id IN (SELECT f.id {b['frm']} WHERE {' AND '.join(b['where'])})"
        args = b["args"]
    con = ro()
    t0 = time.monotonic()
    con.set_progress_handler(lambda: 1 if time.monotonic() - t0 > TIME_LIMIT else 0, 20000)
    try:
        con.execute("PRAGMA query_only=1")
        cur = con.execute(sql, args)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(limit + 1)
    except sqlite3.OperationalError as e:
        msg = ("Query took longer than %ds and was stopped" % TIME_LIMIT if "interrupt" in str(e)
               else "Inside a tag or category the query must return an id column (files.id AS id)" if flt and "q.id" in str(e)
               else str(e))
        raise HttpError(400, msg)
    finally:
        con.close()
    return {"columns": cols, "rows": [[_cell(v) for v in r] for r in rows[:limit]],
            "truncated": len(rows) > limit, "ms": int((time.monotonic() - t0) * 1000)}


def _cell(v):
    if isinstance(v, bytes):
        return f"<{len(v)} bytes>"
    if isinstance(v, str) and len(v) > 2000:
        return v[:2000] + "…"
    return v


@route("POST", "/api/query/generate", write=False)
def generate(req):
    """{prompt, sql?} -> {sql}. sql = the current query, so follow-ups can refine it."""
    ask = str(req.b("prompt") or "").strip()
    if not ask:
        raise ValueError("Describe what to find")
    q = S.cfg.get("query") or {}
    s = llm.resolve(S.cfg, {k: q.get(k) for k in ("provider", "model", "extra_body", "temperature")})
    con = ro()
    try:
        sch = _schema(con)
    finally:
        con.close()
    tpl = q.get("prompt") or ""
    system = tpl.replace("{schema}", sch).replace("{now}", str(int(time.time())))
    msgs = [{"role": "system", "content": system}]
    if req.b("scope"):  # e.g. "tag SCNU/Timeline": the server filters rows by their id afterwards
        msgs.append({"role": "user", "content": f"Context: results are automatically limited to {req.b('scope')} by their id column, "
                                                "so don't filter on that yourself, but always return files.id AS id."})
    if req.b("sql"):
        msgs.append({"role": "user", "content": "Current query:\n" + str(req.b("sql"))})
    msgs.append({"role": "user", "content": ask})
    text = llm.chat(s, msgs, max_tokens=int(q.get("max_output_tokens") or 2000))
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.S)
    sql = (m.group(1) if m else text).strip().rstrip(";")
    if not SQL_START.match(sql):
        raise HttpError(502, "The model didn't return a SELECT query: " + text[:200])
    return {"sql": sql}
