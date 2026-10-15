"""Two-phase indexer.

Phase 1 (scan): walk roots with os.scandir, upsert metadata in batches.
  Files whose (size, mtime) changed — or whose plugin assignment changed —
  are reset to 'pending'. Rows not seen in this generation are deleted.
Phase 2 (extract): pending rows are fed to a bounded thread pool; a single
  writer (this thread) commits results in batches. Resumable: an interrupted
  run just leaves rows 'pending' for next time.
"""
import fnmatch, os, queue, signal, sys, threading, time, traceback
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait

from . import db, plugins


class Indexer:
    def __init__(self, cfg, log=None):
        self.cfg = cfg
        self.log = log or (lambda m: print(m, file=sys.stderr, flush=True))
        self.trace = None  # optional per-file callback (web console)
        self.stop = threading.Event()
        self.plugins, self.ext_map = plugins.discover(cfg)
        self.excl = cfg.get("exclude", [])

    # ---------- helpers
    def _excluded(self, path, name):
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
        gen = int(db.get_meta(con, "generation", "0")) + 1
        db.set_meta(con, "scan_state", "scanning")
        db.set_meta(con, "last_scan_start", time.time())
        con.commit()
        bs = self.cfg.get("batch_size", 200)
        n = changed = 0
        batch = []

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
                elif stt in ("pending", "skip"):
                    # content stale/irrelevant: clear body now, extract later
                    con.execute("UPDATE fts SET body='' WHERE rowid=? AND body!=''", (fid,))
            con.commit()
            batch.clear()

        for root in self.cfg["roots"]:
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
        # delete vanished rows (only when the scan completed)
        gone = [r[0] for r in con.execute("SELECT id FROM files WHERE seen!=?", (gen,))]
        for i in range(0, len(gone), 500):
            chunk = gone[i:i + 500]
            q = ",".join("?" * len(chunk))
            con.execute(f"DELETE FROM fts WHERE rowid IN ({q})", chunk)
            con.execute(f"DELETE FROM files WHERE id IN ({q})", chunk)
            con.commit()
        db.set_meta(con, "generation", gen)
        con.commit()
        return {"scanned": n, "new": changed, "removed": len(gone)}

    # ---------- phase 2
    def _do(self, fid, path, pname):
        p = self.plugins[pname]
        try:
            txt = p.extract(path)
            cap = self.cfg.get("max_content_chars") or 0
            if txt and cap and len(txt) > cap:
                txt = txt[:cap]
            if self.trace:
                pv = " ".join((txt or "").split())[:160]
                self.trace(f"[{pname}] {path} ({len(txt or '')} chars) {pv}")
            return fid, "done", txt or "", None
        except Exception as e:  # plugin failure must not kill the run
            err = f"{type(e).__name__}: {e}"[:500]
            if self.trace:
                self.trace(f"[{pname}] {path} ERROR {err}")
            return fid, "error", "", err

    def extract(self, con, limit=None, retry_errors=False):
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
        last_id = 0
        results = []
        last_commit = [time.time()]

        def commit():
            last_commit[0] = time.time()
            for fid, st, body, err in results:
                # a user may have edited the row manually while it was being extracted
                con.execute("UPDATE fts SET body=? WHERE rowid=? AND "
                            "(SELECT status FROM files WHERE id=?)!='manual'", (body, fid, fid))
                con.execute("UPDATE files SET status=?, error=?, indexed_at=? WHERE id=? AND status!='manual'",
                            (st, err, time.time(), fid))
            con.commit(); results.clear()

        ex = ThreadPoolExecutor(workers)
        try:
            inflight = set()
            exhausted = False
            while not self.stop.is_set():
                while not exhausted and len(inflight) < workers * 4:
                    q = ",".join("?" * len(statuses))
                    rows = con.execute(
                        f"SELECT id, path, plugin FROM files WHERE status IN ({q}) AND id>? "
                        "AND plugin IS NOT NULL ORDER BY id LIMIT ?",
                        (*statuses, last_id, workers * 8)).fetchall()
                    if not rows:
                        exhausted = True; break
                    for r in rows:
                        last_id = r["id"]
                        if r["plugin"] in bad or r["plugin"] not in self.plugins:
                            continue
                        inflight.add(ex.submit(self._do, r["id"], r["path"], r["plugin"]))
                        if limit and done + len(inflight) >= limit:
                            exhausted = True; break
                if not inflight:
                    break
                fin, inflight = wait(inflight, timeout=1, return_when=FIRST_COMPLETED)
                for f in fin:
                    res = f.result(); results.append(res)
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
        path = os.path.abspath(path)
        for root in self.cfg["roots"]:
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
            raise ValueError("不在索引目录内或被排除")
        st = os.stat(path, follow_symlinks=self.cfg.get("follow_symlinks", False))
        if not os.path.isfile(path):
            raise ValueError("不是普通文件")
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
            con.execute("DELETE FROM fts WHERE rowid=?", (fid,))
            con.execute("INSERT INTO fts(rowid,name,path,body) VALUES(?,?,?,'')", (fid, name, path))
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
            con.commit()
        finally:
            con.close()
        return {"id": fid, "status": stt, "error": err}

    def run(self, scan=True, extract=True, limit=None, retry_errors=False):
        con = db.connect(self.cfg["db_path"])
        summary = {}
        try:
            if scan:
                summary.update(self.scan(con))
            if extract and not self.stop.is_set():
                summary.update(self.extract(con, limit=limit, retry_errors=retry_errors))
            summary["seconds"] = round(time.time() - float(db.get_meta(con, "last_scan_start", time.time())), 1)
            db.set_meta(con, "last_scan_end", time.time())
            db.set_meta(con, "last_scan_summary", __import__("json").dumps(summary, ensure_ascii=False))
            con.commit()
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                con.execute("PRAGMA optimize")
            except Exception:
                pass
        finally:
            con.close()
        return summary
