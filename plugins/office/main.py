"""docx/xlsx/pptx text via `officecli view <file> text`."""
import re, shutil, subprocess

NODE = re.compile(r"^\[/\S*\] ?", re.M)          # "[/body/p[@paraId=..]] " prefixes
EMPTY_CELL = re.compile(r"(?:^|\t)[A-Z]{1,3}\d+=(?=\t|$)", re.M)  # "C2=" empty cells
TRAILER = re.compile(r"^\.\.\. \(showed .*$", re.M)


def check(options):
    if not shutil.which(options.get("bin", "officecli")):
        return "officecli not found in PATH"


def extract(path, options):
    r = subprocess.run([options.get("bin", "officecli"), "view", path, "text", "--max-lines", "100000000"],
                       capture_output=True, text=True, timeout=int(options.get("timeout", 180)),
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300] or f"exit {r.returncode}")
    out = TRAILER.sub("", EMPTY_CELL.sub("", NODE.sub("", r.stdout)))
    return re.sub(r"\n{3,}", "\n\n", out).strip()
