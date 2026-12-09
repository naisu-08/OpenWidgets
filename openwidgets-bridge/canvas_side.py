"""The side image of OpenWidgets v0.4.0: an 80 x 100 picture on the right, above the avatar.

Card shows it at x262 y46 (Expanded x486 y46), 80 x 100, so a route map, a column of weather icons
or a large arrow sits beside the body while the body narrows to a left column of 7 lines
(card_side_body 244 px, exp_side_body 468 px). A board's "side_image" is one of:

  "none"                      nothing (the same as leaving it out): an 80 x 100 transparent PNG
  "arrow:right", ...          a built-in drawing: arrow:up|down|left|right|up-left|up-right|train,
                              progress:0..100 or badge:0..9999999 (canvas_images.draw at 80 px,
                              centred in 80 x 100)
  "<group>:<name>"            a registered file: assets/side/<group>/<name>.png, or else
                              assets/avatars/<group>/<name>.png, so "weather:sunny" or "muse:navi"
                              work from either folder. Same name rules, path checks and reload on
                              change (size + mtime) as canvas_avatars.
  "data:image/png;base64,..." an inline PNG (a live route map, a weather strip). It is checked
                              strictly (signature, CRCs, at most MAX_INLINE_PX a side and
                              MAX_INLINE_BYTES), fitted into 80 x 100 (aspect kept, centred), put
                              on black, quantized to 16 grey levels with black transparent, and
                              stored in that small normalized form (typically 1-6 KB), never the
                              original upload.

Every picture the glasses get is an RGBA PNG of exactly SIDE_W x SIDE_H. side_value() never raises:
a file removed later, or a stored value that no longer reads, gives None and the body falls back to
the layout without the side image, so the text never goes blank.
"""
import base64
import binascii
import hashlib
import re
import threading
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

import canvas_avatars
from canvas_avatars import NAME, AvatarError, AvatarLibrary, blank_png, decode_png, encode_png, normalize
from canvas_images import draw

NONE = "none"
SIDE_W, SIDE_H = 80, 100
INLINE = "data:image/png;base64,"
MAX_INLINE_BYTES = 256 * 1024
MAX_INLINE_PX = 1024
# The base64 text of a MAX_INLINE_BYTES PNG, plus the prefix.
MAX_INLINE_CHARS = len(INLINE) + 4 * ((MAX_INLINE_BYTES + 2) // 3)
PRESET = re.compile(r"arrow:(?:up|down|left|right|up-left|up-right|train)|progress:[0-9]{1,3}|badge:[0-9]{1,7}")
# Registered side pictures; read on every call, so tests (or another install) can point it elsewhere.
ROOT = Path(__file__).resolve().parent / "assets" / "side"
BLANK = base64.b64encode(blank_png(SIDE_W, SIDE_H)).decode("ascii")
_CACHE_SIZE = 64


class SideImageError(ValueError):
    pass


# --- built-in drawings -------------------------------------------------------------------------

@lru_cache(maxsize=64)
def preset_png(spec):
    """The 80 px drawing of an icon spec (canvas_images.draw), centred in 80 x 100."""
    if not PRESET.fullmatch(spec) or (spec.startswith("progress:") and int(spec.split(":")[1]) > 100):
        raise SideImageError("Invalid side image")
    square = draw(spec, SIDE_W)
    pixels = bytearray(SIDE_W * SIDE_H * 4)
    top = (SIDE_H - SIDE_W) // 2
    stride = SIDE_W * 4
    pixels[top * stride:(top + SIDE_W) * stride] = square.pixels
    return encode_png(SIDE_W, SIDE_H, pixels)


# --- registered files --------------------------------------------------------------------------

_LIBRARIES = {}
_GUARD = threading.Lock()


def _library(root):
    with _GUARD:
        root = Path(root)
        if root not in _LIBRARIES:
            _LIBRARIES[root] = AvatarLibrary(root, SIDE_W, SIDE_H)
        return _LIBRARIES[root]


def libraries():
    """(assets/side, assets/avatars) as 80 x 100 libraries, in lookup order."""
    return _library(ROOT), _library(canvas_avatars.ROOT)


def registered_png(name):
    """The normalized 80 x 100 PNG of "<group>:<name>": assets/side first, then assets/avatars."""
    side, avatars = libraries()
    try:
        side.path(name)
    except AvatarError:
        return avatars.png(name)
    return side.png(name)


def names():
    """Every registered side picture name (assets/side and assets/avatars), sorted, without duplicates."""
    side, avatars = libraries()
    return sorted(set(side.names()) | set(avatars.names()))


# --- inline PNGs -------------------------------------------------------------------------------

_INLINE = OrderedDict()
_INLINE_LOCK = threading.Lock()


def inline_png(value):
    """The normalized 80 x 100 PNG of a "data:image/png;base64,..." value; SideImageError if unusable."""
    if not isinstance(value, str) or not value.startswith(INLINE) or len(value) > MAX_INLINE_CHARS:
        raise SideImageError("Invalid inline side image")
    key = hashlib.sha256(value.encode("ascii", "replace")).digest()
    with _INLINE_LOCK:
        if key in _INLINE:
            _INLINE.move_to_end(key)
            return _INLINE[key]
    try:
        data = base64.b64decode(value[len(INLINE):], validate=True)
    except (binascii.Error, ValueError):
        raise SideImageError("Invalid inline side image")
    if not data or len(data) > MAX_INLINE_BYTES:
        raise SideImageError("Inline side image too large")
    width, height, _ = decode_png(data)   # signature, every CRC, the size, the pixel data
    if width > MAX_INLINE_PX or height > MAX_INLINE_PX:
        raise SideImageError("Inline side image too large")
    image = normalize(data, SIDE_W, SIDE_H)
    with _INLINE_LOCK:
        _INLINE[key] = image
        while len(_INLINE) > _CACHE_SIZE:
            _INLINE.popitem(last=False)
    return image


def inline_value(png):
    """PNG bytes as the stored "data:image/png;base64,..." form."""
    return INLINE + base64.b64encode(png).decode("ascii")


# --- the field ---------------------------------------------------------------------------------

def side_png(value):
    """PNG bytes for a side_image value, or None for "none"; AvatarError / SideImageError if unusable."""
    if value == NONE:
        return None
    if not isinstance(value, str):
        raise SideImageError("Invalid side image")
    if value.startswith(INLINE):
        return inline_png(value)
    if PRESET.fullmatch(value):
        return preset_png(value)
    if NAME.fullmatch(value):
        return registered_png(value)
    raise SideImageError("Invalid side image")


def validate_side(value):
    """The stored form of a side_image field; ValueError for anything that cannot be shown now.

    "none", a preset and a registered name are stored as given; an inline PNG is stored as its
    normalized 80 x 100 PNG (a few KB), whatever was uploaded.
    """
    png = side_png(value)
    if png is None:
        return NONE
    return inline_value(png) if value.startswith(INLINE) else value


def side_value(value):
    """Base64 PNG for the card_side / exp_side bindings, or None when there is nothing to show."""
    if not value or value == NONE:
        return None
    try:
        png = side_png(value)
    except (AvatarError, SideImageError, ValueError):
        return None
    return base64.b64encode(png).decode("ascii") if png else None


def describe(value):
    """A short label for `openwidgets show`: "none", "arrow:right", "weather:sunny", "inline-png 3.1KB"."""
    if not value or value == NONE:
        return NONE
    if isinstance(value, str) and value.startswith(INLINE):
        size = len(value) - len(INLINE)
        return f"inline-png {size * 3 // 4 / 1024:.1f}KB"
    return str(value)[:60]
