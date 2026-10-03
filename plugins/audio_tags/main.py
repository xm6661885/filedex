"""Index audio tags via mutagen (easy keys + lyrics + duration)."""
import mutagen

LYRIC_KEYS = ("USLT", "LYRICS", "UNSYNCEDLYRICS", "\xa9lyr", "lyrics")


def check(options):
    return None


def _lyrics(f):
    tags = getattr(f, "tags", None)
    if not tags:
        return []
    out = []
    try:
        for k in list(tags.keys()):
            if str(k).split(":")[0] in LYRIC_KEYS or str(k).lower() == "lyrics":
                v = tags[k]
                out.append(str(getattr(v, "text", v) if not isinstance(v, list) else "\n".join(map(str, v))))
    except Exception:
        pass
    return out


def extract(path, options):
    lines = []
    easy = mutagen.File(path, easy=True)
    if easy is None:
        return None
    for k, v in sorted((easy.tags or {}).items()):
        vals = v if isinstance(v, list) else [v]
        lines.append(f"{k}: {' / '.join(map(str, vals))}")
    info = getattr(easy, "info", None)
    if info is not None:
        if getattr(info, "length", None):
            s = int(info.length)
            lines.append(f"duration: {s // 60}:{s % 60:02d}")
        for a in ("bitrate", "sample_rate", "channels"):
            if getattr(info, a, None):
                lines.append(f"{a}: {getattr(info, a)}")
    if options.get("include_lyrics", True):
        try:
            lines += _lyrics(mutagen.File(path))
        except Exception:
            pass
    return "\n".join(lines)
