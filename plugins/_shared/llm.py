"""OpenAI-compatible chat helper shared by LLM plugins (not a plugin: no plugin.json).

Credentials: explicit base_url/api_key/model options win; otherwise they are read
at call time from `config_from` (default: llm-cli's config), so keys are never copied.
"""
import json, os, time, urllib.error, urllib.request


def resolve(options):
    o = dict(options)
    src = os.path.expanduser(o.get("config_from") or "")
    if src and os.path.exists(src) and not (o.get("api_key") and o.get("base_url") and o.get("model")):
        with open(src, encoding="utf-8") as f:
            ext = json.load(f)
        for k in ("base_url", "api_key", "model"):
            o[k] = o.get(k) or ext.get(k, "")
    return o


def check(options):
    o = resolve(options)
    if not (o.get("base_url") and o.get("api_key") and o.get("model")):
        return "base_url/api_key/model not configured (set them or config_from)"


def chat(options, content, max_tokens=600):
    o = resolve(options)
    url = o["base_url"].rstrip("/") + "/chat/completions"
    body = {"model": o["model"], "messages": [{"role": "user", "content": content}], "max_tokens": max_tokens}
    req = urllib.request.Request(url, json.dumps(body).encode(), {
        "Content-Type": "application/json", "Authorization": "Bearer " + o["api_key"]})
    last = None
    for attempt in range(int(o.get("retries", 3))):
        try:
            with urllib.request.urlopen(req, timeout=int(o.get("timeout", 120))) as r:
                data = json.load(r)
            return (data["choices"][0]["message"]["content"] or "").strip()
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read()[:200]!r}"
            if e.code not in (408, 409, 429) and e.code < 500:
                break
        except Exception as e:
            last = str(e)
        time.sleep(2 ** attempt * 3)
    raise RuntimeError(last)
