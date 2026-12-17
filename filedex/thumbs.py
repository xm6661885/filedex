"""Thumbnails: generated ahead of time (after scans/uploads, in small batches) so the web grid
never decodes full images or videos on request. Cache: <data>/thumbs/<id%256>/<id>-<size>-<mtime>.jpg.
files.thumb_mtime/thumb_ok record the mtime the thumbnail was made for and whether it worked,
so a changed file is picked up again and a broken one is not retried on every pass."""
import io, os, secrets, shutil, subprocess

IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"})
VIDEO_EXTS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".avi", ".flv", ".webm", ".wmv", ".ts", ".mts", ".3gp"})
SIZES = (160, 320, 640, 1024)
GRID = 320  # what the batch pre-generates; the UI uses it for grid and list views


class ThumbError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def has_thumb(ext):
    return ext in IMAGE_EXTS or ext in VIDEO_EXTS


def snap(size):
    return min(SIZES, key=lambda s: abs(s - size))


def cache_path(cfg, fid, size, mtime):
    d = os.path.join(os.path.dirname(cfg["db_path"]), "thumbs", str(fid % 256))
    return d, os.path.join(d, f"{fid}-{size}-{int(mtime)}.jpg")


def _ffmpeg():
    extra = os.pathsep.join([os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    return shutil.which("ffmpeg") or shutil.which("ffmpeg", path=extra)


def make(p, ext, size):
    """JPEG bytes for an image or a video frame. Raises ThumbError."""
    if ext in VIDEO_EXTS:
        ffmpeg = _ffmpeg()
        if not ffmpeg:
            raise ThumbError(415, "ffmpeg not installed")
        for ss in ("3", "0"):  # keyframes only: 4K HEVC is slow to decode on this CPU
            try:
                r = subprocess.run([ffmpeg, "-v", "error", "-threads", "1", "-skip_frame", "nokey", "-ss", ss, "-i", p,
                                    "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale='min({size},iw)':-2",
                                    "-f", "image2", "-c:v", "mjpeg", "-q:v", "5", "-"], capture_output=True, timeout=90)
            except subprocess.TimeoutExpired:
                continue
            if r.returncode == 0 and r.stdout:
                return r.stdout
        raise ThumbError(415, "no video frame")
    if ext not in IMAGE_EXTS:
        raise ThumbError(415, "no preview for this type")
    from PIL import Image, ImageOps
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        with Image.open(p) as img:
            if img.width * img.height > 100_000_000:
                raise ThumbError(413, "image too large for preview")
            img.draft("RGB", (size, size))
            img = ImageOps.exif_transpose(img)
            img.thumbnail((size, size), Image.Resampling.LANCZOS)
            if img.mode not in ("RGB", "L"):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, "white")
                bg.paste(rgba, mask=rgba.getchannel("A"))
                img = bg
            out = io.BytesIO()
            img.convert("RGB").save(out, "JPEG", quality=78)
            return out.getvalue()
    except ThumbError:
        raise
    except Exception as e:
        raise ThumbError(415, f"{type(e).__name__}: {e}")


def get(cfg, fid, path, mtime, size):
    """Cached bytes, generating (and caching) when missing."""
    d, cp = cache_path(cfg, fid, size, mtime)
    if os.path.exists(cp):
        with open(cp, "rb") as f:
            return f.read()
    data = make(path, os.path.splitext(path)[1].lower(), size)
    os.makedirs(d, exist_ok=True)
    tmp = cp + f".{secrets.token_hex(3)}"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, cp)
    return data


def get_child(cfg, fid, path, mtime, size):
    """get() with the decoding done by `filedex thumbs --one` (the web server stays PIL-free)."""
    import json, sys
    r = subprocess.run([sys.executable, "-m", "filedex.cli", "thumbs", "--one", str(fid), path, str(mtime), str(size)],
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL,
                       cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if r.returncode != 0:
        try:
            e = json.loads(r.stdout)
        except ValueError:
            e = {"code": 500, "error": r.stderr.decode(errors="replace").strip()[-300:] or "thumbnail failed"}
        raise ThumbError(e["code"], e["error"])
    with open(cache_path(cfg, fid, size, mtime)[1], "rb") as f:
        return f.read()


def cached(cfg, fid, size, mtime):
    return os.path.exists(cache_path(cfg, fid, size, mtime)[1])


EXT_SQL = ",".join(f"'{e}'" for e in sorted(IMAGE_EXTS | VIDEO_EXTS))
TODO_SQL = (f"FROM files WHERE trashed IS NULL AND is_dir=0 AND ext IN ({EXT_SQL}) "
            "AND (thumb_mtime IS NULL OR thumb_mtime<>mtime)")


def pending(con):
    return con.execute(f"SELECT count(*) {TODO_SQL}").fetchone()[0]


def counts(con):
    """{total, done, failed, pending} over live image/video files."""
    total, done, failed = con.execute(
        "SELECT count(*), coalesce(sum(thumb_mtime IS NOT NULL AND thumb_ok=1), 0), coalesce(sum(thumb_mtime IS NOT NULL AND thumb_ok=0), 0) "
        f"FROM files WHERE trashed IS NULL AND is_dir=0 AND ext IN ({EXT_SQL})").fetchone()
    return {"total": total, "done": done, "failed": failed, "pending": pending(con)}


def _todo(con, limit):
    """Pending rows newest first, fetched 200 at a time (keyset on (mtime, id)) instead of all at once."""
    left = int(limit) if limit else None
    cur = None
    while left is None or left > 0:
        n = 200 if left is None else min(200, left)
        if cur is None:
            rows = con.execute(f"SELECT id, path, mtime {TODO_SQL} ORDER BY mtime DESC, id DESC LIMIT ?", (n,)).fetchall()
        else:
            rows = con.execute(f"SELECT id, path, mtime {TODO_SQL} AND (mtime<? OR (mtime=? AND id<?)) "
                               "ORDER BY mtime DESC, id DESC LIMIT ?", (cur[0], cur[0], cur[1], n)).fetchall()
        if not rows:
            return
        for r in rows:
            yield tuple(r)
        cur = (rows[-1][2], rows[-1][0])
        if left is not None:
            left -= len(rows)


def run(cfg, con, limit=None, force=False, log=None, stop=None):
    """Generate grid thumbnails for files that need one, newest first. Returns counts."""
    if not os.path.isdir(os.path.realpath(os.path.expanduser(cfg["storage"]["root"]))):
        return {"thumbs": 0, "failed": 0, "left": pending(con)}
    if force:
        con.execute(f"UPDATE files SET thumb_mtime=NULL WHERE ext IN ({EXT_SQL})"); con.commit()
    done = failed = 0
    for i, (fid, path, mtime) in enumerate(_todo(con, limit)):
        if stop is not None and stop.is_set():
            break
        ok = 1
        try:
            get(cfg, fid, path, mtime, GRID)
            done += 1
            if log:
                log(f"[thumb] {i + 1} {os.path.basename(path)}")
        except (ThumbError, OSError) as e:
            ok = 0; failed += 1
            if log:
                log(f"[thumb] {path}: {e}")
        # commit per row: never hold the write lock while the next (slow) thumbnail renders
        con.execute("UPDATE files SET thumb_mtime=?, thumb_ok=? WHERE id=? AND mtime=?", (mtime, ok, fid, mtime))
        con.commit()
    con.commit()
    return {"thumbs": done, "failed": failed, "left": pending(con)}
