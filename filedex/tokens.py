"""API tokens for non-browser clients (iOS app, scripts): `Authorization: Bearer fdx_...`.

Stored in <config dir>/tokens.json as sha256 hashes; the plain token is shown once at
creation. A token grants the same access as a logged-in web session.
"""
import hashlib, hmac, json, os, secrets, threading, time

from . import config

PATH = os.path.join(config.CONFIG_DIR, "tokens.json")
_lock = threading.Lock()
_cache = {"mtime": None, "data": []}
_used = {}  # id -> last used ts (memory; flushed on create/revoke/list)


def _h(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def _load():
    try:
        m = os.path.getmtime(PATH)
    except FileNotFoundError:
        _cache.update(mtime=None, data=[]); return []
    if _cache["mtime"] != m:
        with open(PATH, encoding="utf-8") as f:
            _cache.update(mtime=m, data=json.load(f))
    return _cache["data"]


def _save(data):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    for t in data:
        if t["id"] in _used:
            t["last_used"] = _used[t["id"]]
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, PATH)
    _cache.update(mtime=os.path.getmtime(PATH), data=data)  # coarse mtimes: don't trust a re-stat


def create(name):
    name = str(name or "").strip()[:80] or "token"
    tok = "fdx_" + secrets.token_urlsafe(32)
    with _lock:
        data = list(_load())
        tid = secrets.token_hex(4)
        data.append({"id": tid, "name": name, "hash": _h(tok), "created": time.time(), "last_used": None})
        _save(data)
    return {"id": tid, "name": name, "token": tok}


def listing():
    with _lock:
        data = _load()
        return [{"id": t["id"], "name": t["name"], "created": t["created"],
                 "last_used": _used.get(t["id"], t.get("last_used"))} for t in data]


def revoke(tid):
    with _lock:
        old = _load()
        data = [t for t in old if t["id"] != tid]
        if len(data) == len(old):
            return False
        _save(data)
        _used.pop(tid, None)
        return True


def verify(tok):
    """Token id if valid, else None. Constant-time compare on hashes."""
    if not tok or not tok.startswith("fdx_"):
        return None
    h = _h(tok)
    with _lock:
        for t in _load():
            if hmac.compare_digest(t["hash"], h):
                _used[t["id"]] = time.time()
                return t["id"]
    return None
