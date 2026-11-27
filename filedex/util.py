"""Small shared helpers (parsing, locking, formatting). No filedex imports here."""
import datetime, fcntl, os, time


def parse_time(s):
    """'2026-01-01', '2026-01-01 12:00', or relative '7d' '12h' '30m' '2w' -> unix seconds."""
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip()
    unit = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
    if s[-1:] in unit and s[:-1].replace(".", "").isdigit():
        return time.time() - float(s[:-1]) * unit[s[-1]]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(s, fmt).timestamp()
        except ValueError:
            pass
    raise ValueError(f"bad time: {s}")


def parse_size(s):
    """'1M', '500k', '2G', '123' -> bytes."""
    if s is None or s == "":
        return None
    if isinstance(s, int):
        return s
    s = str(s).strip().upper().rstrip("B")
    mult = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}
    if s[-1:] in mult:
        return int(float(s[:-1]) * mult[s[-1]])
    return int(s)


def human(n):
    for u in ("B", "K", "M", "G", "T"):
        if n < 1024 or u == "T":
            return f"{n:.0f}{u}" if u == "B" else f"{n:.1f}{u}"
        n /= 1024


def lock_path(cfg):
    return cfg["db_path"] + ".lock"


def acquire_lock(cfg, wait=False, kind=""):
    """Single writer for bulk jobs (scan / file moves / library apply). Returns fd or None
    if busy. kind="extract": separate lock that only keeps extraction runs from overlapping
    (extraction doesn't move files, so it never needs the bulk lock)."""
    os.makedirs(os.path.dirname(cfg["db_path"]), exist_ok=True)
    fd = os.open(lock_path(cfg) + (f".{kind}" if kind else ""), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        return fd
    except BlockingIOError:
        os.close(fd)
        return None


def wait_lock(cfg, seconds, kind=""):
    """acquire_lock, retrying for up to `seconds`. Returns fd or None."""
    end = time.time() + seconds
    while True:
        fd = acquire_lock(cfg, kind=kind)
        if fd is not None or time.time() >= end:
            return fd
        time.sleep(0.25)


def as_list(v):
    """None -> [], scalar -> [scalar], 'a,b' stays one item (callers split if they want)."""
    if v is None or v == "":
        return []
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


def split_csv(v):
    """Accept list or 'a,b c' -> ['a','b','c'] (for ext lists from forms/query strings)."""
    out = []
    for x in as_list(v):
        out += [p for p in str(x).replace(",", " ").split() if p]
    return out


def search_filters(src):
    """Normalize filter kwargs for db.search()/facets()/tags.tree() from a dict of
    query-string lists or a JSON body. Unknown keys are ignored. Raises ValueError."""
    def one(k):
        v = src.get(k)
        if isinstance(v, list):
            v = v[0] if v else None
        return None if v in (None, "") else v

    def many(k):
        return [str(x) for x in as_list(src.get(k)) if str(x).strip()]

    def flag(k):
        v = one(k)
        return None if v is None else (v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes"))

    f = {}
    exts = split_csv(src.get("ext")) + ([""] if "" in as_list(src.get("ext")) else [])  # "" = no extension
    if exts:
        f["ext"] = exts
    if split_csv(src.get("not_ext")):
        f["not_ext"] = split_csv(src.get("not_ext"))
    for k in ("under", "exclude", "tag", "not_tag", "direct", "plugin", "status", "category", "keyword"):
        if many(k):
            f[{"tag": "tags", "not_tag": "not_tags"}.get(k, k)] = many(k)
    if one("min_size") is not None: f["min_size"] = parse_size(one("min_size"))
    if one("max_size") is not None: f["max_size"] = parse_size(one("max_size"))
    if one("after") is not None: f["after"] = parse_time(one("after"))
    if one("before") is not None: f["before"] = parse_time(one("before"))
    if one("regex"): f["regex"] = str(one("regex"))
    field = "fast" if flag("fast") else (one("field") or "all")
    f["field"] = field
    if flag("tagged") is not None: f["tagged"] = flag("tagged")
    if flag("has_content") is not None: f["has_content"] = flag("has_content")
    if flag("dirs"): f["include_dirs"] = True
    if flag("dirs_only"): f["dirs_only"] = True
    if flag("trashed"): f["trashed"] = True
    if flag("fold"): f["fold"] = True
    return f
