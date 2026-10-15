"""Config loading/saving. JSON so the web UI can round-trip it."""
import copy, json, os, threading

HOME = os.path.expanduser("~")
CONFIG_DIR = os.environ.get("FILEDEX_CONFIG_DIR", os.path.join(HOME, ".config", "filedex"))
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT = {
    "db_path": os.path.join(HOME, ".local", "share", "filedex", "index.db"),
    "exclude": [  # fnmatch against basename or full path
        ".git", "node_modules", "__pycache__", ".venv", "venv", ".cache",
        ".npm", ".local/share/Trash", ".local/share/filedex", "*.pyc", "*.sqlite-wal", "*.db-wal", "*.db-shm",
    ],
    "follow_symlinks": False,
    "index_hidden": True,
    "concurrency": 4,             # content-extraction worker threads
    "batch_size": 200,            # rows per sqlite transaction
    "max_content_chars": 5000000,  # per-file cap (chars); 0 = unlimited
    "plugin_dirs": [os.path.join(REPO, "plugins")],
    # extension -> plugin name; overrides plugin.json claims, resolves conflicts.
    # Use "" or null to disable content indexing for an extension.
    "ext_map": {},
    # plugin name -> option overrides (merged over plugin.json "options")
    "plugins": {
        "text": {"enabled": True},
        "audio_tags": {"enabled": True},
        "pdf": {"enabled": True},
        "office": {"enabled": True},
        "text_llm": {"enabled": True},
        "image_llm": {"enabled": True},
    },
    # --- LLM: one place for every model endpoint (agent, LLM plugins, tag suggestions).
    # providers: name -> {base_url (incl. /v1), api_key, model, ...}; users pick a provider
    # by name and may override "model". Self-hosted OpenAI-compatible servers work too.
    "llm": {
        "default": "default",
        "providers": {
            "default": {"base_url": "", "api_key": "", "model": "",
                        "token_limit_param": "max_tokens", "timeout": 120, "retries": 3, "extra_body": {}},
        },
    },
    "agent": {"provider": "", "model": "", "reasoning_effort": "", "max_output_tokens": 3000,
              "temperature": None, "extra_body": {}},
    "suggest": {"provider": "", "model": "", "max_tags": 6, "body_chars": 3000, "max_output_tokens": 400},
    # --- Library: flat-by-type storage; all other structure is tags (see docs/LIBRARY.md).
    "storage": {
        "root": "~/Storage",
        "inbox": "Inbox",           # uploads wait here until explicitly organized
        "inbox_poll_seconds": 60,
        "auto_extract": True,
        "extract_batch": 50,
        "trash_days": 30,
        "upload_max_mb": 4096,
        "reserve_mb": 2048,         # keep this much disk free when importing/uploading
        "project_markers": [".git", "package.json", "pyproject.toml", "setup.py", "Cargo.toml",
                            "go.mod", "build.gradle", "build.gradle.kts", "settings.gradle",
                            "Package.swift", "pom.xml", "CMakeLists.txt", "Makefile"],
        # ordered; first category whose ext list matches wins; "dirs": true = whole folders (projects)
        "categories": [
            {"name": "Pictures", "ext": [".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".avif",
                                         ".bmp", ".tif", ".tiff", ".svg", ".ico", ".raw", ".cr2", ".nef", ".arw", ".dng", ".psd"]},
            {"name": "Videos", "ext": [".mp4", ".mov", ".m4v", ".mkv", ".avi", ".flv", ".webm", ".wmv", ".ts", ".mts", ".3gp"]},
            {"name": "Music", "ext": [".mp3", ".m4a", ".flac", ".wav", ".aac", ".ogg", ".oga", ".opus", ".wma",
                                      ".ape", ".aiff", ".aif", ".mid", ".midi", ".m4b", ".dsf", ".wv"]},
            {"name": "Documents", "ext": [".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pages", ".numbers",
                                          ".key", ".odt", ".ods", ".odp", ".rtf", ".txt", ".md", ".markdown", ".csv", ".tsv",
                                          ".epub", ".mobi", ".azw3", ".djvu", ".html", ".htm", ".json", ".xml", ".yaml", ".yml",
                                          ".tex", ".ttf", ".otf", ".woff", ".woff2", ".sketch", ".fig", ".ai", ".xd", ".srt", ".ass", ".lrc"]},
            {"name": "Software", "ext": [".iso", ".img", ".dmg", ".wim", ".esd", ".exe", ".msi", ".apk", ".ipa", ".deb", ".rpm",
                                         ".appimage", ".pkg", ".vhd", ".vhdx", ".vmdk", ".qcow2"]},
            {"name": "Archives", "ext": [".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst"]},
            {"name": "Projects", "dirs": True},
            {"name": "Others", "default": True},
        ],
    },
    # materialized tag tree as symlinks for Finder/Samba/openlist browsing; dir excluded from scans
    "views": {"dir": "", "auto": False},
    "web": {"host": "::", "port": 8768, "password": "070827", "secret": ""},
}

_lock = threading.Lock()


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


# dict-valued settings that are user-owned collections: replaced as a whole, not merged
# with DEFAULT (otherwise a placeholder entry from DEFAULT would reappear)
REPLACE = (("llm", "providers"),)


def _merge_cfg(data):
    cfg = _merge(DEFAULT, data)
    for path in REPLACE:
        src, dst = data, cfg
        for k in path[:-1]:
            src, dst = (src or {}).get(k), dst.get(k)
        if isinstance(src, dict) and path[-1] in src:
            dst[path[-1]] = copy.deepcopy(src[path[-1]])
    return cfg


def load():
    data = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
    cfg = _merge_cfg(_translate(data))
    cfg["db_path"] = os.path.expanduser(cfg["db_path"])
    cfg["plugin_dirs"] = [os.path.expanduser(p) for p in cfg["plugin_dirs"]]
    lib = cfg["storage"]
    lib["root"] = os.path.realpath(os.path.expanduser(lib["root"]))
    if cfg["views"].get("dir"):
        cfg["views"]["dir"] = os.path.abspath(os.path.expanduser(cfg["views"]["dir"]))
    return cfg


def _translate(data):
    data = copy.deepcopy(data)
    old = data.pop("library", {})
    storage = data.setdefault("storage", {})
    for key in ("root", "categories", "inbox", "upload_max_mb", "reserve_mb", "project_markers"):
        if key in old and key not in storage and (key != "root" or old[key]):
            storage[key] = old[key]
    data.pop("roots", None)
    data.pop("scan_interval_minutes", None)
    return data


def validate_categories(items, inbox="Inbox"):
    if not isinstance(items, list):
        raise ValueError("分类必须是列表")
    names, extensions, defaults = set(), set(), 0
    def name_ok(n):
        return isinstance(n, str) and n.strip() and not n.startswith(".") and not any(c in n for c in "/\\\0") and len(n.encode()) <= 240 and not any(ord(c) < 32 for c in n)
    if not name_ok(inbox):
        raise ValueError("收件箱名称无效")
    for c in items:
        if not isinstance(c, dict) or not name_ok(c.get("name")):
            raise ValueError("分类名称无效")
        n = c["name"].casefold()
        if n == inbox.casefold() or n in names:
            raise ValueError("分类名称重复或与收件箱相同")
        names.add(n)
        exts = c.get("ext", [])
        if not isinstance(exts, list) or (c.get("dirs") and "ext" in c):
            raise ValueError("目录分类不能有扩展名列表")
        if c.get("dirs") and c.get("default"):
            raise ValueError("目录分类不能是默认分类")
        for e in exts:
            if not isinstance(e, str) or not e.startswith(".") or len(e) < 2 or e != e.lower() or any(x in e for x in "/\\\0"):
                raise ValueError("扩展名必须以点开头且为小写")
            if e in extensions:
                raise ValueError("扩展名重复")
            extensions.add(e)
        defaults += bool(c.get("default"))
    if defaults != 1:
        raise ValueError("必须恰好有一个默认分类")
    return items


def redact(cfg, mask="__unchanged__"):
    """Copy of cfg with secrets masked (web password, provider api keys, plugin secrets)."""
    from . import plugins  # local: plugins imports config
    c = json.loads(json.dumps(cfg))
    for p in c.get("llm", {}).get("providers", {}).values():
        if p.get("api_key"):
            p["api_key"] = mask
    for name, keys in plugins.secret_keys(cfg).items():
        p = c.get("plugins", {}).get(name, {})
        for k in keys:
            if p.get(k):
                p[k] = mask
    c["web"]["password"] = mask
    c["web"].pop("secret", None)
    return c


def unredact(new):
    """Restore masked secrets in a config posted back by the UI from the on-disk config."""
    from . import plugins
    raw = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            raw = json.load(f)
    old = _merge_cfg(raw)
    oldp = old.get("llm", {}).get("providers", {})
    for name, p in new.get("llm", {}).get("providers", {}).items():
        src = p.pop("_from", None) or name  # provider renamed in the UI
        if p.get("api_key") == "__unchanged__":
            p["api_key"] = oldp.get(src, {}).get("api_key", "")
    for name, keys in plugins.secret_keys(old).items():
        p = new.get("plugins", {}).get(name, {})
        for k in keys:
            if p.get(k) == "__unchanged__":
                p[k] = old.get("plugins", {}).get(name, {}).get(k, "")
    w = new.setdefault("web", {})
    if w.get("password") in (None, "", "__unchanged__"):
        w["password"] = old["web"]["password"]
    w["secret"] = old["web"].get("secret") or os.urandom(24).hex()
    return new


def save(cfg):
    cfg = copy.deepcopy(cfg)
    for key in ("roots", "library", "scan_interval_minutes"):
        cfg.pop(key, None)
    cfg = _merge_cfg(cfg)
    validate_categories(cfg["storage"]["categories"], cfg["storage"]["inbox"])
    with _lock:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)  # contains API keys / web password
        os.replace(tmp, CONFIG_PATH)


def ensure():
    """Create a config file with defaults if missing; return loaded config."""
    if not os.path.exists(CONFIG_PATH):
        cfg = copy.deepcopy(DEFAULT)
        cfg["web"]["secret"] = os.urandom(24).hex()
        save(cfg)
    cfg = load()
    if not cfg["web"].get("secret"):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        raw.setdefault("web", {})["secret"] = os.urandom(24).hex()
        save(raw)
        cfg = load()
    return cfg
