"""Library: categories, inbox organize, imports (plan -> apply), journals/undo, views."""
import os

from .. import library, views
from .server import HttpError, S, route


@route("GET", "/api/library")
def status(req):
    return library.status(S.reload())


def _plan(cfg, req):
    if req.b("rebalance"):
        return library.rebalance(cfg)
    specs = req.b("specs")
    if specs is None:
        specs = library.auto_specs(cfg) if req.b("auto") else [library.inbox_spec(cfg)]
    if not isinstance(specs, list):
        raise ValueError("specs 必须是列表")
    return library.plan(cfg, specs, settle_minutes=req.b("settle_minutes"))


@route("POST", "/api/library/plan")
def plan(req):
    """Dry run. Body: {} = Inbox, {auto:true} = Inbox + sources, {specs:[...]}, {rebalance:true}."""
    cfg = S.reload()
    p = _plan(cfg, req)
    lim = int(req.b("show") or 200)
    return {"summary": library.summary(p), "ops": p["ops"][:lim], "more": max(0, len(p["ops"]) - lim)}


@route("POST", "/api/library/apply", auth="session")
def apply(req):
    """Same body as /plan; runs in the background (see /api/status job)."""
    cfg = S.reload()
    library.check_roots(cfg)
    p = _plan(cfg, req)
    if not p["ops"]:
        return {"ok": True, "ops": 0}
    S.start_job("library", lambda stop, log: library.apply(cfg, p["ops"], log=log, stop=stop))
    return {"ok": True, "ops": len(p["ops"]), "job": "library"}


@route("POST", "/api/library/undo", auth="session")
def undo(req):
    cfg = S.reload()
    name = os.path.basename(str(req.b("journal") or ""))
    if not name.endswith(".jsonl"):
        raise ValueError("journal 无效")
    S.start_job("undo", lambda stop, log: library.undo(cfg, name, log=log))
    return {"ok": True, "job": "undo"}


@route("POST", "/api/views/export")
def views_export(req):
    cfg = S.reload()
    if not (cfg.get("views") or {}).get("dir"):
        raise HttpError(400, "未配置 views.dir")
    return views.export(cfg)
