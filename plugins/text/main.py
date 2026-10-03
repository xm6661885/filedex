"""Return the decoded text of a file; None for binary content."""

ENCODINGS = ("utf-8", "gb18030", "utf-16", "big5", "shift_jis")


def extract(path, options):
    max_bytes = int(options.get("max_bytes") or 0)
    with open(path, "rb") as f:
        data = f.read(max_bytes) if max_bytes else f.read()
    if not data:
        return ""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if b"\x00" in data[:8192]:
        return None  # binary
    for enc in ENCODINGS:
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            # a truncated read may cut a multibyte char at the end
            if enc == "utf-8":
                try:
                    return data[:-3].decode("utf-8") + data[-3:].decode("utf-8", "ignore")
                except UnicodeDecodeError:
                    pass
    return data.decode("utf-8", "replace")
