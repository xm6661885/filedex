"""Keywords: short search terms an LLM derives from a file's extracted content.

Optional phase after extraction (cfg.keywords.enabled). Stored one per line in fts.kw, so
normal search matches them too, and `keyword=` filters on an exact keyword.
files.kw_status: NULL = to do (once the body is non-empty) | done | error | manual
(set by a user; never regenerated automatically). When a body changes, generated
keywords are cleared (indexer.reset_keywords) and made again on the next run.
"""
import json, re, time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import db, llm

PLACEHOLDERS = "{content} {name} {path} {max}"
MAX_LEN = 60
# connection-level failures (DNS, refused, timeout): the file isn't at fault, so not an error row
UNREACHABLE = re.compile(r"URLError|ConnectionError|ConnectionRefused|timed out|Name or service|No address associated")
TODO = ("FROM files f JOIN fts ON fts.rowid=f.id WHERE f.trashed IS NULL AND f.is_dir=0 AND f.kw_status IS NULL "
        "AND f.status IN ('done','manual') AND fts.body!=''")


def opts(cfg):
    return cfg.get("keywords") or {}


def settings(cfg):
    k = opts(cfg)
    return llm.resolve(cfg, {x: k.get(x) for x in ("provider", "model", "extra_body", "temperature")})


def check(cfg, force=False):
    """None if keyword generation can run, else why not. force: run even with automatic
    generation (keywords.enabled) off, e.g. Settings → Generate now."""
    if not force and not opts(cfg).get("enabled"):
        return "keywords are disabled (settings → keywords.enabled)"
    try:
        return llm.check(settings(cfg))
    except ValueError as e:
        return str(e)


def clean(items, limit=50):
    """Normalize a keyword list: one line each, trimmed, deduped (case-insensitive), capped."""
    out, seen = [], set()
    for x in items:
        if not isinstance(x, str):
            continue
        x = " ".join(x.split()).strip("\"'`#,，。;；:：").strip()
        if not x or len(x) > MAX_LEN or x.lower() in seen:
            continue
        seen.add(x.lower()); out.append(x)
        if len(out) >= limit:
            break
    return out


def parse(text, limit):
    s = (text or "").strip()
    i, j = s.find("["), s.rfind("]")
    items = None
    if i >= 0 and j > i:
        try:
            items = json.loads(s[i:j + 1])
        except ValueError:
            items = None
    if not isinstance(items, list):
        items = re.split(r"[,\n，、;；]", s.strip("[]"))
    return clean(items, limit)


def render(k, name, path, body):
    tpl = k.get("prompt") or ""
    n = str(int(k.get("max_keywords") or 12))
    out = tpl.replace("{name}", name).replace("{path}", path).replace("{max}", n)
    return out.replace("{content}", body) if "{content}" in tpl else out + "\n\n" + body


def generate(cfg, name, path, body, s=None):
    """-> list of keywords for one body. Raises on LLM failure or an unusable reply."""
    k = opts(cfg)
    s = s or settings(cfg)
    text = llm.chat(s, render(k, name, path, body[:int(k.get("body_chars") or 4000)]),
                    max_tokens=int(k.get("max_output_tokens") or 300))
    words = parse(text, int(k.get("max_keywords") or 12))
    if not words:
        raise llm.EmptyReply("no keywords in reply: " + text[:120])
    return words


# ---------------------------------------------------------------- storage
def of_file(con, fid):
    """{keywords, status, error} for one file."""
    r = con.execute("SELECT f.kw_status, f.kw_error, fts.kw FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.id=?",
                    (int(fid),)).fetchone()
    if not r:
        raise KeyError("not found")
    return {"keywords": split(r["kw"]), "status": r["kw_status"], "error": r["kw_error"]}


def split(kw):
    return [x for x in (kw or "").split("\n") if x]


def attach(con, rows):
    """Add r["keywords"] to search rows (one cheap rowid lookup per 500)."""
    ids = [r["id"] for r in rows]
    got = {}
    for i in range(0, len(ids), 500):
        got.update({r[0]: r[1] for r in con.execute(f"SELECT rowid, kw FROM fts WHERE rowid IN ({db._ids(ids[i:i + 500])})")})
    for r in rows:
        r["keywords"] = split(got.get(r["id"]))
    return rows


def set_manual(con, fid, words):
    """User-set keywords (status manual, kept across re-extraction). Empty list = back to
    automatic: cleared and generated again on the next run."""
    if not con.execute("SELECT 1 FROM files WHERE id=? AND trashed IS NULL", (int(fid),)).fetchone():
        raise KeyError("not found")
    words = clean(words)
    con.execute("UPDATE fts SET kw=? WHERE rowid=?", ("\n".join(words), int(fid)))
    con.execute("UPDATE files SET kw_status=?, kw_error=NULL WHERE id=?", ("manual" if words else None, int(fid)))
    return words


def todo(con):
    return con.execute("SELECT count(*) " + TODO).fetchone()[0]


def counts(con):
    out = {"todo": todo(con)}
    out.update({k or "none": v for k, v in con.execute(
        "SELECT kw_status, count(*) FROM files WHERE trashed IS NULL AND is_dir=0 AND kw_status IS NOT NULL GROUP BY 1")})
    return out


def requeue(con, scope="errors", ids=None):
    """Generate again: errors | all (everything but manual) | ids (also resets manual).
    Old keywords stay searchable until replaced. Returns rows queued."""
    if ids:
        ids = [int(i) for i in ids]
        return con.execute(f"UPDATE files SET kw_status=NULL, kw_error=NULL WHERE id IN ({db._ids(ids)})").rowcount
    if scope not in ("errors", "all"):
        raise ValueError("scope must be errors or all")
    cond = "kw_status='error'" if scope == "errors" else "kw_status IN ('done','error')"
    return con.execute(f"UPDATE files SET kw_status=NULL, kw_error=NULL WHERE trashed IS NULL AND {cond}").rowcount


def top(con, query="", limit=50, **flt):
    """Most common keywords among matching files: [{key, count, size}]."""
    b = db._build(con, query, **flt)
    frm = b["frm"] if "fts" in b["frm"] else b["frm"] + " LEFT JOIN fts ON fts.rowid=f.id"
    w = " AND ".join(b["where"] + ["coalesce(fts.kw,'')!=''"])
    n, size, label = {}, {}, {}
    for kw, sz in con.execute(f"SELECT fts.kw, f.size {frm} WHERE {w}", b["args"]):
        for x in set(split(kw)):
            k = x.lower(); n[k] = n.get(k, 0) + 1; size[k] = size.get(k, 0) + (sz or 0); label.setdefault(k, x)
    return [{"key": label[k], "count": c, "size": size[k]}
            for k, c in sorted(n.items(), key=lambda kv: (-kv[1], kv[0]))[:int(limit)]]


# ---------------------------------------------------------------- batch phase (after extraction)
def run(cfg, con, limit=None, stop=None, log=None, trace=None, force=False):
    """Generate keywords for files whose body has none yet, newest first. A single writer
    (this thread) commits; LLM calls run in a small pool. Returns stats (+ "left" to do)."""
    msg = check(cfg, force)
    if msg:
        return {"keywords_skipped": msg} if force or opts(cfg).get("enabled") else {}
    k = opts(cfg)
    s = settings(cfg)
    workers = max(1, int(k.get("concurrency") or 2))
    chars = int(k.get("body_chars") or 4000)
    done = errors = 0
    last_id = 9223372036854775807
    down = []  # endpoint unreachable: stop without marking files (retried next run)

    def one(r):
        try:
            return r, generate(cfg, r["name"], r["path"], r["body"], s), None
        except Exception as e:
            return r, None, f"{type(e).__name__}: {e}"[:500]

    def save(r, words, err):
        if err and UNREACHABLE.search(err):
            down.append(err); return
        # the body may have changed while the model was thinking: only fill the same version
        ok = con.execute("UPDATE files SET kw_status=?, kw_error=? WHERE id=? AND kw_status IS NULL AND indexed_at IS ?",
                         ("error" if err else "done", err, r["id"], r["indexed_at"])).rowcount
        if ok and not err:
            con.execute("UPDATE fts SET kw=? WHERE rowid=?", ("\n".join(words), r["id"]))
        if trace:
            trace(f"[keywords] {r['path']} " + (f"ERROR {err}" if err else ", ".join(words)))

    ex = ThreadPoolExecutor(workers)
    try:
        inflight, exhausted = set(), False
        while not (stop and stop.is_set()):
            while not exhausted and len(inflight) < workers * 2:
                rows = con.execute(f"SELECT f.id, f.path, f.name, f.indexed_at, substr(fts.body,1,{chars}) AS body {TODO} "
                                   "AND f.id<? ORDER BY f.id DESC LIMIT ?", (last_id, workers * 4)).fetchall()
                if not rows:
                    exhausted = True; break
                for r in rows:
                    last_id = r["id"]
                    inflight.add(ex.submit(one, dict(r)))
                    if limit and done + errors + len(inflight) >= limit:
                        exhausted = True; break
            if not inflight:
                break
            fin, inflight = wait(inflight, timeout=1, return_when=FIRST_COMPLETED)
            for f in fin:
                r, words, err = f.result()
                save(r, words, err)
                if not down:
                    done += not err; errors += bool(err)
            if down:
                break
            if fin:  # commit right away: never hold the write lock while waiting on the model
                con.commit()
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    con.commit()
    if log and (done or errors):
        log(f"keywords: {done} done, {errors} errors")
    out = {"keywords": done, "keyword_errors": errors, "left": todo(con)}
    if down:
        out["keywords_unreachable"] = down[0][:300]
    return out


def regenerate(cfg, fid):
    """Generate keywords for one file now (works even when the batch phase is off).
    Replaces manual keywords. Returns the new list."""
    s = settings(cfg)
    msg = llm.check(s)
    if msg:
        raise RuntimeError(msg)
    con = db.connect(cfg["db_path"])
    try:
        r = con.execute("SELECT f.name, f.path, f.indexed_at, fts.body FROM files f JOIN fts ON fts.rowid=f.id "
                        "WHERE f.id=? AND f.trashed IS NULL", (int(fid),)).fetchone()
        if not r:
            raise KeyError("not found")
        if not (r["body"] or "").strip():
            raise ValueError("no indexed content to derive keywords from")
        name, path, body = r["name"], r["path"], r["body"]
    finally:
        con.close()
    try:
        words, err = generate(cfg, name, path, body, s), None  # slow: no db held open
    except Exception as e:
        words, err = None, f"{type(e).__name__}: {e}"[:500]
    con = db.connect(cfg["db_path"])
    try:
        con.execute("UPDATE files SET kw_status=?, kw_error=? WHERE id=?", ("error" if err else "done", err, int(fid)))
        if words:
            con.execute("UPDATE fts SET kw=? WHERE rowid=?", ("\n".join(words), int(fid)))
        con.commit()
    finally:
        con.close()
    if err:
        raise RuntimeError(err)
    return words
