"""Two-phase indexer.

Phase 1 (scan): walk roots with os.scandir, upsert metadata in batches.
  Files whose (size, mtime) changed — or whose plugin assignment changed —
  are reset to 'pending'. After a complete walk, vanished rows are paired with
  new rows (same name+size+mtime, or a unique size+mtime+ext = rename) and their
  extracted content, manual edits and tags move over (no re-extraction, no lost
  tags). Remaining rows not seen in this generation are deleted.
Phase 2 (extract): pending rows are fed to a bounded thread pool; a single
  writer (this thread) commits results in batches. Resumable: an interrupted
  run just leaves rows 'pending' for next time.
Phase 3 (rules): tag rules are recomputed (filedex/tags.py); optional views export.
"""
import fnmatch, json, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait

from . import db, plugins, tags


def drop_rows(con, ids):
    """Delete file rows and everything hanging off them."""
    if not ids:
        return
    q = db._ids(ids)
    for t, c in (("fts", "rowid"), ("emb", "file_id"), ("file_tags", "file_id"), ("tag_suggestions", "file_id"), ("files", "id")):
        con.execute(f"DELETE FROM {t} WHERE {c} IN ({q})")


def drop_tree(con, path):
    """Remove indexed descendants in bounded batches; never touch their files."""
    while True:
        ids = [r[0] for r in con.execute("SELECT id FROM files WHERE path=? OR (path>=? AND path<?) LIMIT 200", (path, path + '/', path + '0'))]
        if not ids: break
        drop_rows(con, ids)


def reset_keywords(con, fid):
    """The body of `fid` changed: generated keywords are stale (manual ones stay)."""
    if con.execute("UPDATE files SET kw_status=NULL, kw_error=NULL WHERE id=? AND coalesce(kw_status,'')!='manual'", (fid,)).rowcount:
        con.execute("UPDATE fts SET kw='' WHERE rowid=? AND kw!=''", (fid,))


def reset_embeddings(con, fid):
    """The body of `fid` changed: stored embeddings are stale."""
    con.execute("UPDATE files SET emb_status=NULL, emb_error=NULL WHERE id=?", (fid,))
    con.execute("DELETE FROM emb WHERE file_id=?", (fid,))


REQUEUE_SCOPES = ("errors", "incomplete", "all")


def requeue(cfg, con, scope, plugin=None, dry_run=False):
    """Mark files for extraction again (caller holds the bulk lock and commits).
    errors = status error; incomplete = 'done' rows whose plugin says the stored body is a
    failed result (e.g. image_llm rows with only EXIF lines); all = everything not edited
    manually. plugin narrows to one extractor. Returns the number of rows."""
    if scope not in REQUEUE_SCOPES:
        raise ValueError("scope must be " + "/".join(REQUEUE_SCOPES))
    base, args = "f.trashed IS NULL AND f.is_dir=0", []
    if plugin:
        base += " AND f.plugin=?"; args.append(plugin)
    if scope != "incomplete":
        where = base + (" AND f.status='error'" if scope == "errors" else " AND f.status!='manual' AND f.plugin IS NOT NULL")
        n = con.execute(f"SELECT count(*) FROM files f WHERE {where}", args).fetchone()[0]
        if not dry_run:
            con.execute(f"UPDATE files SET status='pending', error=NULL WHERE id IN (SELECT f.id FROM files f WHERE {where})", args)
        return n
    found = plugins.discover(cfg)[0]
    ids = []
    for r in con.execute(f"SELECT f.id, f.plugin, fts.body FROM files f JOIN fts ON fts.rowid=f.id WHERE {base} AND f.status='done'", args):
        p = found.get(r["plugin"])
        if p and p.incomplete(r["body"]):
            ids.append(r["id"])
    if not dry_run:
        for i in range(0, len(ids), 500):
            con.execute(f"UPDATE files SET status='pending', error=NULL WHERE id IN ({db._ids(ids[i:i + 500])})")
    return len(ids)


class Indexer:
    def __init__(self, cfg, log=None):
        self.cfg = cfg
        self.log = log or (lambda m: print(m, file=sys.stderr, flush=True))
        self.trace = None  # optional per-file callback (web console)
        self.stop = threading.Event()
        self.plugins, self.ext_map = plugins.discover(cfg)
        self.excl = cfg.get("exclude", [])
        self.views_dir = (cfg.get("views") or {}).get("dir") or None

    # ---------- helpers
    def _excluded(self, path, name):
        if name.startswith(".fdx-"):
            return True  # library temp/staging files
        if self.views_dir and (path == self.views_dir or path.startswith(self.views_dir + "/")):
            return True  # symlink views are generated from the index
        if not self.cfg.get("index_hidden", True) and name.startswith("."):
            return True
        for pat in self.excl:
            if "/" in pat:
                if fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(path, "*/" + pat) \
                        or path.endswith("/" + pat):
                    return True
            elif fnmatch.fnmatch(name, pat):
                return True
        return False

    @staticmethod
    def _ext(name):
        i = name.rfind(".")
        return name[i:].lower() if i > 0 else ""

    def _walk(self, root):
        follow = self.cfg.get("follow_symlinks", False)
        stack = [root]
        storage_root = os.path.realpath(os.path.expanduser(self.cfg["storage"]["root"]))
        if not os.path.isdir(storage_root):
            return
        actual = os.path.realpath(root)
        if actual != storage_root and not actual.startswith(storage_root + "/"):
            return
        if any(p.startswith(".fdx-") for p in os.path.relpath(actual, storage_root).split("/")):
            return
        seen_dirs = set()
        while stack and not self.stop.is_set():
            d = stack.pop()
            try:
                it = os.scandir(d)
            except OSError:
                continue
            with it:
                for e in it:
                    p = e.path
                    if follow:
                        rp = os.path.realpath(p)
                        if not rp.startswith(storage_root + "/") or any(x.startswith(".fdx-") for x in os.path.relpath(rp, storage_root).split("/")):
                            continue
                    if self._excluded(p, e.name):
                        continue
                    try:
                        if e.is_symlink() and not follow:
                            continue
                        st = e.stat(follow_symlinks=follow)
                        is_dir = e.is_dir(follow_symlinks=follow)
                    except OSError:
                        continue
                    if is_dir:
                        key = (st.st_dev, st.st_ino)
                        if key in seen_dirs:
                            continue
                        seen_dirs.add(key)
                        stack.append(p)
                    elif not e.is_file(follow_symlinks=follow):
                        continue  # sockets, fifos, devices
                    yield p, e.name, st, is_dir

    # ---------- phase 1
    def scan(self, con):
        if not os.path.isdir(os.path.expanduser(self.cfg["storage"]["root"])):
            raise FileNotFoundError("Storage root does not exist; scan cancelled")
        gen = int(db.get_meta(con, "generation", "0")) + 1
        db.set_meta(con, "scan_state", "scanning")
        db.set_meta(con, "last_scan_start", time.time())
        con.commit()
        bs = self.cfg.get("batch_size", 200)
        n = changed = 0
        batch = []
        con.execute("CREATE TEMP TABLE IF NOT EXISTS scan_new(id INTEGER PRIMARY KEY)")
        con.execute("DELETE FROM scan_new")

        def flush():
            nonlocal changed
            for (p, name, st, is_dir) in batch:
                ext = "" if is_dir else self._ext(name)
                pl = None if is_dir else self.ext_map.get(ext)
                pname = pl.name if pl else None
                status = "pending" if pname else "skip"
                cur = con.execute(
                    "INSERT INTO files(path,dir,name,ext,size,mtime,ctime,is_dir,plugin,status,seen)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(path) DO UPDATE SET seen=excluded.seen,"
                    "  status=CASE WHEN files.status='manual' THEN 'manual'"
                    "   WHEN files.size!=excluded.size OR files.mtime!=excluded.mtime"
                    "   OR coalesce(files.plugin,'')!=coalesce(excluded.plugin,'')"
                    "   THEN excluded.status ELSE files.status END,"
                    "  size=excluded.size, mtime=excluded.mtime, ctime=excluded.ctime,"
                    "  plugin=excluded.plugin, is_dir=excluded.is_dir"
                    " RETURNING id, status, (SELECT count(*) FROM fts WHERE rowid=files.id)",
                    (p, os.path.dirname(p), name, ext, 0 if is_dir else st.st_size,
                     st.st_mtime, st.st_ctime, int(is_dir), pname, status, gen))
                fid, stt, has_fts = cur.fetchone()
                if not has_fts:
                    con.execute("INSERT INTO fts(rowid,name,path,body) VALUES(?,?,?,'')", (fid, name, p))
                    changed += 1
                    if not is_dir:
                        con.execute("INSERT OR IGNORE INTO scan_new VALUES(?)", (fid,))
                elif stt in ("pending", "skip"):
                    # content stale/irrelevant: clear body (and generated keywords) now, extract later
                    if con.execute("UPDATE fts SET body='' WHERE rowid=? AND body!=''", (fid,)).rowcount:
                        reset_keywords(con, fid)
                        reset_embeddings(con, fid)
            con.commit()
            batch.clear()

        for root in [os.path.abspath(os.path.expanduser(self.cfg["storage"]["root"]))]:
            if not os.path.isdir(root):
                self.log(f"skip missing root {root}")
                continue
            try:
                rst = os.stat(root)
                batch.append((root, os.path.basename(root) or root, rst, True))
            except OSError:
                pass
            for item in self._walk(root):
                batch.append(item); n += 1
                if len(batch) >= bs:
                    flush()
                if n % 20000 == 0:
                    self.log(f"scan: {n} entries")
        flush()
        if self.stop.is_set():
            db.set_meta(con, "scan_state", "interrupted"); con.commit()
            return {"scanned": n, "interrupted": True}
        moved = self._match_moves(con, gen)
        # delete vanished rows (only when the scan completed)
        removed = 0
        while True:
            gone = [r[0] for r in con.execute("SELECT id FROM files WHERE trashed IS NULL AND seen!=? LIMIT 500", (gen,))]
            if not gone: break
            drop_rows(con, gone); removed += len(gone)
            con.commit()
        if removed:
            tags.prune(con)
        db.set_meta(con, "generation", gen)
        con.commit()
        return {"scanned": n, "new": changed - moved, "moved": moved, "removed": removed}

    # ---------- move detection
    def _match_moves(self, con, gen):
        """Match unique metadata keys in SQLite; keep the original file id."""
        moved = 0
        con.execute("CREATE TEMP TABLE IF NOT EXISTS scan_pairs(old_id INTEGER PRIMARY KEY,new_id INTEGER UNIQUE)")
        con.execute("DELETE FROM scan_pairs")
        for columns in (("name", "size", "mtime"), ("size", "mtime", "ext")):
            keys = ",".join(columns)
            equal = " AND ".join(f"o.{c}=n.{c}" for c in columns)
            con.execute(f"INSERT OR IGNORE INTO scan_pairs SELECT o.id,n.id FROM "
                        f"(SELECT min(id) id,{keys} FROM files WHERE trashed IS NULL AND seen!=? AND is_dir=0 AND size>0 "
                        f"AND id NOT IN (SELECT old_id FROM scan_pairs) GROUP BY {keys} HAVING count(*)=1) o JOIN "
                        f"(SELECT min(f.id) id,{','.join('f.'+c for c in columns)} FROM files f JOIN scan_new s ON s.id=f.id "
                        f"WHERE f.id NOT IN (SELECT new_id FROM scan_pairs) GROUP BY {','.join('f.'+c for c in columns)} HAVING count(*)=1) n ON {equal}", (gen,))
        for pair in con.execute("SELECT old_id,new_id FROM scan_pairs"):
            old = con.execute("SELECT path FROM files WHERE id=?", (pair[0],)).fetchone()
            nw = con.execute("SELECT * FROM files WHERE id=?", (pair[1],)).fetchone()
            drop_rows(con, [pair[1]])
            self.relocate(con, old[0], nw['path'])
            con.execute("UPDATE files SET seen=?,size=?,mtime=?,ctime=?,plugin=? WHERE id=?",
                        (gen,nw['size'],nw['mtime'],nw['ctime'],nw['plugin'],pair[0]))
            moved += 1
        con.commit()
        return moved

    def _carry(self, con, old, new, move):
        """Give `new` the content (if still valid) and tags of `old`. move=True takes them
        (old row is about to be deleted); move=False copies (library copy import)."""
        if old["status"] == "manual" or (old["status"] == "done" and old["plugin"] == new["plugin"]):
            body = con.execute("SELECT body, kw FROM fts WHERE rowid=?", (old["id"],)).fetchone()
            con.execute("UPDATE fts SET body=?, kw=? WHERE rowid=?", (body[0] if body else "", body[1] if body else "", new["id"]))
            con.execute("UPDATE files SET status=?, error=NULL, indexed_at=?, kw_status=(SELECT kw_status FROM files WHERE id=?) WHERE id=?",
                        (old["status"], old["indexed_at"], old["id"], new["id"]))
        if old["origin"] and not new["origin"]:
            con.execute("UPDATE files SET origin=? WHERE id=?", (old["origin"], new["id"]))
        if move:
            con.execute("UPDATE OR IGNORE file_tags SET file_id=? WHERE file_id=?", (new["id"], old["id"]))
            con.execute("UPDATE OR IGNORE tag_suggestions SET file_id=? WHERE file_id=?", (new["id"], old["id"]))
        else:
            con.execute("INSERT OR IGNORE INTO file_tags(file_id,tag_id,source,created) SELECT ?,tag_id,source,created "
                        "FROM file_tags WHERE file_id=? AND source NOT LIKE 'rule:%'", (new["id"], old["id"]))

    # ---------- rows written outside a scan (library import / move, uploads)
    def register(self, con, path, origin=None, clone_path=None):
        """Upsert the row for a file just written into a root. clone_path: indexed file
        with identical bytes whose content and non-rule tags carry over. Returns id."""
        st = os.stat(path)
        name = os.path.basename(path); ext = self._ext(name)
        pl = self.ext_map.get(ext); pname = pl.name if pl else None
        gen = db.live_generation(con)
        fid = con.execute(
            "INSERT INTO files(path,dir,name,ext,size,mtime,ctime,is_dir,plugin,status,seen,origin)"
            " VALUES(?,?,?,?,?,?,?,0,?,?,?,?) ON CONFLICT(path) DO UPDATE SET size=excluded.size,"
            " mtime=excluded.mtime, ctime=excluded.ctime, plugin=excluded.plugin, seen=excluded.seen,"
            " origin=coalesce(files.origin, excluded.origin),"
            " status=CASE WHEN files.status='manual' THEN 'manual'"
            "  WHEN files.size!=excluded.size OR files.mtime!=excluded.mtime"
            "  OR coalesce(files.plugin,'')!=coalesce(excluded.plugin,'') THEN excluded.status"
            "  ELSE files.status END RETURNING id",
            (path, os.path.dirname(path), name, ext, st.st_size, st.st_mtime, st.st_ctime, pname,
             "pending" if pname else "skip", gen, origin)).fetchone()[0]
        if not con.execute("SELECT 1 FROM fts WHERE rowid=?", (fid,)).fetchone():
            con.execute("INSERT INTO fts(rowid,name,path,body) VALUES(?,?,?,'')", (fid, name, path))
        if clone_path:
            cols = "id, path, name, size, mtime, ext, plugin, status, origin, indexed_at"
            old = con.execute(f"SELECT {cols} FROM files WHERE path=?", (clone_path,)).fetchone()
            new = con.execute(f"SELECT {cols} FROM files WHERE id=?", (fid,)).fetchone()
            if old and old["id"] != fid and old["size"] == new["size"]:
                self._carry(con, old, new, move=False)
        return fid

    def register_dir(self, con, path, origin=None):
        """Upsert a directory row (library tree import); origin marks it as imported."""
        st = os.stat(path)
        name = os.path.basename(path)
        fid = con.execute(
            "INSERT INTO files(path,dir,name,ext,size,mtime,ctime,is_dir,plugin,status,seen,origin)"
            " VALUES(?,?,?,'',0,?,?,1,NULL,'skip',?,?) ON CONFLICT(path) DO UPDATE SET seen=excluded.seen, mtime=excluded.mtime, ctime=excluded.ctime,"
            " origin=coalesce(files.origin, excluded.origin) RETURNING id",
            (path, os.path.dirname(path), name, st.st_mtime, st.st_ctime, db.live_generation(con), origin)).fetchone()[0]
        if not con.execute("SELECT 1 FROM fts WHERE rowid=?", (fid,)).fetchone():
            con.execute("INSERT INTO fts(rowid,name,path,body) VALUES(?,?,?,'')", (fid, name, path))
        return fid

    def relocate(self, con, old, new):
        """Rows for a file or directory tree moved old -> new on disk keep their ids
        (content, tags, origin). Returns number of rows updated."""
        gen = db.live_generation(con)
        n = 0
        last_id = 0
        while True:
            rows = con.execute("SELECT id,path FROM files WHERE id>? AND (path=? OR (path>=? AND path<?)) ORDER BY id LIMIT 200", (last_id, old, old + "/", old + "0")).fetchall()
            if not rows: break
            last_id = rows[-1]['id']
            for r in rows:
                p = new + r["path"][len(old):]
                if con.execute("SELECT 1 FROM files WHERE path=? AND id!=?", (p, r["id"])).fetchone():
                    raise FileExistsError("Target path is already indexed")
                con.execute("UPDATE files SET path=?, dir=?, name=?, ext=CASE WHEN is_dir=0 THEN ? ELSE '' END, seen=? WHERE id=?",
                            (p, os.path.dirname(p), os.path.basename(p), self._ext(p), gen, r["id"]))
                con.execute("UPDATE fts SET path=?, name=? WHERE rowid=?", (p, os.path.basename(p), r["id"]))
                n += 1
        return n

    # ---------- phase 2
    def _do(self, fid, path, pname):
        p = self.plugins[pname]
        try:
            txt = p.extract(path)
            cap = self.cfg.get("max_content_chars") or 0
            if txt and cap and len(txt) > cap:
                txt = txt[:cap]
            if self.trace:
                pv = " ".join((txt or "").split())[:160].encode("utf-8", "replace").decode()
                self.trace(f"[{pname}] {path} ({len(txt or '')} chars) {pv}")
            # lone surrogates (e.g. a split emoji from a plugin/LLM) can't be stored as UTF-8
            txt = (txt or "").encode("utf-8", "replace").decode("utf-8")
            return fid, "done", txt, None
        except Exception as e:  # plugin failure must not kill the run
            err = f"{type(e).__name__}: {e}"[:500]
            if self.trace:
                self.trace(f"[{pname}] {path} ERROR {err}")
            return fid, "error", "", err

    def extract(self, con, limit=None, retry_errors=False, order="old"):
        if order not in ("old", "new"):
            raise ValueError("order must be old or new")
        db.set_meta(con, "scan_state", "extracting"); con.commit()
        statuses = ("pending", "error") if retry_errors else ("pending",)
        # check plugins once; unusable ones are skipped without marking rows
        bad = {}
        for name, p in self.plugins.items():
            if not p.enabled:
                continue
            try:
                msg = p.check()
            except Exception as e:
                msg = str(e)
            if msg:
                bad[name] = msg
                self.log(f"plugin {name} unavailable: {msg}")
        workers = max(1, int(self.cfg.get("concurrency", 2)))
        bs = self.cfg.get("batch_size", 200)
        done = errors = 0
        t0 = time.time()
        storage_root = os.path.realpath(os.path.expanduser(self.cfg["storage"]["root"]))
        if not os.path.isdir(storage_root):
            return {"extracted": 0, "errors": 0, "skipped_plugins": bad}
        last_id = 9223372036854775807 if order == "new" else 0
        results = []
        last_commit = [time.time()]
        q = ",".join("?" * len(statuses))

        def commit():
            last_commit[0] = time.time()
            for (fid, st, body, err), (path, mtime) in results:
                # skip rows that changed meanwhile: edited manually, or content replaced. Extraction
                # runs without the bulk lock, so uploads/organize/rename may happen alongside it;
                # a move keeps id and mtime, so its result still applies.
                # an error after a move is likely the move itself (file gone mid-read): stays pending
                if con.execute(f"UPDATE files SET status=?, error=?, indexed_at=? WHERE id=? AND status IN ({q}) AND mtime=?"
                               + (" AND path=?" if err else ""),
                               (st, err, time.time(), fid, *statuses, mtime) + ((path,) if err else ())).rowcount:
                    if con.execute("UPDATE fts SET body=? WHERE rowid=? AND body IS NOT ?", (body, fid, body)).rowcount:
                        reset_keywords(con, fid)
                        reset_embeddings(con, fid)
            con.commit(); results.clear()

        ex = ThreadPoolExecutor(workers)
        try:
            inflight = set()
            exhausted = False
            while not self.stop.is_set():
                while not exhausted and len(inflight) < workers * 4:
                    rows = con.execute(
                        f"SELECT id, path, plugin, mtime FROM files WHERE status IN ({q}) AND trashed IS NULL AND id{'<' if order == 'new' else '>'}? "
                        f"AND path>=? AND path<? AND plugin IS NOT NULL ORDER BY id {'DESC' if order == 'new' else 'ASC'} LIMIT ?",
                        (*statuses, last_id, storage_root + "/", storage_root + "0", workers * 8)).fetchall()
                    if not rows:
                        exhausted = True; break
                    for r in rows:
                        last_id = r["id"]
                        if not self.in_scope(r["path"]) or r["plugin"] in bad or r["plugin"] not in self.plugins:
                            continue
                        fut = ex.submit(self._do, r["id"], r["path"], r["plugin"])
                        fut.row = (r["path"], r["mtime"])
                        inflight.add(fut)
                        if limit and done + len(inflight) >= limit:
                            exhausted = True; break
                if not inflight:
                    break
                fin, inflight = wait(inflight, timeout=1, return_when=FIRST_COMPLETED)
                for f in fin:
                    res = f.result(); results.append((res, f.row))
                    done += 1; errors += res[1] == "error"
                    if done % 500 == 0:
                        rate = done / max(time.time() - t0, 1e-6)
                        self.log(f"extract: {done} done ({errors} errors, {rate:.1f}/s)")
                # also commit on a timer so status/search see progress when extraction is slow
                if len(results) >= bs or (results and time.time() - last_commit[0] >= 5):
                    commit()
        finally:
            # stop: queued work is cancelled; in-flight results are dropped (rows stay 'pending').
            # The web UI runs the indexer as a child process and kills it for an instant stop.
            ex.shutdown(wait=False, cancel_futures=True)
        commit()
        db.set_meta(con, "scan_state", "interrupted" if self.stop.is_set() else "idle")
        con.commit()
        return {"extracted": done, "errors": errors, "skipped_plugins": bad}

    # ---------- single file (web "index now")
    def in_scope(self, path):
        """True if path is inside a configured root and not excluded."""
        path = os.path.realpath(path)
        for root in [os.path.abspath(os.path.expanduser(self.cfg["storage"]["root"]))]:
            r = os.path.abspath(root).rstrip("/") or "/"
            if path == r or path.startswith(r.rstrip("/") + "/"):
                rel = path[len(r):].strip("/")
                cur = r
                for part in rel.split("/") if rel else []:
                    cur = os.path.join(cur, part)
                    if self._excluded(cur, part):
                        return False
                return True
        return False

    def index_one(self, path):
        """Re-scan + re-extract one file now (clears a manual edit). Caller holds the lock."""
        path = os.path.abspath(path)
        if not self.in_scope(path):
            raise ValueError("Outside the indexed root or excluded")
        st = os.stat(path, follow_symlinks=self.cfg.get("follow_symlinks", False))
        if not os.path.isfile(path):
            raise ValueError("Not a regular file")
        name = os.path.basename(path); ext = self._ext(name)
        pl = self.ext_map.get(ext); pname = pl.name if pl else None
        con = db.connect(self.cfg["db_path"])
        try:
            gen = db.live_generation(con)
            fid = con.execute(
                "INSERT INTO files(path,dir,name,ext,size,mtime,ctime,is_dir,plugin,status,seen)"
                " VALUES(?,?,?,?,?,?,?,0,?,?,?) ON CONFLICT(path) DO UPDATE SET"
                " size=excluded.size, mtime=excluded.mtime, ctime=excluded.ctime, plugin=excluded.plugin,"
                " status=excluded.status, error=NULL, seen=excluded.seen RETURNING id",
                (path, os.path.dirname(path), name, ext, st.st_size, st.st_mtime, st.st_ctime,
                 pname, "pending" if pname else "skip", gen)).fetchone()[0]
            kw = con.execute("SELECT kw FROM fts WHERE rowid=?", (fid,)).fetchone()
            con.execute("DELETE FROM fts WHERE rowid=?", (fid,))
            con.execute("INSERT INTO fts(rowid,name,path,body,kw) VALUES(?,?,?,'',?)", (fid, name, path, (kw[0] or "") if kw else ""))
            reset_keywords(con, fid)
            reset_embeddings(con, fid)
            con.commit()
            if not pname:
                con.execute("UPDATE files SET indexed_at=? WHERE id=?", (time.time(), fid)); con.commit()
                return {"id": fid, "status": "skip"}
            msg = self.plugins[pname].check() if self.plugins[pname].enabled else "plugin disabled"
            if msg:
                raise RuntimeError(f"plugin {pname} unavailable: {msg}")
        finally:
            con.close()
        fid, stt, body, err = self._do(fid, path, pname)  # may be slow (LLM); no db held open
        con = db.connect(self.cfg["db_path"])
        try:
            con.execute("UPDATE fts SET body=? WHERE rowid=?", (body, fid))
            con.execute("UPDATE files SET status=?, error=?, indexed_at=? WHERE id=?", (stt, err, time.time(), fid))
            reset_keywords(con, fid)
            reset_embeddings(con, fid)
            con.commit()
        finally:
            con.close()
        return {"id": fid, "status": stt, "error": err}

    def after_index(self, con):
        """Rules, tag backup, optional symlink views. Failures are logged, not fatal."""
        out = {}
        try:
            res = tags.run_rules(con)
            out["rules"] = {"run": len(res), "added": sum(r.get("added", 0) for r in res),
                            "removed": sum(r.get("removed", 0) for r in res)}
            errs = [f"{r['name']}: {r['error']}" for r in res if r.get("error")]
            if errs:
                out["rule_errors"] = errs
                for e in errs:
                    self.log(f"rule error {e}")
            tags.backup(self.cfg, con)
            v = self.cfg.get("views") or {}
            if v.get("auto") and v.get("dir"):
                from . import views
                out["views"] = views.export(self.cfg, con)["links"]
        except Exception as e:
            self.log(f"after-index error: {type(e).__name__}: {e}")
            out["after_index_error"] = str(e)
        return out

    def manual_edit(self, path, text):
        """Replace a file's indexed body; status='manual' so scans/extraction keep it.
        Returns {"id", "unchanged"}."""
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            raise ValueError("File does not exist (cannot create a record for it)")
        if not self.in_scope(path):
            raise ValueError("File is excluded by a rule and would be dropped by the next scan")
        st = os.stat(path); name = os.path.basename(path)
        con = db.connect(self.cfg["db_path"])
        try:
            old = con.execute("SELECT f.id, fts.body FROM files f JOIN fts ON fts.rowid=f.id WHERE f.path=?",
                              (path,)).fetchone()
            if old is not None and (old[1] or "") == text:
                return {"id": old[0], "unchanged": True}
            fid = con.execute(
                "INSERT INTO files(path,dir,name,ext,size,mtime,ctime,is_dir,plugin,status,indexed_at,seen)"
                " VALUES(?,?,?,?,?,?,?,0,NULL,'manual',?,?) ON CONFLICT(path) DO UPDATE SET"
                " status='manual', error=NULL, indexed_at=excluded.indexed_at, seen=excluded.seen RETURNING id",
                (path, os.path.dirname(path), name, self._ext(name), st.st_size, st.st_mtime, st.st_ctime,
                 time.time(), db.live_generation(con))).fetchone()[0]
            kw = con.execute("SELECT kw FROM fts WHERE rowid=?", (fid,)).fetchone()
            con.execute("DELETE FROM fts WHERE rowid=?", (fid,))
            con.execute("INSERT INTO fts(rowid,name,path,body,kw) VALUES(?,?,?,?,?)", (fid, name, path, text, (kw[0] or "") if kw else ""))
            reset_keywords(con, fid)
            reset_embeddings(con, fid)
            con.commit()
            return {"id": fid, "unchanged": False}
        finally:
            con.close()

    def run(self, scan=True, extract=True, limit=None, retry_errors=False, order="old", keywords=True, embed=True, on_scanned=None):
        con = db.connect(self.cfg["db_path"])
        summary = {}
        try:
            if scan:
                summary.update(self.scan(con))
            if on_scanned:
                on_scanned()  # CLI drops the bulk lock here: extraction doesn't need it
            if extract and not self.stop.is_set():
                summary.update(self.extract(con, limit=limit, retry_errors=retry_errors, order=order))
            if extract and keywords and not self.stop.is_set():
                from . import keywords as kw
                summary.update(kw.run(self.cfg, con, limit=limit, stop=self.stop, log=self.log, trace=self.trace))
            if extract and embed and not self.stop.is_set():
                from . import embeddings as emb
                summary.update(emb.run(self.cfg, con, limit=limit, stop=self.stop, log=self.log, trace=self.trace))
            if not self.stop.is_set():
                summary.update(self.after_index(con))
            summary["seconds"] = round(time.time() - float(db.get_meta(con, "last_scan_start", time.time())), 1)
            db.set_meta(con, "last_scan_end", time.time())
            db.set_meta(con, "last_scan_summary", json.dumps(summary, ensure_ascii=False))
            con.commit()
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                con.execute("PRAGMA optimize")
            except Exception:
                pass
        finally:
            con.close()
        return summary
