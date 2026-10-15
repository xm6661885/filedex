"""Config loading/saving. JSON so the web UI can round-trip it."""
import copy, json, os, threading

HOME = os.path.expanduser("~")
CONFIG_DIR = os.environ.get("FILEDEX_CONFIG_DIR", os.path.join(HOME, ".config", "filedex"))
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT = {
    "db_path": os.path.join(HOME, ".local", "share", "filedex", "index.db"),
    "roots": [HOME],
    "exclude": [  # fnmatch against basename or full path
        ".git", "node_modules", "__pycache__", ".venv", "venv", ".cache",
        ".npm", ".local/share/Trash", ".local/share/filedex", "*.pyc", "*.sqlite-wal", "*.db-wal", "*.db-shm",
    ],
    "follow_symlinks": False,
    "index_hidden": True,
    "concurrency": 4,             # content-extraction worker threads
    "batch_size": 200,            # rows per sqlite transaction
    "max_content_chars": 5000000,  # per-file cap (chars); 0 = unlimited
    "scan_interval_minutes": 60,  # 0 disables periodic scans in the daemon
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
    # Base URL includes /v1 for OpenAI-compatible APIs; /chat/completions is appended.
    "agent": {"base_url": "", "api_key": "", "model": "",
              "reasoning_effort": "", "max_output_tokens": 3000,
              "token_limit_param": "max_tokens", "temperature": None, "extra_body": {}},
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


def load():
    data = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
    cfg = _merge(DEFAULT, data)
    cfg["roots"] = [os.path.abspath(os.path.expanduser(r)) for r in cfg["roots"]]
    cfg["db_path"] = os.path.expanduser(cfg["db_path"])
    cfg["plugin_dirs"] = [os.path.expanduser(p) for p in cfg["plugin_dirs"]]
    return cfg


def save(cfg):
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
        raw = json.load(open(CONFIG_PATH, encoding="utf-8"))
        raw.setdefault("web", {})["secret"] = os.urandom(24).hex()
        save(raw)
        cfg = load()
    return cfg
