"""Empty LLM replies, re-extract scopes, extraction alongside moves/uploads, favorite tags,
keywords. Run: .venv/bin/python -m unittest discover -s tests"""
import os, sqlite3, unittest

from test_core import Base, FakeLLM, write  # noqa: F401 (sets FILEDEX_CONFIG_DIR first)
import test_api

from filedex import db, indexer, keywords, llm, storage, tags, util
from filedex.indexer import Indexer


def noisy_png(path, size=(160, 160)):
    from PIL import Image
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(path)  # > min_bytes
    return path


class Hooked(Base):
    """FakeLLM with a per-request hook (to act while a file is being extracted)."""
    def setUp(self):
        super().setUp()
        self.reply, FakeLLM.reply = FakeLLM.reply, "一张测试图片"
        self.hook = None
        orig = FakeLLM.do_POST
        test = self

        def do_POST(handler):
            if test.hook:
                h, test.hook = test.hook, None
                h()
            orig(handler)
        FakeLLM.do_POST, self._orig = do_POST, orig
        self.cfg["plugins"]["image_llm"] = {"enabled": True}

    def tearDown(self):
        FakeLLM.do_POST, FakeLLM.reply = self._orig, self.reply
        super().tearDown()

    def con(self):
        return db.connect(self.cfg["db_path"])

    def row(self, c, path):
        return c.execute("SELECT f.*, fts.body, fts.kw FROM files f JOIN fts ON fts.rowid=f.id WHERE f.path=?", (path,)).fetchone()


class EmptyReplyTests(Hooked):
    def test_empty_reply_is_an_error_and_incomplete_rows_requeue(self):
        a = noisy_png(os.path.join(self.lib, "Pictures", "a.png"))
        b = noisy_png(os.path.join(self.lib, "Pictures", "b.png"))
        FakeLLM.reply = ""
        with self.assertRaises(llm.EmptyReply):
            llm.chat({**llm.resolve(self.cfg), "retries": 1}, "hi")
        Indexer(self.cfg, log=lambda m: None).run()
        c = self.con()
        r = self.row(c, a)
        self.assertEqual(r["status"], "error")
        self.assertIn("EmptyReply", r["error"])
        # a row stored by an older version: "done" with only the EXIF/size line
        c.execute("UPDATE files SET status='done', error=NULL WHERE path=?", (b,))
        c.execute("UPDATE fts SET body='size: 160x160\n' WHERE rowid=(SELECT id FROM files WHERE path=?)", (b,))
        c.commit()
        self.assertEqual(indexer.requeue(self.cfg, c, "incomplete", dry_run=True), 1)
        self.assertEqual(indexer.requeue(self.cfg, c, "errors"), 1)
        self.assertEqual(indexer.requeue(self.cfg, c, "incomplete", plugin="image_llm"), 1)
        c.commit()
        FakeLLM.reply = "一张测试图片"
        Indexer(self.cfg, log=lambda m: None).run(scan=False)
        for p in (a, b):
            r = self.row(c, p)
            self.assertEqual(r["status"], "done")
            self.assertIn("一张测试图片", r["body"])
        self.assertEqual(indexer.requeue(self.cfg, c, "incomplete"), 0)
        c.close()


class ConcurrentExtractTests(Hooked):
    def test_move_during_extraction_keeps_result(self):
        a = noisy_png(os.path.join(self.lib, "Inbox", "a.png"))
        Indexer(self.cfg, log=lambda m: None).run(extract=False)
        c = self.con()
        fid = self.row(c, a)["id"]

        def organize():  # what the web UI does while the extraction batch runs
            con = db.connect(self.cfg["db_path"])
            storage.organize(self.cfg, con, [{"id": fid, "category": "Pictures"}])
            con.close()
        self.hook = organize
        Indexer(self.cfg, log=lambda m: None).run(scan=False)
        r = c.execute("SELECT f.path, f.status, fts.body FROM files f JOIN fts ON fts.rowid=f.id WHERE f.id=?", (fid,)).fetchone()
        self.assertEqual(r["path"], os.path.join(self.lib, "Pictures", "a.png"))
        self.assertEqual(r["status"], "done")
        self.assertIn("一张测试图片", r["body"])
        c.close()

    def test_replaced_during_extraction_stays_pending(self):
        a = noisy_png(os.path.join(self.lib, "Pictures", "a.png"))
        Indexer(self.cfg, log=lambda m: None).run(extract=False)

        def replace():
            os.utime(a, (5, 5))
            con = db.connect(self.cfg["db_path"])
            Indexer(self.cfg, log=lambda m: None).register(con, a); con.commit(); con.close()
        self.hook = replace
        Indexer(self.cfg, log=lambda m: None).run(scan=False)
        c = self.con()
        self.assertEqual(self.row(c, a)["status"], "pending")  # stale result dropped, redone next batch
        c.close()

    def test_extract_lock_is_separate(self):
        bulk = util.acquire_lock(self.cfg)
        try:
            ex = util.acquire_lock(self.cfg, kind="extract")
            self.assertIsNotNone(ex)
            self.assertIsNone(util.acquire_lock(self.cfg, kind="extract"))
            os.close(ex)
        finally:
            os.close(bulk)


class FavoriteTests(Base):
    def test_favorites(self):
        a = write(os.path.join(self.lib, "Documents", "a.md"), "a")
        Indexer(self.cfg, log=lambda m: None).run()
        c = db.connect(self.cfg["db_path"])
        fa = c.execute("SELECT id FROM files WHERE path=?", (a,)).fetchone()[0]
        tags.add(c, [fa], ["歌手/周杰伦"])
        self.assertEqual(tags.set_favorites(c, ["收藏", "歌手/周杰伦", "收藏"]), ["收藏", "歌手/周杰伦"])
        c.commit()
        tags.prune(c)  # an unused favorite survives prune
        self.assertEqual([f["name"] for f in tags.favorites(c)], ["收藏", "歌手/周杰伦"])
        self.assertEqual({r["name"]: r["fav"] for r in tags.listing(c)}["收藏"], 1)
        tags.rename(c, "歌手", "Artists")
        self.assertEqual([f["name"] for f in tags.favorites(c)], ["收藏", "Artists/周杰伦"])
        self.assertTrue(any(t["name"] == "收藏" and t["fav"] == 1 for t in tags.export(c)["tags"]))
        tags.set_favorites(c, ["Artists/周杰伦"])
        self.assertEqual([f["name"] for f in tags.favorites(c)], ["Artists/周杰伦"])
        self.assertIsNone(c.execute("SELECT 1 FROM tags WHERE name=?", ("收藏",)).fetchone())  # unused + no longer favorite: pruned
        c.close()


class KeywordTests(Base):
    def setUp(self):
        super().setUp()
        self.reply = FakeLLM.reply
        self.cfg["keywords"] = {**self.cfg["keywords"], "enabled": True}

    def tearDown(self):
        FakeLLM.reply = self.reply
        super().tearDown()

    def test_pipeline_search_manual(self):
        a = write(os.path.join(self.lib, "Documents", "a.md"), "台风天气预报 内容")
        b = write(os.path.join(self.lib, "Documents", "b.md"), "别的东西")
        FakeLLM.reply = '好的：["气象", "Typhoon", "气象", "#预报"]'
        r = Indexer(self.cfg, log=lambda m: None).run()
        self.assertEqual(r["keywords"], 2)
        c = db.connect(self.cfg["db_path"])
        fa = c.execute("SELECT id FROM files WHERE path=?", (a,)).fetchone()[0]
        self.assertEqual(keywords.of_file(c, fa), {"keywords": ["气象", "Typhoon", "预报"], "status": "done", "error": None})
        prompt = FakeLLM.calls[-1]["messages"][0]["content"]
        self.assertNotIn("{content}", prompt)
        # normal search hits keywords; the exact filter matches whole keywords only
        self.assertEqual(len(db.search(c, "typhoon")), 2)
        self.assertEqual(len(db.search(c, "typhoon", field="fast")), 0)
        self.assertEqual(len(db.search(c, "", keyword=["typhoon"])), 2)
        self.assertEqual(len(db.search(c, "", keyword=["typh"])), 0)
        self.assertEqual(db.search(c, "台风", keyword="气象", with_keywords=True)[0]["keywords"], ["气象", "Typhoon", "预报"])
        self.assertEqual(db.facets(c, by="keyword")[0]["count"], 2)
        # manual keywords survive a content change; generated ones are redone
        keywords.set_manual(c, fa, ["手动", "手动", " 词 "]); c.commit()
        write(a, "改过的内容", mtime=12345)
        write(b, "也改了", mtime=12345)
        FakeLLM.reply = '["新的"]'
        Indexer(self.cfg, log=lambda m: None).run()
        self.assertEqual(keywords.of_file(c, fa)["keywords"], ["手动", "词"])
        self.assertEqual(keywords.of_file(c, fa)["status"], "manual")
        fb = c.execute("SELECT id FROM files WHERE path=?", (b,)).fetchone()[0]
        self.assertEqual(keywords.of_file(c, fb)["keywords"], ["新的"])
        # clearing manual -> automatic again
        keywords.set_manual(c, fa, []); c.commit()
        self.assertEqual(keywords.todo(c), 1)
        # a reply without keywords is an error; requeue retries it
        FakeLLM.reply = "  "
        Indexer(self.cfg, log=lambda m: None).run(scan=False)
        self.assertEqual(keywords.of_file(c, fa)["status"], "error")
        self.assertEqual(keywords.requeue(c, "errors"), 1); c.commit()
        FakeLLM.reply = '["好了"]'
        Indexer(self.cfg, log=lambda m: None).run(scan=False)
        self.assertEqual(keywords.of_file(c, fa)["keywords"], ["好了"])
        # rules can filter on keywords
        rid = tags.save_rule(c, {"name": "kw", "filters": {"keyword": ["好了"]}, "tags": ["有关键词"]})
        tags.run_rules(c, [rid])
        self.assertEqual([r["id"] for r in db.search(c, "", tags=["有关键词"])], [fa])
        c.close()

    def test_disabled_does_nothing(self):
        self.cfg["keywords"]["enabled"] = False
        write(os.path.join(self.lib, "Documents", "a.md"), "abc")
        n = len(FakeLLM.calls)
        r = Indexer(self.cfg, log=lambda m: None).run()
        self.assertNotIn("keywords", r)
        self.assertEqual(len(FakeLLM.calls), n)

    def test_force_run_when_disabled(self):
        self.cfg["keywords"]["enabled"] = False
        write(os.path.join(self.lib, "Documents", "a.md"), "abc def")
        write(os.path.join(self.lib, "Documents", "b.md"), "ghi jkl")
        Indexer(self.cfg, log=lambda m: None).run()
        c = db.connect(self.cfg["db_path"])
        self.assertEqual(keywords.run(self.cfg, c), {})  # off: nothing
        FakeLLM.reply = '["k"]'
        self.assertEqual(keywords.run(self.cfg, c, limit=1, force=True), {"keywords": 1, "keyword_errors": 0, "left": 1})
        self.assertEqual(keywords.run(self.cfg, c, force=True)["left"], 0)
        c.close()

    def test_unreachable_endpoint_marks_nothing(self):
        write(os.path.join(self.lib, "Documents", "a.md"), "abc def")
        self.cfg["keywords"]["enabled"] = False
        Indexer(self.cfg, log=lambda m: None).run()
        prov = self.cfg["llm"]["providers"][self.cfg["llm"]["default"]]
        url, prov["base_url"], prov["retries"] = prov["base_url"], "http://127.0.0.1:9/v1", 1
        c = db.connect(self.cfg["db_path"])
        try:
            r = keywords.run(self.cfg, c, force=True)
        finally:
            prov["base_url"] = url
        self.assertIn("keywords_unreachable", r)
        self.assertEqual((r["keyword_errors"], keywords.todo(c)), (0, 1))
        c.close()

    def test_v4_fts_migrates(self):
        p = os.path.join(self.dir, "old.db")
        c = sqlite3.connect(p)
        c.executescript("""CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, dir TEXT NOT NULL,
          name TEXT NOT NULL, ext TEXT NOT NULL, size INTEGER NOT NULL, mtime REAL NOT NULL, ctime REAL NOT NULL,
          is_dir INTEGER NOT NULL DEFAULT 0, plugin TEXT, status TEXT NOT NULL DEFAULT 'pending', error TEXT,
          indexed_at REAL, seen INTEGER NOT NULL DEFAULT 0);
          CREATE TABLE tags(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, parent_id INTEGER,
          color TEXT, icon TEXT, description TEXT, pinned INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
          CREATE VIRTUAL TABLE fts USING fts5(name, path, body, tokenize='trigram case_sensitive 0');
          CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
          INSERT INTO files VALUES(7,'/x/a.txt','/x','a.txt','.txt',1,1,1,0,'text','done',NULL,1,1);
          INSERT INTO fts(rowid,name,path,body) VALUES(7,'a.txt','/x/a.txt','旧的正文内容');
          INSERT INTO meta VALUES('schema_version','4');""")
        c.commit(); c.close()
        c = db.connect(p)
        self.assertEqual([r[1] for r in c.execute("PRAGMA table_info(fts)")], ["name", "path", "body", "kw"])
        self.assertEqual(db.search(c, "正文内容")[0]["id"], 7)
        self.assertEqual(keywords.todo(c), 1)
        c.close()


class SuggestPromptTests(Base):
    def test_custom_prompt(self):
        write(os.path.join(self.lib, "Documents", "a.md"), "正文ABC")
        Indexer(self.cfg, log=lambda m: None).run()
        c = db.connect(self.cfg["db_path"])
        fid = c.execute("SELECT id FROM files WHERE name='a.md'").fetchone()[0]
        c.close()
        old, FakeLLM.reply = FakeLLM.reply, '["主题/测试"]'
        try:
            self.cfg["suggest"] = {**self.cfg["suggest"], "prompt": "给 {name} 最多 {max_tags} 个标签 {json}"}
            self.assertEqual(tags.suggest(self.cfg, [fid])["suggested"], 1)
            p = FakeLLM.calls[-1]["messages"][0]["content"]
            self.assertTrue(p.startswith("给 a.md 最多 6 个标签 {json}"))  # unknown braces kept
            self.assertIn("正文ABC", p)  # no {body}: content appended
        finally:
            FakeLLM.reply = old


class UploadLockApiTests(test_api.ApiTests):
    def test_upload_not_blocked_by_extraction(self):
        from filedex.web import api_files
        ex = util.acquire_lock(self.cfg, kind="extract")  # a background extraction batch
        try:
            st, up = self.call("POST", "/api/upload?name=a.txt", b"one")
            self.assertEqual(st, 200)
            st, up2 = self.call("POST", "/api/upload?name=a.txt", b"two")
            self.assertEqual((st, up2["renamed"], os.path.basename(up2["path"])), (200, True, "a (2).txt"))
        finally:
            os.close(ex)
        bulk, api_files.UPLOAD_LOCK_WAIT = util.acquire_lock(self.cfg), 0.5
        try:
            self.assertEqual(self.call("POST", "/api/upload?name=b.txt", b"x")[0], 409)  # a scan/move: wait, then 409
        finally:
            os.close(bulk); api_files.UPLOAD_LOCK_WAIT = 20

    def test_keyword_and_favorite_routes(self):
        a = write(os.path.join(self.lib, "Documents", "a.md"), "内容")
        Indexer(self.cfg, log=lambda m: None).run()
        st, res = self.call("GET", "/api/search?q=a.md")
        fid = res["rows"][0]["id"]
        st, r = self.call("POST", "/api/keywords", {"id": fid, "keywords": ["甲", "乙"]})
        self.assertEqual((st, r["keywords"]), (200, ["甲", "乙"]))
        st, r = self.call("GET", f"/api/show?id={fid}")
        self.assertEqual((r["keywords"], r["kw_status"]), (["甲", "乙"], "manual"))
        st, r = self.call("GET", "/api/search?keyword=%E7%94%B2")
        self.assertEqual([x["id"] for x in r["rows"]], [fid])
        self.assertEqual(r["rows"][0]["keywords"], ["甲", "乙"])
        FakeLLM.reply, old = '["丙"]', FakeLLM.reply
        try:
            st, r = self.call("POST", "/api/keywords/generate", {"id": fid})
        finally:
            FakeLLM.reply = old
        self.assertEqual((st, r["keywords"]), (200, ["丙"]))
        st, r = self.call("GET", "/api/keywords")
        self.assertEqual(r[0]["key"], "丙")
        st, r = self.call("POST", "/api/tags/favorites", {"tags": ["B", "A"]})
        self.assertEqual(r["tags"], ["B", "A"])
        self.assertEqual([x["name"] for x in self.call("GET", "/api/tags/favorites")[1]], ["B", "A"])
        self.assertEqual(self.call("POST", "/api/reextract", {"scope": "errors"})[0], 403)  # browser session only
        r0, _ = self.call("POST", "/api/login", {"password": self.cfg["web"]["password"]}, auth=False, raw=True)
        cookie = {"Cookie": r0.getheader("Set-Cookie").split(";")[0]}
        st, r = self.call("POST", "/api/reextract", {"scope": "incomplete", "dry_run": True}, headers=cookie, auth=False)
        self.assertEqual((st, r["count"]), (200, 0))

    def test_stop_kinds(self):
        from filedex.web.server import S
        Indexer(self.cfg, log=lambda m: None).run()
        S.extract_paused = S.keywords_paused = S.thumbs_paused = False
        self.assertEqual(self.call("POST", "/api/stop", {"kind": "keywords"})[0], 200)
        self.assertEqual((S.keywords_paused, S.extract_paused, S.thumbs_paused), (True, False, False))
        self.assertEqual(self.call("POST", "/api/stop", {"kind": "bogus"})[0], 400)
        st, r = self.call("GET", "/api/status")
        self.assertTrue(r["keywords"]["paused"])
        st, r = self.call("POST", "/api/keywords/generate", {"scope": "todo"})
        self.assertEqual((st, S.keywords_paused, S.keywords_requested), (200, False, True))
        S.keywords_requested = False


if __name__ == "__main__":
    unittest.main()


class TokenScopeApiTests(test_api.ApiTests):
    """Per-key access: read-only vs read/write, allow/deny tag lists (deny wins, sub-tags and
    folder tags included), routes that don't understand scopes refuse limited keys."""
    test_flow = None  # the inherited end-to-end flow expects an empty store

    def setUp(self):
        super().setUp()
        from filedex import tokens
        from filedex.web import api_advanced, api_preview  # noqa: F401 (routes)
        d = os.path.join(self.lib, "Documents")
        p = {n: write(os.path.join(d, n + ".txt"), n + " scopetest") for n in ("tl", "priv", "other")}
        write(os.path.join(self.lib, "Projects", "proj", "in.txt"), "in scopetest")
        write(os.path.join(self.lib, "Projects", "proj", "secret.txt"), "secret scopetest")
        Indexer(server_cfg(), log=lambda m: None).run()
        con = db.connect(self.cfg["db_path"])
        self.id = {os.path.basename(r[0]).split(".")[0]: r[1] for r in con.execute("SELECT path, id FROM files")}
        tags.add(con, [self.id["tl"]], ["SCNU/Timeline"], "manual")
        tags.add(con, [self.id["priv"]], ["SCNU/Private"], "manual")
        tags.add(con, [self.id["other"]], ["Other"], "manual")
        tags.add(con, [self.id["proj"]], ["SCNU"], "manual")        # folder tag: everything inside counts
        tags.add(con, [self.id["secret"]], ["SCNU/Private/x"], "manual")  # sub-tag of a denied tag
        con.commit(); con.close()
        self.full = self.tok
        self.ro = tokens.create("ro", write=False, allow=["SCNU"], deny=["SCNU/Private"])["token"]
        self.rw = tokens.create("rw", write=True, allow=["scnu"], deny=["SCNU/Private"])["token"]
        self.plain_ro = tokens.create("plain", write=False)["token"]

    def as_(self, tok, *a, **k):
        self.tok = tok
        return self.call(*a, **k)

    def names(self, tok):
        st, r = self.as_(tok, "GET", "/api/search?q=scopetest&count=100&limit=100")
        self.assertEqual(st, 200)
        return sorted(os.path.basename(x["path"]).split(".")[0] for x in r["rows"])

    def test_scope_visibility(self):
        self.assertEqual(self.names(self.full), ["in", "other", "priv", "secret", "tl"])
        self.assertEqual(self.names(self.ro), ["in", "tl"])
        for name, want in (("tl", 200), ("in", 200), ("priv", 403), ("secret", 403), ("other", 403)):
            self.assertEqual(self.as_(self.ro, "GET", f"/api/show?id={self.id[name]}")[0], want, name)
            self.assertEqual(self.as_(self.ro, "GET", f"/api/file?id={self.id[name]}")[0], want, name)
        self.assertEqual(self.as_(self.ro, "GET", f"/api/link?id={self.id['priv']}")[0], 403)
        st, r = self.as_(self.ro, "GET", "/api/tags?limit=100")
        self.assertEqual(sorted(t["name"] for t in r), ["SCNU", "SCNU/Timeline"])
        st, r = self.as_(self.ro, "GET", "/api/ls?path=" + os.path.join(self.lib, "Projects", "proj"))
        self.assertEqual([e["name"] for e in r["entries"]], ["in.txt"])
        # a folder ZIP leaves out files the key can't see
        r, body = self.as_(self.ro, "GET", f"/api/zip?ids={self.id['proj']}", raw=True)
        import io, zipfile
        self.assertEqual(zipfile.ZipFile(io.BytesIO(body)).namelist(), ["proj/in.txt"])
        self.assertEqual(self.as_(self.ro, "GET", f"/api/zip?ids={self.id['tl']},{self.id['priv']}")[0], 403)

    def test_scope_routes_and_writes(self):
        # not scope-aware -> refused for limited keys, fine for full ones
        for path in ("/api/status", "/api/tags/tree", "/api/inbox"):
            self.assertEqual(self.as_(self.ro, "GET", path)[0], 403, path)
            self.assertEqual(self.as_(self.full, "GET", path)[0], 200, path)
        self.assertEqual(self.as_(self.ro, "POST", "/api/query/sql", {"sql": "SELECT 1"})[0], 403)
        self.assertEqual(self.as_(self.plain_ro, "POST", "/api/query/sql", {"sql": "SELECT 1"})[0], 200)  # read-only POST
        # read-only keys can't write
        self.assertEqual(self.as_(self.ro, "POST", "/api/tags/add", {"ids": [self.id["tl"]], "tags": ["T"]})[0], 403)
        self.assertEqual(self.as_(self.plain_ro, "POST", "/api/tags/add", {"ids": [self.id["tl"]], "tags": ["T"]})[0], 403)
        # read/write limited key: only inside its scope
        self.assertEqual(self.as_(self.rw, "POST", "/api/tags/add", {"ids": [self.id["tl"]], "tags": ["SCNU/New"]})[0], 200)
        self.assertEqual(self.as_(self.rw, "POST", "/api/tags/add", {"ids": [self.id["other"]], "tags": ["SCNU"]})[0], 403)
        self.assertEqual(self.as_(self.rw, "POST", "/api/keywords", {"id": self.id["priv"], "keywords": ["k"]})[0], 403)
        self.assertEqual(self.as_(self.rw, "POST", "/api/trash", {"ids": [self.id["other"]]})[0], 403)
        # uploads must land inside the key's tags
        self.assertEqual(self.as_(self.rw, "POST", "/api/upload?name=u.txt", b"x")[0], 403)
        self.assertEqual(self.as_(self.rw, "POST", "/api/upload?name=u.txt&tag=SCNU/Private/y", b"x")[0], 403)
        self.assertEqual(self.as_(self.rw, "POST", "/api/upload?name=u.txt&tag=SCNU/Inbox", b"x")[0], 200)
        # tokens without limits behave like before
        self.assertEqual(self.as_(self.full, "POST", "/api/tags/add", {"ids": [self.id["priv"]], "tags": ["T"]})[0], 200)

    def test_sql_route_is_read_only(self):
        st, r = self.call("POST", "/api/query/sql", {"sql": "SELECT count(*) AS n FROM files WHERE is_dir=0"})
        self.assertEqual((st, r["columns"], r["rows"]), (200, ["n"], [[5]]))
        for bad in ("DELETE FROM files", "SELECT 1; DELETE FROM files", "WITH x AS (SELECT 1) DELETE FROM files",
                    "PRAGMA writable_schema=1"):
            self.assertEqual(self.call("POST", "/api/query/sql", {"sql": bad})[0], 400, bad)
        st, r = self.call("POST", "/api/query/sql", {"sql": "SELECT id, name FROM files WHERE is_dir=0 ORDER BY name",
                                                      "filters": {"tag": ["SCNU"], "not_tag": ["SCNU/Private"]}})
        self.assertEqual((st, [x[1] for x in r["rows"]]), (200, ["in.txt", "tl.txt"]))  # folder tag counts too
        self.assertEqual(self.call("POST", "/api/query/sql", {"sql": "SELECT name FROM files", "filters": {"tag": ["SCNU"]}})[0], 400)
        con = db.connect(self.cfg["db_path"], readonly=True)
        n = con.execute("SELECT count(*) FROM files").fetchone()[0]; con.close()
        self.assertEqual(self.call("POST", "/api/query/sql", {"sql": "SELECT count(*) FROM files"})[1]["rows"], [[n]])


def server_cfg():
    from filedex.web.server import S
    return S.cfg


class WebDavTests(TokenScopeApiTests):
    """Read-only WebDAV over the tag tree, per-token scope and switches."""
    test_scope_visibility = None

    def setUp(self):
        super().setUp()
        from filedex import tokens
        self.dav = tokens.create("dav", write=False, allow=["SCNU"], deny=["SCNU/Private"], dav=True)["token"]
        self.nodav = self.ro

    def dav_(self, tok, method, path, depth="1"):
        import base64
        h = {"Authorization": "Basic " + base64.b64encode(f"x:{tok}".encode()).decode(), "Depth": depth}
        self.tok = None
        return self.call(method, path, headers=h, auth=False)

    def test_dav(self):
        from filedex import tokens
        self.assertEqual(self.dav_(self.nodav, "PROPFIND", "/dav/")[0], 401)
        st, x = self.dav_(self.dav, "PROPFIND", "/dav/")
        self.assertEqual(st, 207)
        self.assertIn(b"/dav/SCNU/", x)
        st, x = self.dav_(self.dav, "PROPFIND", "/dav/SCNU/")
        self.assertIn(b"/dav/SCNU/Timeline/", x); self.assertIn(b"/dav/SCNU/proj/", x)
        self.assertNotIn(b"Private", x); self.assertNotIn(b"tl.txt", x)
        st, x = self.dav_(self.dav, "PROPFIND", "/dav/SCNU/proj/")
        self.assertIn(b"in.txt", x); self.assertNotIn(b"secret.txt", x)  # deny applies inside folders
        st, x = self.dav_(self.dav, "GET", "/dav/SCNU/Timeline/tl.txt")
        self.assertEqual((st, x), (200, b"tl scopetest"))
        self.assertEqual(self.dav_(self.dav, "GET", "/dav/SCNU/Private/priv.txt")[0], 404)
        self.assertEqual(self.dav_(self.dav, "PUT", "/dav/SCNU/a.txt")[0], 403)
        self.assertEqual(self.dav_(self.dav, "OPTIONS", "/dav/")[0], 200)
        tid = next(t["id"] for t in tokens.listing() if t["name"] == "dav")
        tokens.update(tid, dav_flat=True)
        st, x = self.dav_(self.dav, "PROPFIND", "/dav/SCNU/")
        self.assertIn(b"tl.txt", x); self.assertNotIn(b"priv.txt", x)


class TokenSecretTests(Base):
    def test_listed_and_reset(self):
        from filedex import tokens
        t = tokens.create("x")
        self.assertEqual(next(r for r in tokens.listing() if r["id"] == t["id"])["token"], t["token"])
        n = tokens.reset(t["id"])["token"]
        self.assertIsNone(tokens.verify(t["token"])); self.assertEqual(tokens.verify(n), t["id"])
