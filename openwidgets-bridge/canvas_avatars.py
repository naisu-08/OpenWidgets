"""Character avatars for the bottom-right corner of OpenWidgets (v0.3.0 layout, Card and Expanded).

An avatar is named "<char>:<expr>" (e.g. "muse:happy", "orca:happy") and is the file
assets/avatars/<char>/<expr>.png next to this module. "none" (or no avatar) shows nothing.
A content write that names its editor ("muse" or "orca") and no avatar shows "<editor>:normal" if that local image exists.

Replacing a PNG or adding a new expression needs no rebuild and no restart: a file is read again
as soon as its size or mtime changes. Any PNG works (grey, RGB, palette, with or without alpha,
1-16 bit, interlaced or not, at most MAX_SIDE px a side). On load it is scaled to fit the
AVATAR_PX square (aspect kept, centred), composited over black (the glasses show transparency as
unlit black), quantized to 16 grey levels and written back as an RGBA PNG whose black pixels are
transparent. So an 80 x 80 avatar is a few KB and both views' copies stay far below the 256 KB
response limit.

Names are checked against NAME (lowercase letters, digits, "_" and "-" only, so no path can be
formed) and must resolve to a regular file inside the avatars folder.
"""
import base64
import re
import struct
import threading
import zlib
from pathlib import Path


NONE = "none"
AVATAR_PX = 80
NAME = re.compile(r"[a-z0-9_-]{1,24}:[a-z0-9_-]{1,24}")
# Aliases group equivalent expressions for the two dashboard editors.
FACES = (
    ("normal", ("normal", "listen", "print")),
    ("happy", ("happy", "joy", "morning")),
    ("thinking", ("thinking", "working", "write")),
    ("alert", ("alert",)),
    ("sleep", ("sleep",)),
    ("troubled", ("angry", "cry", "trash", "uruuru")),
    ("puzzled", ("puzzled", "cute", "navi")),
    ("search", ("search", "chart")),
    ("done", ("done",)),
    ("notice", ("notice",)),
)
EXPRESSIONS = tuple(sorted(name for _, names in FACES for name in names))
# The agents that edit the dashboard, each with its own faces (assets/avatars/<editor>/). A content
# write that names its editor and no avatar shows that editor's DEFAULT_FACE (see editor_face).
EDITORS = ("muse", "orca")
DEFAULT_FACE = "normal"
# The folder read on every call, so tests (or another install) can point it elsewhere.
ROOT = Path(__file__).resolve().parent / "assets" / "avatars"
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_SIDE = 1024
LEVELS = 16
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
# Adam7 passes: (x start, y start, x step, y step).
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


class AvatarError(ValueError):
    pass


# --- PNG decoding (stdlib only) ------------------------------------------------------------

def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter(kind, line, prev, bpp):
    n = len(line)
    if kind == 0:
        return
    if kind == 1:
        for i in range(bpp, n):
            line[i] = (line[i] + line[i - bpp]) & 0xFF
    elif kind == 2:
        for i in range(n):
            line[i] = (line[i] + prev[i]) & 0xFF
    elif kind == 3:
        for i in range(n):
            left = line[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
    elif kind == 4:
        for i in range(n):
            left = line[i - bpp] if i >= bpp else 0
            upper_left = prev[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + _paeth(left, prev[i], upper_left)) & 0xFF
    else:
        raise AvatarError("Bad PNG filter")


def _samples(line, count, depth):
    """count samples of depth bits from one unfiltered scanline, as raw integers."""
    if depth == 8:
        return line[:count]
    if depth == 16:
        return [(line[2 * i] << 8) | line[2 * i + 1] for i in range(count)]
    per_byte, mask = 8 // depth, (1 << depth) - 1
    out = []
    for i in range(count):
        byte = line[i // per_byte]
        shift = 8 - depth * (i % per_byte + 1)
        out.append((byte >> shift) & mask)
    return out


def decode_png(data):
    """(width, height, RGBA bytearray) for a PNG file's bytes; AvatarError for anything unusable."""
    if not isinstance(data, (bytes, bytearray)) or data[:8] != PNG_SIGNATURE:
        raise AvatarError("Not a PNG file")
    pos, header, palette, alpha_key, chunks = 8, None, None, None, []
    while pos + 12 <= len(data):
        length, tag = struct.unpack_from(">I4s", data, pos)
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length or pos + 12 + length > len(data):
            raise AvatarError("Truncated PNG")
        crc, = struct.unpack_from(">I", data, pos + 8 + length)
        if crc != zlib.crc32(tag + body) & 0xFFFFFFFF:
            raise AvatarError("PNG checksum mismatch")
        if tag == b"IHDR":
            header = struct.unpack(">IIBBBBB", body) if length == 13 else None
        elif tag == b"PLTE":
            palette = body
        elif tag == b"tRNS":
            alpha_key = body
        elif tag == b"IDAT":
            chunks.append(body)
        elif tag == b"IEND":
            break
        pos += 12 + length
    if header is None or not chunks:
        raise AvatarError("Incomplete PNG")
    width, height, depth, kind, compression, filtering, interlace = header
    if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE):
        raise AvatarError("PNG too large")
    if kind not in CHANNELS or depth not in DEPTHS[kind] or compression or filtering or interlace not in (0, 1):
        raise AvatarError("Unsupported PNG format")
    if kind == 3 and (not palette or len(palette) % 3):
        raise AvatarError("PNG palette missing")
    channels = CHANNELS[kind]
    bits = channels * depth
    bpp = max(1, bits // 8)
    passes = ADAM7 if interlace else ((0, 0, 1, 1),)
    expected = 0
    for x0, y0, dx, dy in passes:
        pw, ph = (width - x0 + dx - 1) // dx, (height - y0 + dy - 1) // dy
        if pw and ph:
            expected += ph * (1 + (pw * bits + 7) // 8)
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(b"".join(chunks), expected + 1)
    except zlib.error:
        raise AvatarError("Corrupt PNG data")
    if len(raw) < expected:
        raise AvatarError("Truncated PNG data")
    top = (1 << depth) - 1
    scale = 255 / top if depth < 8 else 1
    shift = 8 if depth == 16 else 0
    if kind == 3:
        colors = [tuple(palette[i:i + 3]) for i in range(0, len(palette), 3)]
        alphas = list(alpha_key or b"") + [255] * (len(colors) - len(alpha_key or b""))
    key = None
    if alpha_key and kind == 0 and len(alpha_key) >= 2:
        key = (struct.unpack(">H", alpha_key[:2])[0],)
    elif alpha_key and kind == 2 and len(alpha_key) >= 6:
        key = struct.unpack(">HHH", alpha_key[:6])
    rgba = bytearray(width * height * 4)
    offset = 0
    for x0, y0, dx, dy in passes:
        pw, ph = (width - x0 + dx - 1) // dx, (height - y0 + dy - 1) // dy
        if not pw or not ph:
            continue
        stride = (pw * bits + 7) // 8
        prev = bytearray(stride)
        for row in range(ph):
            kind_byte = raw[offset]
            line = bytearray(raw[offset + 1:offset + 1 + stride])
            offset += 1 + stride
            _unfilter(kind_byte, line, prev, bpp)
            values = _samples(line, pw * channels, depth)
            y = y0 + row * dy
            for i in range(pw):
                px = values[i * channels:(i + 1) * channels]
                if kind == 3:
                    if px[0] >= len(colors):
                        raise AvatarError("PNG palette index out of range")
                    r, g, b = colors[px[0]]
                    a = alphas[px[0]]
                else:
                    transparent = key is not None and tuple(px[:len(key)]) == key
                    if depth < 8:
                        px = [round(v * scale) for v in px]
                    elif shift:
                        px = [v >> shift for v in px]
                    if kind in (0, 4):
                        r = g = b = px[0]
                        a = px[1] if kind == 4 else 255
                    else:
                        r, g, b = px[0], px[1], px[2]
                        a = px[3] if kind == 6 else 255
                    if transparent:
                        a = 0
                at = ((y * width) + x0 + i * dx) * 4
                rgba[at:at + 4] = bytes((r, g, b, a))
            prev = line
    return width, height, rgba


# --- normalization ---------------------------------------------------------------------------

def _light(width, height, rgba):
    """Brightness each pixel has on the glasses (0-255): luma composited over black."""
    out = [0.0] * (width * height)
    for i in range(width * height):
        r, g, b, a = rgba[4 * i:4 * i + 4]
        out[i] = (0.299 * r + 0.587 * g + 0.114 * b) * a / 255
    return out


def _resample(values, width, height, out_w, out_h):
    """Area-average values (row-major width x height) into out_w x out_h."""
    if (width, height) == (out_w, out_h):
        return list(values)
    sx, sy = width / out_w, height / out_h

    def spans(count, step, limit):
        result = []
        for k in range(count):
            start, end = k * step, (k + 1) * step
            cells = []
            for src in range(int(start), min(limit, int(end) + 1)):
                cover = min(end, src + 1) - max(start, src)
                if cover > 1e-9:
                    cells.append((src, cover))
            result.append(cells)
        return result

    cols, rows = spans(out_w, sx, width), spans(out_h, sy, height)
    out = [0.0] * (out_w * out_h)
    for oy, ycells in enumerate(rows):
        for ox, xcells in enumerate(cols):
            total = weight = 0.0
            for y, wy in ycells:
                base = y * width
                for x, wx in xcells:
                    w = wx * wy
                    total += values[base + x] * w
                    weight += w
            out[oy * out_w + ox] = total / weight if weight else 0.0
    return out


def encode_png(width, height, rgba):
    """An 8-bit RGBA PNG of width x height pixels (filter 0, zlib level 9, as canvas_images.Raster.png)."""
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    stride = width * 4
    rows = b"".join(b"\0" + bytes(rgba[i:i + stride]) for i in range(0, len(rgba), stride))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")


def blank_png(width, height=None):
    """A fully transparent RGBA PNG (the glasses show it as unlit black)."""
    height = height or width
    return encode_png(width, height, bytearray(width * height * 4))


def normalize(data, size=AVATAR_PX, height=None):
    """Any PNG's bytes -> the RGBA PNG the glasses get: 16 grey levels, black transparent.

    The picture is fitted into a size x height box (height defaults to size), aspect kept and centred.
    """
    box_w, box_h = size, height or size
    width, height_px, rgba = decode_png(data)
    fit = min(box_w / width, box_h / height_px)
    out_w = max(1, min(box_w, round(width * fit)))
    out_h = max(1, min(box_h, round(height_px * fit)))
    light = _resample(_light(width, height_px, rgba), width, height_px, out_w, out_h)
    left, top = (box_w - out_w) // 2, (box_h - out_h) // 2
    step = 255 // (LEVELS - 1)
    pixels = bytearray(box_w * box_h * 4)
    for y in range(out_h):
        for x in range(out_w):
            level = min(LEVELS - 1, int(light[y * out_w + x] / step + 0.5))
            if level:
                shade = level * step
                at = ((top + y) * box_w + left + x) * 4
                pixels[at:at + 4] = bytes((shade, shade, shade, 255))
    return encode_png(box_w, box_h, pixels)


# --- the avatar folder -------------------------------------------------------------------------

class AvatarLibrary:
    """Avatars under root, normalized once per file version (size + mtime) and cached."""

    def __init__(self, root, size=AVATAR_PX, height=None):
        # size x height box (square by default); the v0.4.0 side image uses 80 x 100.
        self.root, self.size, self.height = Path(root), size, height or size
        self.lock = threading.Lock()
        self.cache = {}
        self.blank = base64.b64encode(blank_png(size, self.height)).decode("ascii")

    def path(self, name):
        """The file of a well-formed, registered name; AvatarError otherwise (never a path outside root)."""
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise AvatarError("Invalid avatar")
        char, expr = name.split(":")
        root = self.root.resolve()
        path = (root / char / (expr + ".png"))
        try:
            real = path.resolve(strict=True)
        except (OSError, RuntimeError):
            raise AvatarError("Unknown avatar")
        if real.parent.parent != root or not real.is_file():
            raise AvatarError("Unknown avatar")
        return real

    def source(self, name):
        """One bounded snapshot of the registered PNG, for layouts with a different target size."""
        try:
            with self.path(name).open("rb") as stream:
                data = stream.read(MAX_FILE_BYTES + 1)
        except OSError as error:
            raise AvatarError("Unreadable avatar") from error
        if len(data) > MAX_FILE_BYTES:
            raise AvatarError("Avatar file too large")
        return data

    def png(self, name):
        """The normalized PNG bytes of a registered avatar (re-read when the file changes)."""
        path = self.path(name)
        try:
            stat = path.stat()
        except OSError:
            raise AvatarError("Unknown avatar")
        if stat.st_size > MAX_FILE_BYTES:
            raise AvatarError("Avatar file too large")
        version = (stat.st_size, stat.st_mtime_ns)
        with self.lock:
            cached = self.cache.get(path)
            if cached and cached[0] == version:
                return cached[1]
            try:
                data = path.read_bytes()
            except OSError:
                raise AvatarError("Unknown avatar")
            image = normalize(data, self.size, self.height)
            self.cache[path] = (version, image)
            return image

    def validate(self, name):
        """name if it can be shown ("none" or a registered, readable PNG); AvatarError otherwise."""
        if name == NONE:
            return name
        self.png(name)
        return name

    def image_value(self, name):
        """Base64 PNG for a binding, or None when name is "none" or cannot be shown now."""
        if not name or name == NONE:
            return None
        try:
            return base64.b64encode(self.png(name)).decode("ascii")
        except AvatarError:
            return None

    def names(self):
        """Every registered avatar name, sorted ("muse:alert", "muse:happy", ...)."""
        found = []
        try:
            chars = sorted(p for p in self.root.iterdir() if p.is_dir())
        except OSError:
            return found
        for folder in chars:
            for file in sorted(folder.glob("*.png")):
                name = f"{folder.name}:{file.stem}"
                try:
                    self.path(name)
                except AvatarError:
                    continue
                found.append(name)
        return found


_LIBRARIES = {}
_GUARD = threading.Lock()


def library():
    """The shared library for the current ROOT."""
    with _GUARD:
        root = Path(ROOT)
        if root not in _LIBRARIES:
            _LIBRARIES[root] = AvatarLibrary(root)
        return _LIBRARIES[root]


def validate_avatar(name):
    """The stored form of an avatar field: "none" or a registered "<char>:<expr>"; ValueError otherwise."""
    return library().validate(name)


def validate_editor(name):
    """name if it is one of EDITORS ("muse" or "orca"); ValueError otherwise."""
    if not isinstance(name, str) or name not in EDITORS:
        raise AvatarError("Invalid editor")
    return name


def editor_face(editor):
    """The avatar a content write by editor shows when it names none: "<editor>:normal".

    ValueError unless editor is one of EDITORS. None when that face cannot be shown now (its file is
    missing or broken): the write then keeps the earlier rule (no avatar) instead of failing.
    A caller that names no editor never gets here and also keeps the earlier rule.
    """
    name = f"{validate_editor(editor)}:{DEFAULT_FACE}"
    try:
        return library().validate(name)
    except AvatarError:
        return None
