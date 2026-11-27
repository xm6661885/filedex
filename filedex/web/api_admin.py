"""Status, console log, errors, indexing control, config, plugins, LLM providers."""
import json, os, subprocess, sys, time

from .. import config, db, keywords, llm, plugins
from ..indexer import requeue
from ..util import acquire_lock
from .server import HttpError, S, ro, route


@route("GET", "/api/status")
def status(req):
    con = ro()
    try:
        st = db.stats(con)
        from .. import storage
        st["pending"] = con.execute("SELECT count(*) FROM files WHERE status='pending' AND trashed IS NULL AND is_dir=0").fetchone()[0]
        st["inbox"] = con.execute("SELECT count(*) FROM files WHERE is_dir=0 AND trashed IS NULL AND (path>=? AND path<?)", (storage.inbox(S.cfg) + "/", storage.inbox(S.cfg) + "0")).fetchone()[0]
        st["trash"] = con.execute("SELECT count(*) FROM files WHERE trashed IS NOT NULL AND is_dir=0").fetchone()[0]
        st["tags"] = con.execute("SELECT count(*) FROM tags").fetchone()[0]
        st["tagged_files"] = con.execute("SELECT count(DISTINCT file_id) FROM file_tags JOIN files ON files.id=file_id WHERE files.trashed IS NULL").fetchone()[0]
        from .. import thumbs
        st["thumbs"] = thumbs.counts(con)
        st["thumbs_pending"] = st["thumbs"]["pending"]
        st["keywords"] = {**keywords.counts(con), "enabled": bool((S.cfg.get("keywords") or {}).get("enabled"))}
        # Lazy counts query: avoid importing embeddings/sqlite_vec during normal status polls.
        emb_todo = con.execute("SELECT count(*) FROM files f JOIN fts ON fts.rowid=f.id WHERE f.trashed IS NULL "
                               "AND f.is_dir=0 AND f.emb_status IS NULL AND f.status IN ('done','manual') "
                               "AND (fts.body!='' OR fts.kw!='')").fetchone()[0]
        emb_st = {"todo": emb_todo, "model": db.get_meta(con, "emb_model") or "",
                  "enabled": bool((S.cfg.get("embeddings") or {}).get("enabled"))}
        emb_st.update({k or "none": v for k, v in con.execute(
            "SELECT emb_status, count(*) FROM files WHERE trashed IS NULL AND is_dir=0 AND emb_status IS NOT NULL GROUP BY 1")})
        st["embeddings"] = emb_st
        st["rules"] = con.execute("SELECT count(*) FROM rules WHERE enabled=1").fetchone()[0]
        st["pending_suggestions"] = con.execute(
            "SELECT count(DISTINCT file_id) FROM tag_suggestions JOIN files ON files.id=file_id WHERE files.trashed IS NULL AND state='pending'").fetchone()[0]
    finally:
        con.close()
    st["running"] = S.running
    st["busy"] = S.busy()
    st["job"] = S.job_info()
    st["last_error"] = S.last_error
    st["db_bytes"] = os.path.getsize(S.cfg["db_path"])
    st["extract_paused"] = S.extract_paused
    st["keywords"]["paused"] = S.keywords_paused
    st["keywords"]["requested"] = S.keywords_requested
    st["keywords"]["running"] = S.keywords_running
    st["embeddings"]["paused"] = S.embeddings_paused
    st["embeddings"]["requested"] = S.embeddings_requested
    st["embeddings"]["running"] = S.embeddings_running
    st["thumbs_paused"] = S.thumbs_paused
    return st


@route("GET", "/api/log")
def log(req):
    since = req.qint("since", 0)
    with S.lock:
        rows = [r for r in S.console if r[0] > since]
    return {"seq": S.seq, "lines": rows}


@route("GET", "/api/errors")
def errors(req):
    con = ro()
    try:
        return [dict(r) for r in con.execute(
            "SELECT id,path,plugin,error FROM files WHERE trashed IS NULL AND status='error' ORDER BY id DESC LIMIT 200")]
    finally:
        con.close()


@route("GET", "/api/skipped")
def skipped(req):
    con = ro()
    try:
        rows = [dict(r) for r in con.execute(
            "SELECT id,path,ext FROM files WHERE trashed IS NULL AND status='skip' AND is_dir=0 ORDER BY id DESC LIMIT 200")]
        exts = [dict(r) for r in con.execute(
            "SELECT ext, count(*) AS count FROM files WHERE trashed IS NULL AND status='skip' AND is_dir=0 GROUP BY ext ORDER BY count DESC, ext")]
    finally:
        con.close()
    return {"files": rows, "extensions": exts}


@route("POST", "/api/sync")
def sync(req):
    S.request_sync()
    return {"ok": True}


@route("POST", "/api/extract")
def extract(req):
    S.extract_paused = False
    S.extract_requested = True
    S.retry = bool(req.b("retry_errors", False))
    S.wake.set()
    S.yield_thumbs()  # thumbnails are filler; extraction takes the slot right away
    return {"ok": True}


@route("POST", "/api/reextract", auth="session")
def reextract(req):
    """{scope: errors|incomplete|all, plugin?, dry_run?} -> {count}. incomplete = rows marked
    done whose stored body is a failed result (e.g. image_llm saved only EXIF lines)."""
    fd = acquire_lock(S.cfg)
    if fd is None: raise HttpError(409, "Another job is running")
    con = db.connect(S.cfg["db_path"])
    try:
        n = requeue(S.cfg, con, req.b("scope"), plugin=req.b("plugin") or None, dry_run=bool(req.b("dry_run")))
        con.commit()
    finally:
        con.close(); os.close(fd)
    if not req.b("dry_run"):
        S.wake.set()
    return {"ok": True, "count": n}


@route("POST", "/api/thumbs")
def thumbs_run(req):
    """Generate pending thumbnails now (background, same as the scheduler pass). {force?}"""
    if req.b("force"):
        con = S.rw_con()
        try:
            from .. import thumbs
            con.execute(f"UPDATE files SET thumb_mtime=NULL WHERE ext IN ({thumbs.EXT_SQL})"); con.commit()
        finally:
            con.close()
    S.thumbs_paused = False
    S.wake.set()
    return {"ok": True}


@route("POST", "/api/stop")
def stop(req):
    """{kind?: extract|keywords|embeddings|thumbs} pauses that background work; no kind = everything."""
    kind = req.b("kind") or None
    if kind not in (None, "extract", "keywords", "embeddings", "thumbs"):
        raise HttpError(400, "kind must be extract, keywords, embeddings or thumbs")
    S.stop(kind)
    return {"ok": True}


@route("GET", "/api/config", auth="session")
def get_config(req):
    return config.redact(config.load())


@route("POST", "/api/config", auth="session")
def set_config(req):
    new = config.unredact(req.body())
    config._merge(config.DEFAULT, new)  # shape check
    config.save(new)
    S.reload()
    return {"ok": True}


@route("GET", "/api/plugins")
def plugin_list(req):
    # in a child: check() imports each plugin (PIL, pypdf, mutagen...), ~25MB that would stay resident here
    r = subprocess.run([sys.executable, "-m", "filedex.cli", "plugins", "--json"], capture_output=True, timeout=120,
                       stdin=subprocess.DEVNULL, cwd=os.path.dirname(os.path.dirname(plugins.__file__)))
    if r.returncode != 0:
        raise HttpError(500, r.stderr.decode(errors="replace").strip()[-300:] or "plugin listing failed")
    return json.loads(r.stdout)


@route("POST", "/api/llm/test", auth="session")
def llm_test(req):
    """{provider, model?} -> one tiny completion to verify endpoint/key/model."""
    cfg = S.reload()
    s = llm.resolve(cfg, {"provider": req.b("provider"), "model": req.b("model")})
    t0 = time.time()
    try:
        text = llm.chat({**s, "retries": 1}, "回复 OK 两个字母即可。", max_tokens=16)
    except Exception as e:
        return {"ok": False, "error": str(e), "seconds": round(time.time() - t0, 2)}
    return {"ok": True, "reply": text[:200], "model": s["model"], "seconds": round(time.time() - t0, 2)}
