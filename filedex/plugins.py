"""Plugin discovery.

Each plugin is a folder containing:
  plugin.json  {"name", "description", "extensions": [".txt", ...],
                "options": {...defaults}, "max_concurrency": N (optional),
                "priority": int (optional, higher wins when not set in ext_map),
                "secrets": ["api_key", ...] (optional, option keys masked in UI/CLI),
                "llm": true (optional: options "provider"/"model" pick an entry of
                             cfg.llm.providers; resolved settings arrive as options["llm"])}
  main.py      def extract(path: str, options: dict) -> str | None
               (optional) def check(options) -> str | None   # error message if unusable
Return value is the text to index (None/"" = nothing). Raise to mark an error.
"""
import importlib.util, json, os, threading

from . import llm


class Plugin:
    def __init__(self, folder):
        self.folder = folder
        with open(os.path.join(folder, "plugin.json"), encoding="utf-8") as f:
            self.manifest = json.load(f)
        self.name = self.manifest.get("name") or os.path.basename(folder)
        self.extensions = [e.lower() for e in self.manifest.get("extensions", [])]
        self.priority = int(self.manifest.get("priority", 0))
        self.default_options = self.manifest.get("options", {})
        self.secrets = list(self.manifest.get("secrets", []))
        self.options = dict(self.default_options)
        self.enabled = True
        self._mod = None
        self._mod_lock = threading.Lock()
        self.sem = None

    def module(self):
        with self._mod_lock:
            if self._mod is None:
                spec = importlib.util.spec_from_file_location(
                    f"filedex_plugin_{self.name}", os.path.join(self.folder, "main.py"))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                self._mod = mod
            return self._mod

    def extract(self, path):
        if self.sem:
            with self.sem:
                return self.module().extract(path, self.options)
        return self.module().extract(path, self.options)

    def check(self):
        if getattr(self, "llm_error", None):
            return self.llm_error
        fn = getattr(self.module(), "check", None)
        return fn(self.options) if fn else None


def discover(cfg):
    """Return (plugins_by_name, ext_to_plugin)."""
    found = {}
    for d in cfg["plugin_dirs"]:
        if not os.path.isdir(d):
            continue
        for sub in sorted(os.listdir(d)):
            folder = os.path.join(d, sub)
            if not sub.startswith("_") and os.path.isfile(os.path.join(folder, "plugin.json")):
                p = Plugin(folder)
                found.setdefault(p.name, p)  # first dir wins
    for name, p in found.items():
        opts = dict(cfg.get("plugins", {}).get(name, {}))
        p.enabled = bool(opts.pop("enabled", True))
        p.options.update(opts)
        if p.manifest.get("llm"):
            try:
                p.options["llm"] = llm.resolve(cfg, {"provider": p.options.get("provider"),
                                                     "model": p.options.get("model")})
            except ValueError as e:
                p.options["llm"] = None
                p.llm_error = str(e)
        mc = p.options.get("max_concurrency", p.manifest.get("max_concurrency"))
        if mc:
            p.sem = threading.BoundedSemaphore(int(mc))
    ext_map = {}
    for p in sorted(found.values(), key=lambda p: p.priority):
        if p.enabled:
            for e in p.extensions:
                ext_map[e] = p  # higher priority overwrites
    for e, name in (cfg.get("ext_map") or {}).items():
        e = e.lower() if e.startswith(".") else "." + e.lower()
        if not name:
            ext_map.pop(e, None)
        elif name in found and found[name].enabled:
            ext_map[e] = found[name]
    return found, ext_map


def secret_keys(cfg):
    """{plugin_name: [option keys declared secret]} for masking."""
    return {n: p.secrets for n, p in discover(cfg)[0].items() if p.secrets}
