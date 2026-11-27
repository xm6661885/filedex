"""Streaming ZIP (stored, no compression) with an exact size known up front, so a browser
download gets a real Content-Length and progress bar. Memory stays at one chunk; CRCs are
computed while streaming and written in data descriptors (flag bit 3). Zip64 is used for the
whole archive when it would pass 4 GiB or 65535 entries."""
import os, struct, time, zlib

CHUNK = 256 * 1024
FLAGS = 0x0008 | 0x0800  # data descriptor follows | names are UTF-8
LIM = 0xFFFFFFFF


def _dos(mtime):
    t = time.localtime(max(mtime, 315532800))  # zip dates start at 1980
    return ((t.tm_hour << 11) | (t.tm_min << 5) | (t.tm_sec // 2),
            ((t.tm_year - 1980) << 9) | (t.tm_mon << 5) | t.tm_mday)


class Zip:
    """entries: [(arcname, path, size, mtime)]. len(zip) = exact bytes; iterate for chunks."""

    def __init__(self, entries):
        self.entries = [(n.encode("utf-8"), p, int(s), m) for n, p, s, m in entries]
        self.z64 = False
        if self._size() > LIM or len(self.entries) >= 0xFFFF:
            self.z64 = True

    def _size(self):
        x_l, desc, x_c = (20, 24, 28) if self.z64 else (0, 16, 0)
        n = sum(30 + len(a) + x_l + s + desc + 46 + len(a) + x_c for a, _, s, _ in self.entries)
        return n + (56 + 20 if self.z64 else 0) + 22

    def __len__(self):
        return self._size()

    def __iter__(self):
        z64, off, central = self.z64, 0, []
        for name, path, size, mtime in self.entries:
            tm, dt = _dos(mtime)
            ver = 45 if z64 else 20
            if z64:
                extra = struct.pack("<HHQQ", 1, 16, 0, 0)
                head = struct.pack("<IHHHHHIIIHH", 0x04034b50, ver, FLAGS, 0, tm, dt, 0, LIM, LIM, len(name), len(extra))
            else:
                extra = b""
                head = struct.pack("<IHHHHHIIIHH", 0x04034b50, ver, FLAGS, 0, tm, dt, 0, 0, 0, len(name), 0)
            yield head + name + extra
            crc = 0
            left = size
            try:
                f = open(path, "rb")
            except OSError:
                f = None
            try:
                while left > 0:
                    buf = f.read(min(CHUNK, left)) if f else b""
                    if not buf:  # vanished/shrunk since listing: pad so offsets stay valid
                        buf = bytes(min(CHUNK, left))
                    crc = zlib.crc32(buf, crc)
                    left -= len(buf)
                    yield buf
            finally:
                if f:
                    f.close()
            yield (struct.pack("<IIQQ", 0x08074b50, crc, size, size) if z64
                   else struct.pack("<IIII", 0x08074b50, crc, size, size))
            central.append((name, tm, dt, crc, size, off, ver))
            off += 30 + len(name) + len(extra) + size + (24 if z64 else 16)
        cd_start = off
        for name, tm, dt, crc, size, o, ver in central:
            if z64:
                extra = struct.pack("<HHQQQ", 1, 24, size, size, o)
                rec = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014b50, 0x0300 | ver, ver, FLAGS, 0, tm, dt, crc,
                                  LIM, LIM, len(name), len(extra), 0, 0, 0, 0o100644 << 16, LIM)
            else:
                extra = b""
                rec = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014b50, 0x0300 | ver, ver, FLAGS, 0, tm, dt, crc,
                                  size, size, len(name), 0, 0, 0, 0, 0o100644 << 16, o)
            off += len(rec) + len(name) + len(extra)
            yield rec + name + extra
        cd_size, n = off - cd_start, len(central)
        if z64:
            yield struct.pack("<IQHHIIQQQQ", 0x06064b50, 44, 45, 45, 0, 0, n, n, cd_size, cd_start)
            yield struct.pack("<IIQI", 0x07064b50, 0, off, 1)
            yield struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, 0xFFFF, 0xFFFF, LIM, LIM, 0)
        else:
            yield struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, n, n, cd_size, cd_start, 0)


def unique(name, seen):
    """'a.txt' -> 'a (2).txt' when taken (case-insensitive)."""
    stem, ext = os.path.splitext(name)
    out, i = name, 2
    while out.lower() in seen:
        out = f"{stem} ({i}){ext}"; i += 1
    seen.add(out.lower())
    return out
