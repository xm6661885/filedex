"""Library: flat-by-type storage under cfg.library.root. Folders only answer "what kind
of file is this" (Pictures, Videos, Documents...); everything else is tags.

  plan(cfg, specs)  -> ops     pure: what would be copied/moved where, with which tags
  apply(cfg, ops)   -> stats   does it, records a journal (undo) and keeps the index in sync
  undo(cfg, journal)           reverses an apply as far as it is safe

Sources ("specs") describe where files come from and which tags the old location implied:

  {"path": "/mnt/extdisk/Storage/Pictures",   # file or directory
   "mode": "copy" | "move",                    # default copy (move for the Inbox)
   "tags": ["来源/旧硬盘"],                     # every file
   "map": {"永雏塔菲表情包": ["人物/永雏塔菲", "类型/表情包"],   # dir prefix (glob per segment)
           "SCNU/*": ["时间/{1}"],                # placeholders as in rules ({1} = 1st folder...)
           "地铁打卡": {"skip": true},
           "*": {"category": "Documents"}},       # value: tag list, or {tags, category, skip}
   "unmapped": ["合集/{dir}"],                  # tags for files no "map" key matched
   "names": {"*.ttf": ["类型/字体"]},           # filename globs -> extra tags
   "projects": false,                           # top-level subfolders are whole projects
   "detect_projects": true,                     # folders with a project marker are kept whole
   "exclude": ["README.md"],                    # globs on name or relative path
   "settle_minutes": 0}

Categories (cfg.library.categories) are an ordered, configurable list; adding one is a
config change, and `filedex library rebalance` refiles existing files into it.
"""
import fnmatch, hashlib, json, os, shutil, time

from . import db, tags, util
from .indexer import Indexer, drop_rows

JUNK = {".DS_Store", "Thumbs.db", "desktop.ini", "._.DS_Store"}
PARTIAL = ("*.part", "*.crdownload", "*.download", "*.partial", "*.tmp", ".fdx-*", "~$*")


# ---------------------------------------------------------------- categories
def categories(cfg):
    return cfg["library"]["categories"]


def category_for(cfg, name):
    ext = os.path.splitext(name)[1].lower()
    default = None
    for c in categories(cfg):
        if ext and ext in [e.lower() for e in c.get("ext", [])]:
            return c["name"]
        if c.get("default"):
            default = c["name"]
    return default or "Others"


def projects_category(cfg):
    return next((c["name"] for c in categories(cfg) if c.get("dirs")), "Projects")


def root(cfg):
    r = cfg["library"].get("root")
    if not r:
        raise ValueError("未配置 library.root")
    return r


def inbox(cfg):
    return os.path.join(root(cfg), cfg["library"].get("inbox") or "Inbox")


def is_project(cfg, d):
    try:
        names = set(os.listdir(d))
    except OSError:
        return False
    return any(m in names for m in cfg["library"].get("project_markers", []))


def check_roots(cfg):
    """The library must be indexed, or imported rows would be dropped by the next scan."""
    r = os.path.realpath(root(cfg))
    for x in cfg["roots"]:
        x = os.path.realpath(x)
        if r == x or r.startswith(x + "/"):
            return
    raise ValueError(f"library.root {r} 不在索引目录 roots 中；请先把它加入 roots")


# ---------------------------------------------------------------- spec matching
def _seg_match(pattern, rel_parts):
    """Does the dir-prefix pattern match the start of rel_parts? -> specificity or None."""
    if pattern in (".", ""):
        return (0, 0) if not rel_parts else None
    pp = pattern.strip("/").split("/")
    if len(pp) > len(rel_parts):
        return None
    lit = 0
    for p, r in zip(pp, rel_parts):
        if not fnmatch.fnmatchcase(r.lower(), p.lower()):
            return None
        lit += "*" not in p and "?" not in p
    return (len(pp), lit)


def _entry(v):
    if isinstance(v, dict):
        return {"tags": list(v.get("tags", [])), "category": v.get("category"), "skip": bool(v.get("skip"))}
    return {"tags": list(v or []), "category": None, "skip": False}


def _resolve(spec, rel_dir_parts, name):
    """-> (tag templates, category override or None, skip)."""
    tg, cat, hit, skip = list(spec.get("tags", [])), None, False, False
    best = None
    for pat, val in (spec.get("map") or {}).items():
        sc = _seg_match(pat, rel_dir_parts)
        if sc is None:
            continue
        e = _entry(val)
        hit = True
        tg += e["tags"]
        skip |= e["skip"]
        if e["category"] and (best is None or sc > best):
            cat, best = e["category"], sc
    if not hit:
        tg += list(spec.get("unmapped", []))
    for pat, val in (spec.get("names") or {}).items():
        if fnmatch.fnmatchcase(name.lower(), pat.lower()):
            e = _entry(val)
            tg += e["tags"]
            skip |= e["skip"]
            cat = e["category"] or cat
    return tg, cat, skip


def _excluded(spec, rel, name, global_ix):
    for pat in list(spec.get("exclude", [])):
        if fnmatch.fnmatchcase(name, pat) or fnmatch.fnmatchcase(rel, pat) or fnmatch.fnmatchcase(rel, pat + "/*"):
            return True
    if name in JUNK or any(fnmatch.fnmatchcase(name, p) for p in PARTIAL):
        return True
    return global_ix._excluded("/" + rel, name)


# ---------------------------------------------------------------- planning
class _Names:
    """Destination folders: names on disk or claimed by this plan (case-insensitive), and
    files by size for content de-duplication (hash only on size collisions)."""

    def __init__(self):
        self.dirs, self.sizes = {}, {}

    def _load(self, d):
        if d in self.dirs:
            return
        names, sizes = {}, {}
        try:
            for e in os.scandir(d):
                names[e.name.lower()] = e.path
                if e.is_file(follow_symlinks=False) and not e.name.startswith(".fdx-"):
                    sizes.setdefault(e.stat().st_size, []).append(e.path)
        except FileNotFoundError:
            pass
        self.dirs[d], self.sizes[d] = names, sizes

    def taken(self, d):
        self._load(d)
        return self.dirs[d]

    def same_size(self, d, size):
        self._load(d)
        return self.sizes[d].get(size, [])

    def claim(self, path, size=None):
        d = os.path.dirname(path)
        self._load(d)
        self.dirs[d][os.path.basename(path).lower()] = path
        if size is not None:
            self.sizes[d].setdefault(size, []).append(path)


def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _same(a, b, cache):
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        for p in (a, b):
            if p not in cache:
                cache[p] = _sha1(p)
    except OSError:
        return False
    return cache[a] == cache[b]


def _dest(names, d, name, src, size, hint, hashes, planned_src):
    """-> (free file name, None), or (None, existing path) when identical bytes are
    already in the destination folder (on disk or planned)."""
    if size:
        for other in names.same_size(d, size):
            if _same(src, planned_src.get(other, other), hashes):  # planned: compare with its source
                return None, other
    stem, ext = os.path.splitext(name)
    cands = [name] + ([f"{stem} ({hint}){ext}"] if hint else []) + [f"{stem} ({i}){ext}" for i in range(2, 10000)]
    for c in cands:
        if c.lower() not in names.taken(d):
            return c, None
    raise RuntimeError(f"too many name collisions for {name}")


def plan(cfg, specs, settle_minutes=None, limit=None):
    """Build the op list. Ops: {op: copy|move|dedupe|tree, src, dst, category, tags, size,
    files (tree), mode, note}. Nothing is written."""
    lib = root(cfg)
    ix = Indexer(cfg, log=lambda m: None)
    names, hashes, planned_src = _Names(), {}, {}
    ops, skipped = [], {"excluded": 0, "unsettled": 0, "imported": 0, "in_library": 0, "skipped": 0}
    con = db.connect(cfg["db_path"], readonly=True) if os.path.exists(cfg["db_path"]) else None
    proj = projects_category(cfg)
    lib_real = os.path.realpath(lib)
    try:
        for spec in specs:
            src_root = os.path.abspath(os.path.expanduser(spec["path"]))
            mode = spec.get("mode", "copy")
            if mode not in ("copy", "move"):
                raise ValueError(f"mode 只能是 copy/move: {spec['path']}")
            settle = spec.get("settle_minutes", settle_minutes if settle_minutes is not None
                              else cfg["library"].get("settle_minutes", 10))
            cutoff = time.time() - float(settle) * 60 if settle else float("inf")
            if not os.path.exists(src_root):
                raise FileNotFoundError(src_root)
            base = src_root if os.path.isdir(src_root) else os.path.dirname(src_root)

            def add_file(p, st, rel_parts):
                name = os.path.basename(p)
                tpls, cat, skip = _resolve(spec, rel_parts, name)
                if skip:
                    skipped["skipped"] += 1; return
                if st.st_mtime > cutoff:
                    skipped["unsettled"] += 1; return
                if mode == "copy" and con is not None and con.execute(
                        "SELECT 1 FROM files WHERE origin=? AND size=? AND CAST(mtime AS INTEGER)=?",
                        (p, st.st_size, int(st.st_mtime))).fetchone():
                    skipped["imported"] += 1; return
                cat = cat or category_for(cfg, name)
                d = os.path.join(lib, cat)
                if os.path.realpath(os.path.dirname(p)) == os.path.realpath(d):
                    skipped["in_library"] += 1; return
                row = {"dir": os.path.dirname(p), "name": name, "ext": os.path.splitext(name)[1].lower(),
                       "mtime": st.st_mtime}
                tg = [t for t in (tags.render(x, row, base) for x in tpls) if t]
                hint = rel_parts[-1] if rel_parts else None
                fname, dup = _dest(names, d, name, p, st.st_size, hint, hashes, planned_src)
                if dup:
                    ops.append({"op": "dedupe", "src": p, "dst": dup, "category": cat, "tags": tg,
                                "size": st.st_size, "mode": mode})
                    return
                dst = os.path.join(d, fname)
                names.claim(dst, st.st_size); planned_src[dst] = p
                ops.append({"op": mode, "src": p, "dst": dst, "category": cat, "tags": tg,
                            "size": st.st_size, "mode": mode, "note": "renamed" if fname != name else None})

            def add_tree(p, rel_parts):
                tpls, _, skip = _resolve(spec, rel_parts, os.path.basename(p))
                if skip:
                    skipped["skipped"] += 1; return
                n = size = 0; newest = 0
                for dp, dn, fn in os.walk(p):
                    for f in fn:
                        try:
                            st = os.lstat(os.path.join(dp, f))
                        except OSError:
                            continue
                        n += 1; size += st.st_size; newest = max(newest, st.st_mtime)
                if newest > cutoff:
                    skipped["unsettled"] += 1; return
                if mode == "copy" and con is not None and con.execute(
                        "SELECT 1 FROM files WHERE origin=? AND is_dir=1", (p,)).fetchone():
                    skipped["imported"] += 1; return
                d = os.path.join(lib, proj)
                fname, _ = _dest(names, d, os.path.basename(p), p, 0, rel_parts[-2] if len(rel_parts) > 1 else None,
                                 {}, planned_src)
                dst = os.path.join(d, fname)
                names.claim(dst)
                # the tree itself counts as a folder level: {1} of Projects/App is "App"
                row = {"dir": p, "name": os.path.basename(p), "ext": "", "mtime": newest}
                tg = [t for t in (tags.render(x, row, base) for x in tpls) if t]
                ops.append({"op": "tree", "src": p, "dst": dst, "category": proj, "tags": tg, "size": size,
                            "files": n, "mode": mode, "note": "renamed" if fname != os.path.basename(p) else None})

            if os.path.isfile(src_root):
                add_file(src_root, os.stat(src_root), [])
                continue
            src_inside = os.path.realpath(src_root).startswith(lib_real + "/")
            queue = [(src_root, [])]
            while queue:
                d, rel_parts = queue.pop(0)  # breadth-first, sorted: deterministic plans
                rp = os.path.realpath(d)
                if not src_inside and (rp == lib_real or rp.startswith(lib_real + "/")):
                    continue  # never re-import the library into itself
                try:
                    ents = sorted(os.scandir(d), key=lambda e: e.name)
                except OSError:
                    continue
                for e in ents:
                    rel = "/".join(rel_parts + [e.name])
                    if _excluded(spec, rel, e.name, ix):
                        skipped["excluded"] += 1; continue
                    if e.is_symlink():
                        skipped["excluded"] += 1; continue
                    if e.is_dir():
                        whole = (spec.get("projects") and not rel_parts) or \
                                (spec.get("detect_projects", True) and is_project(cfg, e.path))
                        if whole:
                            add_tree(e.path, rel_parts + [e.name])
                        else:
                            queue.append((e.path, rel_parts + [e.name]))
                    elif e.is_file():
                        add_file(e.path, e.stat(), rel_parts)
                    if limit and len(ops) >= limit:
                        return {"ops": ops, "skipped": skipped, "truncated": True}
    finally:
        if con is not None:
            con.close()
    ops.sort(key=lambda o: (o["category"], o["dst"], o["op"] == "dedupe"))  # kept copy before its dupes
    return {"ops": ops, "skipped": skipped, "truncated": False}


def summary(p):
    by = {}
    for o in p["ops"]:
        c = by.setdefault(o["category"], {"files": 0, "bytes": 0, "dedupe": 0, "renamed": 0, "trees": 0})
        if o["op"] == "dedupe":
            c["dedupe"] += 1
        elif o["op"] == "tree":
            c["trees"] += 1; c["files"] += o["files"]; c["bytes"] += o["size"]
        else:
            c["files"] += 1; c["bytes"] += o["size"]
        c["renamed"] += o.get("note") == "renamed"
    need = sum(o["size"] for o in p["ops"] if o["op"] != "dedupe" and o["mode"] == "copy")
    return {"categories": by, "ops": len(p["ops"]), "copy_bytes": need, "skipped": p["skipped"]}


# ---------------------------------------------------------------- apply / undo
DUP_DIR = ".fdx-duplicates"  # inside the Inbox: move-mode duplicates are parked, never deleted


def journal_dir(cfg):
    return os.path.join(os.path.dirname(cfg["db_path"]), "library-journal")


def ensure_dirs(cfg):
    for c in categories(cfg):
        os.makedirs(os.path.join(root(cfg), c["name"]), exist_ok=True)
    os.makedirs(inbox(cfg), exist_ok=True)


def _tmp(dst):
    return os.path.join(os.path.dirname(dst), ".fdx-tmp-" + os.path.basename(dst))


def _clean_tmp(cfg):
    for c in categories(cfg):
        d = os.path.join(root(cfg), c["name"])
        for n in os.listdir(d) if os.path.isdir(d) else []:
            if n.startswith(".fdx-tmp-"):
                p = os.path.join(d, n)
                shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)


def _tree_stats(p):
    n = size = 0
    for dp, dn, fn in os.walk(p):
        for f in fn:
            try:
                size += os.lstat(os.path.join(dp, f)).st_size; n += 1
            except OSError:
                pass
    return n, size


def _move(src, dst):
    try:
        os.rename(src, dst)
    except OSError:  # other filesystem
        shutil.move(src, dst)


def _apply_one(ix, con, o, dup_dir):
    rec = dict(o)
    src, dst = o["src"], o["dst"]
    if o["op"] == "dedupe":
        if o["mode"] == "move":
            park = os.path.join(dup_dir, os.path.basename(src))
            stem, ext = os.path.splitext(park); i = 2
            while os.path.exists(park):
                park = f"{stem} ({i}){ext}"; i += 1
            os.makedirs(os.path.dirname(park), exist_ok=True)
            _move(src, park)
            r = con.execute("SELECT id FROM files WHERE path=?", (src,)).fetchone()
            if r:  # its tags go to the kept copy
                con.execute("UPDATE OR IGNORE file_tags SET file_id=(SELECT id FROM files WHERE path=?) "
                            "WHERE file_id=? AND source NOT LIKE 'rule:%'", (dst, r[0]))
                drop_rows(con, [r[0]])
            rec["parked"] = park
        fid = con.execute("SELECT id FROM files WHERE path=?", (dst,)).fetchone()
        fid = fid[0] if fid else ix.register(con, dst)
        if o["tags"]:
            tags.add(con, [fid], o["tags"], "import")
        return rec
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.lexists(dst):
        raise FileExistsError(dst)
    if o["op"] == "tree":
        if o["mode"] == "copy":
            tmp = _tmp(dst)
            if os.path.lexists(tmp):
                shutil.rmtree(tmp)
            shutil.copytree(src, tmp, symlinks=True, copy_function=shutil.copy2)
            os.rename(tmp, dst)
        else:
            _move(src, dst)
            ix.relocate(con, src, dst)
        ix.register_dir(con, dst, origin=src if o["mode"] == "copy" else None)
        rec["files"], rec["size"] = _tree_stats(dst)
        if o["tags"]:
            ids = [ix.register(con, p, origin=src + p[len(dst):] if o["mode"] == "copy" else None,
                               clone_path=src + p[len(dst):] if o["mode"] == "copy" else None)
                   for p, _, _, is_dir in ix._walk(dst) if not is_dir]
            tags.add(con, ids, o["tags"], "import")
        return rec
    if o["mode"] == "copy":
        tmp = _tmp(dst)
        shutil.copy2(src, tmp)
        os.rename(tmp, dst)
        fid = ix.register(con, dst, origin=src, clone_path=src)
    else:
        _move(src, dst)
        n = ix.relocate(con, src, dst)
        fid = ix.register(con, dst, origin=None if n else src)
    if o["tags"]:
        tags.add(con, [fid], o["tags"], "import")
    st = os.stat(dst)
    rec["mtime"], rec["size"] = st.st_mtime, st.st_size
    return rec


def apply(cfg, ops, log=None, stop=None):
    """Execute ops (caller holds the indexer lock). Journal: one JSON line per done op."""
    log = log or (lambda m: None)
    check_roots(cfg)
    ensure_dirs(cfg)
    _clean_tmp(cfg)
    need = sum(o["size"] for o in ops if o["op"] != "dedupe" and o["mode"] == "copy")
    free = shutil.disk_usage(root(cfg)).free
    reserve = int(cfg["library"].get("reserve_mb", 2048)) * 1024 * 1024
    if need and need > free - reserve:
        raise RuntimeError(f"空间不足：需要 {util.human(need)}，可用 {util.human(free)}（保留 {util.human(reserve)}）")
    os.makedirs(journal_dir(cfg), exist_ok=True)
    jpath = os.path.join(journal_dir(cfg), time.strftime("%Y%m%d-%H%M%S") + ".jsonl")
    ix = Indexer(cfg, log=log)
    dup_dir = os.path.join(inbox(cfg), DUP_DIR)
    con = db.connect(cfg["db_path"])
    stats = {"done": 0, "errors": 0, "bytes": 0, "dedupe": 0, "journal": jpath, "error_list": []}
    t0 = last = time.time()
    try:
        with open(jpath, "a", encoding="utf-8") as j:
            for i, o in enumerate(ops):
                if stop is not None and stop.is_set():
                    stats["stopped"] = True; break
                try:
                    rec = _apply_one(ix, con, o, dup_dir)
                    con.commit()
                    j.write(json.dumps(rec, ensure_ascii=False) + "\n"); j.flush()
                    stats["done"] += 1; stats["dedupe"] += o["op"] == "dedupe"
                    stats["bytes"] += o["size"] if o["op"] != "dedupe" else 0
                    log(f"[{o['op']}] {o['src']} -> {o['dst']}" + (f"  #{' #'.join(o['tags'])}" if o["tags"] else ""))
                except Exception as e:
                    con.rollback()
                    stats["errors"] += 1
                    if len(stats["error_list"]) < 100:
                        stats["error_list"].append(f"{o['src']}: {type(e).__name__}: {e}")
                    log(f"[error] {o['src']}: {type(e).__name__}: {e}")
                if time.time() - last > 30:
                    last = time.time()
                    rate = stats["bytes"] / max(last - t0, 1e-6)
                    log(f"library: {i + 1}/{len(ops)} ops, {util.human(stats['bytes'])} ({util.human(rate)}/s)")
        tags.run_rules(con)
        _remove_empty_dirs(inbox(cfg))
    finally:
        con.close()
    if not stats["done"]:
        os.remove(jpath); stats["journal"] = None
    stats["seconds"] = round(time.time() - t0, 1)
    return stats


def _remove_empty_dirs(top):
    if not os.path.isdir(top):
        return
    for dp, dn, fn in os.walk(top, topdown=False):
        if dp != top and not os.listdir(dp) and not os.path.basename(dp).startswith(".fdx-"):
            try:
                os.rmdir(dp)
            except OSError:
                pass


def journals(cfg):
    d = journal_dir(cfg)
    out = []
    for n in sorted(os.listdir(d) if os.path.isdir(d) else [], reverse=True):
        p = os.path.join(d, n)
        with open(p, encoding="utf-8") as f:
            k = sum(1 for _ in f)
        out.append({"name": n, "path": p, "ops": k, "undone": n.endswith(".undone"), "mtime": os.path.getmtime(p)})
    return out


def undo(cfg, journal, log=None):
    """Reverse an apply (newest op first). Copies are removed only if unchanged since the
    import; moves are moved back if the original location is free. Caller holds the lock."""
    log = log or (lambda m: None)
    path = journal if os.path.isabs(journal) else os.path.join(journal_dir(cfg), journal)
    recs = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    ix = Indexer(cfg, log=log)
    con = db.connect(cfg["db_path"])
    st = {"reverted": 0, "kept": 0, "errors": []}
    try:
        for r in reversed(recs):
            src, dst = r["src"], r["dst"]
            try:
                if r["op"] == "dedupe":
                    if r.get("parked") and os.path.exists(r["parked"]) and not os.path.exists(src):
                        os.makedirs(os.path.dirname(src), exist_ok=True)
                        _move(r["parked"], src); st["reverted"] += 1
                    else:
                        st["kept"] += 1
                elif r["mode"] == "copy":
                    if not os.path.exists(src):
                        raise RuntimeError("原文件已不存在，保留副本")
                    if r["op"] == "tree":
                        if _tree_stats(dst) != (r["files"], r["size"]):
                            raise RuntimeError("目录导入后有改动，未删除")
                        shutil.rmtree(dst)
                        ids = [x[0] for x in con.execute("SELECT id FROM files WHERE path=? OR path LIKE ? ESCAPE '\\'",
                                                         (dst, db._esc(dst)[1:-1] + "/%"))]
                    else:
                        s2 = os.stat(dst)
                        if s2.st_size != r["size"] or abs(s2.st_mtime - r["mtime"]) > 1:
                            raise RuntimeError("文件导入后有改动，未删除")
                        os.remove(dst)
                        ids = [x[0] for x in con.execute("SELECT id FROM files WHERE path=?", (dst,))]
                    drop_rows(con, ids); st["reverted"] += 1
                else:
                    if os.path.lexists(src):
                        raise RuntimeError("原位置已有文件")
                    os.makedirs(os.path.dirname(src), exist_ok=True)
                    _move(dst, src)
                    if ix.in_scope(src):
                        ix.relocate(con, dst, src)
                    else:
                        drop_rows(con, [x[0] for x in con.execute(
                            "SELECT id FROM files WHERE path=? OR path LIKE ? ESCAPE '\\'", (dst, db._esc(dst)[1:-1] + "/%"))])
                    st["reverted"] += 1
                con.commit()
                log(f"[undo] {dst} -> {src if r['mode'] == 'move' else '(removed)'}")
            except Exception as e:
                con.rollback()
                st["errors"].append(f"{dst}: {e}")
                log(f"[undo error] {dst}: {e}")
        tags.prune(con); con.commit()
    finally:
        con.close()
    os.rename(path, path + ".undone")
    return st


# ---------------------------------------------------------------- inbox / rebalance / status
def inbox_spec(cfg):
    """Inbox: moved out by type. Subfolders become 合集/<folder path> tags unless
    library.inbox_map says otherwise (same 'map' syntax as specs)."""
    lib = cfg["library"]
    return {"path": inbox(cfg), "mode": "move", "map": lib.get("inbox_map") or {},
            "unmapped": ["合集/{dir}"], "exclude": [DUP_DIR], "detect_projects": True,
            "settle_minutes": lib.get("settle_minutes", 10)}


def auto_specs(cfg):
    """Inbox + library.sources (re-runnable imports, e.g. folders written by other programs)."""
    specs = [inbox_spec(cfg)] if os.path.isdir(inbox(cfg)) else []
    return specs + [s for s in cfg["library"].get("sources", []) if s.get("enabled", True)]


def rebalance(cfg):
    """Ops that move top-level files of each category folder into the category their
    extension now maps to (after categories changed). Subfolders are left alone."""
    lib = root(cfg)
    names, hashes, ops = _Names(), {}, []
    for c in categories(cfg):
        if c.get("dirs"):
            continue
        d = os.path.join(lib, c["name"])
        for e in sorted(os.scandir(d), key=lambda e: e.name) if os.path.isdir(d) else []:
            if not e.is_file(follow_symlinks=False) or e.name.startswith(".fdx-"):
                continue
            want = category_for(cfg, e.name)
            if want == c["name"]:
                continue
            nd = os.path.join(lib, want)
            fname, dup = _dest(names, nd, e.name, e.path, e.stat().st_size, c["name"], hashes, {})
            if dup:
                continue
            dst = os.path.join(nd, fname); names.claim(dst, e.stat().st_size)
            ops.append({"op": "move", "src": e.path, "dst": dst, "category": want, "tags": [],
                        "size": e.stat().st_size, "mode": "move", "note": "renamed" if fname != e.name else None})
    return {"ops": ops, "skipped": {}, "truncated": False}


def status(cfg):
    lib = cfg["library"]
    if not lib.get("root"):
        return {"enabled": False}
    out = {"enabled": True, "root": lib["root"], "inbox": inbox(cfg), "auto_organize": lib.get("auto_organize"),
           "categories": [], "sources": lib.get("sources", []), "journals": journals(cfg)[:20]}
    try:
        check_roots(cfg); out["indexed"] = True
    except ValueError as e:
        out["indexed"] = False; out["warning"] = str(e)
    con = db.connect(cfg["db_path"], readonly=True)
    try:
        for c in categories(cfg) + [{"name": lib.get("inbox") or "Inbox", "inbox": True}]:
            d = os.path.join(lib["root"], c["name"])
            r = con.execute("SELECT count(*), coalesce(sum(size),0) FROM files WHERE is_dir=0 AND (path LIKE ? ESCAPE '\\')",
                            (db._esc(d)[1:-1] + "/%",)).fetchone()
            out["categories"].append({**{k: c.get(k) for k in ("name", "ext", "dirs", "default", "inbox")},
                                      "path": d, "exists": os.path.isdir(d), "files": r[0], "size": r[1]})
    finally:
        con.close()
    return out
