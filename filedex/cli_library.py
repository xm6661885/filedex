"""CLI: `filedex library`, `filedex token`, `filedex views`, `filedex llm`."""
import json, os

from . import library, llm, tokens, views
from .cli import acquire_lock, human, out_json


def _specs(a, cfg):
    if a.rebalance:
        return None
    specs = []
    if a.spec:
        data = json.load(open(a.spec, encoding="utf-8"))
        specs += data["sources"] if isinstance(data, dict) else data
    if a.inbox:
        specs.append(library.inbox_spec(cfg))
    if a.auto:
        specs += library.auto_specs(cfg)
    for p in a.path or []:
        specs.append({"path": p, "mode": "move" if a.move else "copy", "tags": a.tag or [],
                      "unmapped": ["合集/{dir}"] if a.folder_tags else []})
    if not specs:
        raise SystemExit("nothing to do: give --spec FILE, --inbox, --auto, --rebalance or PATH")
    return specs


def _print_plan(p, show):
    s = library.summary(p)
    for cat, c in sorted(s["categories"].items()):
        extra = ", ".join(f"{k} {v}" for k, v in (("trees", c["trees"]), ("dedupe", c["dedupe"]),
                                                    ("renamed", c["renamed"])) if v)
        print(f"{cat:12} {c['files']:>7} files {human(c['bytes']):>8}" + (f"  ({extra})" if extra else ""))
    print(f"-- {s['ops']} ops, copy {human(s['copy_bytes'])}; skipped: "
          + ", ".join(f"{k} {v}" for k, v in s["skipped"].items() if v))
    for o in p["ops"][:show]:
        t = "  #" + " #".join(o["tags"]) if o["tags"] else ""
        print(f"  [{o['op']}] {o['src']}\n      -> {o['dst']}{t}")
    if len(p["ops"]) > show:
        print(f"  … {len(p['ops']) - show} more (--show N, or --json)")


def cmd_library(a, cfg):
    act = a.lib_cmd
    if act == "status":
        st = library.status(cfg)
        if a.json or not st.get("enabled"):
            return out_json(st)
        print(f"root {st['root']}  inbox {st['inbox']}  auto_organize={st['auto_organize']}")
        if st.get("warning"):
            print("WARNING:", st["warning"])
        for c in st["categories"]:
            print(f"  {c['name']:12} {c['files']:>7} files {human(c['size']):>8}{'' if c['exists'] else '  (missing)'}")
        for j in st["journals"][:5]:
            print(f"  journal {j['name']} ({j['ops']} ops{', undone' if j['undone'] else ''})")
        return
    if act == "init":
        library.ensure_dirs(cfg)
        print("created", ", ".join(c["name"] for c in library.categories(cfg)), "+", library.inbox(cfg))
        library.check_roots(cfg)
        return
    if act == "journals":
        for j in library.journals(cfg):
            print(f"{j['name']}  {j['ops']} ops{'  (undone)' if j['undone'] else ''}")
        return
    if act in ("plan", "apply"):
        p = library.rebalance(cfg) if a.rebalance else library.plan(cfg, _specs(a, cfg), settle_minutes=a.settle)
        if a.json:
            return out_json(p)
        if act == "plan" or not p["ops"]:
            _print_plan(p, a.show)
            if a.save:
                json.dump(p, open(a.save, "w", encoding="utf-8"), ensure_ascii=False)
                print(f"plan saved to {a.save}")
            return
    fd = acquire_lock(cfg, wait=getattr(a, "wait", False))
    if fd is None:
        raise SystemExit("another indexer/library job is running (use --wait)")
    try:
        if act == "apply":
            _print_plan(p, 0)
            r = library.apply(cfg, p["ops"], log=lambda m: print(m, flush=True) if a.verbose or m.startswith(("[error]", "library:")) else None)
        elif act == "undo":
            r = library.undo(cfg, a.journal, log=lambda m: print(m, flush=True))
        print(json.dumps(r, ensure_ascii=False))
    finally:
        os.close(fd)


def cmd_token(a, cfg):
    if a.tok_cmd == "create":
        t = tokens.create(a.name)
        print(f"id {t['id']} ({t['name']})\n{t['token']}\n(shown once — use as `Authorization: Bearer <token>`)")
    elif a.tok_cmd == "ls":
        for t in tokens.listing():
            print(f"{t['id']}  {t['name']}  last used: {t['last_used'] or '-'}")
    elif a.tok_cmd == "revoke":
        print("revoked" if tokens.revoke(a.id) else "no such token")


def cmd_views(a, cfg):
    print(json.dumps(views.export(cfg), ensure_ascii=False))


def cmd_llm(a, cfg):
    if a.llm_cmd == "ls":
        d = cfg["llm"].get("default")
        for name, p in cfg["llm"]["providers"].items():
            ok = llm.check({**p, "provider": name})
            print(f"{'*' if name == d else ' '} {name:12} {p.get('base_url') or '-'}  model={p.get('model') or '-'}"
                  f"  key={'set' if p.get('api_key') else '-'}{'  ! ' + ok if ok else ''}")
        users = {"agent": cfg.get("agent"), "suggest": cfg.get("suggest")}
        for n, pc in cfg.get("plugins", {}).items():
            if "provider" in pc or "model" in pc:
                users[f"plugin {n}"] = pc
        for n, u in users.items():
            u = u or {}
            print(f"  {n:18} -> provider={u.get('provider') or '(default)'} model={u.get('model') or '(provider)'}")
    elif a.llm_cmd == "test":
        s = llm.resolve(cfg, {"provider": a.provider, "model": a.model})
        print(f"{s['provider']}: {s['base_url']} model={s['model']}")
        print(llm.chat({**s, "retries": 1}, "回复 OK 两个字母即可。", max_tokens=16))


def register(sub):
    p = sub.add_parser("library", aliases=["lib"], help="flat-by-type library: import/organize/undo")
    ls = p.add_subparsers(dest="lib_cmd", required=True)
    s = ls.add_parser("status"); s.add_argument("--json", action="store_true")
    ls.add_parser("init", help="create category folders + Inbox")
    ls.add_parser("journals", help="list apply journals (for undo)")
    for name in ("plan", "apply"):
        s = ls.add_parser(name, help="dry run (plan) or execute (apply)")
        s.add_argument("path", nargs="*", help="ad-hoc source paths (copy unless --move)")
        s.add_argument("--spec", help="JSON file: list of source specs (see docs/LIBRARY.md)")
        s.add_argument("--inbox", action="store_true", help="file the Inbox")
        s.add_argument("--auto", action="store_true", help="Inbox + library.sources")
        s.add_argument("--rebalance", action="store_true", help="refile category folders after categories changed")
        s.add_argument("--move", action="store_true", help="ad-hoc paths: move instead of copy")
        s.add_argument("-t", "--tag", action="append", help="ad-hoc paths: tag every file")
        s.add_argument("--folder-tags", action="store_true", help="ad-hoc paths: tag 合集/<subfolder>")
        s.add_argument("--settle", type=float, help="override settle minutes")
        s.add_argument("--show", type=int, default=20, help="ops to print")
        s.add_argument("--json", action="store_true")
        s.add_argument("--save", help="plan: also save JSON")
        s.add_argument("-v", "--verbose", action="store_true", help="apply: print every op")
        s.add_argument("--wait", action="store_true", help="wait for a running indexer")
    s = ls.add_parser("undo", help="reverse an apply (journal name from `journals`)"); s.add_argument("journal")
    p.set_defaults(fn=cmd_library)

    p = sub.add_parser("token", help="API tokens for apps/scripts (Authorization: Bearer)")
    ts = p.add_subparsers(dest="tok_cmd", required=True)
    s = ts.add_parser("create"); s.add_argument("name")
    ts.add_parser("ls")
    s = ts.add_parser("revoke"); s.add_argument("id")
    p.set_defaults(fn=cmd_token)

    sub.add_parser("views", help="regenerate the symlink tag tree in views.dir").set_defaults(fn=cmd_views)

    p = sub.add_parser("llm", help="LLM providers (shared by agent, plugins, suggestions)")
    lsub = p.add_subparsers(dest="llm_cmd", required=True)
    lsub.add_parser("ls")
    s = lsub.add_parser("test"); s.add_argument("provider", nargs="?"); s.add_argument("--model")
    p.set_defaults(fn=cmd_llm)
