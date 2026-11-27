"""Read-only search agent (streams NDJSON events)."""
import json, threading

from .. import agent, config, llm
from .server import NOT_JSON, HttpError, S, resolve, route

AGENT_SLOTS = threading.BoundedSemaphore(2)


@route("GET", "/api/agent/files")
def files(req):
    session = agent.get_session(req.q("session"))
    return agent.file_rows(S.cfg, session, req.qint("offset", 0, 0), req.qint("limit", 30, 1, 100))


@route("GET", "/api/agent/session")
def session(req):
    return agent.session_snapshot(S.cfg, agent.get_session(req.q("session")))


@route("POST", "/api/agent/cancel", write=False)
def cancel(req):
    agent.get_session(req.b("session")).cancel.set()
    return {"ok": True}


@route("POST", "/api/agent/clear", write=False)
def clear(req):
    if req.b("session"):
        agent.clear_session(req.b("session"))
    return {"ok": True}


@route("POST", "/api/agent/run", write=False)
def run(req):
    question = str(req.b("question", "")).strip()
    if not question or len(question) > 4000:
        raise ValueError("Enter a question of 1–4000 characters")
    cfg = config.load()
    msg = llm.check_cfg(cfg, cfg.get("agent"))
    if msg:
        raise ValueError(msg)
    if not AGENT_SLOTS.acquire(blocking=False):
        raise HttpError(429, "The agent is busy with another request; try again later")
    try:
        sess = agent.get_session(req.b("session")) if req.b("session") else agent.new_session()
        if not sess.run_lock.acquire(blocking=False):
            raise HttpError(409, "This agent session is still answering; try again later")
        sess.cancel.clear()
    except Exception:
        AGENT_SLOTS.release()
        raise
    req.send_response(200)
    req.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    req.send_header("Cache-Control", "no-store")
    req.send_header("X-Accel-Buffering", "no")
    req.send_header("X-Content-Type-Options", "nosniff")
    req.end_headers()
    req.close_connection = True

    def emit(event):
        req.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
        req.wfile.flush()
    try:
        emit({"type": "session", "id": sess.id})
        agent.run(question, cfg, sess, emit, resolve)
    except (BrokenPipeError, ConnectionResetError):
        sess.cancel.set()
    except InterruptedError:
        try: emit({"type": "cancelled"})
        except OSError: pass
    except Exception as e:
        try: emit({"type": "error", "message": f"{type(e).__name__}: {e}"})
        except OSError: pass
    finally:
        sess.run_lock.release()
        AGENT_SLOTS.release()
    return NOT_JSON
