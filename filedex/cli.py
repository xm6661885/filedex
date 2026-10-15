"""filedex command line."""
import argparse, datetime, fcntl, json, os, signal, sys, time

from . import config, db, plugins
from .indexer import Indexer


def lock_path(cfg):
    return cfg["db_path"] + ".lock"


def acquire_lock(cfg, wait=False):
    """Only one indexer at a time (CLI or daemon). Returns fd or None."""
    os.makedirs(os.path.dirname(cfg["db_path"]), exist_ok=True)
    fd = os.open(lock_path(cfg), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        return fd
    except BlockingIOError:
        os.close(fd)
        return None


def parse_time(s):
    """'2026-01-01', '2026-01-01 12:00', or relative '7d' '12h' '30m'."""
    if s is None:
        return None
    s = s.strip()
    unit = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
    if s[-1:] in unit and s[:-1].replace(".", "").isdigit():
        return time.time() - float(s[:-1]) * unit[s[-1]]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(s, fmt).timestamp()
        except ValueError:
            pass
    raise SystemExit(f"bad time: {s}")


def parse_size(s):
    if s is None:
        return None
    s = s.strip().upper().rstrip("B")
    mult = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}
    if s[-1:] in mult:
        return int(float(s[:-1]) * mult[s[-1]])
    return int(s)


def human(n):
    for u in ("B", "K", "M", "G", "T"):
        if n < 1024 or u == "T":
            return f"{n:.0f}{u}" if u == "B" else f"{n:.1f}{u}"
        n /= 1024


def filters(a):
    hc = {"yes": True, "no": False}.get(a.content)
    return dict(ext=a.ext, not_ext=a.not_ext, under=a.under, exclude=a.exclude,
                min_size=parse_size(a.min_size), max_size=parse_size(a.max_size),
                after=parse_time(a.after), before=parse_time(a.before),
                field="fast" if a.fast else a.field, plugin=a.plugin, status=a.status,
                include_dirs=a.dirs, dirs_only=a.dirs_only, regex=a.regex, has_content=hc)


def open_db(cfg):
    if not os.path.exists(cfg["db_path"]):
        raise SystemExit("index not built yet: run `filedex index`")
    return db.connect(cfg["db_path"], readonly=True)


def cmd_search(a, cfg):
    con = open_db(cfg)
    if a.count:
        _, total = db.search(con, " ".join(a.query), limit=0, count_cap=10 ** 9, **filters(a))
        print(total); return
    rows = db.search(con, " ".join(a.query), limit=a.limit, offset=a.offset, sort=a.sort,
                     snippet_len=a.snippet_len, **filters(a))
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


def cmd_show(a, cfg):
    con = db.connect(cfg["db_path"], readonly=True)
    p = os.path.abspath(os.path.expanduser(a.path))
    r = con.execute("SELECT f.*, fts.body FROM files f LEFT JOIN fts ON fts.rowid=f.id WHERE f.path=?",
                    (p,)).fetchone()
    if not r:
        raise SystemExit("not indexed: " + p)
    d = dict(r)
    body = d.pop("body") or ""
    if a.json:
        d["body"] = body if a.full else body[a.start:a.start + a.max_chars]
        d["body_chars"] = len(body)
        print(json.dumps(d, ensure_ascii=False, indent=1)); return
    for k in ("path", "size", "mtime", "plugin", "status", "error", "indexed_at"):
        v = d[k]
        if k in ("mtime", "indexed_at") and v:
            v = datetime.datetime.fromtimestamp(v).isoformat(timespec="seconds")
        if k == "size":
            v = f"{v} ({human(v)})"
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
    if a.root:
        cfg["roots"] = [os.path.abspath(os.path.expanduser(r)) for r in a.root]
        if not a.yes_partial:
            raise SystemExit("--root replaces configured roots and files outside it will be "
                             "REMOVED from the index; add --yes-partial to confirm")
    fd = acquire_lock(cfg, wait=a.wait)
    if fd is None:
        raise SystemExit("another indexer is running (the daemon?). Use --wait, or "
                         "`systemctl --user restart filedex` / web UI to trigger a rescan.")
    ix = Indexer(cfg, log=lambda m: print(m, flush=True)) if a.trace else Indexer(cfg)
    if a.trace:  # per-file lines on stdout (web console reads them)
        ix.trace = lambda m: print(m, flush=True)
    signal.signal(signal.SIGINT, lambda *_: ix.stop.set())
    signal.signal(signal.SIGTERM, lambda *_: ix.stop.set())
    s = ix.run(scan=not a.extract_only, extract=not a.scan_only, limit=a.limit,
               retry_errors=a.retry_errors)
    print(json.dumps(s, ensure_ascii=False))


def cmd_status(a, cfg):
    if not os.path.exists(cfg["db_path"]):
        print("no index yet"); return
    con = db.connect(cfg["db_path"], readonly=True)
    st = db.stats(con)
    fd = acquire_lock(cfg)
    st["indexer_running"] = fd is None
    if fd is not None:
        os.close(fd)
    for k in ("last_scan_start", "last_scan_end"):
        if st.get(k):
            st[k] = datetime.datetime.fromtimestamp(float(st[k])).isoformat(timespec="seconds")
    st["db_size"] = human(os.path.getsize(cfg["db_path"]))
    st["total_size"] = human(st["total_size"])
    st["roots"] = cfg["roots"]
    print(json.dumps(st, ensure_ascii=False, indent=1))


def cmd_errors(a, cfg):
    con = db.connect(cfg["db_path"], readonly=True)
    for r in con.execute("SELECT path, plugin, error FROM files WHERE status='error' LIMIT ?", (a.limit,)):
        print(f"{r['path']}\t{r['plugin']}\t{r['error']}")


def cmd_plugins(a, cfg):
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
        c = json.loads(json.dumps(cfg))
        for name, keys in plugins.secret_keys(cfg).items():
            p = c.get("plugins", {}).get(name, {})
            for k in keys:
                if p.get(k):
                    p[k] = "***"
        c["web"]["password"] = "***"; c["web"]["secret"] = "***"
        print(json.dumps(c, ensure_ascii=False, indent=1))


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
        s.add_argument("-f", "--field", choices=["all", "name", "path", "content", "fast"], default="all")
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

    s = sub.add_parser("search", aliases=["s"], help="search the index")
    add_filters(s)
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

    s = sub.add_parser("index", help="scan roots and extract content (incremental, resumable)")
    s.add_argument("-j", "--concurrency", type=int)
    s.add_argument("--scan-only", action="store_true"); s.add_argument("--extract-only", action="store_true")
    s.add_argument("--retry-errors", action="store_true")
    s.add_argument("--limit", type=int, help="max files to extract this run")
    s.add_argument("--root", action="append", help="override roots for this run")
    s.add_argument("--yes-partial", action="store_true")
    s.add_argument("--wait", action="store_true", help="wait for a running indexer instead of failing")
    s.add_argument("--trace", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_index)

    sub.add_parser("status", help="index statistics").set_defaults(fn=cmd_status)
    s = sub.add_parser("errors", help="list extraction errors"); s.add_argument("-n", "--limit", type=int, default=50)
    s.set_defaults(fn=cmd_errors)
    sub.add_parser("plugins", help="list plugins and extension routing").set_defaults(fn=cmd_plugins)
    s = sub.add_parser("config", help="config helpers"); s.add_argument("action", choices=["path", "show"])
    s.set_defaults(fn=cmd_config)
    sub.add_parser("serve", help="run web UI + periodic indexer (systemd)").set_defaults(fn=cmd_serve)

    a = ap.parse_args(argv)
    cfg = config.ensure()
    try:
        a.fn(a, cfg)
    except BrokenPipeError:
        pass


if __name__ == "__main__":
    main()
