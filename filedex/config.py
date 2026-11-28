"""Config loading/saving. JSON so the web UI can round-trip it."""
import copy, json, os, threading

HOME = os.path.expanduser("~")
CONFIG_DIR = os.environ.get("FILEDEX_CONFIG_DIR", os.path.join(HOME, ".config", "filedex"))
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SUGGEST_PROMPT = """你在为个人文件库打标签。标签是用 / 分隔的层级路径，第一段是维度，例如：
人物/<人名或角色>  主题/<话题>/<子话题>  来源/<平台或渠道>  项目/<项目名>  类型/<内容语义类型>  机构/<单位>  时间/<事件或时期>  状态/<处理状态>
规则：
- 优先复用已有标签（见下），确有必要时才新建；可以新建维度，但要克制。
- 不要重复文件格式、扩展名、所在大类文件夹或年份月份这类可从元数据得到的信息。
- 只给出有把握的标签，最多 {max_tags} 个；没有合适的就输出 []。
- 只输出一个 JSON 字符串数组，不要解释。

已有标签（按使用次数）：
{vocab}

文件：{path}
大小：{size}  修改时间：{mtime}{origin}
已有的标签：{have}
索引内容（可能是摘要、描述或全文节选）：
{body}"""

QUERY_PROMPT = """You write SQLite queries for a personal file index. Reply with exactly one read-only
SELECT (or WITH ... SELECT) statement in a ```sql block, nothing else.

Schema:
{schema}

Notes:
- Live files: files.trashed IS NULL. Folders have is_dir=1; plain files is_dir=0.
- Always select files.id AS id first when rows are files (the UI links it), then name and useful columns.
- mtime/ctime/indexed_at are unix seconds; now = {now}. Show dates with datetime(mtime,'unixepoch','localtime').
- Tags: tags.name is the full path ('SCNU/Timeline'). A tag includes its sub-tags:
  tags.name = 'X' OR tags.name LIKE 'X/%'. Files link via file_tags(file_id, tag_id).
  A tag on a folder applies to everything inside: also match files whose path starts with a tagged folder's path || '/'.
- Content: fts.rowid = files.id; fts.body = extracted text, fts.kw = keywords (one per line).
  Use fts.body LIKE '%term%' (or fts MATCH '"term"' for terms of 3+ chars).
- files.ext is lowercase with the dot: '.pdf', '.jpg'. Sizes are bytes. Add LIMIT 200 unless asked for counts or everything.
- If the user's message refines an earlier query, return the full new query."""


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
        "audio_asr": {"enabled": False},  # audio_tags + asr-cli transcript; takes over audio files when on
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
    # AI tag suggestions (tags.suggest). prompt placeholders: {max_tags} {vocab} {path} {name}
    # {size} {mtime} {origin} {have} {body}; the reply should be a JSON array of tag paths
    "suggest": {"provider": "", "model": "", "max_tags": 6, "body_chars": 3000, "max_output_tokens": 400,
                "prompt": SUGGEST_PROMPT},
    # LLM keywords generated from each file's extracted content (filedex/keywords.py).
    # prompt placeholders: {content} {name} {path} {max}
    "keywords": {"enabled": False, "provider": "", "model": "", "max_keywords": 12, "body_chars": 4000,
                 "max_output_tokens": 300, "concurrency": 2, "batch": 20,
                 "prompt": "为下面的文件内容提取最多 {max} 个检索关键词：人物、地点、作品、主题、专有名词和核心概念，"
                           "可补充常用同义词或中英文对照。只输出 JSON 字符串数组，例如 [\"关键词1\", \"关键词2\"]。\n\n"
                           "文件名：{name}\n内容：\n{content}"},
    # Semantic search embeddings from extracted content (filedex/embeddings.py).
    # image_input: pass image thumbnails to a vision-capable embedding model for image files
    # that have no text body (e.g. photos without an AI description).
    "embeddings": {"enabled": False, "provider": "", "model": "", "dim": 512,
                   "chunk_chars": 1500, "max_chunks": 3, "batch": 8,
                   "query_instruction": "Given a search query, retrieve files whose content matches it",
                   "hybrid_k": 60, "image_input": False},
    # Default search mode for the web UI and CLI: text | hybrid | semantic.
    "search": {"default_mode": "text"},
    # Agent → SQL: the model writes a read-only SQLite query from a description (web/api_advanced.py).
    # prompt = system prompt; placeholders {schema} (CREATE statements) {now} (unix time)
    "query": {"provider": "xm-agent", "model": "", "max_output_tokens": 2000, "temperature": None,
              "prompt": QUERY_PROMPT},
    # --- Library: flat-by-type storage; all other structure is tags (see docs/LIBRARY.md).
    "storage": {
        "root": "~/Storage",
        "inbox": "Inbox",           # uploads wait here until explicitly organized
        "inbox_poll_seconds": 60,
        "auto_extract": True,
        "extract_batch": 50,
        "auto_thumbs": True,        # pre-generate grid thumbnails in the background (small batches)
        "thumb_batch": 100,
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
        raise ValueError("categories must be a list")
    names, extensions, defaults = set(), set(), 0
    def name_ok(n):
        return isinstance(n, str) and n.strip() and not n.startswith(".") and not any(c in n for c in "/\\\0") and len(n.encode()) <= 240 and not any(ord(c) < 32 for c in n)
    if not name_ok(inbox):
        raise ValueError("Invalid Inbox name")
    for c in items:
        if not isinstance(c, dict) or not name_ok(c.get("name")):
            raise ValueError("Invalid category name")
        n = c["name"].casefold()
        if n == inbox.casefold() or n in names:
            raise ValueError("Duplicate category name or same as Inbox")
        names.add(n)
        exts = c.get("ext", [])
        if not isinstance(exts, list) or (c.get("dirs") and "ext" in c):
            raise ValueError("A dirs category cannot have extensions")
        if c.get("dirs") and c.get("default"):
            raise ValueError("A dirs category cannot be the default")
        for e in exts:
            if not isinstance(e, str) or not e.startswith(".") or len(e) < 2 or e != e.lower() or any(x in e for x in "/\\\0"):
                raise ValueError("Extensions must be lowercase and start with a dot")
            if e in extensions:
                raise ValueError("Duplicate extension")
            extensions.add(e)
        acc = c.get("accept", [])
        if not isinstance(acc, list) or (c.get("dirs") and acc):
            raise ValueError("accept must be a list of extensions (not on a dirs category)")
        for e in acc:
            if not isinstance(e, str) or not e.startswith(".") or len(e) < 2 or e != e.lower() or any(x in e for x in "/\\\0"):
                raise ValueError("Extensions must be lowercase and start with a dot")
        defaults += bool(c.get("default"))
    if defaults != 1:
        raise ValueError("Exactly one default category is required")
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
