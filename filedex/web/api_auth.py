"""Login/session, API info, API tokens."""
import hmac, time

from .. import __version__, tokens
from .server import API_VERSION, COOKIE, NOT_JSON, SESSION_TTL, HttpError, S, route, sign


@route("GET", "/api/info", auth=False)
def info(req):
    """Unauthenticated capability probe for app clients."""
    return {"name": "filedex", "version": __version__, "api": API_VERSION,
            "auth": ["cookie", "bearer"], "authed": req.authed(),
            "features": ["search", "tags", "rules", "suggestions", "storage", "upload", "range", "thumbs",
                         "signed_links", "agent", "views", "webdav"],
            "storage": True}


@route("GET", "/api/me", auth=False)
def me(req):
    return {"authed": req.authed()}


@route("POST", "/api/login", auth=False)
def login(req):
    ip = req.ip()
    cnt, first = S.fails.get(ip, [0, time.time()])
    if time.time() - first > 900:
        cnt, first = 0, time.time()
    if cnt >= 10:
        raise HttpError(429, "too many attempts, wait 15 minutes")
    if hmac.compare_digest(str(req.b("password", "")).encode(), str(S.cfg["web"]["password"]).encode()):
        S.fails.pop(ip, None)
        ts = str(int(time.time()))
        secure = "; Secure" if req.headers.get("X-Forwarded-Proto") == "https" else ""
        req.send(200, {"ok": True}, headers=[(
            "Set-Cookie", f"{COOKIE}={ts}.{sign(ts)}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_TTL}{secure}")])
        return NOT_JSON
    S.fails[ip] = [cnt + 1, first]
    raise HttpError(403, "wrong password")


@route("POST", "/api/logout", auth=False, write=False)
def logout(req):
    req.send(200, {"ok": True}, headers=[("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0")])
    return NOT_JSON


@route("GET", "/api/tokens", auth="session")
def token_list(req):
    return tokens.listing()


@route("POST", "/api/tokens/create", auth="session")
def token_create(req):
    """{name, write?, allow?:[tags], deny?:[tags]} -> {id, name, token (shown once), write, allow, deny}."""
    t = tokens.create(req.b("name"), write=req.b("write", True) is not False, allow=req.b("allow") or [], deny=req.b("deny") or [],
                      **{k: req.b(k) for k in tokens.DAV_KEYS})
    S.say(f"[token] created {t['id']} ({t['name']})")
    return t


@route("POST", "/api/tokens/update", auth="session")
def token_update(req):
    """{id, name?, write?, allow?, deny?} -> the token's new settings."""
    t = tokens.update(str(req.b("id", "")), name=req.b("name"), write=req.b("write"), allow=req.b("allow"), deny=req.b("deny"),
                      **{k: req.b(k) for k in tokens.DAV_KEYS})
    S.say(f"[token] updated {t['id']}")
    return t


@route("POST", "/api/tokens/reset", auth="session")
def token_reset(req):
    """{id} -> {id, token}: new secret, old one stops working."""
    t = tokens.reset(str(req.b("id", "")))
    S.say(f"[token] new secret for {t['id']}")
    return t


@route("POST", "/api/tokens/revoke", auth="session")
def token_revoke(req):
    if not tokens.revoke(str(req.b("id", ""))):
        raise KeyError("Token not found")
    S.say(f"[token] revoked {req.b('id')}")
    return {"ok": True}
