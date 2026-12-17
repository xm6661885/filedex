"""Embeddings: dense vectors for semantic and hybrid search over extracted content.

Optional phase after extraction (cfg.embeddings.enabled), mirroring keywords.py.
Stored as normalized float32 BLOBs in `emb(file_id, chunk, v)` (no vec0 virtual table, so
queries join directly with db._build()'s structural filters). `sqlite-vec` is loaded lazily
only when a semantic/hybrid query runs.
files.emb_status: NULL = to do (once body or kw is non-empty) | done | error.
When a body changes, embeddings are cleared (indexer.reset_embeddings) and rebuilt next run.

image_input (cfg.embeddings.image_input):
  When True and the embedding model accepts images, image files with a cached 320px
  thumbnail get an additional image chunk alongside any text chunks (the closest chunk
  wins at search time). Image chunks are sent via vLLM-compatible /embeddings `messages`
  payloads: {"messages": [{"role": "user", "content": [{"type": "image_url", ...}]}]}.
"""
import array, base64, math, os, sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import db, llm

# Text-only queue: files with extracted body or keywords.
TODO = ("FROM files f JOIN fts ON fts.rowid=f.id WHERE f.trashed IS NULL AND f.is_dir=0 AND f.emb_status IS NULL "
        "AND f.status IN ('done','manual') AND (fts.body!='' OR fts.kw!='')")


# ---------------------------------------------------------------- config / check
def opts(cfg):
    return cfg.get("embeddings") or {}


def image_input_enabled(cfg):
    return bool(opts(cfg).get("image_input"))


def settings(cfg):
    e = opts(cfg)
    return llm.resolve(cfg, {x: e.get(x) for x in ("provider", "model", "extra_body")})


def dim_of(cfg):
    return max(1, int(opts(cfg).get("dim") or 512))


def model_id(cfg):
    """Identity of stored vectors: '<model>@<dim>'. Changing either wipes `emb`."""
    s = settings(cfg)
    return f"{s.get('model') or ''}@{dim_of(cfg)}"


def check(cfg, force=False):
    """None if embedding generation can run, else why not. force: run even with automatic
    generation (embeddings.enabled) off, e.g. Settings → Generate now."""
    if not force and not opts(cfg).get("enabled"):
        return "embeddings are disabled (settings → embeddings.enabled)"
    try:
        return llm.check(settings(cfg), require_key=False)
    except ValueError as e:
        return str(e)


# ---------------------------------------------------------------- text
def query_text(q, cfg):
    """Format a search query for asymmetric embedding models (e.g. Qwen3)."""
    inst = (opts(cfg).get("query_instruction") or "").strip()
    return f"Instruct: {inst}\nQuery:{q}" if inst else q


def _split_body(body, chunk_chars, max_chunks):
    """Split body on paragraph/line boundaries into <= max_chunks pieces of ~chunk_chars."""
    body = (body or "").strip()
    if not body:
        return []
    out, cur = [], ""
    # Split on blank lines first; break oversized paragraphs on single lines, then hard-slice.
    for para in body.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        units = [para] if len(para) <= chunk_chars else para.splitlines()
        for u in units:
            u = u.strip()
            if not u:
                continue
            while len(u) > chunk_chars:
                if cur:
                    out.append(cur); cur = ""
                    if len(out) >= max_chunks:
                        return out
                out.append(u[:chunk_chars]); u = u[chunk_chars:]
                if len(out) >= max_chunks:
                    return out
            if cur and len(cur) + 1 + len(u) > chunk_chars:
                out.append(cur); cur = u
                if len(out) >= max_chunks:
                    return out
            else:
                cur = f"{cur}\n{u}" if cur else u
    if cur and len(out) < max_chunks:
        out.append(cur)
    return out


def doc_chunks(name, body, kw, cfg):
    """Build <= max_chunks text pieces for one file: filename prefix on every chunk,
    keywords appended to chunk 0."""
    e = opts(cfg)
    chunk_chars = max(100, int(e.get("chunk_chars") or 1500))
    max_chunks = max(1, int(e.get("max_chunks") or 3))
    kw_line = ", ".join(x for x in (kw or "").split("\n") if x)
    pieces = _split_body(body, chunk_chars, max_chunks)
    if not pieces:
        if not kw_line:
            return []
        pieces = [""]
    out = []
    for i, piece in enumerate(pieces):
        parts = []
        if name:
            parts.append(name)
        if piece:
            parts.append(piece)
        if i == 0 and kw_line:
            parts.append("Keywords: " + kw_line)
        out.append("\n".join(parts))
    return out


# ---------------------------------------------------------------- vectors
def load_vec(con):
    """Lazily load sqlite-vec scalar functions into `con` (no vec0 virtual table used)."""
    try:
        import sqlite_vec
    except ImportError as e:
        raise RuntimeError("sqlite-vec not installed: run ./install.sh") from e
    con.enable_load_extension(True)
    try:
        sqlite_vec.load(con)
    finally:
        con.enable_load_extension(False)


def pack(vec, dim):
    """Truncate to `dim` (Matryoshka prefix), L2-normalize, and pack as little-endian float32 BLOB."""
    a = vec[:dim] if isinstance(vec, array.array) and vec.typecode == "f" else array.array("f", vec[:dim])
    if len(a) < dim:
        raise ValueError(f"Embedding dim {len(a)} < configured dim {dim}")
    norm = math.sqrt(sum(x * x for x in a))
    if norm > 0:
        inv = 1.0 / norm
        for i in range(len(a)):
            a[i] *= inv
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


# ---------------------------------------------------------------- storage
def _todo_sql(cfg):
    """Combined TODO query depending on whether image_input is enabled."""
    if image_input_enabled(cfg):
        return f"FROM files f JOIN fts ON fts.rowid=f.id WHERE f.trashed IS NULL AND f.is_dir=0 AND f.emb_status IS NULL AND f.status IN ('done','manual') AND (fts.body!='' OR fts.kw!='' OR f.ext IN ('.jpg','.jpeg','.png','.webp','.gif','.bmp','.tif','.tiff','.heic','.heif','.avif'))"
    return TODO


def todo(con, cfg=None):
    return con.execute("SELECT count(*) " + _todo_sql(cfg or {})).fetchone()[0]


def counts(con, cfg=None):
    out = {"todo": todo(con, cfg), "model": db.get_meta(con, "emb_model") or ""}
    out.update({k or "none": v for k, v in con.execute(
        "SELECT emb_status, count(*) FROM files WHERE trashed IS NULL AND is_dir=0 AND emb_status IS NOT NULL GROUP BY 1")})
    return out


def requeue(con, scope="errors", ids=None):
    """Re-embed: errors | all | ids. Old vectors stay searchable until replaced."""
    if ids:
        ids = [int(i) for i in ids]
        return con.execute(f"UPDATE files SET emb_status=NULL, emb_error=NULL WHERE id IN ({db._ids(ids)})").rowcount
    if scope not in ("errors", "all"):
        raise ValueError("scope must be errors or all")
    cond = "emb_status='error'" if scope == "errors" else "emb_status IN ('done','error')"
    return con.execute(f"UPDATE files SET emb_status=NULL, emb_error=NULL WHERE trashed IS NULL AND {cond}").rowcount


def ensure_model(con, cfg):
    """Wipe stored vectors if model or dim changed so two models are never mixed."""
    want = model_id(cfg)
    if db.get_meta(con, "emb_model") == want:
        return False
    con.execute("DELETE FROM emb")
    con.execute("UPDATE files SET emb_status=NULL, emb_error=NULL WHERE emb_status IS NOT NULL")
    db.set_meta(con, "emb_model", want)
    con.commit()
    return True


def save(con, fid, indexed_at, blobs=None, err=None):
    """Write vectors only if the row is still pending with the same body version (`indexed_at`)."""
    ok = con.execute("UPDATE files SET emb_status=?, emb_error=? WHERE id=? AND emb_status IS NULL AND indexed_at IS ?",
                     ("error" if err else "done", err, fid, indexed_at)).rowcount
    if ok and not err:
        con.execute("DELETE FROM emb WHERE file_id=?", (fid,))
        con.executemany("INSERT INTO emb(file_id, chunk, v) VALUES(?,?,?)",
                        ((fid, i, b) for i, b in enumerate(blobs or ())))
    return ok


# ---------------------------------------------------------------- image helpers
def _thumb_b64(cfg, fid, mtime, ext):
    """Return base64-encoded JPEG bytes of the cached 320px thumbnail, or None if missing."""
    from . import thumbs
    if not thumbs.has_thumb(ext):
        return None
    _, path = thumbs.cache_path(cfg, fid, thumbs.GRID, mtime)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def _image_input(b64):
    """One image_url input item for an OpenAI-compatible /embeddings endpoint."""
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


# ---------------------------------------------------------------- batch phase (bounded concurrency, low memory)
def run(cfg, con, limit=None, stop=None, log=None, trace=None, force=False):
    """Embed files in small chunk batches, newest first. Uses cfg.concurrency worker threads
    for HTTP calls while a single writer (this thread) commits to SQLite. Never holds the DB
    write lock while waiting on the model. Returns stats (+ 'left' to do)."""
    msg = check(cfg, force)
    if msg:
        return {"embeddings_skipped": msg} if force or opts(cfg).get("enabled") else {}
    ensure_model(con, cfg)
    e = opts(cfg)
    s = settings(cfg)
    dim = dim_of(cfg)
    use_img = image_input_enabled(cfg)
    chunk_chars = max(100, int(e.get("chunk_chars") or 1500))
    max_chunks = max(1, int(e.get("max_chunks") or 3))
    batch_chunks = max(1, int(e.get("batch") or 8))
    workers = max(1, int(cfg.get("concurrency") or 1))
    # Cap body bytes read from SQLite so giant files never enter Python.
    body_cap = chunk_chars * max_chunks + 512
    done = errors = processed = 0
    last_id = 9223372036854775807
    down = None

    def call_batch(items):
        inputs = [t for _, chunks in items for t in chunks]
        try:
            return items, llm.embed(s, inputs, dimensions=dim), None
        except Exception as exc:
            return items, None, f"{type(exc).__name__}: {exc}"[:500]

    def apply_result(items, vecs, err):
        nonlocal done, errors, down
        if err is None:
            pos = 0
            for r, chunks in items:
                blobs = [pack(v, dim) for v in vecs[pos:pos + len(chunks)]]
                pos += len(chunks)
                save(con, r["id"], r["indexed_at"], blobs)
                done += 1
                if trace:
                    img_note = " [image]" if any(not isinstance(c, str) for c in chunks) else ""
                    trace(f"[embeddings] {r['path']} ({len(blobs)} chunk{img_note})")
            del vecs
            con.commit()
            return
        if llm.UNREACHABLE.search(err):
            down = err
            return
        if len(items) == 1:
            r = items[0][0]
            save(con, r["id"], r["indexed_at"], err=err)
            errors += 1
            if trace:
                trace(f"[embeddings] {r['path']} ERROR {err}")
            con.commit()
            return
        # Multi-file batch failed with a non-network error: isolate per file so good rows succeed.
        for one in items:
            if (stop and stop.is_set()) or down:
                break
            its, vs, er = call_batch([one])
            apply_result(its, vs, er)

    todo_sql = _todo_sql(cfg)

    def iter_batches():
        nonlocal last_id, processed, done
        batch, batch_len = [], 0
        while not (stop and stop.is_set()) and not down:
            page_lim = 16 if not limit else min(16, limit - processed)
            if page_lim <= 0:
                break
            rows = con.execute(
                f"SELECT f.id, f.path, f.name, f.ext, f.mtime, f.indexed_at, substr(fts.body,1,{body_cap}) AS body, fts.kw "
                f"{todo_sql} AND f.id<? ORDER BY f.id DESC LIMIT ?", (last_id, page_lim)).fetchall()
            if not rows:
                break
            for r in rows:
                if (stop and stop.is_set()) or down:
                    break
                last_id = r["id"]
                processed += 1
                chunks = doc_chunks(r["name"], r["body"], r["kw"], cfg)
                if use_img:
                    # Append image chunk alongside any text chunks so both text and
                    # visual semantics are stored; the closest chunk wins at search time.
                    b64 = _thumb_b64(cfg, r["id"], r["mtime"], r["ext"])
                    if b64:
                        chunks = (chunks or []) + [_image_input(b64)]
                if not chunks:
                    save(con, r["id"], r["indexed_at"], [])
                    done += 1
                    con.commit()
                    continue
                if batch and batch_len + len(chunks) > batch_chunks:
                    yield batch
                    batch, batch_len = [], 0
                    if down:
                        return
                batch.append((dict(r), chunks))
                batch_len += len(chunks)
                if batch_len >= batch_chunks:
                    yield batch
                    batch, batch_len = [], 0
                    if down:
                        return
        if batch and not (stop and stop.is_set()) and not down:
            yield batch

    if workers == 1:
        for b in iter_batches():
            if (stop and stop.is_set()) or down:
                break
            apply_result(*call_batch(b))
    else:
        ex = ThreadPoolExecutor(workers)
        try:
            it = iter_batches()
            inflight, exhausted = set(), False
            while not (stop and stop.is_set()) and not down:
                while not exhausted and len(inflight) < workers:
                    try:
                        b = next(it)
                    except StopIteration:
                        exhausted = True
                        break
                    inflight.add(ex.submit(call_batch, b))
                if not inflight:
                    break
                fin, inflight = wait(inflight, timeout=1, return_when=FIRST_COMPLETED)
                for f in fin:
                    apply_result(*f.result())
                    if down:
                        break
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
    con.commit()
    if log and (done or errors):
        log(f"embeddings: {done} done, {errors} errors")
    out = {"embedded": done, "embed_errors": errors, "left": todo(con, cfg)}
    if down:
        out["embeddings_unreachable"] = down[:300]
    return out


# ---------------------------------------------------------------- search
def rank(con, query, cfg, b, limit=50, on_stage=None):
    """Top `limit` (file_id, cosine_distance, best_chunk) matching structural filters `b` (built
    with text=False). Streams distance calculation inside SQLite with a bounded top-N sorter."""
    msg = check(cfg, force=True)
    if msg:
        raise ValueError(msg)
    stored = db.get_meta(con, "emb_model")
    if not stored:
        return []
    want = model_id(cfg)
    if stored != want:
        raise ValueError(f"Embeddings were built for {stored}, config is {want} (re-embed required)")
    load_vec(con)
    dim = dim_of(cfg)
    if on_stage:
        on_stage("embed", "Encoding query with model")
    qvec = pack(llm.embed(settings(cfg), [query_text(query, cfg)], dimensions=dim)[0], dim)
    if on_stage:
        on_stage("vector", "Searching vector database")
    max_chunks = max(1, int(opts(cfg).get("max_chunks") or 3))
    scan_lim = max(1, int(limit)) * max_chunks
    # Without extra structural filters, CROSS JOIN forces SQLite to scan `emb` sequentially
    # and probe `files` by PK (~10x faster than scanning `files` and doing random `emb` lookups).
    join_kw = "CROSS JOIN" if len(b["where"]) <= 2 else "JOIN"
    frm = b["frm"].replace("FROM files f", f"FROM emb e {join_kw} files f ON f.id=e.file_id", 1)
    w = " AND ".join(b["where"])
    sql = f"SELECT e.file_id, vec_distance_cosine(e.v, ?) AS d, e.chunk {frm} {'WHERE ' + w if w else ''} ORDER BY d LIMIT ?"
    out, seen = [], set()
    for fid, dist, chunk in con.execute(sql, [qvec] + b["args"] + [scan_lim]):
        if fid not in seen:
            seen.add(fid)
            out.append((fid, dist, chunk))
            if len(out) >= limit:
                break
    return out
