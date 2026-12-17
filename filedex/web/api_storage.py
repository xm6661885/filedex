"""Managed storage routes; request/auth plumbing delegates all mutations to storage."""
from .. import storage, views
from .server import HttpError, S, ro, route, rw


def _call(fn, *args, write=False, **kwargs):
    con = rw() if write else ro()
    try:
        return fn(S.cfg, con, *args, **kwargs)
    finally:
        con.close()


@route('GET', '/api/storage')
def info(req):
    return _call(storage.info)


@route('POST', '/api/storage/categories', auth='session')
def categories(req):
    out = _call(storage.save_categories, req.b('categories'), write=True)
    S.reload()
    return out


@route('GET', '/api/storage/rebalance')
def rebalance_plan(req):
    return _call(storage.rebalance_plan)


@route('POST', '/api/storage/rebalance', auth='session')
def rebalance(req):
    S.start_job('rebalance', lambda stop, log: _call(storage.rebalance, stop=stop, locked=True, write=True))
    return {'ok': True}


@route('GET', '/api/inbox')
def inbox(req):
    return _call(storage.inbox_items, sort=req.q('sort', 'mtime'), offset=req.qint('offset', 0, 0), limit=req.qint('limit', 100, 1, 500))


@route('POST', '/api/inbox/organize')
def organize(req):
    out = _call(storage.organize, req.b('items', []), req.b('tags', []), all=req.b('all') is True, write=True)
    S.wake.set()
    return out


def _scoped(req, ids):
    if req.scope:
        con = ro()
        try:
            req.check_ids(con, ids)
        finally:
            con.close()


@route('POST', '/api/rename', scoped=True)
def rename(req):
    _scoped(req, [int(req.b('id'))])
    return _call(storage.rename, req.b('id'), req.b('name'), write=True)


@route('POST', '/api/move', scoped=True)
def move(req):
    """{ids, category} -> {moved, errors}: filed files into another flat category they fit."""
    _scoped(req, [int(i) for i in req.b('ids', [])])
    out = _call(storage.move_to, req.b('ids', []), req.b('category'), write=True)
    S.wake.set()
    return out


@route('GET', '/api/trash')
def trash_list(req):
    return _call(storage.trash_items, offset=req.qint('offset', 0, 0), limit=req.qint('limit', 100, 1, 500))


@route('POST', '/api/trash', scoped=True)
def trash(req):
    _scoped(req, [int(i) for i in req.b('ids', [])])
    return _call(storage.trash, req.b('ids', []), write=True)


@route('POST', '/api/trash/restore')
def restore(req):
    return _call(storage.restore, req.b('ids', []), write=True)


@route('POST', '/api/trash/empty', auth='session')
def empty(req):
    return _call(storage.empty_trash, req.b('ids'), all=req.b('all') is True, write=True)


@route('GET', '/api/storage/check')
def check(req):
    return _call(storage.check)


@route('POST', '/api/storage/fix', auth='session')
def fix(req):
    return _call(storage.fix, req.b('paths', []), write=True)


@route('POST', '/api/views/export')
def views_export(req):
    if not S.cfg.get('views', {}).get('dir'):
        raise HttpError(400, 'views.dir is not configured')
    return views.export(S.cfg)
