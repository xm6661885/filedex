"""Tests for optional semantic/hybrid embedding search (filedex/embeddings.py).
Run: .venv/bin/python -W ignore -m unittest tests.test_embeddings
"""
import array, base64, hashlib, http.server, json, math, os, re, socketserver, sqlite3, threading, unittest

from test_core import Base, write  # noqa: F401 (sets FILEDEX_CONFIG_DIR first)
import test_api

from filedex import agent, config, db, embeddings, indexer, llm, storage, tags, tokens
from filedex.indexer import Indexer

try:
    import sqlite_vec  # noqa: F401
    HAS_VEC = True
except ImportError:
    HAS_VEC = False


def _hash_vec(text, dim=2048):
    """Deterministic Matryoshka-style projection into `dim` floats (signal concentrated in the
    first 32 dims so truncating to 32/64/512 preserves similarity)."""
    v = [0.0] * dim
    s = (text or "").lower()
    # Strip the query instruction prefix so query tokens match document tokens directly.
    if "\nquery:" in s:
        s = s.split("\nquery:", 1)[1]
    toks = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{1,2}", s)
    head = min(dim, 32)
    for t in toks or ["_empty_"]:
        h = int.from_bytes(hashlib.blake2b(t.encode(), digest_size=8).digest(), "little")
        sign = 1.0 if (h >> 16) & 1 else -1.0
        v[h % head] += sign
        v[(h >> 8) % head] += sign * 0.5
        v[(h >> 24) % dim] += sign * 0.25
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


class FakeEmbedHandler(http.server.BaseHTTPRequestHandler):
    calls = []
    use_base64 = True
    fail_on = None      # substring in input -> HTTP 500
    reject_opt = False  # simulate server rejecting encoding_format/dimensions with 400
    full_dim = 2048

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeEmbedHandler.calls.append((self.path, body))
        if FakeEmbedHandler.reject_opt and ("encoding_format" in body or "dimensions" in body):
            out = b'{"error":"unsupported parameter"}'
            self.send_response(400); self.send_header("Content-Length", str(len(out))); self.end_headers()
            self.wfile.write(out); return
        if "messages" in body:
            msgs = body.get("messages") or []
            parts = [p for m in msgs for p in (m.get("content") or []) if isinstance(p, dict)]
            tag = " ".join(
                (p.get("image_url") or {}).get("url", "")[:48] if p.get("type") == "image_url" else str(p.get("text") or "")
                for p in parts
            )
            texts = [tag]
        else:
            # Mirror real OpenAI/vLLM gateways: `input` only processes strings, ignoring non-str objects.
            texts = [t for t in (body.get("input") or []) if isinstance(t, str)]
        if FakeEmbedHandler.fail_on and any(FakeEmbedHandler.fail_on in t for t in texts):
            out = b'{"error":"bad input"}'
            self.send_response(500); self.send_header("Content-Length", str(len(out))); self.end_headers()
            self.wfile.write(out); return
        data = []
        for i, t in enumerate(texts):
            vec = _hash_vec(t, FakeEmbedHandler.full_dim)
            if FakeEmbedHandler.use_base64 and body.get("encoding_format") == "base64":
                emb = base64.b64encode(array.array("f", vec).tobytes()).decode("ascii")
            else:
                emb = vec
            data.append({"object": "embedding", "index": i, "embedding": emb})
        out = json.dumps({"object": "list", "model": body.get("model"), "data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def start_embed_server():
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeEmbedHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class EmbeddingUnitTests(unittest.TestCase):
    def test_pack_truncates_and_normalizes(self):
        raw = [3.0, 4.0, 100.0, 200.0]
        blob = embeddings.pack(raw, 2)
        self.assertEqual(len(blob), 8)
        a = array.array("f"); a.frombytes(blob)
        self.assertAlmostEqual(a[0], 0.6, places=5)
        self.assertAlmostEqual(a[1], 0.8, places=5)
        with self.assertRaises(ValueError):
            embeddings.pack([1.0, 2.0], 4)

    def test_doc_chunks_and_query_text(self):
        cfg = config._merge(config.DEFAULT, {"embeddings": {"chunk_chars": 120, "max_chunks": 2}})
        body = "\n\n".join([f"para {i} " + ("x" * 70) for i in range(6)])
        chunks = embeddings.doc_chunks("note.md", body, "alpha\nbeta", cfg)
        self.assertEqual(len(chunks), 2)
        self.assertTrue(chunks[0].startswith("note.md\n"))
        self.assertIn("Keywords: alpha, beta", chunks[0])
        self.assertTrue(chunks[1].startswith("note.md\n"))
        self.assertNotIn("Keywords:", chunks[1])
        # empty body with keywords still yields 1 chunk
        kw_only = embeddings.doc_chunks("img.jpg", "", "sunset\nbeach", cfg)
        self.assertEqual(kw_only, ["img.jpg\nKeywords: sunset, beach"])
        self.assertEqual(embeddings.doc_chunks("empty.txt", "", "", cfg), [])
        # query instruction formatting
        self.assertTrue(embeddings.query_text("invoice", cfg).startswith("Instruct:"))
        cfg_no_inst = config._merge(cfg, {"embeddings": {"query_instruction": ""}})
        self.assertEqual(embeddings.query_text("invoice", cfg_no_inst), "invoice")

    def test_rrf_ordering(self):
        # 20 is rank 2 + rank 1, 10 is rank 1 + rank 3 -> 20 wins
        res = db._rrf([[10, 20, 30], [20, 40, 10]], k=60)
        self.assertEqual([fid for fid, _ in res[:2]], [20, 10])
        # exact tie (rank 1+2 vs rank 2+1) broken by id ascending
        res2 = db._rrf([[20, 10], [10, 20]], k=60)
        self.assertEqual([fid for fid, _ in res2], [10, 20])


class EmbeddingPipelineTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.esrv = start_embed_server()

    @classmethod
    def tearDownClass(cls):
        cls.esrv.shutdown()
        cls.esrv.server_close()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        FakeEmbedHandler.calls.clear()
        FakeEmbedHandler.use_base64 = True
        FakeEmbedHandler.fail_on = None
        FakeEmbedHandler.reject_opt = False
        eurl = f"http://127.0.0.1:{self.esrv.server_address[1]}/v1"
        self.cfg["llm"]["providers"]["emb"] = {"base_url": eurl, "api_key": "", "model": "qwen3-emb", "retries": 1}
        self.cfg["embeddings"] = {**self.cfg["embeddings"], "enabled": True, "provider": "emb", "dim": 64, "batch": 4}

    def test_disabled_does_nothing(self):
        self.cfg["embeddings"]["enabled"] = False
        write(os.path.join(self.lib, "Documents", "a.md"), "alpha beta gamma")
        r = self.index()
        self.assertNotIn("embedded", r)
        self.assertEqual(len(FakeEmbedHandler.calls), 0)

    def test_run_reset_drop_model_wipe_and_errors(self):
        a = write(os.path.join(self.lib, "Documents", "a.md"), "alpha expense invoice")
        b = write(os.path.join(self.lib, "Documents", "b.md"), "beach sunset ocean")
        r = self.index()
        self.assertEqual((r["embedded"], r["embed_errors"], r["left"]), (2, 0, 0))
        c = self.con()
        self.assertEqual(c.execute("SELECT count(*) FROM emb").fetchone()[0], 2)
        self.assertEqual(db.get_meta(c, "emb_model"), "qwen3-emb@64")

        # body change resets emb_status and deletes old vector
        write(a, "completely new content", mtime=123456)
        self.cfg["embeddings"]["enabled"] = False
        Indexer(self.cfg, log=lambda m: None).run()
        fa = self.fid(a)
        self.assertIsNone(c.execute("SELECT emb_status FROM files WHERE id=?", (fa,)).fetchone()[0])
        self.assertEqual(c.execute("SELECT count(*) FROM emb WHERE file_id=?", (fa,)).fetchone()[0], 0)
        self.assertEqual(embeddings.todo(c), 1)

        # force run embeds when disabled; also test fallback when server rejects optional params
        FakeEmbedHandler.reject_opt = True
        res = embeddings.run(self.cfg, c, force=True)
        self.assertEqual((res["embedded"], res["left"]), (1, 0))
        FakeEmbedHandler.reject_opt = False

        # model/dim change wipes emb and re-embeds all
        self.cfg["embeddings"]["dim"] = 32
        res = embeddings.run(self.cfg, c, force=True)
        self.assertEqual((res["embedded"], res["left"]), (2, 0))
        self.assertEqual(db.get_meta(c, "emb_model"), "qwen3-emb@32")
        self.assertEqual(len(c.execute("SELECT v FROM emb LIMIT 1").fetchone()[0]), 32 * 4)

        # multi-file batch error isolates only the bad file
        d = write(os.path.join(self.lib, "Documents", "bad.md"), "POISON document")
        e = write(os.path.join(self.lib, "Documents", "good.md"), "clean document")
        Indexer(self.cfg, log=lambda m: None).run()
        FakeEmbedHandler.fail_on = "POISON"
        res = embeddings.run(self.cfg, c, force=True)
        self.assertEqual((res["embedded"], res["embed_errors"]), (1, 1))
        fd, fe = self.fid(d), self.fid(e)
        self.assertEqual(c.execute("SELECT emb_status FROM files WHERE id=?", (fd,)).fetchone()[0], "error")
        self.assertEqual(c.execute("SELECT emb_status FROM files WHERE id=?", (fe,)).fetchone()[0], "done")
        # requeue errors retries only the error row
        FakeEmbedHandler.fail_on = None
        self.assertEqual(embeddings.requeue(c, "errors"), 1); c.commit()
        res = embeddings.run(self.cfg, c, force=True)
        self.assertEqual((res["embedded"], res["left"]), (1, 0))

        # drop_rows removes emb rows
        indexer.drop_rows(c, [fd]); c.commit()
        self.assertEqual(c.execute("SELECT count(*) FROM emb WHERE file_id=?", (fd,)).fetchone()[0], 0)
        c.close()

    def test_image_input_uses_messages_alongside_batched_text(self):
        from filedex import thumbs
        p = write(os.path.join(self.lib, "Pictures", "cat.png"), b"\x89PNG\r\n\x1a\nfake")
        self.cfg["embeddings"]["enabled"] = False
        self.index()
        c = self.con()
        fid = self.fid(p)
        row = c.execute("SELECT mtime FROM files WHERE id=?", (fid,)).fetchone()
        # Simulate extracted text body + cached 320px thumbnail
        c.execute("UPDATE files SET status='done', indexed_at=1 WHERE id=?", (fid,))
        c.execute("UPDATE fts SET body='cute orange cat' WHERE rowid=?", (fid,))
        c.commit()
        _, tpath = thumbs.cache_path(self.cfg, fid, thumbs.GRID, row["mtime"])
        os.makedirs(os.path.dirname(tpath), exist_ok=True)
        with open(tpath, "wb") as f:
            f.write(b"\xff\xd8\xff\xe0fakejpeg")

        self.cfg["embeddings"]["image_input"] = True
        FakeEmbedHandler.calls.clear()
        res = embeddings.run(self.cfg, c, force=True)
        self.assertEqual((res["embedded"], res["embed_errors"], res["left"]), (1, 0, 0))
        self.assertEqual(c.execute("SELECT count(*) FROM emb WHERE file_id=?", (fid,)).fetchone()[0], 2)
        # Expect one batched text call via `input` (str only) and one image call via `messages`.
        self.assertEqual(len(FakeEmbedHandler.calls), 2)
        text_call, img_call = FakeEmbedHandler.calls[0][1], FakeEmbedHandler.calls[1][1]
        self.assertIn("input", text_call)
        self.assertTrue(all(isinstance(x, str) for x in text_call["input"]))
        self.assertIn("messages", img_call)
        self.assertEqual(img_call["messages"][0]["content"][0]["type"], "image_url")
        c.close()

    def test_unreachable_marks_nothing(self):
        write(os.path.join(self.lib, "Documents", "a.md"), "hello world")
        self.cfg["embeddings"]["enabled"] = False
        self.index()
        self.cfg["llm"]["providers"]["emb"]["base_url"] = "http://127.0.0.1:9/v1"
        c = self.con()
        r = embeddings.run(self.cfg, c, force=True)
        self.assertIn("embeddings_unreachable", r)
        self.assertEqual((r["embed_errors"], embeddings.todo(c)), (0, 1))
        c.close()

    def test_v5_migrates_to_v6(self):
        p = os.path.join(self.dir, "v5.db")
        c = sqlite3.connect(p)
        c.executescript("""CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, dir TEXT NOT NULL,
          name TEXT NOT NULL, ext TEXT NOT NULL, size INTEGER NOT NULL, mtime REAL NOT NULL, ctime REAL NOT NULL,
          is_dir INTEGER NOT NULL DEFAULT 0, plugin TEXT, status TEXT NOT NULL DEFAULT 'pending', error TEXT,
          indexed_at REAL, seen INTEGER NOT NULL DEFAULT 0, origin TEXT, trashed REAL, trash_from TEXT,
          thumb_mtime REAL, thumb_ok INTEGER, kw_status TEXT, kw_error TEXT);
          CREATE TABLE tags(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, parent_id INTEGER,
          color TEXT, icon TEXT, description TEXT, pinned INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL,
          ord INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0, fav INTEGER NOT NULL DEFAULT 0);
          CREATE VIRTUAL TABLE fts USING fts5(name, path, body, kw, tokenize='trigram case_sensitive 0');
          CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
          INSERT INTO files(id,path,dir,name,ext,size,mtime,ctime,plugin,status,indexed_at,seen)
            VALUES(9,'/x/a.txt','/x','a.txt','.txt',1,1,1,'text','done',1,1);
          INSERT INTO fts(rowid,name,path,body,kw) VALUES(9,'a.txt','/x/a.txt','hello','');
          INSERT INTO meta VALUES('schema_version','5');""")
        c.commit(); c.close()
        c = db.connect(p)
        cols = {r[1] for r in c.execute("PRAGMA table_info(files)")}
        self.assertIn("emb_status", cols)
        self.assertIn("emb_error", cols)
        self.assertEqual(db.get_meta(c, "schema_version"), str(db.SCHEMA_VERSION))
        self.assertEqual(embeddings.todo(c), 1)
        c.close()

    @unittest.skipUnless(HAS_VEC, "sqlite-vec not installed")
    def test_semantic_and_hybrid_search_filters_and_scope(self):
        a = write(os.path.join(self.lib, "Documents", "finance.md"), "reimbursement invoice travel receipt budget")
        b = write(os.path.join(self.lib, "Documents", "vacation.md"), "beach sunset ocean waves sand")
        c_file = write(os.path.join(self.lib, "Others", "secret.txt"), "reimbursement invoice confidential payroll")
        self.index()
        c = self.con()
        fa, fb, fc = self.fid(a), self.fid(b), self.fid(c_file)
        tags.add(c, [fa], ["Work/Finance"])
        tags.add(c, [fb], ["Life/Travel"])
        tags.add(c, [fc], ["Work/Secret"])
        c.commit()

        # semantic ranks finance/secret above vacation for invoice query
        rows = db.search(c, "invoice receipt", mode="semantic", cfg=self.cfg)
        self.assertIn(rows[0]["id"], (fa, fc))
        self.assertEqual(rows[-1]["id"], fb)

        # category filter
        rows_doc = db.search(c, "invoice", mode="semantic", cfg=self.cfg, category=["Documents"], storage_root=self.lib)
        self.assertEqual({r["id"] for r in rows_doc}, {fa, fb})
        self.assertEqual(rows_doc[0]["id"], fa)

        # tag + token scope (allow Work, deny Work/Secret -> only fa)
        rows_sc = db.search(c, "invoice", mode="semantic", cfg=self.cfg, scope=(["Work"], ["Work/Secret"]))
        self.assertEqual([r["id"] for r in rows_sc], [fa])

        # hybrid search combines text + semantic and preserves snippets
        hyb, tot = db.search(c, "reimbursement", mode="hybrid", cfg=self.cfg, count_cap=100, with_tags=True)
        self.assertGreaterEqual(tot, 2)
        self.assertEqual(hyb[0]["id"], fa if hyb[0]["id"] == fa else fc)
        self.assertTrue(any(r.get("snip") for r in hyb))
        self.assertTrue(hyb[0]["tags"])

        # trashed file excluded by default, included with trashed=True
        storage.trash(self.cfg, c, [fa])
        c.commit()
        live_ids = [r["id"] for r in db.search(c, "invoice", mode="semantic", cfg=self.cfg)]
        self.assertNotIn(fa, live_ids)
        trash_ids = [r["id"] for r in db.search(c, "invoice", mode="semantic", cfg=self.cfg, trashed=True)]
        self.assertEqual(trash_ids, [fa])

        # empty query falls back to text
        all_live = db.search(c, "", mode="semantic", cfg=self.cfg)
        self.assertEqual({r["id"] for r in all_live}, {fb, fc})

        # text mode unchanged
        txt = db.search(c, "beach", mode="text")
        self.assertEqual([r["id"] for r in txt], [fb])
        c.close()

    def test_agent_and_sql_schema_hide_emb(self):
        from filedex.web import api_advanced
        write(os.path.join(self.lib, "Documents", "a.md"), "hello")
        self.index()
        c = self.con()
        sch = api_advanced._schema(c)
        self.assertNotIn("CREATE TABLE emb", sch)
        c.close()
        sess = agent.new_session()
        with self.assertRaises(sqlite3.DatabaseError):
            agent._sql(self.cfg, sess, {"sql": "SELECT * FROM emb"})


class EmbeddingApiTests(test_api.ApiTests):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.esrv = start_embed_server()

    @classmethod
    def tearDownClass(cls):
        cls.esrv.shutdown()
        cls.esrv.server_close()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        eurl = f"http://127.0.0.1:{self.esrv.server_address[1]}/v1"
        self.cfg["llm"]["providers"]["emb"] = {"base_url": eurl, "api_key": "", "model": "qwen3-emb", "retries": 1}
        self.cfg["embeddings"] = {**self.cfg["embeddings"], "enabled": False, "provider": "emb", "dim": 64, "batch": 4}
        from filedex.web import server
        server.S.cfg = self.cfg

    @unittest.skipUnless(HAS_VEC, "sqlite-vec not installed")
    def test_api_search_status_stop_and_generate(self):
        a = write(os.path.join(self.lib, "Documents", "a.md"), "quantum physics optics")
        b = write(os.path.join(self.lib, "Documents", "b.md"), "chocolate cake recipe")
        Indexer(self.cfg, log=lambda m: None).run()
        c = db.connect(self.cfg["db_path"])
        embeddings.run(self.cfg, c, force=True)
        fa = c.execute("SELECT id FROM files WHERE path=?", (a,)).fetchone()[0]
        tags.add(c, [fa], ["Science"])
        c.commit(); c.close()

        st, status = self.call("GET", "/api/status")
        self.assertEqual(st, 200)
        self.assertEqual(status["embeddings"]["done"], 2)
        self.assertEqual(status["embeddings"]["todo"], 0)
        self.assertEqual(status["embeddings"]["model"], "qwen3-emb@64")

        st, res = self.call("GET", "/api/search?q=optics&mode=semantic&count=100")
        self.assertEqual((st, res["rows"][0]["id"]), (200, fa))
        self.assertIn("semantic", res["rows"][0]["match"]["reasons"])
        self.assertIsNotNone(res["rows"][0]["match"].get("sim"))
        self.assertTrue(res["rows"][0].get("snip"))

        st, res = self.call("GET", "/api/search?q=optics&mode=hybrid&count=100")
        self.assertEqual((st, res["rows"][0]["id"]), (200, fa))

        # streaming search emits stage events + final done payload
        r, raw = self.call("GET", "/api/search?q=optics&mode=hybrid&count=100&stream=1", raw=True)
        self.assertEqual(r.status, 200)
        evs = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
        stages = [e["stage"] for e in evs if "stage" in e]
        self.assertIn("embed", stages)
        self.assertIn("vector", stages)
        self.assertTrue(evs[-1]["done"])
        self.assertEqual(evs[-1]["rows"][0]["id"], fa)

        # tag-limited token can use semantic search within scope, cannot trigger generate
        tok = tokens.create("lim", write=True, allow=["Science"])["token"]
        h = {"Authorization": "Bearer " + tok}
        st, res = self.call("GET", "/api/search?q=cake&mode=semantic", auth=False, headers=h)
        self.assertEqual((st, [r["id"] for r in res["rows"]]), (200, [fa]))
        st, _ = self.call("POST", "/api/embeddings/generate", {"scope": "todo"}, auth=False, headers=h)
        self.assertEqual(st, 403)

        st, r = self.call("POST", "/api/stop", {"kind": "embeddings"})
        self.assertEqual((st, r["ok"]), (200, True))
        st, r = self.call("POST", "/api/embeddings/generate", {"scope": "all"})
        self.assertEqual((st, r["count"]), (200, 2))


if __name__ == "__main__":
    unittest.main()
