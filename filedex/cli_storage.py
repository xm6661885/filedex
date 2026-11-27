"""CLI for managed storage; shares the HTTP implementation."""
from . import db, storage
from .cli import out_json


def command(a, cfg):
    con = db.connect(cfg['db_path'])
    try:
        cmd = a.storage_cmd
        if cmd == 'add' and a.name and len(a.files) > 1:
            raise SystemExit('--name needs a single file')
        if cmd == 'info': result = storage.info(cfg, con)
        elif cmd == 'categories': result = storage.categories(cfg)
        elif cmd == 'inbox': result = storage.inbox_items(cfg, con)
        elif cmd == 'organize': result = storage.organize(cfg, con, [{'id': i, 'category': 'split' if a.split else a.category} for i in a.ids])
        elif cmd == 'add':
            result = [storage.add_file(cfg, con, f, a.name, a.tag or [], move=a.move, wait=a.wait) for f in a.files]
        elif cmd == 'rename': result = storage.rename(cfg, con, a.id, a.name)
        elif cmd == 'move': result = storage.move_to(cfg, con, a.ids, a.category)
        elif cmd == 'trash': result = storage.trash(cfg, con, a.ids)
        elif cmd == 'restore': result = storage.restore(cfg, con, a.ids)
        elif cmd == 'check': result = storage.check(cfg, con)
        elif cmd == 'rebalance': result = storage.rebalance(cfg, con) if a.apply else storage.rebalance_plan(cfg, con)
        out_json(result)
    finally:
        con.close()


def register(sub):
    p = sub.add_parser('storage', help='managed flat file store')
    ss = p.add_subparsers(dest='storage_cmd', required=True)
    for cmd in ('info', 'categories', 'inbox', 'check'):
        ss.add_parser(cmd)
    for cmd in ('organize', 'trash', 'restore'):
        s = ss.add_parser(cmd); s.add_argument('ids', nargs='+', type=int)
        if cmd == 'organize':
            group = s.add_mutually_exclusive_group()
            group.add_argument('-c', '--category'); group.add_argument('--split', action='store_true')
    s = ss.add_parser('add', help='import local files into Inbox (like an upload), optionally tagged')
    s.add_argument('files', nargs='+'); s.add_argument('-t', '--tag', action='append', help='repeatable')
    s.add_argument('--name', help='target file name (single file)'); s.add_argument('--move', action='store_true', help='move instead of copy')
    s.add_argument('--wait', type=int, default=600, help='seconds to wait for a running index/job (default 600)')
    s = ss.add_parser('rename'); s.add_argument('id', type=int); s.add_argument('name')
    s = ss.add_parser('move', help='move filed files into another flat category they fit (ids/tags kept)')
    s.add_argument('category'); s.add_argument('ids', nargs='+', type=int)
    s = ss.add_parser('rebalance'); s.add_argument('--apply', action='store_true')
    p.set_defaults(fn=command)
