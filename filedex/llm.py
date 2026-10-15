"""Unified LLM access. Every model user (agent, LLM plugins, tag suggestions) names a
provider from cfg["llm"]["providers"] and may override the model; this module merges
them into one settings dict and talks OpenAI-compatible /chat/completions.

settings = resolve(cfg, {"provider": "local", "model": "qwen2.5-vl"})
text = chat(settings, [{"role": "user", "content": "hi"}], max_tokens=200)
"""
import json, time, urllib.error, urllib.request

# keys that belong to the endpoint (provider); usage sections can only override model/extra
PROVIDER_KEYS = ("base_url", "api_key", "model", "token_limit_param", "timeout", "retries", "extra_body")


def provider_names(cfg):
    return list(cfg.get("llm", {}).get("providers", {}))


def resolve(cfg, usage=None):
    """Merge provider settings with a usage section ({provider, model, extra_body, ...}).
    Usage-only keys (reasoning_effort, temperature, max_output_tokens...) pass through."""
    usage = dict(usage or {})
    llm = cfg.get("llm", {})
    name = usage.get("provider") or llm.get("default") or "default"
    prov = llm.get("providers", {}).get(name)
    if prov is None:
        raise ValueError(f"LLM provider 不存在: {name}")
    out = {k: prov.get(k) for k in PROVIDER_KEYS}
    out["provider"] = name
    for k, v in usage.items():
        if k in ("provider",):
            continue
        if k == "extra_body":
            out["extra_body"] = {**(prov.get("extra_body") or {}), **(v or {})}
        elif k in ("base_url", "api_key"):
            continue  # endpoints/keys live only in providers
        elif v not in (None, ""):
            out[k] = v
    out["extra_body"] = out.get("extra_body") or {}
    return out


def check(settings):
    """Error message if unusable, else None."""
    if not settings:
        return "LLM 未配置"
    missing = [k for k in ("base_url", "api_key", "model") if not settings.get(k)]
    if missing:
        return f"LLM provider {settings.get('provider', '?')} 缺少 {'/'.join(missing)}（设置 → 模型服务）"


def check_cfg(cfg, usage=None):
    try:
        return check(resolve(cfg, usage))
    except ValueError as e:
        return str(e)


def request(settings, payload, stream=False):
    """POST payload to /chat/completions; returns the open response (caller closes)."""
    url = settings["base_url"].rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + settings["api_key"]}
    if stream:
        headers["Accept"] = "text/event-stream"
    req = urllib.request.Request(url, json.dumps(payload, ensure_ascii=False).encode(), headers)
    return urllib.request.urlopen(req, timeout=int(settings.get("timeout") or 120))


def token_field(settings):
    f = settings.get("token_limit_param") or "max_tokens"
    if f not in ("max_tokens", "max_completion_tokens"):
        raise ValueError("token_limit_param 只能是 max_tokens 或 max_completion_tokens")
    return f


def chat(settings, messages, max_tokens=600, **extra):
    """Non-streaming completion with retries. `messages` may be a str (one user turn).
    Returns the assistant text (stripped)."""
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    msg = check(settings)
    if msg:
        raise RuntimeError(msg)
    payload = {"model": settings["model"], "messages": messages, token_field(settings): max_tokens}
    payload.update(settings.get("extra_body") or {})
    payload.update(extra)
    last = None
    for attempt in range(max(1, int(settings.get("retries") or 3))):
        try:
            with request(settings, payload) as r:
                data = json.load(r)
            return (data["choices"][0]["message"]["content"] or "").strip()
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read()[:200]!r}"
            if e.code not in (408, 409, 429) and e.code < 500:
                break
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
        time.sleep(2 ** attempt * 3)
    raise RuntimeError(last)
