"""OpenWidgets v0.5.1: four 100 x 100 image tiles in the middle of the Card ("blackboard" test, OpenWidgets 4).

The v0.5.1 Card (orca-canvas-widget `scripts/build-slots.mjs --tiles-slot N`) has 8 containers, its
containerID and zOrderIndex both 1..8 without gaps:

  card_tile_0  x76  y44   100 x 100  id/zOrder 1      card_tile_1  x176 y44   100 x 100  id/zOrder 2
  card_tile_2  x76  y144  100 x 100  id/zOrder 3      card_tile_3  x176 y144  100 x 100  id/zOrder 4
  card_header  x10  y8    252 x 28   5                card_meta    x270 y8    72 x 28    6
  card_full    x10  y46   332 x 196  7                card_footer  x10  y252  332 x 28   8

so the four tiles make one 200 x 200 picture in the middle (origin 76,44), each tile shown 1:1.

Why 100 x 100: v0.5.0 used four 176 x 144 tiles covering the whole Card. `evenhub pack` and the Even
Hub server accepted them (the plugin limit is 288 x 144), but the iOS Even app holds widget images to
the documented widget limit (20-100 px a side) and dropped the whole widget declaration: OpenWidgets 4
vanished from the phone's widget list (2026-12-08). 100 x 100 is the largest widget image.

Mode "tiles" shows the owner's four pictures, [top left, top right, bottom left, bottom right]: each is
fitted into 100 x 100 (aspect kept, scaled up or down) and pushed into the corner that touches the
centre, so equally sized tiles join without a seam; 100 x 100 tiles are shown 1:1. "image" (instead
of "tiles") is one picture fitted into 200 x 200 (aspect kept, centred) and cut into the four tiles, so
a 200 x 200 picture is shown 1:1 and 352 x 288 becomes 200 x 164.

"layout" is "2x2-center" (the default and the only geometry). "2x2-full" (v0.5.0's 176 x 144 tiles
over the whole Card) is still accepted so older callers keep working, but it is drawn as 2x2-center
(the phone cannot show more); the update answer says so: layout "2x2-center", requested_layout
"2x2-full". Tiles stored by v0.5.0 are converted once on load (upgrade).

Every input is a PNG as "data:image/png;base64,..." or bare base64; "", "none" and null are an empty
(transparent) tile. Each is checked strictly (signature, every CRC, at most MAX_PX a side and MAX_BYTES)
and stored only in normalized form: grey levels of the light on the glasses quantized to 16, black
transparent, a 100 x 100 RGBA PNG. The four stored PNGs may take TILES_BUDGET bytes together, so the
widget response with every picture and text stays far below Even Hub's 256 KB.
"""
import base64
import binascii
import re

from canvas_avatars import LEVELS, _light, _resample, blank_png, decode_png, encode_png

NONE = "none"
KEYS = ("card_tile_0", "card_tile_1", "card_tile_2", "card_tile_3")
CARD_W, CARD_H = 352, 288
# The v0.5.1 tile containers: 2 x 2 of 100 x 100 in the middle 200 x 200 (origin 76,44).
TILE_W, TILE_H = 100, 100
ORIGIN = (76, 44)
CONTAINERS = tuple((ORIGIN[0] + (n % 2) * TILE_W, ORIGIN[1] + (n // 2) * TILE_H) for n in range(4))
LAYOUT = "2x2-center"
DEFAULT_LAYOUT = LAYOUT
# Accepted "layout" values -> the layout drawn. "2x2-full" (v0.5.0) is kept as an input only.
LAYOUTS = {"2x2-center": LAYOUT, "2x2-full": LAYOUT}
# v0.5.0 stored 2x2-full tiles of 176 x 144 covering the 352 x 288 Card (converted by upgrade()).
OLD_FULL = (176, 144)
INLINE = "data:image/png;base64,"
MAX_BYTES = 256 * 1024
MAX_PX = 1024
MAX_CHARS = 4 * ((MAX_BYTES + 2) // 3)
# The four normalized tiles together (base64 adds a third): 96 KB -> at most 128 KB in the response.
# Four 100 x 100 tiles of pure 16-level noise take about 31 KB, so this is a hard but distant bound.
TILES_BUDGET = 96 * 1024
BLANK = base64.b64encode(blank_png(TILE_W, TILE_H)).decode("ascii")
# A tile the Card does not use: no picture at all (see card_tiles).
CLEARED = ""
_SPACE = re.compile(r"\s+")


class TileError(ValueError):
    pass


# --- reading and normalizing -------------------------------------------------------------------

def decode_input(value):
    """(width, height, RGBA) of one tile input, or None for "", "none" and null; TileError if unusable."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise TileError("A tile is a PNG as base64 text")
    text = value.strip()
    if text in ("", NONE):
        return None
    if text.startswith(INLINE):
        text = text[len(INLINE):]
    # Some tools wrap base64 at 76 columns.
    text = _SPACE.sub("", text)
    if len(text) > MAX_CHARS:
        raise TileError("Tile PNG too large")
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise TileError("Tile is not base64")
    if not data or len(data) > MAX_BYTES:
        raise TileError("Tile PNG too large")
    width, height, rgba = decode_png(data)   # signature, every CRC, at most 1024 px, the pixel data
    if width > MAX_PX or height > MAX_PX:
        raise TileError("Tile PNG too large")
    return width, height, rgba


# Ordered thresholds in screen coordinates. 16-level inputs retain their exact levels.
_BAYER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))


def place(width, height, rgba, box_w, box_h, ax=0.5, ay=0.5, *, dither=False):
    """Fit a picture into box_w x box_h (aspect kept, up or down), at anchor (ax, ay) in 0..1 (0.5 =
    centred, 1 = right / bottom), as RGBA bytes: 16 grey levels of its light on black, black transparent."""
    fit = min(box_w / width, box_h / height)
    out_w = max(1, min(box_w, round(width * fit)))
    out_h = max(1, min(box_h, round(height * fit)))
    light = _resample(_light(width, height, rgba), width, height, out_w, out_h)
    left, top = round((box_w - out_w) * ax), round((box_h - out_h) * ay)
    step = 255 // (LEVELS - 1)
    pixels = bytearray(box_w * box_h * 4)
    for y in range(out_h):
        base = (top + y) * box_w + left
        for x in range(out_w):
            threshold = (_BAYER[(top + y) % 4][(left + x) % 4] + 0.5) / 16 if dither else 0.5
            level = min(LEVELS - 1, int(light[y * out_w + x] / step + threshold))
            if level:
                shade = level * step
                at = (base + x) * 4
                pixels[at:at + 4] = bytes((shade, shade, shade, 255))
    return pixels


def _encode(width, height, pixels):
    """Stored form of one tile: base64 PNG, or "none" when every pixel is transparent."""
    if not any(pixels[3::4]):
        return NONE
    return base64.b64encode(encode_png(width, height, pixels)).decode("ascii")


def crop(pixels, width, x, y, w, h):
    stride, out = width * 4, bytearray(w * h * 4)
    for row in range(h):
        start = (y + row) * stride + x * 4
        out[row * w * 4:(row + 1) * w * 4] = pixels[start:start + w * 4]
    return out


def _split(width, height, rgba):
    """One picture fitted into the 200 x 200 area (aspect kept, centred), cut into the four stored tiles."""
    area_w, area_h = 2 * TILE_W, 2 * TILE_H
    whole = place(width, height, rgba, area_w, area_h)
    return [_encode(TILE_W, TILE_H, crop(whole, area_w, (n % 2) * TILE_W, (n // 2) * TILE_H, TILE_W, TILE_H))
            for n in range(4)]


def prepare(tiles=None, image=None, layout=None):
    """The stored form {"layout": "2x2-center", "images": [4 x base64 PNG or "none"]} of a tiles / image
    write, plus "requested_layout" when the caller asked for "2x2-full" (never stored, see stored()).

    Raises TileError (a ValueError) for anything that cannot be shown: a wrong count, a broken PNG,
    one over MAX_BYTES / MAX_PX, both tiles and image, an unknown layout, or tiles that together pass
    TILES_BUDGET.
    """
    if (tiles is None) == (image is None):
        raise TileError("Give tiles or image")
    requested = DEFAULT_LAYOUT if layout is None else layout
    if not isinstance(requested, str) or requested not in LAYOUTS:
        raise TileError("Invalid tile layout")
    images = []
    if tiles is not None:
        if not isinstance(tiles, list) or len(tiles) != 4:
            raise TileError("tiles is a list of 4 PNGs")
        for n, value in enumerate(tiles):
            picture = decode_input(value)
            if picture is None:
                images.append(NONE)
                continue
            # Towards the centre: tile 0 to its bottom right, 1 bottom left, 2 top right, 3 top left.
            ax, ay = (1 - n % 2), (1 - n // 2)
            images.append(_encode(TILE_W, TILE_H, place(*picture, TILE_W, TILE_H, ax, ay)))
    else:
        picture = decode_input(image)
        images = [NONE] * 4 if picture is None else _split(*picture)
    if stored_bytes({"images": images}) > TILES_BUDGET:
        raise TileError("Tiles too detailed: the four normalized PNGs exceed the response budget")
    result = {"layout": LAYOUTS[requested], "images": images}
    if requested != result["layout"]:
        result["requested_layout"] = requested
    return result


def stored(prepared):
    """What the store keeps of prepare()'s result: layout and images only."""
    return {"layout": prepared["layout"], "images": list(prepared["images"])}


def upgrade(value):
    """Tiles stored by an earlier bridge in the v0.5.1 form, or None to drop them; value itself when current.

    v0.5.0 "2x2-full" kept four 176 x 144 tiles that covered the 352 x 288 Card: they are put back together
    and fitted into 200 x 200 exactly as an "image" of that Card would be. v0.5.0 "2x2-center" kept the
    four 100 x 100 tiles that are now the containers themselves.
    """
    if not isinstance(value, dict):
        return None
    images = value.get("images")
    if not isinstance(images, list) or len(images) != 4 or not all(isinstance(item, str) for item in images):
        return None
    try:
        sizes = [None if item == NONE else decode_png(base64.b64decode(item, validate=True))[:2] for item in images]
    except (binascii.Error, ValueError):
        return None
    if value.get("layout") == LAYOUT and all(size in (None, (TILE_W, TILE_H)) for size in sizes):
        return value
    if value.get("layout") == "2x2-full" and all(size in (None, OLD_FULL) for size in sizes):
        tile_w, tile_h = OLD_FULL
        card = bytearray(2 * tile_w * 2 * tile_h * 4)
        stride = 2 * tile_w * 4
        for n, item in enumerate(images):
            if item == NONE:
                continue
            _, _, rgba = decode_png(base64.b64decode(item))
            x0, y0 = (n % 2) * tile_w, (n // 2) * tile_h
            for row in range(tile_h):
                at = (y0 + row) * stride + x0 * 4
                card[at:at + tile_w * 4] = rgba[row * tile_w * 4:(row + 1) * tile_w * 4]
        converted = {"layout": LAYOUT, "images": _split(2 * tile_w, 2 * tile_h, card)}
        return converted if has_images(converted) else None
    return None


def stored_bytes(value):
    """PNG bytes of the stored tiles together."""
    return sum(len(item) * 3 // 4 for item in value["images"] if item != NONE)


def has_images(value):
    return isinstance(value, dict) and any(item != NONE for item in value.get("images") or ())


def describe(value):
    """`openwidgets show` label: "2x2-center 4枚 計10.7KB", or "none"."""
    if not has_images(value):
        return NONE
    count = sum(item != NONE for item in value["images"])
    return f"{value['layout']} {count}枚 計{stored_bytes(value) / 1024:.1f}KB"


def summary(prepared):
    """What an update answers about a tiles write: what is actually drawn (and what was asked for)."""
    row = {"layout": prepared["layout"], "tile_px": f"{TILE_W}x{TILE_H}",
           "area": f"{2 * TILE_W}x{2 * TILE_H}@{ORIGIN[0]},{ORIGIN[1]}",
           "tiles": sum(item != NONE for item in prepared["images"]), "stored_bytes": stored_bytes(prepared)}
    if prepared.get("requested_layout"):
        row["requested_layout"] = prepared["requested_layout"]
    return row


# --- the four card_tile_* containers -----------------------------------------------------------

def card_tiles(value=None):
    """card_tile_0..3: the stored tiles 1:1 (each 100 x 100), a transparent 100 x 100 PNG where one is none.

    Without stored pictures (every mode but "tiles", or "tiles" with none) each is CLEARED (""), the
    documented way to clear a live image. On the glasses this does NOT uncover the text: an image container
    blacks out every text container it overlaps whatever its zOrderIndex, whether it gets a transparent PNG
    or "".
    Text must never share pixels with an image container.
    """
    if not has_images(value):
        return (CLEARED,) * 4
    return tuple(BLANK if item == NONE else item for item in value["images"])
