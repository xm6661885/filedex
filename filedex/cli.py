"""filedex command line."""
import argparse, datetime, json, os, signal, sys, threading

from . import config, db, plugins
from .indexer import Indexer
from .util import acquire_lock, human, parse_size, parse_time


def filters(a):
    hc = {"yes": True, "no": False}.get(a.content)
    tg = {"yes": True, "no": False}.get(a.tagged)
    try:
        return dict(ext=a.ext, not_ext=a.not_ext, under=a.under, exclude=a.exclude,
                    min_size=parse_size(a.min_size), max_size=parse_size(a.max_size),
                    after=parse_time(a.after), before=parse_time(a.before),
                    field="fast" if a.fast else a.field, plugin=a.plugin, status=a.status,
                    include_dirs=a.dirs, dirs_only=a.dirs_only, regex=a.regex, has_content=hc,
                    tags=a.tag, not_tags=a.not_tag, direct=a.direct, tagged=tg, category=a.category, trashed=a.trashed,
                    keyword=a.keyword,
                    storage_root=config.load()["storage"]["root"])
    except ValueError as e:
        raise SystemExit(str(e))


def open_db(cfg, write=False):
    if not os.path.exists(cfg["db_path"]):
        raise SystemExit("index not built yet: run `filedex index`")
    db.init(cfg["db_path"])
    return db.connect(cfg["db_path"], readonly=not write)


def out_json(v):
    print(json.dumps(v, ensure_ascii=False, indent=1, default=str))


def cmd_search(a, cfg):
    con = open_db(cfg)
    mode = "semantic" if a.semantic else "hybrid" if a.hybrid else "text"
    try:
        if a.count:
            _, total = db.search(con, " ".join(a.query), limit=0, count_cap=10 ** 9, mode=mode, cfg=cfg, **filters(a))
            print(total); return
        rows = db.search(con, " ".join(a.query), limit=a.limit, offset=a.offset, sort=a.sort,
                         snippet_len=a.snippet_len, with_tags=a.json or a.jsonl or a.show_tags,
                         with_keywords=a.json or a.jsonl or a.show_keywords, mode=mode, cfg=cfg, **filters(a))
    except (ValueError, RuntimeError) as e:
        raise SystemExit(str(e))
    for r in rows:
        r["mtime_iso"] = datetime.datetime.fromtimestamp(r["mtime"]).isoformat(timespec="seconds")
    if a.json or a.jsonl:
        if a.fields:
            keep = a.fields.split(",")
            rows = [{k: r.get(k) for k in keep} for r in rows]
        if a.jsonl:
            for r in rows:
                print(json.dumps(r, ensure_ascii=False))
        else:
            print(json.dumps(rows, ensure_ascii=False, indent=None if a.paths else 1))
        return
    if a.paths:
        for r in rows:
            print(r["path"], end="\0" if a.null else "\n")
        return
    for r in rows:
        t = datetime.datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d %H:%M")
        extra = f", {r['plugin']}" if a.verbose and r.get("plugin") else ""
        print(f"{r['path']}{'/' if r['is_dir'] else ''}  [{human(r['size'])}, {t}{extra}]")
        if r.get("tags"):
            print("    # " + "  # ".join(x["tag"] for x in r["tags"]))
        if r.get("keywords"):
            print("    keywords: " + ", ".join(r["keywords"]))
        if r.get("snip") and not a.no_snippet:
            s = " ".join(r["snip"].split())
            if s.strip("…[] "):
                print(f"    {s}")
    if not rows:
        print("(no results)", file=sys.stderr)


def cmd_facet(a, cfg):
    con = open_db(cfg)
    res = db.facets(con, " ".join(a.query), by=a.by, limit=a.limit, depth=a.depth, **filters(a))
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1)); return
    for r in res:
        print(f"{r['count']:>8}  {human(r['size']):>7}  {r['key'] or '(none)'}")
    if not res:
        print("(no results)", file=sys.stderr)


def file_id(con, ref):
    """CLI file reference: numeric id, or a path."""
    if str(ref).isdigit() and not os.path.exists(ref):
        r = con.execute("SELECT id FROM files WHERE id=?", (int(ref),)).fetchone()
    else:
        r = con.execute("SELECT id FROM files WHERE path=?", (os.path.abspath(os.path.expanduser(ref)),)).fetchone()
    if not r:
        raise SystemExit(f"not indexed: {ref}")
    return r[0]


def cmd_show(a, cfg):
    from . import tags
    con = open_db(cfg)
    fid = file_id(con, a.path)
    r = con.execute("SELECT f.*, fts.body, fts.kw FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.id=?", (fid,)).fetchone()
    d = dict(r)
    body = d.pop("body") or ""
    from .keywords import split
    d["keywords"] = split(d.pop("kw"))
    d["tags"] = [t["tag"] for t in tags.of_file(con, fid)]
    if a.json:
        d["body"] = body if a.full else body[a.start:a.start + a.max_chars]
        d["body_chars"] = len(body)
        print(json.dumps(d, ensure_ascii=False, indent=1)); return
    for k in ("id", "path", "size", "mtime", "plugin", "status", "error", "indexed_at", "origin", "tags", "keywords"):
        v = d[k]
        if k in ("mtime", "indexed_at") and v:
            v = datetime.datetime.fromtimestamp(v).isoformat(timespec="seconds")
        if k == "size":
            v = f"{v} ({human(v)})"
        if k == "tags":
            v = "  ".join("#" + t for t in v) or "-"
        if k == "keywords":
            v = ", ".join(v) or "-"
            if d.get("kw_status") in ("error", "manual"):
                v += f"  [{d['kw_status']}{': ' + d['kw_error'] if d.get('kw_error') else ''}]"
        if k == "origin" and not v:
            continue
        print(f"{k:11}: {v}")
    print("-" * 40)
    if a.grep:
        terms = [t.lower() for t in db.parse_terms(a.grep)]
        lines = body.splitlines()
        hit = [i for i, l in enumerate(lines) if any(t in l.lower() for t in terms)]
        shown, last = set(), -2
        for i in hit:
            for j in range(max(0, i - a.context), min(len(lines), i + a.context + 1)):
                if j in shown: continue
                if j > last + 1 and last >= 0: print("--")
                print(f"{j + 1}{':' if j == i or j in hit else '-'} {lines[j]}"); shown.add(j); last = j
        if not hit: print("(no matching lines)", file=sys.stderr)
        return
    body = body[a.start:]
    n = len(body) if a.full else a.max_chars
    print(body[:n] + (f"\n…(truncated, {len(body)} chars; use --start {a.start + n} or --full)" if len(body) > n else ""))


def cmd_index(a, cfg):
    if a.concurrency:
        cfg["concurrency"] = a.concurrency
    scan = not (a.extract_only or a.no_scan)
    # A scan needs the bulk lock (no moves/uploads meanwhile). Extraction only writes bodies
    # by id and re-checks mtime on commit, so it takes the extract lock and lets uploads,
    # organize and renames run alongside it.
    fds = {}
    for kind in ([""] if scan else []) + ([] if a.scan_only else ["extract"]):
        fd = acquire_lock(cfg, wait=a.wait, kind=kind)
        if fd is None:
            for x in fds.values(): os.close(x)
            raise SystemExit("another indexer is running (the daemon?). Use --wait, or "
                             "restart the filedex service in svc-panel / web UI to trigger a rescan.")
        fds[kind] = fd
    if not (a.no_keywords or a.scan_only):  # keyword phase: skip if a keyword run (web) has it
        fd = acquire_lock(cfg, kind="keywords")
        if fd is None:
            a.no_keywords = True
        else:
            fds["keywords"] = fd
    if not (a.no_embed or a.scan_only):  # embedding phase: skip if an embed run (web) has it
        fd = acquire_lock(cfg, kind="embeddings")
        if fd is None:
            a.no_embed = True
        else:
            fds["embeddings"] = fd

    def drop_bulk():
        if "" in fds and "extract" in fds:
            os.close(fds.pop(""))
    ix = Indexer(cfg, log=lambda m: print(m, flush=True)) if a.trace else Indexer(cfg)
    if a.trace:  # per-file lines on stdout (web console reads them)
        ix.trace = lambda m: print(m, flush=True)
    signal.signal(signal.SIGINT, lambda *_: ix.stop.set())
    signal.signal(signal.SIGTERM, lambda *_: ix.stop.set())
    try:
        s = ix.run(scan=scan, extract=not a.scan_only, limit=a.limit, retry_errors=a.retry_errors,
                   order="new" if a.newest_first else "old", keywords=not a.no_keywords, embed=not a.no_embed,
                   on_scanned=drop_bulk)
        if not (a.no_thumbs or a.scan_only or ix.stop.is_set()):
            from . import thumbs
            con = db.connect(cfg["db_path"])
            try:
                s.update(thumbs.run(cfg, con, limit=a.limit, log=(lambda m: print(m, flush=True)) if a.trace else None, stop=ix.stop))
            finally:
                con.close()
    finally:
        for fd in fds.values(): os.close(fd)
    print(json.dumps(s, ensure_ascii=False))


def cmd_thumbs(a, cfg):
    from . import thumbs
    import threading
    if a.one:
        fid, path, mtime, size = a.one
        try:
            thumbs.get(cfg, int(fid), path, float(mtime) if "." in mtime else int(mtime), int(size))
        except thumbs.ThumbError as e:
            print(json.dumps({"code": e.code, "error": str(e)})); sys.exit(1)
        return
    con = open_db(cfg, write=True)
    if a.status:
        print(json.dumps({"pending": thumbs.pending(con)})); return
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    log = (lambda m: print(m, flush=True)) if a.verbose else None
    print(json.dumps(thumbs.run(cfg, con, limit=a.limit, force=a.force, log=log, stop=stop)))


def cmd_status(a, cfg):
    if not os.path.exists(cfg["db_path"]):
        print("no index yet"); return
    con = open_db(cfg)
    st = db.stats(con)
    st["tags"] = con.execute("SELECT count(*) FROM tags").fetchone()[0]
    st["tagged_files"] = con.execute("SELECT count(DISTINCT file_id) FROM file_tags").fetchone()[0]
    st["rules"] = con.execute("SELECT count(*) FROM rules WHERE enabled=1").fetchone()[0]
    fd = acquire_lock(cfg)
    st["indexer_running"] = fd is None
    if fd is not None:
        os.close(fd)
    for k in ("last_scan_start", "last_scan_end"):
        if st.get(k):
            st[k] = datetime.datetime.fromtimestamp(float(st[k])).isoformat(timespec="seconds")
    st["db_size"] = human(os.path.getsize(cfg["db_path"]))
    st["total_size"] = human(st["total_size"])
    st["storage"] = cfg["storage"]["root"]
    print(json.dumps(st, ensure_ascii=False, indent=1))


def cmd_errors(a, cfg):
    con = db.connect(cfg["db_path"], readonly=True)
    for r in con.execute("SELECT path, plugin, error FROM files WHERE status='error' LIMIT ?", (a.limit,)):
        print(f"{r['path']}\t{r['plugin']}\t{r['error']}")


def cmd_reextract(a, cfg):
    """Queue files for extraction again; the next `filedex index` (or the web scheduler) runs them."""
    from .indexer import requeue
    fd = acquire_lock(cfg, wait=a.wait)
    if fd is None:
        raise SystemExit("a scan or file move is running; retry, or use --wait")
    try:
        con = open_db(cfg, write=True)
        n = requeue(cfg, con, a.scope, plugin=a.plugin, dry_run=a.dry_run)
        con.commit()
    finally:
        os.close(fd)
    print(f"{n} files {'would be' if a.dry_run else ''} queued for extraction" + ("" if a.dry_run else
          " (run `filedex index --no-scan`, or let the web scheduler pick them up)"))


def cmd_keywords(a, cfg):
    from . import keywords
    act = a.kw_cmd
    if act == "show":
        con = open_db(cfg)
        r = keywords.of_file(con, file_id(con, a.file))
        if a.json: return out_json(r)
        print(", ".join(r["keywords"]) or "(none)")
        if r["status"] in ("error", "manual"):
            print(f"[{r['status']}] {r['error'] or ''}".rstrip(), file=sys.stderr)
        return
    if act == "top":
        con = open_db(cfg)
        res = keywords.top(con, " ".join(a.query), limit=a.limit, **filters(a))
        if a.json: return out_json(res)
        for r in res:
            print(f"{r['count']:>7}  {r['key']}")
        return
    if act == "status":
        con = open_db(cfg)
        out_json({**keywords.counts(con), "enabled": bool(keywords.opts(cfg).get("enabled")), "check": keywords.check(cfg)})
        return
    if act == "gen":
        con = open_db(cfg)
        fid = file_id(con, a.file); con.close()
        print(", ".join(keywords.regenerate(cfg, fid)))
        return
    con = open_db(cfg, write=True)
    if act == "set":
        print(", ".join(keywords.set_manual(con, file_id(con, a.file), a.keywords)) or "(cleared: generated again on the next run)")
    elif act == "requeue":
        print(f"{keywords.requeue(con, a.scope)} files queued")
    elif act == "run":
        con.close()
        # own lock: writes only kw columns of rows whose body is unchanged, so it can run
        # next to extraction, scans and moves
        fd = acquire_lock(cfg, kind="keywords")
        if fd is None:
            raise SystemExit("a keyword run is active; retry later")
        try:
            con = db.connect(cfg["db_path"])
            if keywords.check(cfg, a.force):
                raise SystemExit(keywords.check(cfg, a.force))
            stop = threading.Event()
            signal.signal(signal.SIGTERM, lambda *_: stop.set())
            print(json.dumps(keywords.run(cfg, con, limit=a.limit, stop=stop, log=lambda m: print(m, flush=True),
                                  trace=(lambda m: print(m, flush=True)) if a.verbose else None, force=a.force), ensure_ascii=False))  # one line: the web reads it
        finally:
            os.close(fd)
        return
    con.commit()


def cmd_embed(a, cfg):
    from . import embeddings
    act = a.emb_cmd
    if act == "status":
        con = open_db(cfg)
        out_json({**embeddings.counts(con), "enabled": bool(embeddings.opts(cfg).get("enabled")),
                  "check": embeddings.check(cfg)})
        return
    if act == "requeue":
        con = open_db(cfg, write=True)
        print(f"{embeddings.requeue(con, a.scope)} files queued")
        con.commit()
        return
    if act == "run":
        fd = acquire_lock(cfg, kind="embeddings")
        if fd is None:
            raise SystemExit("an embedding run is active; retry later")
        try:
            con = open_db(cfg, write=True)
            msg = embeddings.check(cfg, a.force)
            if msg:
                raise SystemExit(msg)
            stop = threading.Event()
            signal.signal(signal.SIGTERM, lambda *_: stop.set())
            print(json.dumps(embeddings.run(cfg, con, limit=a.limit, stop=stop, log=lambda m: print(m, flush=True),
                                            trace=(lambda m: print(m, flush=True)) if a.verbose else None,
                                            force=a.force), ensure_ascii=False))  # one line: the web reads it
        finally:
            os.close(fd)


def cmd_plugins(a, cfg):
    if a.json:
        print(json.dumps(plugins.describe(cfg), ensure_ascii=False, default=str)); return
    found, ext_map = plugins.discover(cfg)
    for name, p in found.items():
        exts = sorted(e for e, pl in ext_map.items() if pl is p)
        state = "enabled" if p.enabled else "disabled"
        try:
            msg = p.check() if p.enabled else None
        except Exception as e:
            msg = str(e)
        print(f"{name} [{state}{', ' + msg if msg else ''}] {p.manifest.get('description', '')}")
        print(f"   active for: {' '.join(exts) or '-'}")
        lost = sorted(set(p.extensions) - set(exts))
        if lost:
            print(f"   claimed but routed elsewhere/disabled: {' '.join(lost)}")


def cmd_config(a, cfg):
    if a.action == "path":
        print(config.CONFIG_PATH)
    elif a.action == "show":
        print(json.dumps(config.redact(cfg, "***"), ensure_ascii=False, indent=1))


def cmd_serve(a, cfg):
    from . import web
    web.serve(cfg)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="filedex", description="Local file index & search (SQLite FTS5 trigram).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_filters(s):
        s.add_argument("query", nargs="*", help='terms ANDed, case-insensitive substrings; -term excludes; '
                       'a|b either; "quote" keeps spaces/literal')
        s.add_argument("-e", "--ext", action="append", help="extension filter, repeatable (pdf, .md; '' = no ext)")
        s.add_argument("-E", "--not-ext", action="append", help="exclude extension, repeatable")
        s.add_argument("-u", "--under", action="append", help="only paths under this dir, repeatable (OR)")
        s.add_argument("-x", "--exclude", action="append", help="exclude paths containing substring, repeatable")
        s.add_argument("-f", "--field", choices=list(db.FIELDS), default="all",
                       help="all = name+path+content+keywords; content = extracted text+keywords")
        s.add_argument("-F", "--fast", action="store_true", help="fast mode: match name+path only, skip content")
        s.add_argument("--min-size"); s.add_argument("--max-size")
        s.add_argument("--after", help="mtime >= (2026-01-01 | 7d | 12h)")
        s.add_argument("--before", help="mtime <")
        s.add_argument("--plugin", action="append", help="extractor plugin, repeatable")
        s.add_argument("--status", action="append", choices=["pending", "done", "error", "skip", "manual"])
        s.add_argument("--content", choices=["yes", "no"], help="only files with/without extracted text")
        s.add_argument("--regex", help="Python regex (case-insensitive) on full path, applied after other filters")
        s.add_argument("--dirs", action="store_true", help="include directories")
        s.add_argument("--dirs-only", action="store_true", help="directories only")
        s.add_argument("-t", "--tag", action="append", help="has tag (or a sub-tag), repeatable (AND)")
        s.add_argument("-T", "--not-tag", action="append", help="does not have tag, repeatable")
        s.add_argument("--category", action="append")
        s.add_argument("--trashed", action="store_true")
        s.add_argument("--tagged", choices=["yes", "no"], help="only files with/without any tag (no = untagged)")
        s.add_argument("-k", "--keyword", action="append", help="has this exact keyword (case-insensitive), repeatable (AND)")
        s.add_argument("--direct", action="append", metavar="TAG",
                       help="has TAG itself but none of its sub-tags (files not filed further down), repeatable")

    s = sub.add_parser("search", aliases=["s"], help="search the index")
    add_filters(s)
    mg = s.add_mutually_exclusive_group()
    mg.add_argument("-S", "--semantic", action="store_true", help="semantic (vector) search over indexed content")
    mg.add_argument("--hybrid", action="store_true", help="hybrid text + semantic search (RRF)")
    s.add_argument("--sort", choices=list(db.SORTS), default="rank")
    s.add_argument("-n", "--limit", type=int, default=20)
    s.add_argument("--offset", type=int, default=0)
    s.add_argument("-c", "--count", action="store_true", help="print match count only")
    s.add_argument("--json", action="store_true")
    s.add_argument("--jsonl", action="store_true", help="one JSON object per line")
    s.add_argument("--fields", help="with --json/--jsonl: comma list, e.g. path,size,mtime_iso,snip")
    s.add_argument("-l", "--paths", action="store_true", help="paths only")
    s.add_argument("-0", "--null", action="store_true", help="with -l: NUL-separated (xargs -0)")
    s.add_argument("-v", "--verbose", action="store_true", help="show plugin")
    s.add_argument("--show-tags", action="store_true", help="print tags under each result")
    s.add_argument("--show-keywords", action="store_true", help="print keywords under each result")
    s.add_argument("--snippet-len", type=int, default=24, help="snippet size in tokens")
    s.add_argument("--no-snippet", action="store_true")
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("facet", aliases=["agg"], help="aggregate matches by ext/dir/plugin/status/year/month")
    add_filters(s)
    s.add_argument("-b", "--by", choices=list(db.FACETS), default="ext")
    s.add_argument("--depth", type=int, help="with --by dir: group by first N path components")
    s.add_argument("-n", "--limit", type=int, default=30)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_facet)

    s = sub.add_parser("show", help="show indexed metadata + content of one file")
    s.add_argument("path"); s.add_argument("--json", action="store_true")
    s.add_argument("--max-chars", type=int, default=4000)
    s.add_argument("--start", type=int, default=0, help="content char offset (paging)")
    s.add_argument("--full", action="store_true", help="whole content, no truncation")
    s.add_argument("-g", "--grep", help="print only content lines containing these terms (like grep -n)")
    s.add_argument("-C", "--context", type=int, default=0, help="context lines with --grep")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("index", help="scan storage and extract content (incremental, resumable)")
    s.add_argument("-j", "--concurrency", type=int)
    s.add_argument("--scan-only", action="store_true"); s.add_argument("--extract-only", action="store_true")
    s.add_argument("--retry-errors", action="store_true")
    s.add_argument("--limit", type=int, help="max files to extract this run")
    s.add_argument("--no-scan", action="store_true")
    s.add_argument("--newest-first", action="store_true")
    s.add_argument("--wait", action="store_true", help="wait for a running indexer instead of failing")
    s.add_argument("--no-thumbs", action="store_true", help="skip pre-generating thumbnails after extraction")
    s.add_argument("--no-keywords", action="store_true", help="skip LLM keyword generation (when enabled in config)")
    s.add_argument("--no-embed", action="store_true", help="skip embedding generation (when enabled in config)")
    s.add_argument("--trace", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_index)

    s = sub.add_parser("thumbs", help="pre-generate grid thumbnails for images/videos (newest first)")
    s.add_argument("-n", "--limit", type=int, help="max files this run")
    s.add_argument("--force", action="store_true", help="redo every thumbnail")
    s.add_argument("--status", action="store_true", help="only print how many are pending")
    s.add_argument("-v", "--verbose", action="store_true", help="print failures")
    s.add_argument("--one", nargs=4, metavar=("ID", "PATH", "MTIME", "SIZE"), help=argparse.SUPPRESS)  # web: one on-demand thumbnail
    s.set_defaults(fn=cmd_thumbs)

    sub.add_parser("status", help="index statistics").set_defaults(fn=cmd_status)
    s = sub.add_parser("errors", help="list extraction errors"); s.add_argument("-n", "--limit", type=int, default=50)
    s.set_defaults(fn=cmd_errors)
    s = sub.add_parser("plugins", help="list plugins and extension routing")
    s.add_argument("--json", action="store_true", help="machine-readable list (used by the web UI)")
    s.set_defaults(fn=cmd_plugins)
    s = sub.add_parser("reextract", help="queue files for extraction again (failed, or saved empty LLM results)")
    s.add_argument("scope", choices=["errors", "incomplete", "all"],
                   help="errors = status error; incomplete = 'done' but the plugin says the stored text is a failed "
                        "result (e.g. image_llm with only EXIF lines); all = everything not edited by hand")
    s.add_argument("--plugin", help="only files routed to this plugin")
    s.add_argument("-n", "--dry-run", action="store_true", help="only count")
    s.add_argument("--wait", action="store_true")
    s.set_defaults(fn=cmd_reextract)

    p = sub.add_parser("keywords", aliases=["kw"], help="LLM keywords derived from indexed content")
    ks = p.add_subparsers(dest="kw_cmd", required=True)
    s = ks.add_parser("show", help="keywords of one file"); s.add_argument("file"); s.add_argument("--json", action="store_true")
    s = ks.add_parser("top", help="most common keywords among matching files")
    add_filters(s); s.add_argument("-n", "--limit", type=int, default=50); s.add_argument("--json", action="store_true")
    ks.add_parser("status", help="counts: to do / done / error / manual")
    s = ks.add_parser("set", help="set a file's keywords by hand (no keywords = back to automatic)")
    s.add_argument("file"); s.add_argument("keywords", nargs="*")
    s = ks.add_parser("gen", help="generate keywords for one file now (also when disabled in config)"); s.add_argument("file")
    s = ks.add_parser("requeue", help="generate again: errors (default) or all (manual ones are kept)")
    s.add_argument("scope", nargs="?", default="errors", choices=["errors", "all"])
    s = ks.add_parser("run", help="generate keywords for files that have none (needs keywords.enabled or --force)")
    s.add_argument("-n", "--limit", type=int); s.add_argument("-v", "--verbose", action="store_true")
    s.add_argument("--force", action="store_true", help="run even with automatic generation off")
    p.set_defaults(fn=cmd_keywords)

    p = sub.add_parser("embed", aliases=["emb"], help="dense embeddings for semantic search")
    es = p.add_subparsers(dest="emb_cmd", required=True)
    es.add_parser("status", help="counts: to do / done / error + active model")
    s = es.add_parser("requeue", help="re-embed: errors (default) or all")
    s.add_argument("scope", nargs="?", default="errors", choices=["errors", "all"])
    s = es.add_parser("run", help="generate embeddings for files that have none (needs embeddings.enabled or --force)")
    s.add_argument("-n", "--limit", type=int); s.add_argument("-v", "--verbose", action="store_true")
    s.add_argument("--force", action="store_true", help="run even with automatic generation off")
    p.set_defaults(fn=cmd_embed)
    s = sub.add_parser("config", help="config helpers"); s.add_argument("action", choices=["path", "show"])
    s.set_defaults(fn=cmd_config)
    sub.add_parser("serve", help="run web UI + Inbox/extraction scheduler (run by svc-panel)").set_defaults(fn=cmd_serve)

    from . import cli_tags, cli_library, cli_storage
    cli_tags.register(sub, add_filters)
    cli_library.register(sub)
    cli_storage.register(sub)

    a = ap.parse_args(argv)
    cfg = config.ensure()
    try:
        a.fn(a, cfg)
    except BrokenPipeError:
        pass


if __name__ == "__main__":
    main()
