"""HTTP API tests against a real server instance on a random port (bearer + cookie auth,
Range downloads, upload, tags, rules, library plan)."""
import http.client, json, os, threading, time, unittest, urllib.parse

from test_core import TMP, Base, write  # noqa: F401 (sets FILEDEX_CONFIG_DIR first)

from filedex import config, tokens
from filedex.indexer import Indexer
from filedex.web import server


class ApiTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from filedex.web import api_auth, api_files, api_tags, api_storage, api_admin, api_agent  # noqa: F401

    def setUp(self):
        super().setUp()
        os.makedirs(config.CONFIG_DIR, exist_ok=True)
        self.cfg["web"]["secret"] = "s" * 48
        config.save(self.cfg)
        server.S.cfg = config.load()
        self.httpd = server.Server(("127.0.0.1", 0), server.Req)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]
        self.tok = tokens.create("test")["token"]

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        super().tearDown()

    def call(self, method, path, body=None, headers=None, auth=True, raw=False):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = dict(headers or {})
        if auth:
            h["Authorization"] = "Bearer " + self.tok
        data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
        if data is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/json"
        c.request(method, path, data, h)
        r = c.getresponse()
        out = r.read()
        c.close()
        if raw:
            return r, out
        return r.status, (json.loads(out) if out and r.getheader("Content-Type", "").startswith("application/json") else out)

    def test_flow(self):
        doc = write(os.path.join(self.lib, "Documents", "hello.txt"), "hello filedex api " * 50)
        Indexer(server.S.cfg, log=lambda m: None).run()
        st, info = self.call("GET", "/api/info", auth=False)
        self.assertEqual((st, info["authed"]), (200, False))
        self.assertEqual(self.call("GET", "/api/search?q=hello", auth=False)[0], 401)
        st, res = self.call("GET", "/api/v1/search?q=filedex&count=100")
        self.assertEqual((st, res["total"]), (200, 1))
        self.assertIn("content", res["rows"][0]["match"]["reasons"])
        fid = res["rows"][0]["id"]
        # tags (rolled-up counts + last_used in /api/tags)
        st, _ = self.call("POST", "/api/tags/add", {"ids": [fid], "tags": ["主題/API", "人物/測試"]})
        self.assertEqual(st, 200)
        st, listing = self.call("GET", "/api/tags")
        self.assertEqual(st, 200)
        by_name = {t["name"]: t for t in listing}
        self.assertEqual(by_name["主題"]["count"], 1)  # rolled-up parent count, not 0
        self.assertGreater(by_name["主題/API"]["last_used"], 0)
        # dashboard & extensions endpoints
        st, exts = self.call("GET", "/api/extensions")
        self.assertEqual((st, exts[0]["ext"], exts[0]["count"]), (200, ".txt", 1))
        st, dash = self.call("GET", "/api/dashboard")
        self.assertEqual((st, dash["files"], dash["tags"]["tagged"]), (200, 1, 1))
        st, tree = self.call("GET", "/api/tags/tree")
        self.assertEqual({c["name"]: c["count"] for c in tree["children"]}, {"主題": 1, "人物": 1})
        st, tree = self.call("GET", "/api/tags/tree?parent=" + urllib.parse.quote("主題"))
        self.assertEqual(tree["children"][0]["label"], "API")
        st, res = self.call("GET", "/api/search?count=10&tag=" + urllib.parse.quote("主題"))
        self.assertEqual(res["total"], 1)
        self.assertEqual({t["tag"] for t in res["rows"][0]["tags"]}, {"主題/API", "人物/測試"})
        st, d = self.call("GET", f"/api/show?id={fid}")
        self.assertEqual(len(d["tags"]), 2)
        self.assertEqual(d["category"], "Documents")
        # rules
        st, r = self.call("POST", "/api/rules/save", {"name": "txt", "filters": {"ext": ["txt"]}, "tags": ["格式/文字"]})
        self.assertEqual((st, r["run"][0]["matched"]), (200, 1))
        st, r = self.call("POST", "/api/rules/save", {"name": "bad", "tags": ["x"]})
        self.assertEqual(st, 400)
        # Range download
        r, body = self.call("GET", f"/api/file?id={fid}", headers={"Range": "bytes=0-4"}, raw=True)
        self.assertEqual((r.status, body, r.getheader("Content-Range")), (206, b"hello", f"bytes 0-4/{os.path.getsize(doc)}"))
        r, body = self.call("GET", f"/api/file?id={fid}", raw=True)
        self.assertEqual((r.status, len(body)), (200, os.path.getsize(doc)))
        # signed links work without auth, tampered ones don't
        st, ln = self.call("GET", f"/api/link?id={fid}")
        r, body = self.call("GET", ln["download"], auth=False, raw=True)
        self.assertEqual(r.status, 200)
        r, body = self.call("GET", ln["download"].replace("sig=", "sig=0"), auth=False, raw=True)
        self.assertEqual(r.status, 401)
        # path confinement
        self.assertEqual(self.call("GET", "/api/file?path=/etc/passwd")[0], 403)
        # upload waits in Inbox even if a removed organize parameter is sent
        st, up = self.call("POST", "/api/upload?name=pic.jpg&organize=1&tag=" + urllib.parse.quote("來源/iPhone"), b"\xff\xd8jpegdata",
                           headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(st, 200, up)
        self.assertEqual(up["path"], os.path.join(self.lib, "Inbox", "pic.jpg"))
        st, d = self.call("GET", f"/api/show?id={up['id']}")
        self.assertEqual([t["tag"] for t in d["tags"]], ["來源/iPhone"])
        # session-only endpoints refuse tokens
        self.assertEqual(self.call("GET", "/api/config")[0], 403)
        self.assertEqual(self.call("POST", "/api/storage/categories", {})[0], 403)
        # cookie login works for them; cross-origin cookie POST refused
        st, _ = self.call("POST", "/api/login", {"password": "wrong"}, auth=False)
        self.assertEqual(st, 403)
        r, _ = self.call("POST", "/api/login", {"password": self.cfg["web"]["password"]}, auth=False, raw=True)
        cookie = r.getheader("Set-Cookie").split(";")[0]
        st, c = self.call("GET", "/api/config", headers={"Cookie": cookie}, auth=False)
        self.assertEqual(st, 200)
        self.assertEqual(c["llm"]["providers"]["fake"]["api_key"], "__unchanged__")
        st, _ = self.call("POST", "/api/tags/add", {"ids": [fid], "tags": ["x"]},
                          headers={"Cookie": cookie, "Origin": "https://evil.example"}, auth=False)
        self.assertEqual(st, 403)
        st, p = self.call("GET", "/api/inbox")
        self.assertEqual((st, p["total"]), (200, 1))
        self.assertEqual(p["items"][0]["suggested"], "Pictures")
        # thumbnails reject non-media
        self.assertEqual(self.call("GET", f"/api/thumb?id={fid}")[0], 415)


if __name__ == "__main__":
    unittest.main()
