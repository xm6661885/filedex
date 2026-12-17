"""Status, console log, errors, indexing control, config, plugins, LLM providers."""
import json, os, subprocess, sys, time

from .. import config, db, keywords, llm, plugins
from ..indexer import requeue
from ..util import acquire_lock
from .server import HttpError, S, ro, route, rw


@route("GET", "/api/status")
def status(req):
    con = ro()
    try:
        from .. import embeddings as _emb, storage, thumbs
        inb_lo, inb_hi = storage.inbox(S.cfg) + "/", storage.inbox(S.cfg) + "0"
        # Single scan over files for all core counts (avoids 12+ full table scans per poll).
        row = con.execute(
            f"SELECT "
            f"coalesce(sum(trashed IS NULL AND is_dir=0), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=1), 0), "
            f"coalesce(sum(CASE WHEN trashed IS NULL AND is_dir=0 THEN size ELSE 0 END), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND status='pending'), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND path>=? AND path<?), 0), "
            f"coalesce(sum(trashed IS NOT NULL AND is_dir=0), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND ext IN ({thumbs.EXT_SQL})), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND ext IN ({thumbs.EXT_SQL}) AND thumb_mtime IS NOT NULL AND thumb_ok=1), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND ext IN ({thumbs.EXT_SQL}) AND thumb_mtime IS NOT NULL AND thumb_ok=0), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND ext IN ({thumbs.EXT_SQL}) AND (thumb_mtime IS NULL OR thumb_mtime<>mtime)), 0) "
            f"FROM files", (inb_lo, inb_hi)).fetchone()
        st = {
            "files": row[0], "dirs": row[1], "total_size": row[2],
            "pending": row[3], "inbox": row[4], "trash": row[5],
            "by_status": {k: v for k, v in con.execute(
                "SELECT status, count(*) FROM files WHERE trashed IS NULL AND is_dir=0 GROUP BY status")},
            "by_plugin": {(k or "-"): v for k, v in con.execute(
                "SELECT plugin, count(*) FROM files WHERE trashed IS NULL AND is_dir=0 GROUP BY plugin ORDER BY 2 DESC")},
            "thumbs": {"total": row[6], "done": row[7], "failed": row[8], "pending": row[9]},
            "thumbs_pending": row[9],
        }
        st["manual"] = st["by_status"].get("manual", 0)
        for k in ("last_scan_start", "last_scan_end", "last_scan_summary", "scan_state"):
            st[k] = db.get_meta(con, k)
        st["tags"] = con.execute("SELECT count(*) FROM tags").fetchone()[0]
        st["tagged_files"] = con.execute(
            "SELECT count(DISTINCT file_id) FROM file_tags JOIN files ON files.id=file_id WHERE files.trashed IS NULL").fetchone()[0]
        st["keywords"] = {**keywords.counts(con), "enabled": bool((S.cfg.get("keywords") or {}).get("enabled"))}
        st["embeddings"] = {**_emb.counts(con, S.cfg),
                            "enabled": bool((S.cfg.get("embeddings") or {}).get("enabled")),
                            "image_input": bool((S.cfg.get("embeddings") or {}).get("image_input"))}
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
    st["default_mode"] = (S.cfg.get("search") or {}).get("default_mode") or "text"
    from .. import storage
    st["storage_available"] = storage.is_available(S.cfg)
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
    S.phase_backoff.pop("extract", None)
    S.wake.set()
    S.yield_bg(("thumbs", "keywords", "embeddings"))  # extraction has priority over lower phases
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
        con = rw()
        try:
            from .. import thumbs
            con.execute(f"UPDATE files SET thumb_mtime=NULL WHERE ext IN ({thumbs.EXT_SQL})"); con.commit()
        finally:
            con.close()
    S.thumbs_paused = False
    S.thumbs_requested = True
    S.phase_backoff.pop("thumbs", None)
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


@route("GET", "/api/extensions")
def extensions(req):
    """All file extensions currently present in the index: [{ext, count, size}]."""
    con = ro()
    try:
        return [dict(r) for r in con.execute(
            "SELECT ext, count(*) AS count, coalesce(sum(size),0) AS size "
            "FROM files WHERE trashed IS NULL AND is_dir=0 AND ext!='' GROUP BY ext ORDER BY count DESC, ext")]
    finally:
        con.close()


@route("GET", "/api/dashboard")
def dashboard(req):
    """Overview stats for the Dashboard page: storage, file types, tags, pipeline, recent files."""
    from .. import embeddings as _emb, storage, tags as _tags, thumbs
    con = ro()
    try:
        st_info = storage.info(S.cfg, con)
        row = con.execute(
            f"SELECT "
            f"coalesce(sum(trashed IS NULL AND is_dir=0), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=1), 0), "
            f"coalesce(sum(CASE WHEN trashed IS NULL AND is_dir=0 THEN size ELSE 0 END), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND ext IN ({thumbs.EXT_SQL})), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND ext IN ({thumbs.EXT_SQL}) AND thumb_mtime IS NOT NULL AND thumb_ok=1), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND ext IN ({thumbs.EXT_SQL}) AND thumb_mtime IS NOT NULL AND thumb_ok=0), 0), "
            f"coalesce(sum(trashed IS NULL AND is_dir=0 AND ext IN ({thumbs.EXT_SQL}) AND (thumb_mtime IS NULL OR thumb_mtime<>mtime)), 0) "
            f"FROM files").fetchone()
        total_files, total_dirs, total_size = row[0], row[1], row[2]
        by_status = {k: v for k, v in con.execute(
            "SELECT status, count(*) FROM files WHERE trashed IS NULL AND is_dir=0 GROUP BY status")}
        exts = [dict(r) for r in con.execute(
            "SELECT ext, count(*) AS count, coalesce(sum(size),0) AS size "
            "FROM files WHERE trashed IS NULL AND is_dir=0 AND ext!='' GROUP BY ext ORDER BY count DESC, ext")]
        # Tag summary: top-level dimensions + recent tags + tagged/untagged counts
        root_tree = _tags.tree(con)
        all_tags = _tags.listing(con, limit=5000)
        tag_colors = {r[0]: r[1] for r in con.execute("SELECT name, color FROM tags WHERE color IS NOT NULL")}
        recent_tags = sorted([t for t in all_tags if t["count"] > 0], key=lambda x: -x["last_used"])[:12]
        for t in recent_tags:
            t["color"] = tag_colors.get(t["name"])
        top_tags = [
            {"name": c["name"], "label": c["label"], "count": c["count"], "size": c["size"], "color": c["color"]}
            for c in sorted(root_tree["children"], key=lambda x: -x["count"]) if c["count"] > 0
        ][:16]
        recent_rows = [dict(r) for r in con.execute(
            f"SELECT {db._SEARCH_SEL} FROM files f WHERE f.trashed IS NULL AND f.is_dir=0 "
            "ORDER BY f.mtime DESC LIMIT 8")]
        db._attach_meta(con, recent_rows, with_tags=True, with_keywords=False)
        for r in recent_rows:
            r["category"] = storage.category_of_path(S.cfg, r["path"])
        monthly = [dict(r) for r in con.execute(
            "SELECT strftime('%Y-%m', mtime, 'unixepoch', 'localtime') AS month, count(*) AS count, coalesce(sum(size),0) AS size "
            "FROM files WHERE trashed IS NULL AND is_dir=0 AND mtime>0 GROUP BY 1 ORDER BY 1 DESC LIMIT 12")]
        monthly.reverse()
        return {
            "files": total_files,
            "dirs": total_dirs,
            "total_size": total_size,
            "db_bytes": os.path.getsize(S.cfg["db_path"]),
            "storage": st_info,
            "extensions": exts[:24],
            "ext_total": len(exts),
            "tags": {
                "total": len(all_tags),
                "tagged": total_files - (root_tree.get("untagged") or 0),
                "untagged": root_tree.get("untagged") or 0,
                "dimensions": top_tags,
                "recent": recent_tags,
            },
            "index": {
                "by_status": by_status,
                "thumbs": {"total": row[3], "done": row[4], "failed": row[5], "pending": row[6]},
                "keywords": {**keywords.counts(con), "enabled": bool((S.cfg.get("keywords") or {}).get("enabled"))},
                "embeddings": {**_emb.counts(con, S.cfg), "enabled": bool((S.cfg.get("embeddings") or {}).get("enabled"))},
            },
            "recent_files": recent_rows,
            "monthly": monthly,
        }
    finally:
        con.close()


@route("GET", "/api/config", auth="session")
def get_config(req):
    return config.redact(config.load())


@route("POST", "/api/config", auth="session")
def set_config(req):
    old_map = {e: p.name for e, p in plugins.discover(S.cfg)[1].items()}
    new = config.unredact(req.body())
    config.save(new)
    cfg = S.reload()
    new_map = {e: p.name for e, p in plugins.discover(cfg)[1].items()}
    if new_map != old_map:
        # Sync files.plugin & queue re-extraction for extensions whose routing changed
        changed_exts = {e for e in set(old_map) | set(new_map) if old_map.get(e) != new_map.get(e)}
        con = rw()
        try:
            for e in changed_exts:
                pname = new_map.get(e)
                stt = "pending" if pname else "skip"
                con.execute(
                    "UPDATE files SET plugin=?, status=?, error=NULL "
                    "WHERE trashed IS NULL AND is_dir=0 AND ext=? AND status!='manual'",
                    (pname, stt, e))
            con.commit()
        finally:
            con.close()
        S.phase_backoff.pop("extract", None)
        S.wake.set()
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
