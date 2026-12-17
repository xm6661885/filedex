"""Managed store. All public mutations own the bulk lock (or accept locked=True).

Moves use rename and preserve database ids.
Filesystem checks use real paths and reject symlinks and internal paths.
"""
import functools
import os
import secrets
import shutil
import time

from . import config, db, tags, util
from .indexer import Indexer, drop_rows


def root(cfg):
    return os.path.realpath(os.path.expanduser(cfg['storage']['root']))


def is_available(cfg):
    """True when the configured storage root directory is currently mounted/accessible."""
    return os.path.isdir(root(cfg))


def categories(cfg):
    return cfg['storage']['categories']


def inbox(cfg):
    return os.path.join(root(cfg), cfg['storage']['inbox'])


def fits(cfg, c, filename):
    """The file may stay in flat category c: its extension routes there, or c lists it under
    `accept` (extensions it also holds when filed by hand, e.g. sound effects apart from Music)."""
    return category_for_name(cfg, filename) == c['name'] or os.path.splitext(filename)[1].lower() in c.get('accept', [])


def category_for_name(cfg, filename):
    ext = os.path.splitext(filename)[1].lower()
    for c in categories(cfg):
        if not c.get('dirs') and ext in c.get('ext', []):
            return c['name']
    return next(c['name'] for c in categories(cfg) if c.get('default'))


def category_of_path(cfg, path):
    p, r = os.path.abspath(path), root(cfg)
    if not p.startswith(r + os.sep):
        return None
    name = os.path.relpath(p, r).split(os.sep)[0]
    return name if name in [c['name'] for c in categories(cfg)] + [cfg['storage']['inbox']] else None


def valid_name(name):
    if not isinstance(name, str) or not name.strip() or name.startswith('.') or any(c in name for c in '/\\\0') or len(name.encode()) > 240 or any(ord(c) < 32 for c in name):
        raise ValueError('Invalid name')
    return name


def confined(cfg, path, internal=False):
    p = os.path.abspath(path)
    r = root(cfg)
    if os.path.realpath(p) != p or not p.startswith(r + '/'):
        raise PermissionError('Path is outside storage root or contains a symlink')
    if not internal and any(s.startswith('.fdx-') for s in os.path.relpath(p, r).split('/')):
        raise PermissionError('Internal directories are off limits')
    return p


def free_name(directory, name, claimed=None):
    valid_name(name)
    claimed = claimed if claimed is not None else set()
    stem, ext = os.path.splitext(name)
    p, n = os.path.join(directory, name), 2
    while os.path.lexists(p) or p in claimed:
        p = os.path.join(directory, f'{stem} ({n}){ext}'); n += 1
    claimed.add(p)
    return p


def mutation(fn):
    @functools.wraps(fn)
    def wrapped(cfg, con, *args, locked=False, **kwargs):
        fd = None if locked else util.acquire_lock(cfg)
        if not locked and fd is None:
            raise BlockingIOError('Another job is running')
        try:
            return fn(cfg, con, *args, **kwargs)
        except Exception:
            con.rollback()
            raise
        finally:
            if fd is not None:
                os.close(fd)
    return wrapped


@mutation
def ensure_dirs(cfg, con):
    """Create the fixed managed layout without changing configuration or scanning files."""
    config.validate_categories(categories(cfg), cfg['storage']['inbox'])
    os.makedirs(root(cfg), exist_ok=True)
    ix = Indexer(cfg, log=lambda m: None)
    for name in [cfg['storage']['inbox']] + [c['name'] for c in categories(cfg)]:
        p = confined(cfg, os.path.join(root(cfg), name))
        os.makedirs(p, exist_ok=True)
        ix.register_dir(con, p)
    con.commit()


def _ids(ids):
    if not isinstance(ids, (list, tuple)) or len(ids) > 20000 or any(type(i) is not int or i <= 0 for i in ids):
        raise ValueError('ids must be a list of at most 20000 positive integers')
    return list(dict.fromkeys(ids))


def _tree(path):
    return (path, path + '/', path + '0')


def _item(cfg, con, fid, trashed=False):
    _ids([fid])
    r = con.execute('SELECT * FROM files WHERE id=?', (int(fid),)).fetchone()
    if not r or bool(r['trashed'] is not None) != trashed:
        raise KeyError('File not found')
    confined(cfg, r['path'], internal=trashed)
    if trashed:
        if not r["path"].startswith(os.path.join(root(cfg), ".fdx-trash") + "/"):
            raise PermissionError("Not in the trash")
        if not _top_trash(con, r):
            raise ValueError('Select a top-level trash item')
    elif r['path'] in [inbox(cfg)] + [os.path.join(root(cfg), c['name']) for c in categories(cfg)]:
        raise ValueError('Cannot operate on Inbox or category folders')
    return r


def _move(cfg, con, src, dst, trash_state=None):
    confined(cfg, src, internal=True); confined(cfg, dst, internal=True)
    if os.path.lexists(dst):
        raise FileExistsError('Target name already exists')
    ix = Indexer({**cfg, 'follow_symlinks': False}, log=lambda m: None)
    is_dir = os.path.isdir(src)
    if not con.execute('SELECT 1 FROM files WHERE path=?', (src,)).fetchone():
        (ix.register_dir if is_dir else ix.register)(con, src)
    # Register externally written descendants before relocating a folder.
    if is_dir:
        for p, _, _, d in ix._walk(src):
            (ix.register_dir if d else ix.register)(con, p)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.rename(src, dst)
    try:
        ix.relocate(con, src, dst)
        if trash_state is not None:
            stamp, original = trash_state
            con.execute("UPDATE files SET trashed=?,trash_from=CASE WHEN ? IS NULL THEN NULL ELSE ? || substr(path,?) END WHERE path=? OR (path>=? AND path<?)",
                        (stamp, original, original, len(dst) + 1, *_tree(dst)))
        con.commit()
    except Exception:
        con.rollback()
        try:
            if os.path.lexists(dst) and not os.path.lexists(src):
                os.rename(dst, src)
        except OSError:
            pass
        raise
    return con.execute('SELECT id FROM files WHERE path=?', (dst,)).fetchone()[0]


@mutation
def place(cfg, con, src, name, directory=None, tag_names=()):
    """Publish a staged upload into Inbox and register all parent dirs."""
    directory = directory or inbox(cfg)
    confined(cfg, directory)
    if directory != inbox(cfg) and not directory.startswith(inbox(cfg) + '/'):
        raise PermissionError('Uploads can only go to Inbox')
    os.makedirs(directory, exist_ok=True)
    ix = Indexer(cfg, log=lambda m: None)
    cur = directory
    while cur.startswith(inbox(cfg)):
        ix.register_dir(con, cur)
        if cur == inbox(cfg): break
        cur = os.path.dirname(cur)
    dst = free_name(directory, name)
    fid = _move(cfg, con, src, dst)
    if tag_names:
        # inside an uploaded folder the tags go on its top folder (inherited by its contents)
        top = os.path.join(inbox(cfg), os.path.relpath(directory, inbox(cfg)).split(os.sep)[0]) if directory != inbox(cfg) else None
        tid = con.execute('SELECT id FROM files WHERE path=? AND is_dir=1', (top,)).fetchone() if top else None
        tags.add(con, [tid[0] if tid else fid], list(tag_names), 'manual')
    con.commit()
    return {'ok': True, 'id': fid, 'path': dst}


def add_file(cfg, con, src, name=None, tag_names=(), move=False, wait=600):
    """Import a local file into Inbox (like an upload) for scripts; waits up to `wait`s for the bulk lock."""
    if not os.path.isfile(src) or os.path.islink(src):
        raise ValueError(f'Not a regular file: {src}')
    name = valid_name(name or os.path.basename(src))
    names = [db.norm_tag(t) for t in tag_names if t.strip()]
    valid_name(cfg['storage']['inbox'])
    dst_inbox = confined(cfg, inbox(cfg))
    deadline = time.time() + max(0, wait)
    while (fd := util.acquire_lock(cfg)) is None:
        if time.time() >= deadline:
            raise BlockingIOError('Another job is running')
        time.sleep(5)
    tmp = None
    renamed_src = False
    try:
        os.makedirs(dst_inbox, exist_ok=True)
        tmp = os.path.join(dst_inbox, '.fdx-up-' + secrets.token_hex(8))
        if move and os.stat(src).st_dev == os.stat(dst_inbox).st_dev:
            os.rename(src, tmp)
            renamed_src = True
        else:
            shutil.copyfile(src, tmp)
            shutil.copystat(src, tmp)
        out = place(cfg, con, tmp, name, None, names, locked=True)
        if move and not renamed_src:
            os.unlink(src)
        return out
    except Exception:
        if renamed_src and tmp and os.path.exists(tmp) and not os.path.lexists(src):
            try:
                os.rename(tmp, src)
            except OSError:
                pass
        raise
    finally:
        if tmp and os.path.exists(tmp) and not renamed_src:
            os.unlink(tmp)
        os.close(fd)


@mutation
def organize(cfg, con, items=None, tag_names=(), all=False):
    if not isinstance(tag_names, (list, tuple)):
        raise ValueError('tags must be a list')
    names = [db.norm_tag(t) for t in tag_names]
    moved, errors = [], []
    cats = {c['name']: c for c in categories(cfg)}
    if all:
        dir_cat = next((c['name'] for c in categories(cfg) if c.get('dirs')), 'split')
        rows = con.execute('SELECT id, is_dir FROM files WHERE dir=? AND trashed IS NULL ORDER BY id', (inbox(cfg),)).fetchall()
        items = [{'id': r['id'], 'category': dir_cat if r['is_dir'] else None} for r in rows]
    else:
        if not isinstance(items, list) or len(items) > 20000 or any(not isinstance(i, dict) or type(i.get('id')) is not int or i['id'] <= 0 for i in items):
            raise ValueError('items must be a list of objects with id')
        for item in items:
            cat = item.get('category')
            if cat is not None and not isinstance(cat, str):
                raise ValueError('category must be a string')
            row = con.execute('SELECT is_dir FROM files WHERE id=? AND trashed IS NULL', (item['id'],)).fetchone()
            if row and row['is_dir'] and cat in cats and not cats[cat].get('dirs'):
                raise ValueError('Folders can only go to a dirs category or be split')
    for item in items:
        fid = item.get('id')
        try:
            r = _item(cfg, con, fid)
            src = r['path']
            if os.path.dirname(src) != inbox(cfg):
                raise ValueError('Select a top-level Inbox item')
            cat = item.get('category') or (category_for_name(cfg, r['name']) if not r['is_dir'] else None)
            if r['is_dir'] and cat == 'split':
                ix = Indexer(cfg, log=lambda m: None)
                # folder tags (the folder itself and tagged sub-folders) move onto the files
                dtags = {}
                for dp, tn in con.execute("SELECT d.path, t.name FROM files d JOIN file_tags ft ON ft.file_id=d.id JOIN tags t ON t.id=ft.tag_id "
                                          "WHERE d.is_dir=1 AND (d.path=? OR (d.path>=? AND d.path<?))", _tree(src)):
                    dtags.setdefault(dp, []).append(tn)
                # scandir walker holds only the active directory entries.
                for p, name, _, isd in ix._walk(src):
                    if isd: continue
                    confined(cfg, p)
                    rel = os.path.relpath(os.path.dirname(p), inbox(cfg))
                    dst = free_name(os.path.join(root(cfg), category_for_name(cfg, name)), name)
                    out_id = _move(cfg, con, p, dst)
                    up = [t for d, ts in dtags.items() if p.startswith(d + '/') for t in ts]
                    tags.add(con, [out_id], names + up + [rel], 'manual')
                    con.commit(); moved.append({'id': out_id, 'path': dst})
                # Never remove directories containing excluded/unindexed files.
                for dp, _, _ in os.walk(src, topdown=False):
                    try:
                        os.rmdir(dp)
                    except OSError:
                        continue
                    for rr in con.execute('SELECT id FROM files WHERE path=?', (dp,)):
                        drop_rows(con, [rr[0]])
                con.commit()
                continue
            if cat not in cats:
                raise ValueError('Unknown category, or folders need a dirs category / split')
            if r['is_dir'] and not cats[cat].get('dirs'):
                raise ValueError('Folders can only go to a dirs category or be split')
            dst = free_name(os.path.join(root(cfg), cat), r['name'])
            _move(cfg, con, src, dst)
            # a folder's tags apply to everything inside it, so tag the folder once
            if names: tags.add(con, [fid], names, 'manual')
            con.commit(); moved.append({'id': fid, 'path': dst})
        except (ValueError, KeyError, OSError) as e:
            errors.append({'id': fid, 'error': str(e)})
    return {'ok': True, 'moved': moved, 'errors': errors}


@mutation
def rename(cfg, con, fid, name):
    valid_name(name)
    r = _item(cfg, con, fid)
    src = r['path']; cat = category_of_path(cfg, src)
    c = next((c for c in categories(cfg) if c['name'] == cat), {})
    if r['is_dir'] and (os.path.dirname(src) != inbox(cfg) and not (c.get('dirs') and os.path.dirname(src) == os.path.join(root(cfg), cat))):
        raise ValueError('Only top-level folders in Inbox or a dirs category can be renamed')
    directory = os.path.dirname(src)
    if not r['is_dir'] and c and not c.get('dirs') and not fits(cfg, c, name):
        directory = os.path.join(root(cfg), category_for_name(cfg, name))
    dst = os.path.join(directory, name)
    if dst != src:
        _move(cfg, con, src, dst)
    return {'ok': True, 'id': int(fid), 'path': dst, 'category': category_of_path(cfg, dst)}


@mutation
def move_to(cfg, con, ids, category):
    """Move filed files (not Inbox, not folders) into another flat category they fit (its own
    extensions or its `accept` list). Ids, tags and content stay."""
    c = next((c for c in categories(cfg) if c['name'] == category), None)
    if not c or c.get('dirs'):
        raise ValueError('Target must be a flat category')
    moved, errors = [], []
    for fid in _ids(ids):
        try:
            r = _item(cfg, con, fid)
            if r['is_dir'] or os.path.dirname(r['path']) == inbox(cfg) or r['trashed'] is not None:
                raise ValueError('Only filed files can be moved (use File for Inbox items)')
            if not fits(cfg, c, r['name']):
                raise ValueError(f"{category} doesn't hold {os.path.splitext(r['name'])[1] or 'files without extension'} (add it under Also holds)")
            if category_of_path(cfg, r['path']) == category:
                continue
            dst = free_name(os.path.join(root(cfg), category), r['name'])
            _move(cfg, con, r['path'], dst)
            moved.append({'id': int(fid), 'path': dst})
        except (ValueError, KeyError, FileExistsError) as e:
            errors.append({'id': fid, 'error': str(e)})
    return {'moved': moved, 'errors': errors}


@mutation
def trash(cfg, con, ids):
    count = 0
    for fid in _ids(ids):
        row = con.execute('SELECT trashed FROM files WHERE id=?', (int(fid),)).fetchone()
        if row and row[0] is not None: continue  # parent already moved
        r = _item(cfg, con, fid)
        if r['is_dir']:
            cat = next((c for c in categories(cfg) if c['name'] == category_of_path(cfg, r['path'])), {})
            if os.path.dirname(r['path']) != inbox(cfg) and not (cat.get('dirs') and os.path.dirname(r['path']) == os.path.join(root(cfg), cat['name'])):
                raise ValueError('Only top-level folders in Inbox or a dirs category can be trashed')
        old = r['path']; now = time.time()
        dst = os.path.join(root(cfg), '.fdx-trash', time.strftime('%Y%m%d-%H%M%S-') + secrets.token_hex(4), r['name'])
        _move(cfg, con, old, dst, trash_state=(now, old))
        count += 1
    return {'ok': True, 'trashed': count}


_TRASH_TOP = "f.trashed IS NOT NULL AND NOT EXISTS(SELECT 1 FROM files p WHERE p.trashed IS NOT NULL AND p.is_dir=1 AND p.path=f.dir)"


def _top_trash(con, r):
    return not con.execute('SELECT 1 FROM files WHERE trashed IS NOT NULL AND path=? LIMIT 1', (r['dir'],)).fetchone()


def trash_items(cfg, con, offset=0, limit=100):
    where = _TRASH_TOP
    total = con.execute('SELECT count(*) FROM files f WHERE ' + where).fetchone()[0]
    items = [dict(r) for r in con.execute('SELECT f.id,f.name,f.trash_from,f.trashed,f.size,f.is_dir FROM files f WHERE ' + where + ' ORDER BY f.trashed DESC,f.id LIMIT ? OFFSET ?', (limit, offset))]
    return {'total': total, 'items': items}


@mutation
def restore(cfg, con, ids):
    restored = []
    for fid in _ids(ids):
        r = _item(cfg, con, fid, trashed=True)
        original = confined(cfg, r['trash_from'])
        cat = category_of_path(cfg, original)
        directory = os.path.dirname(original)
        if not cat or not os.path.isdir(os.path.join(root(cfg), cat)):
            directory = inbox(cfg)
        dst = free_name(directory, os.path.basename(original))
        _move(cfg, con, r['path'], dst, trash_state=(None, None))
        try: os.rmdir(os.path.dirname(r['path']))
        except OSError: pass
        restored.append({'id': fid, 'path': dst})
    return {'ok': True, 'restored': restored}


@mutation
def empty_trash(cfg, con, ids=None, all=False):
    if not all and ids is None: raise ValueError('Specify ids or all')
    if ids is not None: _ids(ids)
    count = 0
    def remove(fid):
        nonlocal count
        r = _item(cfg, con, fid, trashed=True)
        p = r['path']
        if not p.startswith(os.path.join(root(cfg), '.fdx-trash') + '/'):
            raise PermissionError('Not in the trash')
        if os.path.isdir(p): shutil.rmtree(p)
        elif os.path.lexists(p): os.unlink(p)
        while True:
            batch = [x['id'] for x in con.execute("SELECT id FROM files WHERE path=? OR (path>=? AND path<?) LIMIT 200", _tree(p))]
            if not batch: break
            drop_rows(con, batch)
        con.commit(); count += 1
        try: os.rmdir(os.path.dirname(p))
        except OSError: pass
    if all:
        while True:
            page = con.execute('SELECT f.id FROM files f WHERE ' + _TRASH_TOP + ' LIMIT 200').fetchall()
            if not page: break
            for row in page: remove(row['id'])
    else:
        for fid in _ids(ids): remove(fid)
    return {'ok': True, 'deleted': count}


@mutation
def purge_trash(cfg, con):
    if not is_available(cfg):
        return {'ok': True, 'deleted': 0, 'unavailable': True}
    cutoff = time.time() - float(cfg['storage']['trash_days']) * 86400
    count = 0
    while True:
        page = con.execute('SELECT f.id FROM files f WHERE ' + _TRASH_TOP + ' AND f.trashed<? LIMIT 200', (cutoff,)).fetchall()
        if not page: break
        ids = [r['id'] for r in page]
        empty_trash(cfg, con, ids, locked=True); count += len(ids)
    return {'ok': True, 'deleted': count}


def info(cfg, con):
    r_root = root(cfg)
    prefix = r_root + "/"
    plen = len(prefix)
    # Single pass over live files grouped by top-level folder under storage root.
    by_top = {}
    for top, n, b in con.execute(
        "SELECT CASE WHEN instr(substr(path, ?), '/') > 0 "
        "THEN substr(path, ?, instr(substr(path, ?), '/') - 1) ELSE '' END AS top, "
        "count(*), coalesce(sum(size), 0) "
        "FROM files WHERE is_dir=0 AND trashed IS NULL AND path>=? AND path<? GROUP BY top",
        (plen + 1, plen + 1, plen + 1, prefix, r_root + "0"),
    ):
        by_top[top] = {'files': n, 'bytes': b}
    tr_n, tr_b = con.execute('SELECT count(*), coalesce(sum(size),0) FROM files WHERE is_dir=0 AND trashed IS NOT NULL').fetchone()
    dir_cats = [os.path.join(r_root, c['name']) for c in categories(cfg) if c.get('dirs')]
    dir_counts = {}
    if dir_cats:
        q = ",".join("?" * len(dir_cats))
        dir_counts = dict(con.execute(f"SELECT dir, count(*) FROM files WHERE trashed IS NULL AND is_dir=1 AND dir IN ({q}) GROUP BY dir", dir_cats))
    cats = []
    for c in categories(cfg):
        p = os.path.join(r_root, c['name'])
        st = by_top.get(c['name'], {'files': 0, 'bytes': 0})
        cats.append({'name': c['name'], 'ext': c.get('ext', []), 'accept': c.get('accept', []), 'dirs': bool(c.get('dirs')),
                     'default': bool(c.get('default')), **st, 'folders': dir_counts.get(p, 0)})
    disk_path = r_root
    while not os.path.exists(disk_path): disk_path = os.path.dirname(disk_path)
    usage = shutil.disk_usage(disk_path)
    inb = by_top.get(cfg['storage']['inbox'], {'files': 0, 'bytes': 0})
    return {'root': r_root, 'inbox': {'name': cfg['storage']['inbox'], **inb}, 'trash': {'files': tr_n, 'bytes': tr_b},
            'free_bytes': usage.free, 'total_bytes': usage.total, 'categories': cats}


def inbox_items(cfg, con, sort='mtime', offset=0, limit=100):
    order = {'mtime': 'f.mtime DESC', 'name': 'f.name COLLATE NOCASE',
             'size': "CASE WHEN f.is_dir=0 THEN f.size ELSE (SELECT coalesce(sum(d.size),0) FROM files d WHERE d.trashed IS NULL AND d.is_dir=0 AND d.path>=f.path||'/' AND d.path<f.path||'0') END DESC"}.get(sort)
    if order is None: raise ValueError('sort must be mtime, name or size')
    total = con.execute('SELECT count(*) FROM files WHERE dir=? AND trashed IS NULL', (inbox(cfg),)).fetchone()[0]
    items = []
    for r in con.execute('SELECT f.id,f.name,f.path,f.ext,f.is_dir,f.size,f.mtime,f.status,(f.thumb_ok=1 AND f.thumb_mtime=f.mtime) AS thumb FROM files f WHERE f.dir=? AND f.trashed IS NULL ORDER BY ' + order + ',id LIMIT ? OFFSET ?', (inbox(cfg), limit, offset)):
        d = dict(r); d['is_dir'] = bool(d['is_dir'])
        d['tags'] = [t['tag'] for t in db.file_tags(con, [r['id']]).get(r['id'], [])]
        if r['is_dir']:
            n, sz = con.execute("SELECT count(*),coalesce(sum(size),0) FROM files WHERE is_dir=0 AND trashed IS NULL AND (path>=? AND path<?)", _tree(r['path'])[1:]).fetchone()
            d.update(size=sz, files=n,
                     is_project=any(os.path.lexists(os.path.join(r['path'], marker)) for marker in cfg['storage']['project_markers']))
            d.pop('status', None)
        else: d['suggested'] = category_for_name(cfg, r['name'])
        items.append(d)
    return {'total': total, 'items': items}


@mutation
def poll_inbox(cfg, con):
    if not is_available(cfg):
        return {'registered': 0, 'removed': 0, 'unavailable': True}
    ix = Indexer({**cfg, 'follow_symlinks': False}, log=lambda m: None)
    added = removed = processed = 0
    if os.path.isdir(inbox(cfg)):
        confined(cfg, inbox(cfg)); ix.register_dir(con, inbox(cfg))
        for p, _, _, isd in ix._walk(inbox(cfg)):
            confined(cfg, p)
            exists = con.execute('SELECT 1 FROM files WHERE path=?', (p,)).fetchone()
            (ix.register_dir if isd else ix.register)(con, p)
            added += not bool(exists)
            processed += 1
            if processed % 200 == 0: con.commit()
    # keyset pagination; never materialize the Inbox database in Python.
    last = 0
    while True:
        rows = con.execute("SELECT id,path FROM files WHERE id>? AND trashed IS NULL AND (path>=? AND path<?) ORDER BY id LIMIT 200", (last, *_tree(inbox(cfg))[1:])).fetchall()
        if not rows: break
        last = rows[-1]['id']
        gone = [r['id'] for r in rows if not os.path.exists(r['path']) or os.path.realpath(r['path']) != r['path']]
        drop_rows(con, gone); removed += len(gone); con.commit()
    con.commit()
    return {'registered': added, 'removed': removed}


def rebalance_plan(cfg, con, limit=2000):
    ops, count, claimed = [], 0, set()
    for c in categories(cfg):
        if c.get('dirs'): continue
        directory = os.path.join(root(cfg), c['name'])
        for r in con.execute('SELECT id,path,name FROM files WHERE dir=? AND is_dir=0 AND trashed IS NULL', (directory,)):
            if fits(cfg, c, r['name']): continue
            cat = category_for_name(cfg, r['name'])
            count += 1
            if len(ops) < limit:
                dst = free_name(os.path.join(root(cfg), cat), r['name'], claimed)
                ops.append({'id': r['id'], 'src': r['path'], 'dst': dst, 'category': cat})
    return {'ops': ops, 'count': count}


@mutation
def rebalance(cfg, con, stop=None):
    count = 0
    for c in categories(cfg):
        if c.get('dirs'): continue
        last_id = 0
        directory = os.path.join(root(cfg), c['name'])
        while True:
            rows = con.execute('SELECT id,path,name FROM files WHERE dir=? AND id>? AND is_dir=0 AND trashed IS NULL ORDER BY id LIMIT 200', (directory, last_id)).fetchall()
            if not rows: break
            last_id = rows[-1]['id']
            for r in rows:
                if stop and stop.is_set(): return {'moved': count}
                if fits(cfg, c, r['name']): continue
                category = category_for_name(cfg, r['name'])
                dst = free_name(os.path.join(root(cfg), category), r['name'])
                _move(cfg, con, r['path'], dst); count += 1
    return {'moved': count}


@mutation
def save_categories(cfg, con, items):
    config.validate_categories(items, cfg['storage']['inbox'])
    old = {c['name']: c for c in categories(cfg)}
    sources = [c.get('old_name', c['name']) for c in items]
    if len(sources) != len(set(sources)): raise ValueError('Duplicate source category name')
    for c in items:
        src = c.get('old_name', c['name'])
        if 'old_name' in c:
            valid_name(src)
            if src not in old: raise ValueError('Source category not found')
        if src != c['name'] and os.path.lexists(os.path.join(root(cfg), c['name'])):
            raise FileExistsError('Target category folder already exists')
        # Changing dirs to ext must not silently create nested flat categories.
        if old.get(src, {}).get('dirs') and not c.get('dirs'):
            p = os.path.join(root(cfg), src)
            if os.path.isdir(p):
                with os.scandir(p) as it:
                    if any(e.is_dir(follow_symlinks=False) for e in it):
                        raise FileExistsError('dirs category still has folders')
    dropped = [n for n in old if n not in sources]
    for n in dropped:
        p = confined(cfg, os.path.join(root(cfg), n))
        if os.path.isdir(p):
            for dp, _, files in os.walk(p):
                with os.scandir(dp) as it:
                    if files or any(e.is_symlink() for e in it):
                        raise FileExistsError('Category folder is not empty; cannot delete')
    for c in items:
        src, dst = os.path.join(root(cfg), c.get('old_name', c['name'])), os.path.join(root(cfg), c['name'])
        confined(cfg, dst)
        if src != dst and os.path.exists(src): _move(cfg, con, src, dst)
        else: os.makedirs(dst, exist_ok=True)
        Indexer(cfg, log=lambda m: None).register_dir(con, dst)
    for n in dropped:
        p = os.path.join(root(cfg), n)
        if os.path.isdir(p):
            for dp, _, _ in os.walk(p, topdown=False): os.rmdir(dp)
        while True:
            rows = [r['id'] for r in con.execute("SELECT id FROM files WHERE path=? OR (path>=? AND path<?) LIMIT 200", _tree(p))]
            if not rows: break
            drop_rows(con, rows)
    new_items = [{k: v for k, v in c.items() if k in ('name', 'ext', 'dirs', 'default', 'accept') and v not in ([], None)} for c in items]
    updated = {**cfg, 'storage': {**cfg['storage'], 'categories': new_items}}
    config.save(updated)
    cfg['storage']['categories'] = new_items
    con.commit()
    return {'ok': True, 'misplaced': rebalance_plan(cfg, con)['count']}


def check(cfg, con):
    problems = []
    def add(p, kind, hint='Move to Inbox, then organize'):
        if len(problems) < 500: problems.append({'path': p, 'kind': kind, 'hint': hint})
    cats = {c['name']: c for c in categories(cfg)}
    if not os.path.isdir(root(cfg)): return {'problems': []}
    with os.scandir(root(cfg)) as it:
        for e in it:
            if e.name.startswith('.fdx-') or e.name == cfg['storage']['inbox']: continue
            if e.is_symlink(): continue
            if e.is_file(follow_symlinks=False): add(e.path, 'stray_root_file'); continue
            if e.name not in cats: add(e.path, 'unknown_top_dir'); continue
            c = cats[e.name]
            if c.get('dirs'): continue
            with os.scandir(e.path) as children:
                for f in children:
                    if f.name.startswith('.fdx-') or f.is_symlink(): continue
                    if f.is_dir(follow_symlinks=False): add(f.path, 'nested_dir')
                    elif f.is_file(follow_symlinks=False) and not fits(cfg, c, f.name):
                        add(f.path, 'wrong_category', category_for_name(cfg, f.name))
                    if len(problems) >= 500: return {'problems': problems}
    return {'problems': problems}


@mutation
def fix(cfg, con, paths):
    if not isinstance(paths, list) or any(not isinstance(p, str) for p in paths):
        raise ValueError('paths must be a list of paths')
    allowed = {p['path'] for p in check(cfg, con)['problems']}
    if any(p not in allowed for p in paths): raise ValueError('Path is not in the current check report')
    moved = []
    for p in dict.fromkeys(paths):
        confined(cfg, p)
        dst = free_name(inbox(cfg), os.path.basename(p))
        fid = _move(cfg, con, p, dst); moved.append({'id': fid, 'path': dst})
    return {'ok': True, 'moved': moved}
