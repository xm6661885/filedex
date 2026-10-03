"""Describe an image with an OpenAI-compatible chat/completions vision model."""
import base64, io, json, time, urllib.request, urllib.error

from PIL import Image, ImageOps, ExifTags

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:  # HEIC just fails per-file if unavailable
    pass

Image.MAX_IMAGE_PIXELS = 200_000_000


def check(options):
    if not options.get("api_key") or not options.get("base_url") or not options.get("model"):
        return "base_url/api_key/model not configured"


def _exif(img):
    out = []
    try:
        ex = img.getexif()
        names = {v: k for k, v in ExifTags.TAGS.items()}
        for key in ("Make", "Model", "DateTime"):
            v = ex.get(names[key])
            if v:
                out.append(f"{key}: {v}")
    except Exception:
        pass
    return out


def _compress(path, max_side, quality):
    with Image.open(path) as img:
        meta = [f"size: {img.width}x{img.height}"] + _exif(img)
        img.draft("RGB", (max_side, max_side))  # cheap JPEG downscale on decode
        img = ImageOps.exif_transpose(img)
        if getattr(img, "n_frames", 1) > 1:
            img.seek(0)
        if img.mode not in ("RGB", "L"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        img.thumbnail((max_side, max_side), Image.LANCZOS)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=quality, optimize=True)
    return buf.getvalue(), meta


def _ask(options, jpeg):
    url = options["base_url"].rstrip("/") + "/chat/completions"
    body = {
        "model": options["model"],
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": options["prompt"]},
            {"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}},
        ]}],
        "max_tokens": 600,
    }
    req = urllib.request.Request(url, json.dumps(body).encode(), {
        "Content-Type": "application/json", "Authorization": "Bearer " + options["api_key"]})
    last = None
    for attempt in range(int(options.get("retries", 3))):
        try:
            with urllib.request.urlopen(req, timeout=int(options.get("timeout", 120))) as r:
                data = json.load(r)
            return data["choices"][0]["message"]["content"].strip()
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read()[:200]!r}"
            if e.code not in (408, 409, 429) and e.code < 500:
                break
        except Exception as e:
            last = str(e)
        time.sleep(2 ** attempt * 3)
    raise RuntimeError(last)


def extract(path, options):
    import os
    if os.path.getsize(path) < int(options.get("min_bytes", 0)):
        return None  # icons / thumbnails: not worth an API call
    jpeg, meta = _compress(path, int(options.get("max_side", 1024)), int(options.get("jpeg_quality", 80)))
    desc = _ask(options, jpeg)
    return "\n".join(meta + [desc])
