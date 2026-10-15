"""CLI for managed storage; shares the HTTP implementation."""
from . import db, storage
from .cli import out_json


def command(a, cfg):
    con = db.connect(cfg['db_path'])
    try:
        cmd = a.storage_cmd
        if cmd == 'info': result = storage.info(cfg, con)
        elif cmd == 'categories': result = storage.categories(cfg)
        elif cmd == 'inbox': result = storage.inbox_items(cfg, con)
        elif cmd == 'organize': result = storage.organize(cfg, con, [{'id': i, 'category': 'split' if a.split else a.category} for i in a.ids])
        elif cmd == 'rename': result = storage.rename(cfg, con, a.id, a.name)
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
    s = ss.add_parser('rename'); s.add_argument('id', type=int); s.add_argument('name')
    s = ss.add_parser('rebalance'); s.add_argument('--apply', action='store_true')
    p.set_defaults(fn=command)
