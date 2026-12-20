"""PNG decoding without third-party packages: the hash of a screenshot must not depend on the PNG encoder."""
import hashlib
import struct
import zlib


def chunks(path):
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a PNG: {path}")
    i = 8
    while i + 8 <= len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        yield data[i + 4:i + 8], data[i + 8:i + 8 + n]
        i += 12 + n


def pixels(path):
    """(width, height, bit depth, color type, filtered scanlines). Equal pixels give equal bytes for a given encoder
    filter choice; `pixels_sha1` unfilters so that different filter choices also compare equal."""
    ihdr, idat = None, b""
    for kind, body in chunks(path):
        if kind == b"IHDR":
            ihdr = body
        elif kind == b"IDAT":
            idat += body
    w, h, depth, ctype = struct.unpack(">IIBB", ihdr[:10])
    return w, h, depth, ctype, zlib.decompress(idat)


def _unfilter(raw, w, h, bpp):
    stride = w * bpp
    out = bytearray(stride * h)
    prev = bytearray(stride)
    pos = 0
    for y in range(h):
        ftype = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if ftype == 1:
                line[x] = (line[x] + a) & 0xFF
            elif ftype == 2:
                line[x] = (line[x] + b) & 0xFF
            elif ftype == 3:
                line[x] = (line[x] + ((a + b) >> 1)) & 0xFF
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[x] = (line[x] + pred) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return bytes(out)


def rgb(path):
    """Raw pixel bytes (8-bit RGB or RGBA), unfiltered."""
    w, h, depth, ctype, raw = pixels(path)
    if depth != 8 or ctype not in (2, 6):
        raise ValueError(f"unsupported PNG format (depth {depth}, color type {ctype})")
    return w, h, _unfilter(raw, w, h, 3 if ctype == 2 else 4)


def pixels_sha1(path):
    w, h, data = rgb(path)
    return hashlib.sha1(struct.pack(">II", w, h) + data).hexdigest()
