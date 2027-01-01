"""A tiny OpenEXR reader: single part, scan lines, no / ZIPS / ZIP compression. That is what our renders use."""
import zlib

import numpy as np

from .util import R2CError

_TYPES = {0: np.dtype("<u4"), 1: np.dtype("<f2"), 2: np.dtype("<f4")}


def read(path, channels="RGB"):
    """H×W×len(channels) float32. Layer names in front of the channel letter are ignored."""
    with open(path, "rb") as f:
        b = f.read()
    if b[:4] != b"\x76\x2f\x31\x01":
        raise R2CError("%s is not an OpenEXR file." % path)
    p, attr = 8, {}
    while b[p]:
        e = b.index(0, p)
        name = b[p:e].decode()
        p = e + 1
        e = b.index(0, p)
        p = e + 1
        n = int.from_bytes(b[p:p + 4], "little")
        attr[name] = b[p + 4:p + 4 + n]
        p += 4 + n
    p += 1
    comp = attr["compression"][0]
    if comp not in (0, 2, 3):
        raise R2CError("%s uses an EXR compression this tool does not read." % path, "Render it with the ZIP codec.")
    x0, y0, x1, y1 = np.frombuffer(attr["dataWindow"], "<i4")
    w, h = int(x1 - x0 + 1), int(y1 - y0 + 1)
    ch, q, c = [], 0, attr["channels"]
    while c[q]:
        e = c.index(0, q)
        ch.append((c[q:e].decode(), _TYPES[int.from_bytes(c[e + 1:e + 5], "little")]))
        q = e + 17
    lines = 16 if comp == 3 else 1
    blocks = -(-h // lines)
    off = np.frombuffer(b, "<u8", blocks, p)
    row = sum(t.itemsize for _, t in ch) * w
    short = [n.rsplit(".", 1)[-1] for n, _ in ch]
    want = [short.index(k) if k in short else None for k in channels]
    if all(k is None for k in want):
        raise R2CError("%s has none of the channels %s." % (path, channels))
    out = np.zeros((h, w, len(channels)), np.float32)
    for o in off:
        o = int(o)
        y, size = np.frombuffer(b, "<i4", 2, o)
        y = int(y) - int(y0)
        n = min(lines, h - y)
        d = b[o + 8:o + 8 + int(size)]
        if comp and len(d) < row * n:
            a = np.frombuffer(zlib.decompress(d), np.uint8).copy()
            a[1:] -= 128
            a = np.cumsum(a, dtype=np.uint8)
            s = np.empty_like(a)
            half = (len(a) + 1) // 2
            s[0::2], s[1::2] = a[:half], a[half:]
            d = s.tobytes()
        a = np.frombuffer(d, np.uint8).reshape(n, row)
        pos = 0
        for i, (_, t) in enumerate(ch):
            k = t.itemsize * w
            for j, v in enumerate(want):
                if v == i:
                    out[y:y + n, :, j] = np.frombuffer(a[:, pos:pos + k].tobytes(), t).reshape(n, w)
            pos += k
    return out
