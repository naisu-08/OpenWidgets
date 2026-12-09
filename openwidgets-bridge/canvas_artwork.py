"""One 160 × 200 Expanded painting, carried losslessly in four 80 × 100 PNGs."""
import base64
from functools import lru_cache

from canvas_avatars import NAME, blank_png, decode_png, encode_png
from canvas_side import INLINE, PRESET, libraries, preset_png
from canvas_tiles import crop, decode_input, has_images, place

WIDTH, HEIGHT = 160, 200
KEYS = tuple(f"exp_art_{n}" for n in range(4))
BLANK = base64.b64encode(blank_png(80, 100)).decode("ascii")
CARD_BLANK = base64.b64encode(blank_png(90, 90)).decode("ascii")


def packed(width, height, pixels):
    return base64.b64encode(encode_png(width, height, pixels)).decode("ascii")


def prepare(value):
    """Decode a bounded upload once, fit and dither before storing the entire painting."""
    picture = decode_input(value)
    if picture is None:
        return "none"
    return INLINE + packed(WIDTH, HEIGHT, place(*picture, WIDTH, HEIGHT, dither=True))


@lru_cache(maxsize=32)
def tiles(image):
    width, height, pixels = decode_png(base64.b64decode(image, validate=True))
    if (width, height) != (WIDTH, HEIGHT):
        raise ValueError("Invalid stored expanded image size")
    return tuple(packed(80, 100, crop(pixels, WIDTH, n % 2 * 80, n // 2 * 100, 80, 100)) for n in range(4))


def legacy_canvas(stored):
    # Older tile-mode boards contain a single 200 x 200 canvas in four pieces.
    pixels = bytearray(200 * 200 * 4)
    for n, value in enumerate(stored["images"]):
        if value == "none":
            continue
        w, h, piece = decode_input(value)
        if (w, h) != (100, 100):
            raise ValueError("Invalid stored tile size")
        for row in range(h):
            dst = ((n // 2 * h + row) * 200 + n % 2 * w) * 4
            pixels[dst:dst + w * 4] = piece[row * w * 4:(row + 1) * w * 4]
    return encode_png(200, 200, pixels)


@lru_cache(maxsize=48)
def resize(source, w, h):
    return packed(w, h, place(*decode_png(source), w, h, dither=True))


def side_source(value):
    if not value or value == "none":
        return None
    if value.startswith(INLINE):
        return base64.b64decode(value[len(INLINE):], validate=True)
    if PRESET.fullmatch(value):
        return preset_png(value)
    if NAME.fullmatch(value):
        for library in libraries():
            try:
                return library.source(value)
            except ValueError:
                continue
    return None


def images(board, avatars, mode):
    # Capture each source once. The card and all four crops share these immutable bytes.
    avatar = None
    card = CARD_BLANK
    if board.get("avatar") not in (None, "none"):
        try:
            avatar = avatars.source(board["avatar"])
            card = resize(avatar, 90, 90)
        except ValueError:
            avatar = None
    try:
        if "expanded_image" in board:
            image = board["expanded_image"]
            if image == "none":
                return card, "", (BLANK,) * 4
            return card, "経路図" if mode == "nav" else "図版", tiles(image[len(INLINE):])
        side = board.get("side_image") or ""
        source = side_source(side)
        if source:
            heading = "天気" if side.startswith("weather:") else "道案内" if mode == "nav" or side.startswith("arrow:") else "図版"
        elif has_images(board.get("tiles")):
            source, heading = legacy_canvas(board["tiles"]), "図版"
        elif avatar:
            source, heading = avatar, board["avatar"].split(":")[0].capitalize()
        else:
            return card, "", (BLANK,) * 4
        return card, heading, tiles(resize(source, WIDTH, HEIGHT))
    except (ValueError, TypeError, IndexError, KeyError):
        # A removed or malformed source clears all four bindings in the same response.
        return card, "", (BLANK,) * 4
