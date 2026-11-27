"""API tokens for non-browser clients (iOS app, scripts): `Authorization: Bearer fdx_...`.

Stored in <config dir>/tokens.json (mode 0600) with a sha256 hash for verification and
the plain token, so Settings can show it again (tokens created before that only have the
hash: use reset() to get a new secret). Each token has an access level and a tag scope:
  write  False = read-only (GET and read-only POSTs); True = may change files and tags
  allow  tags whose files (and sub-tags, and contents of tagged folders) are visible;
         empty = every file
  deny   tags that are never visible, even inside an allowed tag (deny wins)
  dav    also usable as a read-only WebDAV password (/dav/, see web/api_dav.py);
         dav_flat = tag folders also list their sub-tags' files, dav_extra = add
         _Untagged and _Categories folders
A token with allow/deny set ("scoped") can only call routes that understand scopes (see
server.route(scoped=True)); everything else answers 403. Tokens without these fields have
full access, like a web session. Session-only routes (config, tokens...) never accept tokens.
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


def _tags(v):
    from . import db
    out = []
    for x in v or []:
        x = db.norm_tag(str(x)) if str(x).strip() else ""
        if x and x.lower() not in {o.lower() for o in out}:
            out.append(x)
    return out


def _access(t):
    return {"write": bool(t.get("write", True)), "allow": list(t.get("allow") or []), "deny": list(t.get("deny") or []),
            "dav": bool(t.get("dav")), "dav_flat": bool(t.get("dav_flat")), "dav_extra": bool(t.get("dav_extra"))}


DAV_KEYS = ("dav", "dav_flat", "dav_extra")


def create(name, write=True, allow=(), deny=(), **dav):
    name = str(name or "").strip()[:80] or "token"
    tok = "fdx_" + secrets.token_urlsafe(32)
    with _lock:
        data = list(_load())
        tid = secrets.token_hex(4)
        data.append({"id": tid, "name": name, "hash": _h(tok), "token": tok, "created": time.time(), "last_used": None,
                     "write": bool(write), "allow": _tags(allow), "deny": _tags(deny),
                     **{k: bool(dav.get(k)) for k in DAV_KEYS}})
        _save(data)
    return {"id": tid, "name": name, "token": tok, **_access(data[-1])}


def update(tid, name=None, write=None, allow=None, deny=None, **dav):
    """Change a token's name/access in place (the secret stays the same)."""
    with _lock:
        data = [dict(t) for t in _load()]
        t = next((t for t in data if t["id"] == tid), None)
        if t is None:
            raise KeyError("token not found")
        if name is not None: t["name"] = str(name).strip()[:80] or t["name"]
        if write is not None: t["write"] = bool(write)
        if allow is not None: t["allow"] = _tags(allow)
        if deny is not None: t["deny"] = _tags(deny)
        for k in DAV_KEYS:
            if dav.get(k) is not None: t[k] = bool(dav[k])
        _save(data)
        return {"id": tid, "name": t["name"], **_access(t)}


def access(tid):
    """{write, allow, deny} of a token id (None if gone)."""
    with _lock:
        t = next((t for t in _load() if t["id"] == tid), None)
        return _access(t) if t else None


def listing():
    with _lock:
        data = _load()
        return [{"id": t["id"], "name": t["name"], "created": t["created"],
                 "last_used": _used.get(t["id"], t.get("last_used")), "token": t.get("token"), **_access(t)} for t in data]


def reset(tid):
    """New secret for a token (old one stops working); keeps name and access."""
    tok = "fdx_" + secrets.token_urlsafe(32)
    with _lock:
        data = [dict(t) for t in _load()]
        t = next((t for t in data if t["id"] == tid), None)
        if t is None:
            raise KeyError("token not found")
        t.update(hash=_h(tok), token=tok)
        _save(data)
    return {"id": tid, "token": tok}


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
