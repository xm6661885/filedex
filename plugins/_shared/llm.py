"""OpenAI-compatible chat helper shared by LLM plugins (not a plugin: no plugin.json).
base_url/api_key/model come from the plugin's own options (set in the web UI / config)."""
import json, time, urllib.error, urllib.request


def check(options):
    if not (options.get("base_url") and options.get("api_key") and options.get("model")):
        return "base_url/api_key/model 未配置"


def chat(options, content, max_tokens=600):
    o = options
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
