"""CLI: `filedex tag`, `filedex rule`, `filedex suggest`."""
import argparse, json, sys

from . import db, tags
from .cli import file_id, filters, human, open_db, out_json


# ---------------------------------------------------------------- tag
def cmd_tag(a, cfg):
    act = a.tag_cmd
    if act in ("tree", "ls"):
        con = open_db(cfg)
        if act == "ls":
            rows = tags.listing(con, a.prefix or "", a.limit)
            if a.json: return out_json(rows)
            for r in rows:
                print(f"{r['count']:>7}  {r['name']}{'  (pinned)' if r['pinned'] else ''}{'  (favorite)' if r['fav'] else ''}")
            return
        flt = filters(a)

        def walk(parent, depth):
            t = tags.tree(con, parent, " ".join(a.query), **flt)
            for c in t["children"]:
                if c["count"] or a.all:
                    print(f"{'  ' * depth}{c['label']}  ({c['count']}, {human(c['size'])}){'  [hidden]' if c['hidden'] else ''}")
                    if c["has_children"] and (a.depth is None or depth + 1 < a.depth):
                        walk(c["name"], depth + 1)
            return t
        if a.json:
            return out_json(tags.tree(con, a.parent, " ".join(a.query), **flt))
        t = walk(a.parent, 0)
        if not a.parent:
            print(f"-- {t['total']} files match, {t['untagged']} untagged")
        return
    if act == "show":
        con = open_db(cfg)
        rows = tags.of_file(con, file_id(con, a.file))
        if a.json: return out_json(rows)
        for r in rows:
            src = ", ".join(s if not s.startswith("rule:") else "rule " + next(
                (x["name"] for x in r["rules"] if f"rule:{x['id']}" == s), s) for s in r["sources"])
            print(f"#{r['tag']}  [{src}]")
        return
    con = open_db(cfg, write=True)
    if act in ("add", "rm"):
        ids = [file_id(con, f) for f in a.files]
        r = tags.add(con, ids, a.tags) if act == "add" else tags.remove(con, ids, a.tags)
        con.commit()
        print(f"{'added' if act == 'add' else 'removed'}: {r}")
    elif act == "bulk":
        if not (a.add or a.remove):
            raise SystemExit("--add or --remove required")
        flt = {k: v for k, v in vars(a).items() if k in ("ext", "not_ext", "under", "exclude", "plugin", "status",
                                                         "min_size", "max_size", "after", "before", "regex") and v}
        if a.tag: flt["tag"] = a.tag
        if a.not_tag: flt["not_tag"] = a.not_tag
        if a.fast: flt["fast"] = True
        if a.tagged: flt["tagged"] = a.tagged == "yes"
        if a.direct: flt["direct"] = a.direct
        r = tags.bulk(con, " ".join(a.query), flt, a.add or [], a.remove or [], cap=a.cap)
        con.commit()
        print(json.dumps(r, ensure_ascii=False))
    elif act == "mv":
        tags.rename(con, a.old, a.new); con.commit(); print(f"{a.old} -> {a.new}")
    elif act == "move":
        new = tags.move(con, a.name, a.parent or ""); con.commit(); print(f"{a.name} -> {new}")
    elif act == "order":
        print(f"order under '{tags.reorder(con, a.names)}' set"); con.commit()
    elif act in ("hide", "show-tag"):
        for n in a.names:
            tags.set_meta(con, n, hidden=act == "hide")
        con.commit(); print("ok")
    elif act == "del":
        print(json.dumps(tags.delete(con, a.name), ensure_ascii=False)); con.commit()
    elif act == "fav":
        cur = [f["name"] for f in tags.favorites(con)]
        if a.set is not None:
            cur = a.set
        for n in a.add or []:
            n = db.norm_tag(n)
            if n.lower() not in (c.lower() for c in cur):
                cur.append(n)
        drop = {db.norm_tag(n).lower() for n in a.remove or []}
        cur = [c for c in cur if c.lower() not in drop]
        if a.set is not None or a.add or a.remove:
            tags.set_favorites(con, cur); con.commit()
        rows = tags.favorites(con)
        if a.json: return out_json(rows)
        for i, r in enumerate(rows, 1):
            print(f"{i:>3}. {r['name']}  ({r['count']})")
        if not rows:
            print("(no favorite tags)", file=sys.stderr)
    elif act == "meta":
        kw = {k: getattr(a, k) for k in ("color", "icon", "description") if getattr(a, k) is not None}
        if a.pin: kw["pinned"] = True
        if a.unpin: kw["pinned"] = False
        tags.set_meta(con, a.name, **kw); con.commit(); print("ok")
    elif act == "export":
        data = tags.export(con)
        out = open(a.out, "w", encoding="utf-8") if a.out else sys.stdout
        json.dump(data, out, ensure_ascii=False, indent=1)
        if a.out:
            out.close(); print(f"{len(data['files'])} files, {len(data['rules'])} rules -> {a.out}", file=sys.stderr)
    elif act == "import":
        r = tags.import_(con, json.load(open(a.file, encoding="utf-8")), with_rules=not a.no_rules)
        con.commit(); print(json.dumps(r, ensure_ascii=False))


# ---------------------------------------------------------------- rule
RULE_FILTER_ARGS = ("ext", "not_ext", "under", "exclude", "plugin", "min_size", "max_size", "after", "before", "regex")


def _rule_from_args(a):
    flt = {k: getattr(a, k) for k in RULE_FILTER_ARGS if getattr(a, k, None)}
    if a.tag: flt["tag"] = a.tag
    if a.not_tag: flt["not_tag"] = a.not_tag
    if a.fast: flt["field"] = "fast"
    elif a.field and a.field != "all": flt["field"] = a.field
    return {"id": a.id, "name": a.name, "query": " ".join(a.query), "filters": flt, "tags": a.add,
            "enabled": not a.disabled}


def _print_rule(r):
    state = "" if r["enabled"] else " (disabled)"
    print(f"[{r['id']}] {r['name']}{state}  -> {'  '.join('#' + t for t in r['tags'])}")
    q = f"q={r['query']!r} " if r["query"] else ""
    print(f"      {q}{json.dumps(r['filters'], ensure_ascii=False)}  matched={r['last_count']} links={r['links']}")


def cmd_rule(a, cfg):
    act = a.rule_cmd
    if act == "ls":
        con = open_db(cfg)
        rules = tags.rules_list(con)
        if a.json: return out_json(rules)
        for r in rules:
            _print_rule(r)
        if not rules:
            print("(no rules)", file=sys.stderr)
        return
    if act == "preview":
        con = open_db(cfg)
        r = tags.preview_rule(con, _rule_from_args(a))
        print(f"{r['count']} files match; sample:")
        for x in r["sample"]:
            print(f"  {x['path']}  -> {'  '.join('#' + t for t in x['tags'])}")
        return
    con = open_db(cfg, write=True)
    if act == "add":
        if a.dry_run:
            r = tags.preview_rule(con, _rule_from_args(a))
            print(f"{r['count']} files would be tagged; sample:")
            for x in r["sample"]:
                print(f"  {x['path']}  -> {'  '.join('#' + t for t in x['tags'])}")
            return
        rid = tags.save_rule(con, _rule_from_args(a)); con.commit()
        print(json.dumps(tags.run_rules(con, [rid]), ensure_ascii=False))
    elif act in ("enable", "disable"):
        con.execute("UPDATE rules SET enabled=? WHERE id=?", (int(act == "enable"), a.id)); con.commit()
        print(json.dumps(tags.run_rules(con, [a.id]), ensure_ascii=False))
    elif act == "rm":
        print(f"removed {tags.delete_rule(con, a.id)} links"); con.commit()
    elif act == "run":
        for r in tags.run_rules(con, a.ids or None):
            print(json.dumps(r, ensure_ascii=False))


# ---------------------------------------------------------------- suggest
def cmd_suggest(a, cfg):
    act = a.sug_cmd
    if act == "ls":
        con = open_db(cfg)
        r = tags.pending(con, a.limit, 0)
        if a.json: return out_json(r)
        for f in r["files"]:
            print(f"[{f['id']}] {f['path']}")
            print("      " + "  ".join(("#" if t["exists"] else "+#") + t["tag"] for t in f["tags"]))
        print(f"-- {r['total']} files with pending suggestions (+# = new tag)", file=sys.stderr)
        return
    if act == "run":
        con = open_db(cfg)
        if a.files:
            ids = [file_id(con, f) for f in a.files]
        elif a.query or a.tag or a.under or a.ext:
            ids = [r[0] for r in db.match_rows(con, " ".join(a.query), "f.id", limit=a.limit, **filters(a))]
        else:
            ids = tags.suggest_candidates(con, a.limit, untagged_only=not a.all)
        con.close()
        print(f"asking LLM for {len(ids)} files…", file=sys.stderr)
        r = tags.suggest(cfg, ids, log=lambda m: print(m, flush=True))
        print(json.dumps(r, ensure_ascii=False))
        return
    con = open_db(cfg, write=True)
    fid = file_id(con, a.file) if a.file else None
    if fid is None and not a.tags:
        raise SystemExit("give a FILE and/or --tags")
    n = tags.resolve_suggestions(con, act == "accept", fid, a.tags)
    con.commit()
    print(f"{act}ed {n}")


def register(sub, add_filters):
    p = sub.add_parser("tag", help="tags: virtual folders, manual tagging, rename/merge, export")
    ts = p.add_subparsers(dest="tag_cmd", required=True)
    s = ts.add_parser("tree", help="tag tree with counts (optionally within a search)")
    add_filters(s)
    s.add_argument("-p", "--parent", help="start below this tag")
    s.add_argument("-d", "--depth", type=int, help="max depth")
    s.add_argument("-a", "--all", action="store_true", help="also show tags with 0 matches")
    s.add_argument("--json", action="store_true")
    s = ts.add_parser("ls", help="flat tag list (autocomplete)")
    s.add_argument("prefix", nargs="?"); s.add_argument("-n", "--limit", type=int, default=500)
    s.add_argument("--json", action="store_true")
    s = ts.add_parser("show", help="tags of one file and why they are there"); s.add_argument("file")
    s.add_argument("--json", action="store_true")
    s = ts.add_parser("add", help="tag files: filedex tag add FILE... -t TAG [-t TAG]")
    s.add_argument("files", nargs="+", help="paths or file ids"); s.add_argument("-t", "--tags", action="append", required=True)
    s = ts.add_parser("rm", help="remove manual/import/llm tags from files")
    s.add_argument("files", nargs="+"); s.add_argument("-t", "--tags", action="append", required=True)
    s = ts.add_parser("bulk", help="add/remove tags on every file matching a search")
    add_filters(s)
    s.add_argument("--add", action="append", metavar="TAG"); s.add_argument("--remove", action="append", metavar="TAG")
    s.add_argument("--cap", type=int, default=20000, help="refuse if more files match")
    s = ts.add_parser("mv", help="rename/move a tag subtree (merges if target exists; rules updated)")
    s.add_argument("old"); s.add_argument("new")
    s = ts.add_parser("move", help="make a tag (with its subtree) a child of PARENT; omit PARENT for top level")
    s.add_argument("name"); s.add_argument("parent", nargs="?")
    s = ts.add_parser("order", help="manual order of sibling tags: filedex tag order A B C (others follow by count)")
    s.add_argument("names", nargs="+")
    s = ts.add_parser("hide", help="fold tags away in the web sidebar"); s.add_argument("names", nargs="+")
    s = ts.add_parser("show-tag", help="undo hide"); s.add_argument("names", nargs="+")
    s = ts.add_parser("del", help="delete a tag and its sub-tags everywhere"); s.add_argument("name")
    s = ts.add_parser("fav", help="favorite tags (offered first when tagging); no options = list")
    s.add_argument("--add", action="append", metavar="TAG", help="append to the list")
    s.add_argument("--remove", action="append", metavar="TAG")
    s.add_argument("--set", nargs="*", metavar="TAG", help="replace the whole list in this order")
    s.add_argument("--json", action="store_true")
    s = ts.add_parser("meta", help="set color/icon/description, pin (keep when empty)")
    s.add_argument("name"); s.add_argument("--color"); s.add_argument("--icon"); s.add_argument("--description")
    s.add_argument("--pin", action="store_true"); s.add_argument("--unpin", action="store_true")
    s = ts.add_parser("export", help="JSON backup of tags/manual links/rules"); s.add_argument("-o", "--out")
    s = ts.add_parser("import", help="merge a JSON export"); s.add_argument("file")
    s.add_argument("--no-rules", action="store_true")
    p.set_defaults(fn=cmd_tag)

    p = sub.add_parser("rule", help="tag rules: saved searches that keep tags in sync")
    rs = p.add_subparsers(dest="rule_cmd", required=True)
    s = rs.add_parser("ls", help="list rules"); s.add_argument("--json", action="store_true")
    for name, hlp in (("add", "create (or --id N to update) a rule and run it"), ("preview", "dry-run a rule")):
        s = rs.add_parser(name, help=hlp)
        add_filters(s)
        s.add_argument("-N", "--name", required=True)
        s.add_argument("--add", action="append", required=True, metavar="TAG",
                       help="tag template, repeatable; {1}..{9} {dir} {parent} {name} {stem} {ext} {year} {month}")
        s.add_argument("--id", type=int, help="update this rule")
        s.add_argument("--disabled", action="store_true")
        s.add_argument("--dry-run", action="store_true", help=argparse.SUPPRESS if name == "preview" else "same as preview")
    for name in ("enable", "disable", "rm"):
        s = rs.add_parser(name); s.add_argument("id", type=int)
    s = rs.add_parser("run", help="recompute (all or given) rules"); s.add_argument("ids", nargs="*", type=int)
    p.set_defaults(fn=cmd_rule)

    p = sub.add_parser("suggest", help="LLM tag suggestions (reviewed before they apply)")
    ss = p.add_subparsers(dest="sug_cmd", required=True)
    s = ss.add_parser("run", help="ask the LLM about files (default: recent untagged files with content)")
    add_filters(s)
    s.add_argument("--files", nargs="*", help="specific files/ids")
    s.add_argument("-n", "--limit", type=int, default=20)
    s.add_argument("--all", action="store_true", help="include already tagged files")
    s = ss.add_parser("ls", help="pending suggestions"); s.add_argument("-n", "--limit", type=int, default=50)
    s.add_argument("--json", action="store_true")
    for name in ("accept", "reject"):
        s = ss.add_parser(name, help=f"{name} pending suggestions of a file, or a tag on all files")
        s.add_argument("file", nargs="?"); s.add_argument("-t", "--tags", action="append")
    p.set_defaults(fn=cmd_suggest)
