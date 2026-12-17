"""Audio metadata (same lines as audio_tags) + speech transcript via the local asr-cli.

asr-cli uploads to a remote OpenAI-compatible ASR endpoint, so the work here is only cutting:
each segment (segment_minutes, default 10) is re-encoded by ffmpeg to small mono 16 kHz MP3 in a
temp dir and sent on its own, one at a time. Memory stays at one segment; nothing is kept.
Files longer than max_minutes keep their metadata only. Files that carry embedded lyrics
are not sent (the lyrics are already indexed); skip_paths (path substrings, default none) skips more.
"""
import importlib.util, os, shutil, subprocess, tempfile

import mutagen

MARK = "transcript:"
_tags = None


def _audio_tags():
    """The audio_tags plugin's module (sibling folder), for identical metadata lines."""
    global _tags
    if _tags is None:
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "audio_tags", "main.py")
        spec = importlib.util.spec_from_file_location("filedex_plugin_audio_tags_for_asr", p)
        _tags = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_tags)
    return _tags


def _bin(name):
    extra = os.pathsep.join([os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    return shutil.which(name) or shutil.which(name, path=extra)


def check(options):
    for exe in ("asr-cli", "ffmpeg"):
        if not _bin(exe):
            return f"{exe} not found in PATH (~/.local/bin, /opt/homebrew/bin)"
    return None


def _duration(path):
    try:
        f = mutagen.File(path)
        if f is not None and getattr(f.info, "length", None):
            return float(f.info.length)
    except Exception:
        pass
    try:  # formats mutagen can't read
        out = subprocess.run([_bin("ffprobe") or "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        return float(out) if out else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _is_song(path, options):
    if any(s and s in path for s in options.get("skip_paths") or []):
        return True
    try:
        return bool(_audio_tags()._lyrics(mutagen.File(path)))
    except Exception:
        return False


def _stamp(sec):
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _asr(seg, options):
    cmd = [_bin("asr-cli") or "asr-cli", seg, "--timeout", str(int(options.get("timeout") or 600))]
    if options.get("language"):
        cmd += ["-l", str(options["language"])]
    if options.get("prompt"):
        cmd += ["-p", str(options["prompt"])]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=int(options.get("timeout") or 600) + 60)
    if r.returncode != 0:
        raise RuntimeError("asr-cli: " + (r.stderr.strip() or r.stdout.strip() or f"exit {r.returncode}")[-300:])
    return r.stdout.strip()


def transcribe(path, length, options):
    step = max(60, int(float(options.get("segment_minutes") or 10) * 60))
    parts = []
    with tempfile.TemporaryDirectory(prefix="fdx-asr-") as tmp:
        seg = os.path.join(tmp, "seg.mp3")
        start = 0.0
        while start < length:
            r = subprocess.run([_bin("ffmpeg") or "ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(start), "-t", str(step), "-i", path,
                                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", str(options.get("bitrate") or "32k"), seg],
                               capture_output=True, text=True, timeout=900)
            if r.returncode != 0:
                raise RuntimeError("ffmpeg: " + r.stderr.strip()[-300:])
            text = _asr(seg, options) if os.path.getsize(seg) > 1024 else ""
            if text:
                parts.append(f"[{_stamp(start)}] {text}" if length > step else text)
            start += step
    return "\n".join(parts)


def extract(path, options):
    meta = _audio_tags().extract(path, options) or ""
    length = _duration(path)
    if not length or length < float(options.get("min_seconds") or 3):
        return meta or None
    if _is_song(path, options):
        return meta or None
    if length > float(options.get("max_minutes") or 240) * 60:
        return (meta + "\n" if meta else "") + f"(not transcribed: longer than {options.get('max_minutes')} minutes)"
    text = transcribe(path, length, options)
    return "\n".join(x for x in (meta, MARK + "\n" + text if text else "") if x) or None

