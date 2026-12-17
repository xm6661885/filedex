"""docx/xlsx/pptx text via `officecli view <file> text`."""
import os, re, shutil, subprocess

NODE = re.compile(r"^\[/\S*\] ?", re.M)          # "[/body/p[@paraId=..]] " prefixes
EMPTY_CELL = re.compile(r"(?:^|\t)[A-Z]{1,3}\d+=(?=\t|$)", re.M)  # "C2=" empty cells
TRAILER = re.compile(r"^\.\.\. \(showed .*$", re.M)


def _bin(options):
    b = os.path.expanduser(options.get("bin") or "officecli")
    # launchd/svc-panel services only get a minimal PATH (no ~/.local/bin, no Homebrew)
    extra = os.pathsep.join([os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    return shutil.which(b) or shutil.which(b, path=extra)


def check(options):
    if not _bin(options):
        return f"{options.get('bin') or 'officecli'} not found (PATH, ~/.local/bin, /opt/homebrew/bin); set plugin option bin to the full path"


def extract(path, options):
    r = subprocess.run([_bin(options) or "officecli", "view", path, "text", "--max-lines", "100000000"],
                       capture_output=True, text=True, timeout=int(options.get("timeout", 180)),
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300] or f"exit {r.returncode}")
    out = TRAILER.sub("", EMPTY_CELL.sub("", NODE.sub("", r.stdout)))
    return re.sub(r"\n{3,}", "\n\n", out).strip()
