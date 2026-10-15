"""Status, console log, errors, indexing control, config, plugins, LLM providers."""
import os, time

from .. import config, db, llm, plugins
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
    S.retry = bool(req.b("retry_errors", False))
    S.wake.set()
    return {"ok": True}


@route("POST", "/api/reextract", auth="session")
def reextract(req):
    scope = req.b("scope")
    if scope not in ("errors", "all"): raise ValueError("scope 必须是 errors 或 all")
    fd = acquire_lock(S.cfg)
    if fd is None: raise HttpError(409, "已有任务正在运行")
    con = db.connect(S.cfg["db_path"])
    try:
        where = "status='error'" if scope == "errors" else "status!='manual'"
        con.execute("UPDATE files SET status='pending',error=NULL WHERE trashed IS NULL AND is_dir=0 AND " + where)
        con.commit()
    finally:
        con.close(); os.close(fd)
    S.wake.set()
    return {"ok": True}


@route("POST", "/api/stop")
def stop(req):
    S.stop()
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
    found, ext_map = plugins.discover(config.load())
    out = []
    for name, p in found.items():
        try:
            chk = p.check() if p.enabled else None
        except Exception as e:
            chk = f"{type(e).__name__}: {e}"
        defaults = {k: v for k, v in p.default_options.items()}
        out.append({"name": name, "description": p.manifest.get("description", ""), "enabled": p.enabled,
                    "extensions": p.extensions, "active": sorted(e for e, x in ext_map.items() if x is p),
                    "defaults": defaults, "folder": p.folder, "check": chk, "secrets": p.secrets,
                    "priority": p.priority, "llm": bool(p.manifest.get("llm"))})
    return out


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
