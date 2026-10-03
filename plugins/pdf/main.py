"""PDF text layer + document info via pypdf."""
import logging

from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.ERROR)


def extract(path, options):
    reader = PdfReader(path, strict=False)
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:
            raise RuntimeError("encrypted PDF")
    parts = []
    info = reader.metadata or {}
    for k in ("/Title", "/Author", "/Subject", "/Keywords"):
        v = info.get(k)
        if v:
            parts.append(f"{k[1:].lower()}: {v}")
    parts.append(f"pages: {len(reader.pages)}")
    for i, page in enumerate(reader.pages):
        if i >= int(options.get("max_pages", 2000)):
            break
        try:
            parts.append(page.extract_text() or "")
        except Exception:
            continue  # one bad page shouldn't lose the rest
    return "\n".join(parts)
