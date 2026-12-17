"""End-to-end tests on a scratch tree. Run: .venv/bin/python -m unittest discover -s tests

Each test class gets its own FILEDEX_CONFIG_DIR / roots / db under a temp dir (set before
filedex modules read the environment), and a tiny local HTTP server stands in for the LLM.
"""
import http.server, json, os, shutil, socketserver, sys, tempfile, threading, time, unittest

TMP = os.path.realpath(tempfile.mkdtemp(prefix="fdx-test-"))
os.environ["FILEDEX_CONFIG_DIR"] = os.path.join(TMP, "cfg")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from filedex import config, db, keywords, library, llm, tags, tokens  # noqa: E402
from filedex.indexer import Indexer  # noqa: E402


# ---------------------------------------------------------------- fake OpenAI-compatible endpoint
class FakeLLM(http.server.BaseHTTPRequestHandler):
    reply = '["人物/測試員", "主題/單元測試"]'
    calls = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLLM.calls.append(body)
        out = json.dumps({"choices": [{"message": {"content": FakeLLM.reply}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def start_llm():
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeLLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def write(path, data=b"x", mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)
    if mtime:
        os.utime(path, (mtime, mtime))
    return path


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.llm = start_llm()

    def setUp(self):  # fresh tree + db per test
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.src = os.path.join(self.dir, "src")
        self.lib = os.path.join(self.dir, "Storage")
        url = f"http://127.0.0.1:{self.llm.server_address[1]}/v1"
        self.cfg = config._merge(config.DEFAULT, {
            "db_path": os.path.join(self.dir, "index.db"),
            "plugin_dirs": [os.path.join(config.REPO, "plugins")],
            "plugins": {"image_llm": {"enabled": False}, "text_llm": {"enabled": False},
                        "office": {"enabled": False}},
            "llm": {"default": "fake", "providers": {"fake": {"base_url": url, "api_key": "k", "model": "m",
                                                              "retries": 1}}},
            "storage": {"root": self.lib, "reserve_mb": 0},
        })
        os.makedirs(self.lib, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    @classmethod
    def tearDownClass(cls):
        cls.llm.shutdown()
        cls.llm.server_close()

    def index(self):
        return Indexer(self.cfg, log=lambda m: None).run()

    def con(self):
        return db.connect(self.cfg["db_path"])

    def fid(self, path):
        c = self.con()
        try:
            r = c.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()
            return r[0] if r else None
        finally:
            c.close()


# ---------------------------------------------------------------- tags
class TagTests(Base):
    def test_tree_rename_delete(self):
        a = write(os.path.join(self.lib, "Documents", "a.md"), "hello world alpha")
        b = write(os.path.join(self.lib, "Documents", "b.md"), "hello beta")
        self.index()
        c = self.con()
        fa, fb = self.fid(a), self.fid(b)
        tags.add(c, [fa], ["人物/永雛塔菲/表情", "主題/測試"])
        tags.add(c, [fb], ["人物/晴小姐"])
        c.commit()
        # hierarchy: parent counts include descendants, de-duplicated per file
        top = {x["name"]: x["count"] for x in tags.tree(c)["children"]}
        self.assertEqual(top["人物"], 2)
        self.assertEqual(top["主題"], 1)
        sub = {x["label"]: x["count"] for x in tags.tree(c, "人物")["children"]}
        self.assertEqual(sub, {"永雛塔菲": 1, "晴小姐": 1})
        # search by parent tag matches descendants; unknown tag matches nothing
        self.assertEqual(len(db.search(c, "", tags=["人物"])), 2)
        self.assertEqual(len(db.search(c, "", tags=["人物/永雛塔菲"])), 1)
        self.assertEqual(len(db.search(c, "", tags=["不存在"])), 0)
        self.assertEqual(len(db.search(c, "hello", not_tags=["人物/晴小姐"])), 1)
        self.assertEqual(tags.tree(c)["untagged"], 0)
        # case-insensitive, whitespace-normalized names
        tags.add(c, [fb], [" 人物 / 永雛塔菲 "]); c.commit()
        self.assertEqual(len(db.search(c, "", tags=["人物/永雛塔菲"])), 2)
        # rename merges into an existing tag, rules follow
        rid = tags.save_rule(c, {"name": "r", "query": "beta", "tags": ["人物/晴小姐"]})
        tags.rename(c, "人物/晴小姐", "人物/永雛塔菲"); c.commit()
        self.assertEqual(json.loads(c.execute("SELECT tags FROM rules WHERE id=?", (rid,)).fetchone()[0]),
                         ["人物/永雛塔菲"])
        self.assertIsNone(db.tag_index(c).id("人物/晴小姐"))
        # moving a subtree under a new parent
        tags.rename(c, "人物/永雛塔菲", "角色/虛擬主播/永雛塔菲"); c.commit()
        self.assertIsNotNone(db.tag_index(c).id("角色/虛擬主播/永雛塔菲/表情"))
        self.assertEqual(len(db.search(c, "", tags=["角色"])), 2)
        with self.assertRaises(ValueError):
            tags.rename(c, "角色", "角色/x")
        # delete removes the subtree and prunes now-empty parents
        tags.delete(c, "角色"); c.commit()
        self.assertEqual(len(db.search(c, "", tags=["角色"])), 0)
        self.assertEqual({r[0] for r in c.execute("SELECT name FROM tags")}, {"主題", "主題/測試"})
        # pinned tags survive without files
        tags.set_meta(c, "狀態/待整理", color="#ff8800"); tags.prune(c); c.commit()
        self.assertIsNotNone(db.tag_index(c).id("狀態/待整理"))
        c.close()

    def test_rules_sync_and_templates(self):
        p1 = write(os.path.join(self.lib, "Pictures", "taffy_1.png"), b"1")
        p2 = write(os.path.join(self.lib, "Pictures", "other.png"), b"22")
        p3 = write(os.path.join(self.lib, "Projects", "Demo", "src", "main.py"), "print(1)")
        self.index()
        c = self.con()
        rid = tags.save_rule(c, {"name": "taffy", "query": "taffy", "filters": {"field": "name"},
                                 "tags": ["人物/永雛塔菲"]})
        rid2 = tags.save_rule(c, {"name": "projects", "filters": {"under": [os.path.join(self.lib, "Projects")]},
                                  "tags": ["專案/{1}", "格式/{ext}"]})
        res = tags.run_rules(c)
        self.assertTrue(all("error" not in r for r in res), res)
        self.assertEqual([x["path"] for x in db.search(c, "", tags=["人物/永雛塔菲"])], [p1])
        self.assertEqual([x["path"] for x in db.search(c, "", tags=["專案/Demo"])], [p3])
        self.assertEqual([x["path"] for x in db.search(c, "", tags=["格式/py"])], [p3])
        # file stops matching -> rule tag removed; manual tag on the same tag survives
        tags.add(c, [self.fid(p1)], ["人物/永雛塔菲"]); c.commit()
        os.rename(p2, os.path.join(self.lib, "Pictures", "taffy_2.png"))
        c.close(); self.index(); c = self.con()
        self.assertEqual(len(db.search(c, "", tags=["人物/永雛塔菲"])), 2)
        c.execute("UPDATE rules SET enabled=0 WHERE id=?", (rid,)); c.commit()
        tags.run_rules(c)
        names = [x["name"] for x in db.search(c, "", tags=["人物/永雛塔菲"])]
        self.assertEqual(names, ["taffy_1.png"])  # only the manual link remains
        # validation
        with self.assertRaises(ValueError):
            tags.save_rule(c, {"name": "all", "tags": ["x"]})
        with self.assertRaises(ValueError):
            tags.save_rule(c, {"name": "bad", "query": "a", "tags": ["x/{nope}"]})
        with self.assertRaises(ValueError):
            tags.save_rule(c, {"name": "need under", "query": "a", "tags": ["x/{1}"]})
        prev = tags.preview_rule(c, {"name": "p", "filters": {"ext": ["py"]}, "tags": ["t/{stem}"]})
        self.assertEqual(prev["count"], 1)
        self.assertEqual(prev["sample"][0]["tags"], ["t/main"])
        tags.delete_rule(c, rid2); c.commit()
        self.assertEqual(len(db.search(c, "", tags=["專案"])), 0)
        c.close()

    def test_suggestions(self):
        p = write(os.path.join(self.lib, "Documents", "note.md"), "關於單元測試的筆記 " * 10)
        self.index()
        FakeLLM.reply = '好的：["人物/測試員", "主題/單元測試", "主題/單元測試"]'
        st = tags.suggest(self.cfg, [self.fid(p)])
        self.assertEqual(st["suggested"], 2)
        prompt = FakeLLM.calls[-1]["messages"][0]["content"]
        self.assertIn("note.md", prompt)
        self.assertIn("關於單元測試", prompt)
        c = self.con()
        pend = tags.pending(c)
        self.assertEqual(pend["total"], 1)
        self.assertEqual(tags.resolve_suggestions(c, True, self.fid(p), ["主題/單元測試"]), 1)
        self.assertEqual(tags.resolve_suggestions(c, False, self.fid(p)), 1)
        c.commit()
        ft = tags.of_file(c, self.fid(p))
        self.assertEqual([(t["tag"], t["sources"]) for t in ft], [("主題/單元測試", ["llm"])])
        self.assertEqual(tags.pending(c)["total"], 0)
        c.close()

    def test_export_import(self):
        p = write(os.path.join(self.lib, "Documents", "exp.txt"), "export me")
        self.index()
        c = self.con()
        tags.add(c, [self.fid(p)], ["主題/匯出"]); tags.set_meta(c, "主題/匯出", icon="📦")
        tags.save_rule(c, {"name": "exp", "query": "export", "tags": ["主題/規則"]})
        c.commit()
        data = tags.export(c)
        tags.delete(c, "主題"); c.execute("DELETE FROM rules"); c.commit()
        r = tags.import_(c, json.loads(json.dumps(data)))
        c.commit()
        self.assertEqual(r["missing_files"], 0)
        tags.run_rules(c)
        self.assertEqual({t["tag"] for t in tags.of_file(c, self.fid(p))}, {"主題/匯出", "主題/規則"})
        self.assertEqual(c.execute("SELECT icon FROM tags WHERE name='主題/匯出'").fetchone()[0], "📦")
        c.close()


# ---------------------------------------------------------------- indexer move detection
class MoveTests(Base):
    def test_move_keeps_tags_and_content(self):
        p = write(os.path.join(self.lib, "Inbox", "doc.md"), "unique content zeta")
        self.index()
        c = self.con()
        fid = self.fid(p)
        tags.add(c, [fid], ["主題/移動"]); c.commit(); c.close()
        Indexer(self.cfg).manual_edit(p, "manual body zeta")
        # move + rename (same size/mtime/ext, unique) and a plain move
        dst = os.path.join(self.lib, "Documents", "renamed.md")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(p, dst)
        s = self.index()
        self.assertEqual(s["moved"], 1, s)
        c = self.con()
        r = c.execute("SELECT f.id, f.status, fts.body FROM files f JOIN fts ON fts.rowid=f.id WHERE f.path=?",
                      (dst,)).fetchone()
        self.assertEqual(r["id"], fid)
        self.assertEqual(r["status"], "manual")
        self.assertEqual(r["body"], "manual body zeta")
        self.assertEqual([t["tag"] for t in tags.of_file(c, r["id"])], ["主題/移動"])
        self.assertIsNone(c.execute("SELECT 1 FROM files WHERE path=?", (p,)).fetchone())
        c.close()

    def test_ambiguous_rename_not_paired(self):
        t = time.time() - 1000
        a = write(os.path.join(self.lib, "Others", "a.bin"), b"same", t)
        b = write(os.path.join(self.lib, "Others", "b.bin"), b"same", t)
        self.index()
        c = self.con()
        tags.add(c, [self.fid(a)], ["x/a"]); tags.add(c, [self.fid(b)], ["x/b"]); c.commit(); c.close()
        os.rename(a, a + "1"); os.rename(b, b + "1")  # two candidates with equal size/mtime/ext
        s = self.index()
        self.assertEqual(s["moved"], 0, s)
        c = self.con()
        self.assertEqual(c.execute("SELECT count(*) FROM file_tags").fetchone()[0], 0)
        c.close()


# ---------------------------------------------------------------- library
class LibraryTests(Base):
    def test_import_plan_apply_undo(self):
        old = time.time() - 3600
        write(os.path.join(self.src, "Pictures", "塔菲表情", "1.gif"), b"gif1", old)
        write(os.path.join(self.src, "Pictures", "收藏", "1.gif"), b"gif2", old)          # name clash
        write(os.path.join(self.src, "Pictures", "收藏", "dup.gif"), b"gif1", old)        # same bytes as 1.gif
        write(os.path.join(self.src, "SCNU", "2026.09", "課件.pdf"), b"%PDF", old)
        write(os.path.join(self.src, "SCNU", "README.md"), "readme", old)
        write(os.path.join(self.src, "Projects", "App", ".git", "HEAD"), "ref", old)
        write(os.path.join(self.src, "Projects", "App", "main.py"), "print()", old)
        write(os.path.join(self.src, "Pictures", ".DS_Store"), b"junk", old)
        write(os.path.join(self.src, "Pictures", "new.png"), b"fresh")                   # unsettled
        spec = [{"path": os.path.join(self.src, "Pictures"), "tags": ["來源/旧盘"],
                 "map": {"塔菲表情": ["人物/永雛塔菲", "類型/表情包"], "收藏": ["狀態/收藏"]}, "settle_minutes": 5},
                {"path": os.path.join(self.src, "SCNU"), "tags": ["機構/華南師範大學"], "map": {"*": ["時間/{1}"]},
                 "exclude": ["README.md"]},
                {"path": os.path.join(self.src, "Projects"), "projects": True, "map": {"*": ["專案/{1}"]}}]
        p = library.plan(self.cfg, spec)
        ops = {(o["op"], os.path.relpath(o["dst"], self.lib)): o for o in p["ops"]}
        # breadth-first, sorted walk: 塔菲表情 (U+5854) is visited before 收藏 (U+6536)
        self.assertEqual(ops[("copy", "Pictures/1.gif")]["src"], os.path.join(self.src, "Pictures", "塔菲表情", "1.gif"))
        self.assertIn(("copy", "Pictures/1 (收藏).gif"), ops)  # name clash, different bytes
        self.assertIn(("dedupe", "Pictures/1.gif"), ops)       # dup.gif: identical bytes, other name
        self.assertNotIn(("copy", "Pictures/dup.gif"), ops)
        self.assertIn(("copy", "Documents/課件.pdf"), ops)
        self.assertIn(("tree", "Projects/App"), ops)
        self.assertEqual(p["skipped"]["unsettled"], 1)
        self.assertEqual(ops[("copy", "Documents/課件.pdf")]["tags"], ["機構/華南師範大學", "時間/2026.09"])
        self.assertEqual(ops[("tree", "Projects/App")]["tags"], ["專案/App"])
        r = library.apply(self.cfg, p["ops"])
        self.assertEqual(r["errors"], 0, r)
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "Projects", "App", ".git", "HEAD")))
        c = self.con()
        gif = self.fid(os.path.join(self.lib, "Pictures", "1.gif"))
        # dup.gif (收藏) had the same bytes: its tags were merged onto the kept copy
        self.assertEqual({t["tag"] for t in tags.of_file(c, gif)},
                         {"來源/旧盘", "人物/永雛塔菲", "類型/表情包", "狀態/收藏"})
        self.assertEqual(c.execute("SELECT origin FROM files WHERE id=?", (gif,)).fetchone()[0],
                         os.path.join(self.src, "Pictures", "塔菲表情", "1.gif"))
        main = self.fid(os.path.join(self.lib, "Projects", "App", "main.py"))
        self.assertEqual([t["tag"] for t in tags.of_file(c, main)], ["專案/App"])
        c.close()
        # the scan afterwards keeps imported rows, tags and origins
        self.index()
        c = self.con()
        self.assertEqual(len(tags.of_file(c, gif)), 4)
        c.close()
        # re-planning the same sources finds nothing new (origin-based idempotency)
        p2 = library.plan(self.cfg, spec)
        self.assertEqual([o for o in p2["ops"] if o["op"] != "dedupe"], [], p2["ops"])

# ---------------------------------------------------------------- llm + tokens + config
class MiscTests(Base):
    def test_llm_resolve(self):
        cfg = config._merge(self.cfg, {"llm": {"providers": {"local": {"base_url": "http://x/v1", "api_key": "a",
                                                                       "model": "big", "extra_body": {"a": 1}}}}})
        s = llm.resolve(cfg, {"provider": "local", "model": "small", "extra_body": {"b": 2}, "api_key": "evil"})
        self.assertEqual((s["model"], s["api_key"], s["extra_body"]), ("small", "a", {"a": 1, "b": 2}))
        self.assertEqual(llm.resolve(cfg, {})["provider"], "fake")
        with self.assertRaises(ValueError):
            llm.resolve(cfg, {"provider": "nope"})
        self.assertIn("missing", llm.check({"provider": "x", "base_url": "u"}))
        self.assertEqual(llm.chat(llm.resolve(self.cfg), "hi"), FakeLLM.reply)

    def test_tokens(self):
        t = tokens.create("ios")
        self.assertEqual(tokens.verify(t["token"]), t["id"])
        self.assertIsNone(tokens.verify(t["token"] + "x"))
        self.assertIsNone(tokens.verify("nope"))
        self.assertTrue(tokens.revoke(t["id"]))
        self.assertIsNone(tokens.verify(t["token"]))

    def test_redact_roundtrip(self):
        os.makedirs(config.CONFIG_DIR, exist_ok=True)
        config.save(self.cfg)
        red = config.redact(config.load())
        self.assertEqual(red["llm"]["providers"]["fake"]["api_key"], "__unchanged__")
        self.assertNotIn("secret", red["web"])
        back = config.unredact(json.loads(json.dumps(red)))
        self.assertEqual(back["llm"]["providers"]["fake"]["api_key"], "k")
        self.assertEqual(back["web"]["password"], self.cfg["web"]["password"])



# ---------------------------------------------------------------- thumbnails / tag order
class ThumbAndOrderTests(Base):
    def test_thumbs_pregenerated(self):
        from PIL import Image
        from filedex import thumbs
        a = os.path.join(self.lib, "Pictures", "a.png"); os.makedirs(os.path.dirname(a), exist_ok=True)
        Image.new("RGB", (800, 600), "red").save(a)
        b = write(os.path.join(self.lib, "Pictures", "bad.png"), b"not an image")
        self.index()
        c = self.con()
        self.assertEqual(thumbs.pending(c), 2)
        r = thumbs.run(self.cfg, c)
        self.assertEqual((r["thumbs"], r["failed"], r["left"]), (1, 1, 0))
        fa, fb = self.fid(a), self.fid(b)
        self.assertTrue(thumbs.cached(self.cfg, fa, thumbs.GRID, os.stat(a).st_mtime))
        self.assertEqual(c.execute("SELECT thumb_ok FROM files WHERE id=?", (fb,)).fetchone()[0], 0)
        self.assertEqual(db.search(c, "", ext=["png"], sort="name")[0]["thumb"], 1)
        self.assertEqual(thumbs.pending(c), 0)  # failures are not retried every pass
        os.utime(a, (1, 1)); self.index()
        self.assertEqual(thumbs.pending(c), 1)  # changed file is redone
        self.assertEqual(thumbs.run(self.cfg, c, force=True)["thumbs"], 1)
        c.close()

    def test_direct_order_move_hidden(self):
        a = write(os.path.join(self.lib, "Documents", "a.md"), "a")
        b = write(os.path.join(self.lib, "Documents", "b.md"), "b")
        u = write(os.path.join(self.lib, "Documents", "u.md"), "u")
        self.index()
        c = self.con()
        fa, fb, fu = self.fid(a), self.fid(b), self.fid(u)
        tags.add(c, [fa], ["歌手"]); tags.add(c, [fb], ["歌手/周杰倫", "歌手"]); tags.add(c, [fa, fb], ["狀態"]); c.commit()
        # direct: has the tag itself, none of its sub-tags
        self.assertEqual([r["id"] for r in db.search(c, "", direct=["歌手"])], [fa])
        self.assertEqual(tags.tree(c, "歌手")["direct"], 1)
        self.assertEqual([r["id"] for r in db.search(c, "", tagged=False)], [fu])
        # manual sibling order beats count order
        self.assertEqual([x["name"] for x in tags.tree(c)["children"]], ["歌手", "狀態"])
        tags.reorder(c, ["狀態", "歌手"]); c.commit()
        self.assertEqual([x["name"] for x in tags.tree(c)["children"]], ["狀態", "歌手"])
        with self.assertRaises(ValueError):
            tags.reorder(c, ["狀態", "歌手/周杰倫"])
        # move under another tag keeps the label and the files
        self.assertEqual(tags.move(c, "歌手/周杰倫", "狀態"), "狀態/周杰倫"); c.commit()
        self.assertEqual([r["id"] for r in db.search(c, "", tags=["狀態/周杰倫"])], [fb])
        self.assertEqual(tags.move(c, "狀態/周杰倫", ""), "周杰倫"); c.commit()
        tags.set_meta(c, "狀態", hidden=True); c.commit()
        kids = {x["name"]: x for x in tags.tree(c)["children"]}
        self.assertTrue(kids["狀態"]["hidden"]); self.assertFalse(kids["歌手"]["hidden"])
        ex = tags.export(c)
        self.assertTrue(any(t["name"] == "狀態" and t["hidden"] for t in ex["tags"]))
        c.close()


class SearchTagAndRankingTests(Base):
    def test_search_matches_tags_and_inherited_tags(self):
        img_tag = write(os.path.join(self.lib, "Pictures", "img_001.png"), b"pngdata", mtime=100)
        img_body = write(os.path.join(self.lib, "Pictures", "img_002.png"), b"pngdata", mtime=200)
        folder_file = write(os.path.join(self.lib, "Pictures", "album", "shot.png"), b"pngdata", mtime=150)
        other = write(os.path.join(self.lib, "Documents", "note.md"), "nothing related", mtime=300)
        self.index()
        c = self.con()
        f_tag, f_body = self.fid(img_tag), self.fid(img_body)
        f_fold, f_other = self.fid(folder_file), self.fid(other)
        f_album = self.fid(os.path.join(self.lib, "Pictures", "album"))
        # img_002 only mentions 講解石 in body; img_001 only has tag 人物/講解石; album inherits tag
        c.execute("UPDATE fts SET body=? WHERE rowid=?", ("這張圖裡有講解石在桌子上", f_body))
        tags.add(c, [f_tag], ["人物/講解石"], source="manual")
        tags.add(c, [f_album], ["人物/講解石"], source="manual")
        c.commit()

        rows = db.search(c, "講解石", with_tags=True)
        ids = [r["id"] for r in rows]
        self.assertEqual(set(ids), {f_tag, f_body, f_fold})
        self.assertNotIn(f_other, ids)
        # manual direct tag ranks above inherited folder tag and body-only match
        self.assertEqual(ids[0], f_tag)
        self.assertEqual(ids[-1], f_body)
        by_id = {r["id"]: r for r in rows}
        self.assertIn("tag", by_id[f_tag]["match"]["reasons"])
        self.assertIn("tag", by_id[f_fold]["match"]["reasons"])
        self.assertIn("Tags:", by_id[f_tag]["snip"])
        self.assertIn("[講解石]", by_id[f_tag]["snip"])

        # Negation excludes tagged files too
        neg_ids = [r["id"] for r in db.search(c, "img_00 -講解石")]
        self.assertEqual(neg_ids, [])

        # Explicit field=name or field=content does not match tags
        self.assertEqual(db.search(c, "講解石", field="name"), [])
        self.assertEqual([r["id"] for r in db.search(c, "講解石", field="content")], [f_body])
        c.close()

    def test_ranking_short_and_long_queries(self):
        exact = write(os.path.join(self.lib, "Documents", "礦石.md"), "plain", mtime=10)
        name_hit = write(os.path.join(self.lib, "Documents", "關於礦石筆記.md"), "plain", mtime=20)
        tag_manual = write(os.path.join(self.lib, "Pictures", "a.png"), b"x", mtime=30)
        tag_auto = write(os.path.join(self.lib, "Pictures", "b.png"), b"x", mtime=40)
        kw_hit = write(os.path.join(self.lib, "Documents", "c.md"), "unrelated", mtime=50)
        body_hit = write(os.path.join(self.lib, "Documents", "d.md"), "這裡面提到了礦石兩個字", mtime=600)
        self.index()
        c = self.con()
        fe, fn, ftm, fta, fk, fb = (self.fid(p) for p in (exact, name_hit, tag_manual, tag_auto, kw_hit, body_hit))
        tags.add(c, [ftm], ["礦石"], source="manual")
        tags.add(c, [fta], ["礦石"], source="llm")
        keywords.set_manual(c, fk, ["礦石"])
        c.commit()

        ids = [r["id"] for r in db.search(c, "礦石")]
        self.assertEqual(set(ids), {fe, fn, ftm, fta, fk, fb})
        # Exact filename (-30) > manual exact tag (-28) > name substring (-18) > auto tag (-14) > kw (-8) > body (-2)
        self.assertEqual(ids, [fe, ftm, fn, fta, fk, fb])
        c.close()

import atexit
atexit.register(shutil.rmtree, TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
