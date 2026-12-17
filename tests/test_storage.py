"""Managed storage invariants and HTTP contract, entirely on temporary storage."""
import copy
import json
import os
import time
import urllib.parse
from unittest import mock

from test_core import Base, write
import test_api
from filedex import config, db, library, storage, tags, util
from filedex.indexer import Indexer
from filedex.web import server


class StorageTests(Base):
    def setUp(self):
        super().setUp()
        self.c = self.con()
        storage.ensure_dirs(self.cfg, self.c)

    def tearDown(self):
        self.c.close()
        super().tearDown()

    def put(self, rel, data='hello'):
        p = write(os.path.join(storage.inbox(self.cfg), rel), data)
        storage.poll_inbox(self.cfg, self.c)
        return self.fid(p), p

    def test_accept_category_and_move(self):
        cats = copy.deepcopy(self.cfg['storage']['categories'])
        cats.insert(3, {'name': 'Audio', 'ext': [], 'accept': ['.wav', '.m4a']})
        storage.save_categories(self.cfg, self.c, cats)
        self.assertEqual(storage.category_for_name(self.cfg, 'ding.wav'), 'Music')  # routing unchanged
        fid, _ = self.put('ding.wav', 'x')
        storage.organize(self.cfg, self.c, [{'id': fid, 'category': 'Music'}])
        tags.add(self.c, [fid], ['SFX'], 'manual'); self.c.commit()
        r = storage.move_to(self.cfg, self.c, [fid], 'Audio')
        self.assertEqual((len(r['moved']), r['errors']), (1, []))
        p = os.path.join(self.lib, 'Audio', 'ding.wav')
        self.assertTrue(os.path.isfile(p))
        self.assertEqual(self.c.execute('SELECT id FROM files WHERE path=?', (p,)).fetchone()[0], fid)
        self.assertEqual([t['tag'] for t in tags.of_file(self.c, fid)], ['SFX'])
        self.assertEqual(storage.rebalance_plan(self.cfg, self.c)['count'], 0)
        self.assertFalse([x for x in storage.check(self.cfg, self.c)['problems'] if x['kind'] == 'wrong_category'])
        storage.rename(self.cfg, self.c, fid, 'dong.wav')
        self.assertTrue(os.path.isfile(os.path.join(self.lib, 'Audio', 'dong.wav')))
        other, _ = self.put('a.txt')
        storage.organize(self.cfg, self.c, [{'id': other, 'category': 'Documents'}])
        self.assertEqual(len(storage.move_to(self.cfg, self.c, [other], 'Audio')['errors']), 1)
        with self.assertRaises(ValueError):
            config.validate_categories([{'name': 'X', 'accept': ['WAV']}, {'name': 'O', 'default': True}])

    def test_disconnected_storage_root(self):
        from filedex import thumbs
        fid_txt, _ = self.put('note.txt', 'hello')
        fid_img, _ = self.put('pic.jpg', 'img')
        fid_trash, _ = self.put('old.txt', 'bye')
        storage.trash(self.cfg, self.c, [fid_trash])
        self.c.execute('UPDATE files SET trashed=? WHERE id=?', (time.time() - 90 * 86400, fid_trash))
        self.c.commit()
        disconnected = copy.deepcopy(self.cfg)
        disconnected['storage']['root'] = os.path.join(self.dir, 'unmounted-vol', 'Storage')
        self.assertFalse(storage.is_available(disconnected))
        self.assertEqual(storage.poll_inbox(disconnected, self.c)['unavailable'], True)
        self.assertEqual(storage.purge_trash(disconnected, self.c)['unavailable'], True)
        self.assertIsNotNone(self.c.execute('SELECT 1 FROM files WHERE id=?', (fid_txt,)).fetchone())
        self.assertIsNotNone(self.c.execute('SELECT 1 FROM files WHERE id=?', (fid_trash,)).fetchone())
        ext = Indexer(disconnected, log=lambda m: None).extract(self.c)
        self.assertEqual((ext['extracted'], ext['errors']), (0, 0))
        self.assertEqual(self.c.execute('SELECT status FROM files WHERE id=?', (fid_txt,)).fetchone()[0], 'pending')
        th = thumbs.run(disconnected, self.c)
        self.assertEqual((th['thumbs'], th['failed']), (0, 0))
        self.assertIsNone(self.c.execute('SELECT thumb_ok FROM files WHERE id=?', (fid_img,)).fetchone()[0])
        self.assertIn('free_bytes', storage.info(disconnected, self.c))

    def test_helpers_validation_translation(self):
        self.assertEqual(storage.root(self.cfg), self.lib)
        self.assertEqual(storage.category_for_name(self.cfg, 'A.JPG'), 'Pictures')
        self.assertIsNone(storage.category_of_path(self.cfg, '/tmp/elsewhere'))
        self.assertEqual(storage.category_of_path(self.cfg, storage.inbox(self.cfg)), 'Inbox')
        claimed = set()
        a = storage.free_name(self.lib, 'a.txt', claimed)
        self.assertEqual(storage.free_name(self.lib, 'a.txt', claimed), os.path.join(self.lib, 'a (2).txt'))
        bad = [[], [{'name': '', 'default': True}], [{'name': '.hidden', 'default': True}],
               [{'name': 'a/b', 'default': True}], [{'name': 'Inbox', 'default': True}],
               [{'name': 'a', 'default': True}, {'name': 'A'}],
               [{'name': 'a', 'ext': ['JPG'], 'default': True}],
               [{'name': 'a', 'ext': ['.JPG'], 'default': True}],
               [{'name': 'a', 'ext': ['.jpg'], 'default': True}, {'name': 'b', 'ext': ['.jpg']}],
               [{'name': 'a', 'dirs': True, 'ext': []}, {'name': 'b', 'default': True}],
               [{'name': 'a', 'default': True}, {'name': 'b', 'default': True}]]
        for cats in bad:
            with self.subTest(cats=cats), self.assertRaises(ValueError): config.validate_categories(cats)
        old = {'db_path': self.cfg['db_path'], 'roots': [self.lib, '/tmp/old-recordings'], 'scan_interval_minutes': 5,
               'library': {'root': self.lib, 'reserve_mb': 0, 'auto_organize': True, 'sources': []}}
        with mock.patch.object(config, 'CONFIG_PATH', os.path.join(self.dir, 'old.json')):
            with open(config.CONFIG_PATH, 'w') as f: json.dump(old, f)
            cfg = config.load()
        self.assertEqual(cfg['storage']['root'], self.lib)
        for key in ('roots', 'library', 'scan_interval_minutes'): self.assertNotIn(key, cfg)
        self.assertNotIn('sources', cfg['storage'])
        self.assertNotIn('auto_organize', cfg['storage'])

    def test_add_file_copy_and_move(self):
        src = write(os.path.join(self.dir, 'out', 'r.pdf'), b'x')
        a = storage.add_file(self.cfg, self.c, src, tag_names=['SCNU/2026.10'])
        self.assertEqual(a['path'], os.path.join(storage.inbox(self.cfg), 'r.pdf'))
        self.assertTrue(os.path.exists(src))
        self.assertEqual([t['tag'] for t in tags.of_file(self.c, a['id'])], ['SCNU/2026.10'])
        b = storage.add_file(self.cfg, self.c, src, move=True)
        self.assertEqual(os.path.basename(b['path']), 'r (2).pdf')
        self.assertFalse(os.path.exists(src))
        self.assertEqual([n for n in os.listdir(storage.inbox(self.cfg)) if n.startswith('.fdx-up-')], [])
        fd = util.acquire_lock(self.cfg)
        try:
            with self.assertRaises(BlockingIOError):
                storage.add_file(self.cfg, self.c, b['path'], wait=0)
        finally:
            os.close(fd)

    def test_add_file_move_rollback_and_validation(self):
        # Same-device move: failing place() must restore src instead of deleting tmp.
        src = write(os.path.join(self.dir, 'out', 'keep.pdf'), b'same-dev')
        with mock.patch.object(storage, 'place', side_effect=RuntimeError('boom')):
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                storage.add_file(self.cfg, self.c, src, move=True)
        self.assertTrue(os.path.isfile(src))
        self.assertEqual(open(src, 'rb').read(), b'same-dev')
        self.assertEqual([n for n in os.listdir(storage.inbox(self.cfg)) if n.startswith('.fdx-up-')], [])

        # Cross-device move: src is kept intact on place() failure and unlinked only after success.
        src2 = write(os.path.join(self.dir, 'out', 'xdev.pdf'), b'cross-dev')
        real_stat = os.stat
        class _DiffDev:
            def __init__(self, st): self._st = st; self.st_dev = st.st_dev + 1
            def __getattr__(self, k): return getattr(self._st, k)
        def diff_dev(p, *a, **kw):
            st = real_stat(p, *a, **kw)
            return _DiffDev(st) if isinstance(p, (str, bytes, os.PathLike)) and os.path.abspath(p) == os.path.abspath(src2) else st
        with mock.patch.object(storage.os, 'stat', side_effect=diff_dev), \
             mock.patch.object(storage, 'place', side_effect=RuntimeError('xdev-boom')):
            with self.assertRaisesRegex(RuntimeError, 'xdev-boom'):
                storage.add_file(self.cfg, self.c, src2, move=True)
        self.assertTrue(os.path.isfile(src2))
        self.assertEqual(open(src2, 'rb').read(), b'cross-dev')
        self.assertEqual([n for n in os.listdir(storage.inbox(self.cfg)) if n.startswith('.fdx-up-')], [])
        with mock.patch.object(storage.os, 'stat', side_effect=diff_dev):
            out = storage.add_file(self.cfg, self.c, src2, move=True)
        self.assertFalse(os.path.exists(src2))
        self.assertEqual(open(out['path'], 'rb').read(), b'cross-dev')

        # Bad inbox config is rejected before touching filesystem or src.
        bad_cfg = copy.deepcopy(self.cfg)
        bad_cfg['storage']['inbox'] = '../escape'
        with self.assertRaises(ValueError):
            storage.add_file(bad_cfg, self.c, src, move=True)
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.lib), 'escape')))
        self.assertTrue(os.path.isfile(src))

    def test_move_rollback_preserves_original_error(self):
        fid, p = self.put('rb.txt', 'data')
        dst = os.path.join(self.lib, 'Documents', 'rb.txt')
        real_rename = os.rename
        calls = [0]
        def flaky_rename(a, b):
            calls[0] += 1
            if calls[0] == 2:
                raise OSError('rollback rename failed')
            return real_rename(a, b)
        with mock.patch.object(Indexer, 'relocate', side_effect=RuntimeError('db-fail')), \
             mock.patch.object(storage.os, 'rename', side_effect=flaky_rename):
            with self.assertRaisesRegex(RuntimeError, 'db-fail'):
                storage._move(self.cfg, self.c, p, dst)
        self.assertTrue(os.path.isfile(dst))

    def test_organize_rename_and_undo(self):
        fid, p = self.put('a.jpg')
        tags.add(self.c, [fid], ['x']); self.c.commit()
        listing = storage.inbox_items(self.cfg, self.c)
        self.assertEqual(listing['items'][0]['suggested'], 'Pictures')
        out = storage.organize(self.cfg, self.c, [{'id': fid}])
        self.assertEqual(out['errors'], [])
        dst = os.path.join(self.lib, 'Pictures', 'a.jpg')
        self.assertEqual(out['moved'], [{'id': fid, 'path': dst}])
        self.assertEqual(self.fid(dst), fid)
        result = storage.rename(self.cfg, self.c, fid, 'a.txt')
        self.assertEqual(result['path'], os.path.join(self.lib, 'Documents', 'a.txt'))
        self.assertEqual(self.fid(result['path']), fid)
        self.assertEqual(db.file_tags(self.c, [fid])[fid][0]['tag'], 'x')
        write(os.path.join(self.lib, 'Documents', 'b.txt'))
        with self.assertRaises(FileExistsError): storage.rename(self.cfg, self.c, fid, 'b.txt')
        with self.assertRaises(ValueError): storage.rename(self.cfg, self.c, fid, '../x')

    def test_folders_split_and_dirs(self):
        fid, p = self.put('MyApp/package.json')
        self.put('MyApp/sub/a.txt')
        parent = self.fid(os.path.dirname(p))
        listed = storage.inbox_items(self.cfg, self.c)['items'][0]
        self.assertTrue(listed['is_project']); self.assertEqual(listed['files'], 2)
        self.assertNotIn('suggested', listed)
        with self.assertRaises(ValueError):
            storage.organize(self.cfg, self.c, [{'id': parent, 'category': 'Documents'}])
        moved = storage.organize(self.cfg, self.c, [{'id': parent, 'category': 'Projects'}], ['project'])
        dst = moved['moved'][0]['path']
        self.assertEqual(self.fid(dst + '/package.json'), fid)
        self.assertEqual(self.fid(dst), parent)
        renamed = storage.rename(self.cfg, self.c, parent, 'NewApp')['path']
        self.assertEqual(self.fid(renamed + '/package.json'), fid)
        storage.rename(self.cfg, self.c, fid, 'readme.txt')
        with self.assertRaises(ValueError): storage.rename(self.cfg, self.c, self.fid(renamed + '/sub'), 'other')
        a, _ = self.put('旅行/2026/a.jpg')
        b, _ = self.put('旅行/b.txt')
        folder = self.fid(os.path.join(storage.inbox(self.cfg), '旅行'))
        tags.add(self.c, [self.fid(os.path.join(storage.inbox(self.cfg), '旅行', '2026'))], ['trip'])
        result = storage.organize(self.cfg, self.c, [{'id': folder, 'category': 'split'}], ['extra'])
        self.assertEqual(result['errors'], [])
        self.assertEqual(len(result['moved']), 2)
        self.assertEqual({t['tag'] for t in db.file_tags(self.c, [a])[a]}, {'旅行/2026', 'extra', 'trip'})
        self.assertEqual({t['tag'] for t in db.file_tags(self.c, [b])[b]}, {'旅行', 'extra'})
        self.assertFalse(os.path.exists(os.path.join(storage.inbox(self.cfg), '旅行')))

    def test_trash_restore_empty_and_filters(self):
        fid, p = self.put('a.txt')
        tags.add(self.c, [fid], ['only/trash']); self.c.commit()
        self.assertEqual(storage.trash(self.cfg, self.c, [fid])['trashed'], 1)
        self.assertEqual(db.search(self.c), [])
        self.assertEqual(db.facets(self.c), [])
        self.assertEqual(tags.tree(self.c)['total'], 0)
        self.assertEqual(db.stats(self.c)['files'], 0)
        self.assertEqual(len(db.search(self.c, trashed=True)), 1)
        self.assertEqual(storage.trash_items(self.cfg, self.c)['items'][0]['id'], fid)
        # A full scan preserves trashed rows.
        Indexer(self.cfg, log=lambda m: None).scan(self.c)
        write(p, 'collision')
        result = storage.restore(self.cfg, self.c, [fid])
        self.assertTrue(result['restored'][0]['path'].endswith('a (2).txt'))
        self.assertEqual(self.fid(result['restored'][0]['path']), fid)
        self.assertEqual(db.file_tags(self.c, [fid])[fid][0]['tag'], 'only/trash')
        storage.trash(self.cfg, self.c, [fid])
        storage.empty_trash(self.cfg, self.c, [fid])
        self.assertIsNone(self.c.execute('SELECT id FROM files WHERE id=?', (fid,)).fetchone())
        self.assertEqual(db.file_tags(self.c, [fid]), {})
        # Whole folders appear only once in trash, children restore with ids/tags intact.
        child, p = self.put('folder/sub/a.txt')
        parent = self.fid(os.path.join(storage.inbox(self.cfg), 'folder'))
        storage.trash(self.cfg, self.c, [parent, child])
        self.assertEqual(storage.trash_items(self.cfg, self.c)['total'], 1)
        storage.restore(self.cfg, self.c, [parent])
        self.assertEqual(self.fid(p), child)
        storage.trash(self.cfg, self.c, [parent])
        self.c.execute('UPDATE files SET trashed=? WHERE trashed IS NOT NULL', (time.time() - 40*86400,)); self.c.commit()
        self.assertEqual(storage.purge_trash(self.cfg, self.c)['deleted'], 1)
        self.assertEqual(storage.trash_items(self.cfg, self.c)['total'], 0)
        with self.assertRaises(ValueError): storage.trash(self.cfg, self.c, [self.fid(storage.inbox(self.cfg))])

    def test_poll_rebalance_check_categories(self):
        fid, p = self.put('a.jpg')
        outside = write(os.path.join(self.lib, 'Documents', 'outside.txt'))
        self.assertIsNone(self.fid(outside))  # poll only walks Inbox
        os.unlink(p)
        result = storage.poll_inbox(self.cfg, self.c)
        self.assertEqual(result['removed'], 1)
        self.assertIsNone(self.fid(p))
        fid, _ = self.put('a.jpg')
        storage.organize(self.cfg, self.c, [{'id': fid}])
        cats = copy.deepcopy(storage.categories(self.cfg))
        for c in cats:
            if c['name'] == 'Pictures': c['ext'].remove('.jpg')
            if c['name'] == 'Videos': c['ext'].append('.jpg')
        storage.save_categories(self.cfg, self.c, cats)
        self.assertEqual(storage.rebalance_plan(self.cfg, self.c)['count'], 1)
        storage.rebalance(self.cfg, self.c)
        dst = os.path.join(self.lib, 'Videos', 'a.jpg')
        self.assertEqual(self.fid(dst), fid)
        write(os.path.join(self.lib, 'stray.txt'))
        write(os.path.join(self.lib, 'Unknown', 'a.txt'))
        write(os.path.join(self.lib, 'Pictures', 'nested', 'a.txt'))
        write(os.path.join(self.lib, 'Pictures', 'wrong.txt'))
        report = storage.check(self.cfg, self.c)['problems']
        self.assertEqual({p['kind'] for p in report}, {'stray_root_file', 'unknown_top_dir', 'nested_dir', 'wrong_category'})
        storage.fix(self.cfg, self.c, [p['path'] for p in report])
        self.assertEqual(storage.check(self.cfg, self.c)['problems'], [])
        with self.assertRaises(ValueError): storage.fix(self.cfg, self.c, [outside])
        cats = copy.deepcopy(storage.categories(self.cfg))
        for c in cats:
            if c['name'] == 'Videos': c.update(name='Clips', old_name='Videos')
        storage.save_categories(self.cfg, self.c, cats)
        self.assertEqual(self.fid(os.path.join(self.lib, 'Clips', 'a.jpg')), fid)
        with self.assertRaises(FileExistsError): storage.save_categories(self.cfg, self.c, [c for c in cats if c['name'] != 'Clips'])
        # Restore to Inbox when the old category no longer exists.
        storage.trash(self.cfg, self.c, [fid])
        storage.save_categories(self.cfg, self.c, [c for c in cats if c['name'] != 'Clips'])
        self.assertEqual(storage.restore(self.cfg, self.c, [fid])['restored'][0]['path'], os.path.join(storage.inbox(self.cfg), 'a.jpg'))

    def test_newest_and_lock_and_scope(self):
        a, _ = self.put('a.txt'); b, _ = self.put('b.txt')
        result = Indexer(self.cfg, log=lambda m: None).extract(self.c, limit=1, order='new')
        self.assertEqual(result['extracted'], 1)
        self.assertEqual(self.c.execute('SELECT status FROM files WHERE id=?', (a,)).fetchone()[0], 'pending')
        self.assertEqual(self.c.execute('SELECT status FROM files WHERE id=?', (b,)).fetchone()[0], 'done')
        fd = util.acquire_lock(self.cfg)
        try:
            with self.assertRaises(BlockingIOError): storage.rename(self.cfg, self.c, a, 'x.txt')
        finally: os.close(fd)
        outside = write(os.path.join(self.src, 'out.txt'))
        os.symlink(self.src, os.path.join(storage.inbox(self.cfg), 'escape'))
        cfg = copy.deepcopy(self.cfg); cfg['follow_symlinks'] = True
        storage.poll_inbox(cfg, self.c)
        self.assertIsNone(self.fid(os.path.join(storage.inbox(cfg), 'escape', 'out.txt')))
        server.S.cfg = self.cfg
        with self.assertRaises(PermissionError): server.resolve(outside)
        with self.assertRaises(PermissionError): server.resolve(os.path.join(storage.inbox(cfg), 'escape', 'out.txt'))
        with self.assertRaises(PermissionError): server.resolve(os.path.join(self.lib, '.fdx-trash'))
        self.assertFalse(Indexer(cfg).in_scope(outside))
        self.assertEqual(list(Indexer(cfg)._walk(self.src)), [])
        self.assertEqual(list(Indexer(cfg)._walk(os.path.join(self.lib, '.fdx-trash'))), [])
        self.assertEqual(util.search_filters({'category': ['Pictures', 'Inbox'], 'trashed': ['1']})['category'], ['Pictures', 'Inbox'])

    def test_case_sensitive_trees_trash_restore(self):
        import shutil, tempfile
        probe = tempfile.mkdtemp(dir=os.path.realpath(tempfile.gettempdir()))
        try:
            open(os.path.join(probe, 'a'), 'w').close()
            if os.path.exists(os.path.join(probe, 'A')):
                self.skipTest('case-insensitive filesystem (default APFS)')
        finally:
            shutil.rmtree(probe, ignore_errors=True)
        a, pa = self.put('App/a.txt')
        b, pb = self.put('app/b.txt')
        parent = self.fid(os.path.join(storage.inbox(self.cfg), 'App'))
        storage.organize(self.cfg, self.c, [{'id': parent, 'category': 'Projects'}])
        self.assertEqual(self.fid(pb), b)
        self.assertTrue(os.path.exists(pb))
        self.assertEqual(self.c.execute('SELECT trashed FROM files WHERE id=?', (b,)).fetchone()[0], None)
        storage.trash(self.cfg, self.c, [parent])
        self.assertEqual(storage.trash_items(self.cfg, self.c)['items'][0]['id'], parent)
        self.assertIsNotNone(self.c.execute('SELECT trashed FROM files WHERE id=?', (a,)).fetchone()[0])
        storage.restore(self.cfg, self.c, [parent])
        row = self.c.execute('SELECT path,trashed FROM files WHERE id=?', (parent,)).fetchone()
        self.assertEqual(row['path'], os.path.join(self.lib, 'Projects', 'App'))
        self.assertIsNone(row['trashed'])
        self.assertEqual(self.fid(os.path.join(self.lib, 'Projects', 'App', 'a.txt')), a)
        self.assertEqual(self.fid(pb), b)

    def test_schema_config_save_and_scoped_scan(self):
        old = write(os.path.join(self.src, 'old.txt'))
        old_id = Indexer(self.cfg).register(self.c, old)
        self.c.commit()
        self.assertEqual(Indexer(self.cfg, log=lambda m: None).extract(self.c)['extracted'], 0)
        self.assertEqual(self.c.execute('SELECT status FROM files WHERE id=?', (old_id,)).fetchone()[0], 'pending')
        self.put('live.txt')
        Indexer(self.cfg, log=lambda m: None).scan(self.c)
        self.assertIsNone(self.c.execute('SELECT id FROM files WHERE id=?', (old_id,)).fetchone())
        self.assertTrue(os.path.exists(old))
        self.assertEqual(db.get_meta(self.c, 'schema_version'), str(db.SCHEMA_VERSION))
        with mock.patch.object(config, 'CONFIG_PATH', os.path.join(self.dir, 'saved.json')):
            config.save({**self.cfg, 'roots': [self.src], 'library': {'root': self.src}, 'scan_interval_minutes': 1})
            with open(config.CONFIG_PATH) as f: saved = json.load(f)
            for key in ('roots', 'library', 'scan_interval_minutes'): self.assertNotIn(key, saved)
            self.assertEqual(saved['storage']['root'], self.lib)
        old_path = os.path.join(self.dir, 'v2.db')
        import sqlite3
        c = sqlite3.connect(old_path)
        c.executescript(db.SCHEMA)
        db.set_meta(c, 'schema_version', 2); c.commit(); c.close()
        db.init(old_path)
        c = db.connect(old_path)
        self.assertTrue({'trashed', 'trash_from'} <= {r[1] for r in c.execute('PRAGMA table_info(files)')})
        c.close()


    def test_bounded_plan_and_agent_trash_visibility(self):
        # Plans count beyond their response cap without collecting all operations.
        directory = os.path.join(self.lib, 'Pictures')
        self.c.executemany("INSERT INTO files(path,dir,name,ext,size,mtime,ctime,is_dir,status) VALUES(?,?,?,'.txt',1,0,0,0,'skip')",
                           ((directory + '/' + str(i) + '.txt', directory, str(i) + '.txt') for i in range(2003)))
        self.c.commit()
        plan = storage.rebalance_plan(self.cfg, self.c)
        self.assertEqual((plan['count'], len(plan['ops'])), (2003, 2000))
        a, p = self.put('visible.txt')
        b, _ = self.put('hidden.txt')
        storage.trash(self.cfg, self.c, [b])
        from filedex import agent
        session = agent.Session()
        result, _ = agent._sql(self.cfg, session, {'sql': "SELECT id FROM files WHERE dir='" + storage.inbox(self.cfg) + "' AND is_dir=0"})
        self.assertEqual(result['rows'], [[a]])
        with self.assertRaises(Exception):
            agent._sql(self.cfg, session, {'sql': 'SELECT * FROM main.files'})
        with self.assertRaises(ValueError):
            agent._sql(self.cfg, session, {'sql': 'SELECT body FROM fts'})
        result, _ = agent._sql(self.cfg, session, {'sql': "SELECT f.id FROM fts JOIN files f ON f.id=fts.rowid WHERE fts MATCH 'visible'"})
        self.assertEqual(result['rows'], [[a]])

    def test_cli_storage_and_index_flags(self):
        import contextlib, io
        from filedex import cli
        a, _ = self.put('a.txt')
        def run(args):
            out = io.StringIO()
            with mock.patch.object(config, 'ensure', return_value=self.cfg), contextlib.redirect_stdout(out):
                cli.main(args)
            return json.loads(out.getvalue())
        self.assertEqual(run(['storage', 'info'])['root'], self.lib)
        self.assertEqual(run(['storage', 'categories']), storage.categories(self.cfg))
        self.assertEqual(run(['storage', 'inbox'])['total'], 1)
        self.assertEqual(run(['storage', 'organize', str(a)])['errors'], [])
        self.assertEqual(run(['storage', 'rename', str(a), 'renamed.jpg'])['category'], 'Pictures')
        self.assertEqual(run(['storage', 'trash', str(a)])['trashed'], 1)
        self.assertEqual(run(['storage', 'restore', str(a)])['restored'][0]['id'], a)
        self.assertEqual(run(['storage', 'check'])['problems'], [])
        self.assertEqual(run(['storage', 'rebalance'])['count'], 0)
        self.assertEqual(run(['storage', 'rebalance', '--apply'])['moved'], 0)
        with mock.patch.object(Indexer, 'run', return_value={}) as index:
            run(['index', '--no-scan', '--newest-first', '--limit', '1'])
            self.assertEqual(index.call_args.kwargs['scan'], False)
            self.assertEqual(index.call_args.kwargs['order'], 'new')
            self.assertEqual(index.call_args.kwargs['limit'], 1)

    def test_scheduler_batches_pause_and_command(self):
        a, _ = self.put('a.txt'); b, _ = self.put('b.txt')
        state = server.State()
        state.cfg = self.cfg
        class EndTick(Exception): pass
        def batch(**kw):
            self.assertFalse(kw['scan'])
            c = self.con()
            c.execute("UPDATE files SET status='done' WHERE id=(SELECT max(id) FROM files WHERE status='pending')")
            c.commit(); c.close()
        with mock.patch.object(state, 'reload', return_value=self.cfg), mock.patch.object(state, 'run_index', side_effect=batch) as runner, mock.patch.object(state.wake, 'wait', side_effect=EndTick):
            with self.assertRaises(EndTick): state.scheduler()
            self.assertEqual(runner.call_count, 2)
        self.c.execute("UPDATE files SET status='pending' WHERE id IN (?,?)", (a,b)); self.c.commit()
        state.extract_paused = True
        with mock.patch.object(state, 'reload', return_value=self.cfg), mock.patch.object(state, 'run_index') as runner, mock.patch.object(state.wake, 'wait', side_effect=EndTick):
            with self.assertRaises(EndTick): state.scheduler()
            runner.assert_not_called()
        proc = mock.Mock()
        proc.stdout = mock.Mock()
        proc.stdout.__iter__ = mock.Mock(return_value=iter([]))
        proc.wait.return_value = 0
        with mock.patch('filedex.web.server.subprocess.Popen', return_value=proc) as spawn, mock.patch.object(state, 'say'):
            state.run_index(scan=False)
            cmd = spawn.call_args.args[0]
            self.assertIn('--no-scan', cmd); self.assertIn('--newest-first', cmd)
            self.assertEqual(cmd[cmd.index('--limit')+1], str(self.cfg['storage']['extract_batch']))
            state.run_index(scan=True)
            self.assertNotIn('--no-scan', spawn.call_args.args[0])



class StorageApiTests(test_api.ApiTests):
    def session(self):
        r, _ = self.call('POST', '/api/login', {'password': self.cfg['web']['password']}, auth=False, raw=True)
        return {'Cookie': r.getheader('Set-Cookie').split(';')[0]}

    def test_storage_contract(self):
        headers = self.session()
        self.index()
        for endpoint in ('/api/library', '/api/roots'):
            self.assertEqual(self.call('GET', endpoint)[0], 404)
        for endpoint in ('/api/reindex', '/api/clear'):
            self.assertEqual(self.call('POST', endpoint, {})[0], 404)
        for name, directory in (('../evil.txt', ''), ('a.txt', '../bad'), ('a.txt', '/absolute'), ('a.txt', 'a/.hidden'), ('a.txt', 'a//b'), ('a.txt', 'a\\b')):
            query = urllib.parse.urlencode({'name': name, 'dir': directory})
            self.assertEqual(self.call('POST', '/api/upload?' + query, b'x')[0], 400, query)
        st, up = self.call('POST', '/api/upload?name=a.txt&dir=Folder/sub&tag=hello', b'content')
        self.assertEqual(st, 200, up)
        fid = up['id']
        self.assertTrue(up['path'].endswith('/Inbox/Folder/sub/a.txt'))
        st, listing = self.call('GET', '/api/inbox?sort=name&offset=0&limit=1')
        self.assertEqual(st, 200)
        folder = listing['items'][0]
        self.assertNotIn('suggested', folder)
        self.assertEqual(self.call('POST', '/api/inbox/organize', {'items': [{'id': folder['id'], 'category': 'Documents'}]})[0], 400)
        st, out = self.call('POST', '/api/inbox/organize', {'items': [{'id': folder['id'], 'category': 'Projects'}], 'tags': ['project']})
        self.assertEqual((st, out['errors']), (200, []))
        self.assertEqual(self.fid(os.path.join(self.lib, 'Projects/Folder/sub/a.txt')), fid)
        st, renamed = self.call('POST', '/api/rename', {'id': fid, 'name': 'b.jpg'})
        self.assertEqual(st, 200, renamed)
        self.assertTrue(renamed['path'].endswith('/Projects/Folder/sub/b.jpg'))
        st, res = self.call('GET', '/api/search?category=Projects&count=100')
        self.assertEqual((res['total'], res['rows'][0]['category']), (1, 'Projects'))
        self.assertEqual(self.call('GET', '/api/facets?category=Inbox')[1], [])
        self.assertEqual(self.call('GET', '/api/tags/tree?category=Projects')[1]['total'], 1)
        st, show = self.call('GET', f'/api/show?id={fid}')
        self.assertIsNone(show['trashed'])
        self.assertEqual(self.call('POST', '/api/trash', {'ids': [folder['id']]})[1], {'ok': True, 'trashed': 1})
        self.assertEqual(self.call('GET', '/api/trash?limit=1')[1]['total'], 1)
        self.assertEqual(self.call('GET', '/api/search?count=100')[1]['total'], 0)
        self.assertEqual(self.call('GET', '/api/search?trashed=1&count=100')[1]['total'], 1)
        self.assertEqual(self.call('POST', '/api/trash/restore', {'ids': [folder['id']]})[0], 200)
        self.assertEqual(self.call('POST', '/api/reextract', {'scope': 'all'})[0], 403)
        c = self.con()
        c.execute("UPDATE files SET status='manual' WHERE id=?", (fid,)); c.commit(); c.close()
        self.assertEqual(self.call('POST', '/api/reextract', {'scope': 'all'}, headers=headers, auth=False)[0], 200)
        c = self.con()
        self.assertEqual(c.execute('SELECT status FROM files WHERE id=?', (fid,)).fetchone()[0], 'manual')
        # upload tag + organize tag sit on the folder; the file inherits both
        self.assertEqual({t['tag'] for t in db.file_tags(c, [folder['id']])[folder['id']]}, {'hello', 'project'})
        self.assertNotIn(fid, db.file_tags(c, [fid]))
        for t in ('hello', 'project'):
            self.assertIn(fid, [r['id'] for r in db.search(c, '', tags=[t], limit=10)])
        self.assertEqual([r['id'] for r in db.search(c, '', tags=['hello'], fold=True, limit=10)], [folder['id']])
        self.assertEqual(db.search(c, '', tagged=False, limit=10), [])
        self.assertEqual(db.search(c, '', tags=['hello'], not_tags=['project'], limit=10), [])
        self.assertEqual(tags.tree(c)['children'][0]['count'], 1)
        c.close()
        self.call('POST', '/api/stop', {})
        self.assertTrue(self.call('GET', '/api/status')[1]['extract_paused'])
        self.assertEqual(self.call('POST', '/api/extract', {'retry_errors': False})[1], {'ok': True})
        st, status = self.call('GET', '/api/status')
        self.assertFalse(status['extract_paused'])
        for field in ('pending', 'inbox', 'trash'): self.assertIn(field, status)
        for field in ('next_scan', 'scan_interval_minutes'): self.assertNotIn(field, status)
        st, info = self.call('GET', '/api/storage')
        self.assertEqual(set(info), {'root', 'inbox', 'trash', 'free_bytes', 'total_bytes', 'categories'})
        self.assertEqual(set(info['categories'][0]), {'name', 'ext', 'accept', 'dirs', 'default', 'files', 'bytes', 'folders'})
        self.assertEqual(self.call('POST', '/api/trash', {'ids': [folder['id']]})[0], 200)
        self.assertEqual(self.call('POST', '/api/trash/empty', {'all': True})[0], 403)
        self.assertEqual(self.call('POST', '/api/trash/empty', {'all': True}, headers=headers, auth=False)[0], 200)
        st, ls = self.call('GET', '/api/ls?path=' + urllib.parse.quote(self.lib))
        self.assertIsNone(ls['parent'])
        self.assertFalse(any(e['name'].startswith('.fdx-') for e in ls['entries']))

    def test_settings_check_jobs(self):
        self.index(); headers = self.session()
        cats = copy.deepcopy(self.cfg['storage']['categories'])
        st, out = self.call('POST', '/api/storage/categories', {'categories': cats}, headers=headers, auth=False)
        self.assertEqual((st, out), (200, {'ok': True, 'misplaced': 0}))
        self.assertEqual(self.call('POST', '/api/storage/categories', {'categories': []}, headers=headers, auth=False)[0], 400)
        write(os.path.join(self.lib, 'stray.txt'))
        st, report = self.call('GET', '/api/storage/check')
        self.assertEqual(report['problems'][0]['kind'], 'stray_root_file')
        st, result = self.call('POST', '/api/storage/fix', {'paths': [report['problems'][0]['path']]}, headers=headers, auth=False)
        self.assertEqual(st, 200, result)
        self.assertEqual(self.call('GET', '/api/storage/rebalance')[1], {'ops': [], 'count': 0})
        with mock.patch.object(server.S, 'start_job') as job:
            self.assertEqual(self.call('POST', '/api/storage/rebalance', {}, headers=headers, auth=False)[1], {'ok': True})
            self.assertEqual(job.call_args.args[0], 'rebalance')
        server.S.sync_requested = False
        self.assertEqual(self.call('POST', '/api/sync', {})[1], {'ok': True})
        self.assertEqual(self.call('POST', '/api/sync', {})[0], 409)
        server.S.sync_requested = False
        self.assertEqual(self.call('POST', '/api/reextract', {'scope': 'bad'}, headers=headers, auth=False)[0], 400)
        self.assertEqual(self.call('POST', '/api/reextract', {'scope': 'errors'}, headers=headers, auth=False)[0], 200)
        self.assertEqual(self.call('POST', '/api/views/export', {})[0], 400)

    def test_organize_all(self):
        self.index()
        st1, up1 = self.call('POST', '/api/upload?name=photo.jpg', b'img')
        st2, up2 = self.call('POST', '/api/upload?name=note.txt', b'txt')
        st3, up3 = self.call('POST', '/api/upload?name=code.py&dir=Repo', b'py')
        self.assertEqual((st1, st2, st3), (200, 200, 200))
        self.assertEqual(self.call('GET', '/api/inbox')[1]['total'], 3)
        st, out = self.call('POST', '/api/inbox/organize', {'all': True})
        self.assertEqual((st, out['errors']), (200, []))
        self.assertEqual(len(out['moved']), 3)
        self.assertEqual(self.call('GET', '/api/inbox')[1]['total'], 0)
        self.assertEqual(self.fid(os.path.join(self.lib, 'Pictures/photo.jpg')), up1['id'])
        self.assertEqual(self.fid(os.path.join(self.lib, 'Documents/note.txt')), up2['id'])
        self.assertEqual(self.fid(os.path.join(self.lib, 'Projects/Repo/code.py')), up3['id'])
