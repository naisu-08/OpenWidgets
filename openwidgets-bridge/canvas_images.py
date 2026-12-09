"""Small monochrome HUD pictograms encoded as standard RGBA PNGs.

The dashboard card shows one 24 x 24 icon at the left end of the header row, the size of
Even's own weather, notification and step widgets. Those icons are drawn pixel by pixel
below: straight strokes are 2 px, diagonals are 3 px runs that step by one pixel, so no line
thins to a single pixel or breaks into uneven dots when the glasses quantize to 16 greys.
Counts are never squeezed into 24 px; the header text carries them.

The 80 and 100 px outline drawings (a 0-100 coordinate space, 4-6 px strokes) stay available
for callers that still ask for those sizes. "none" yields a fully transparent PNG at any size.
"""
import base64
import math
import re
import struct
import zlib
from functools import lru_cache


DIRECTIONS = ("up", "down", "left", "right", "up-left", "up-right", "train")
SIZES = (24, 80, 100)
CARD_SIZE = 24
STROKE = 7          # 5.6 px at 80 px
THIN = 6            # 4.8 px at 80 px
FINE = 5            # 4.0 px at 80 px
APP_ICON_COLOR = 244
SHADES = {"#": 255, "+": 170}
# Mode pictograms the renderer picks itself; they are not accepted as user icon values.
INTERNAL = ("tasks", "tasks:alert")

# Digits as polylines on a 10 x 16 grid, drawn with round-capped strokes.
GLYPHS = {
    "0": [[(1, 0), (9, 0), (10, 1.5), (10, 14.5), (9, 16), (1, 16), (0, 14.5), (0, 1.5), (1, 0)]],
    "1": [[(2, 3.5), (6, 0), (6, 16)]],
    "2": [[(0, 3), (2, 0), (8, 0), (10, 2.5), (10, 6), (0, 16), (10, 16)]],
    "3": [[(0, 0), (10, 0), (4, 7), (7.5, 7), (10, 9.5), (10, 13.5), (8, 16), (0, 16)]],
    "4": [[(7.5, 16), (7.5, 0), (0, 11), (10, 11)]],
    "5": [[(10, 0), (1, 0), (0, 7), (7, 6.5), (10, 9), (10, 13.5), (8, 16), (0, 16)]],
    "6": [[(9, 0), (3, 0), (0, 4), (0, 14), (2, 16), (8, 16), (10, 14), (10, 9.5), (8, 7.5), (0, 7.5)]],
    "7": [[(0, 0), (10, 0), (3, 16)]],
    "8": [[(2, 0), (8, 0), (10, 2), (10, 5), (8, 7), (2, 7), (0, 5), (0, 2), (2, 0)],
          [(2, 7), (8, 7), (10, 9), (10, 14), (8, 16), (2, 16), (0, 14), (0, 9), (2, 7)]],
    "9": [[(10, 8.5), (2, 8.5), (0, 6.5), (0, 2), (2, 0), (8, 0), (10, 2), (10, 12), (7, 16), (1, 16)]],
    "+": [[(5, 3), (5, 13)], [(0, 8), (10, 8)]],
}

# 12 x 12 orca fin over waves (the "orca" header pictogram, drawn 2 x 2 per cell).
ORCA_FIN = (
    "............",
    "......#.....",
    ".....##.....",
    ".....##.....",
    "....###.....",
    "....####....",
    "...#####....",
    "..#######...",
    "............",
    ".##..##..##.",
    "#..##..##..#",
    "............",
)
# 12 x 12 OpenWidgets Home portal icon: a house in the same rounded frame as the numbered icons
# of OpenWidgets 1-4 (openwidgets-widget/scripts/build-slots.mjs). Each cell is a 2 x 2 block.
APP_ICON = (
    ".##########.",
    "#..........#",
    "#....##....#",
    "#...####...#",
    "#..######..#",
    "#.########.#",
    "#..##..##..#",
    "#..##..##..#",
    "#..##..##..#",
    "#..##..##..#",
    "#..........#",
    ".##########.",
)

# 24 x 24 header pictograms. "#" is full white, "+" a dimmer grey for filled areas.
BRIEF = (
    "........................",
    "........................",
    "........................",
    "....################....",
    "...##################...",
    "...##..............##...",
    "...##..............##...",
    "...##..##########..##...",
    "...##..##########..##...",
    "...##..............##...",
    "...##..............##...",
    "...##..##########..##...",
    "...##..##########..##...",
    "...##..............##...",
    "...##..............##...",
    "...##..######......##...",
    "...##..######......##...",
    "...##..............##...",
    "...##..............##...",
    "...##################...",
    "....################....",
    "........................",
    "........................",
    "........................",
)
NEWS = (
    "........................",
    "........................",
    "........................",
    "....################....",
    "...##################...",
    "...##..............##...",
    "...##..............##...",
    "...##..##########..##...",
    "...##..##########..##...",
    "...##..............##...",
    "...##..............##...",
    "...##..++++..####..##...",
    "...##..++++..####..##...",
    "...##..++++........##...",
    "...##..++++........##...",
    "...##..++++..####..##...",
    "...##..++++..####..##...",
    "...##..............##...",
    "...##..............##...",
    "...##################...",
    "....################....",
    "........................",
    "........................",
    "........................",
)
TASKS = (
    "........................",
    "........................",
    "........................",
    "....################....",
    "...##################...",
    "...##..............##...",
    "...##..............##...",
    "...##..............##...",
    "...##..............##...",
    "...##..........##..##...",
    "...##.........###..##...",
    "...##..##....###...##...",
    "...##..###..###....##...",
    "...##...######.....##...",
    "...##....####......##...",
    "...##.....##.......##...",
    "...##..............##...",
    "...##..............##...",
    "...##..............##...",
    "...##################...",
    "....################....",
    "........................",
    "........................",
    "........................",
)
ARROW_UP = (
    "........................",
    "........................",
    "........................",
    "...........##...........",
    "..........####..........",
    ".........######.........",
    "........########........",
    ".......###.##.###.......",
    "......###..##..###......",
    ".....###...##...###.....",
    "....###....##....###....",
    "....##.....##.....##....",
    "...........##...........",
    "...........##...........",
    "...........##...........",
    "...........##...........",
    "...........##...........",
    "...........##...........",
    "...........##...........",
    "...........##...........",
    "...........##...........",
    "........................",
    "........................",
    "........................",
)
ARROW_UP_RIGHT = (
    "........................",
    "........................",
    "........................",
    "..........###########...",
    "..........###########...",
    ".................####...",
    "................#####...",
    "...............###.##...",
    "..............###..##...",
    ".............###...##...",
    "............###....##...",
    "...........###.....##...",
    "..........###......##...",
    ".........###.......##...",
    "........###.............",
    ".......###..............",
    "......###...............",
    ".....###................",
    "....###.................",
    "....##..................",
    "........................",
    "........................",
    "........................",
    "........................",
)
TRAIN = (
    "........................",
    "........................",
    "......############......",
    ".....##############.....",
    ".....##..........##.....",
    ".....##.++++++++.##.....",
    ".....##.++++++++.##.....",
    ".....##.++++++++.##.....",
    ".....##.++++++++.##.....",
    ".....##..........##.....",
    ".....##..........##.....",
    ".....##.##....##.##.....",
    ".....##.##....##.##.....",
    ".....##..........##.....",
    ".....##..........##.....",
    ".....##############.....",
    "......############......",
    "......###......###......",
    ".....###........###.....",
    "....###..........###....",
    "....##............##....",
    "........................",
    "........................",
    "........................",
)
BUBBLE = (
    "........................",
    "........................",
    "........................",
    "........................",
    "....################....",
    "...##################...",
    "...##..............##...",
    "...##..............##...",
    "...##..............##...",
    "...##..##..##..##..##...",
    "...##..##..##..##..##...",
    "...##..............##...",
    "...##..............##...",
    "...##..............##...",
    "...##################...",
    "....################....",
    "......####..............",
    "......###...............",
    "......##................",
    "........................",
    "........................",
    "........................",
    "........................",
    "........................",
)


def _rotate(rows):
    """Quarter turn clockwise."""
    return tuple("".join(rows[23 - x][y] for x in range(24)) for y in range(24))


def _mirror(rows):
    return tuple(row[::-1] for row in rows)


def _flip(rows):
    return tuple(reversed(rows))


ARROWS = {
    "up": ARROW_UP,
    "right": _rotate(ARROW_UP),
    "down": _flip(ARROW_UP),
    "left": _mirror(_rotate(ARROW_UP)),
    "up-right": ARROW_UP_RIGHT,
    "up-left": _mirror(ARROW_UP_RIGHT),
    "train": TRAIN,
}
ORCA = tuple("".join(cell * 2 for cell in row) for row in ORCA_FIN for _ in range(2))


def _progress_bar(value):
    """A 20 x 10 px outlined bar; the 14 px fill grows in 2 px steps so it never shows a hairline."""
    fill = 2 * round(7 * value / 100)
    rows = ["." * 24] * 24
    rows[7] = rows[16] = "..." + "#" * 18 + "..."
    rows[8] = rows[15] = ".." + "#" * 20 + ".."
    for y in range(9, 15):
        inner = "#" * fill + "." * (14 - fill) if 10 <= y <= 13 else "." * 14
        rows[y] = "..##." + inner + ".##.."
    return tuple(rows)


def _segment_distance(px, py, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx*dx + dy*dy
    t = 0 if not length else max(0, min(1, ((px - a[0]) * dx + (py - a[1]) * dy) / length))
    return math.hypot(px - a[0] - t*dx, py - a[1] - t*dy)


def _rounded_box(px, py, x1, y1, x2, y2, radius):
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    qx = abs(px - cx) - ((x2 - x1) / 2 - radius)
    qy = abs(py - cy) - ((y2 - y1) / 2 - radius)
    return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - radius


class Raster:
    def __init__(self, size):
        self.size = size
        self.pixels = bytearray(size * size * 4)

    def set(self, x, y, shade):
        offset = (y * self.size + x) * 4
        self.pixels[offset:offset + 4] = bytes((shade, shade, shade, 255 if shade else 0))

    def bitmap(self, rows):
        for y, row in enumerate(rows):
            for x, cell in enumerate(row):
                if cell in SHADES:
                    self.set(x, y, SHADES[cell])

    def notification_dot(self):
        """A 6 px dot on the top-right corner of a 24 px pictogram, kept 2 px clear of the strokes."""
        for y in range(self.size):
            for x in range(self.size):
                distance = math.hypot(x + .5 - 20, y + .5 - 4)
                if distance <= 5:
                    self.set(x, y, 255 if distance <= 3 else 0)

    def paint(self, predicate, shade=255):
        color = bytes((shade, shade, shade, 255 if shade else 0))
        for y in range(self.size):
            for x in range(self.size):
                if predicate((x + .5) * 100 / self.size, (y + .5) * 100 / self.size):
                    offset = (y * self.size + x) * 4
                    self.pixels[offset:offset + 4] = color

    def rect(self, x1, y1, x2, y2, shade=255):
        self.paint(lambda x, y: x1 <= x < x2 and y1 <= y < y2, shade)

    def line(self, a, b, width=STROKE, shade=255):
        self.strokes([[a, b]], width, shade)

    def strokes(self, polylines, width=STROKE, shade=255):
        segments = [(p[i], p[i+1]) for p in polylines for i in range(len(p) - 1)]
        half = width / 2
        self.paint(lambda x, y: any(_segment_distance(x, y, a, b) <= half for a, b in segments), shade)

    def outline_box(self, x1, y1, x2, y2, radius, width=STROKE, shade=255):
        half = width / 2
        self.paint(lambda x, y: abs(_rounded_box(x, y, x1, y1, x2, y2, radius)) <= half, shade)

    def dot(self, cx, cy, radius, shade=255):
        self.paint(lambda x, y: (x - cx)**2 + (y - cy)**2 <= radius**2, shade)

    def number(self, value, center_y=50, cap=99):
        label = str(value) if value <= cap else str(cap) + "+"
        scale = 2.0 if len(label) < 3 else 1.6
        gap = 7 if len(label) < 3 else 5
        width = len(label) * 10 * scale + (len(label) - 1) * gap
        left, top = 50 - width / 2, center_y - 8 * scale
        lines = []
        for col, char in enumerate(label):
            x0 = left + col * (10 * scale + gap)
            lines += [[(x0 + x * scale, top + y * scale) for x, y in path] for path in GLYPHS[char]]
        self.strokes(lines, THIN)

    def lit_ratio(self):
        lit = sum(1 for i in range(3, len(self.pixels), 4) if self.pixels[i] and self.pixels[i-1])
        return lit / (self.size * self.size)

    def png(self):
        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
        rows = b"".join(b"\0" + self.pixels[i:i+self.size*4]
                        for i in range(0, len(self.pixels), self.size*4))
        header = struct.pack(">IIBBBBB", self.size, self.size, 8, 6, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")


def validate_icon(spec):
    if not isinstance(spec, str):
        raise ValueError("Invalid icon")
    if spec in ("brief", "orca", "none") or spec in {"arrow:" + d for d in DIRECTIONS}:
        return
    if re.fullmatch(r"news:[\w-]{1,24}|badge:[0-9]{1,7}", spec):
        return
    if re.fullmatch(r"progress:[0-9]{1,3}", spec) and int(spec.split(":")[1]) <= 100:
        return
    raise ValueError("Invalid icon")


def _pictogram(spec):
    """The 24 px header icon. A badge is a speech bubble; any count above zero adds a dot."""
    kind, _, arg = spec.partition(":")
    r = Raster(24)
    if kind == "none":
        return r
    rows = {"orca": ORCA, "brief": BRIEF, "news": NEWS, "tasks": TASKS, "badge": BUBBLE}.get(kind)
    if kind == "arrow":
        rows = ARROWS[arg]
    elif kind == "progress":
        rows = _progress_bar(int(arg))
    r.bitmap(rows)
    if spec == "tasks:alert" or (kind == "badge" and int(arg) > 0):
        r.notification_dot()
    return r


def draw(spec, size=CARD_SIZE):
    if spec not in INTERNAL:
        validate_icon(spec)
    if size not in SIZES:
        raise ValueError("Unsupported PNG size")
    if size == 24:
        return _pictogram(spec)
    r = Raster(size)
    kind, _, arg = spec.partition(":")
    if kind == "none":
        return r
    if kind == "arrow" and arg != "train":
        angle = math.radians({"up": 0, "right": 90, "down": 180, "left": -90,
                              "up-left": -45, "up-right": 45}[arg])
        def point(x, y):
            return (50 + x*math.cos(angle) - y*math.sin(angle),
                    50 + x*math.sin(angle) + y*math.cos(angle))
        # Hollow block arrow: head and shaft as one closed outline.
        shape = [(0, -38), (30, -6), (11, -6), (11, 38), (-11, 38), (-11, -6), (-30, -6), (0, -38)]
        r.strokes([[point(x, y) for x, y in shape]])
    elif kind == "arrow":
        # Front view of a train: body, windscreen, headlights and two rails.
        r.outline_box(25, 8, 75, 68, 11, THIN)
        r.outline_box(35, 18, 65, 36, 4, THIN)
        for x in (37, 63):
            r.dot(x, 54, 3.6)
        r.strokes([[(35, 68), (25, 90)], [(65, 68), (75, 90)]], THIN)
    elif kind == "progress":
        value = int(arg)
        def ring(x, y):
            return 37**2 <= (x-50)**2 + (y-50)**2 <= 43**2
        r.paint(ring, 85)
        r.paint(lambda x, y: ring(x, y) and math.atan2(x-50, 50-y) % (2*math.pi) < 2*math.pi*value/100)
        r.number(value, 50, 100)
    elif kind == "badge":
        # Speech bubble whose bottom edge opens into the tail; >99 reads "99+".
        r.outline_box(8, 10, 92, 68, 13, FINE)
        r.rect(24, 64, 40, 72, 0)
        r.strokes([[(24, 68), (20, 90), (40, 68)]], FINE)
        r.number(int(arg), 39)
    elif kind == "tasks":
        # Checkbox with a tick; the alert variant adds a dot on the top-right corner.
        r.outline_box(12, 12, 88, 88, 8, FINE)
        r.strokes([[(30, 52), (44, 66), (70, 36)]], STROKE)
        if arg == "alert":
            r.dot(84, 16, 18, 0)
            r.dot(84, 16, 12)
    elif kind in ("news", "brief"):
        r.outline_box(12, 16, 88, 84, 6, FINE)
        r.strokes([[(24, 32), (76, 32)]], STROKE)
        if kind == "news":
            r.outline_box(24, 45, 46, 70, 2, THIN, 170)
            r.strokes([[(56, 48), (76, 48)], [(56, 58), (76, 58)], [(56, 68), (70, 68)]], THIN)
        else:
            r.strokes([[(24, 50), (76, 50)], [(24, 66), (62, 66)]], THIN)
    else:
        # A dorsal fin above two breaking waves.
        r.strokes([[(16, 66), (27, 50), (40, 34), (53, 21), (68, 11), (61, 27), (60, 42), (65, 56), (76, 66), (16, 66)]], THIN)
        r.strokes([[(8, 82), (20, 76), (32, 82), (44, 88), (56, 82), (68, 76), (80, 82), (92, 88)]], THIN)
    return r


@lru_cache(maxsize=128)
def png(spec, size=CARD_SIZE):
    return draw(spec, size).png()


def image_value(spec, size=CARD_SIZE):
    """Base64 PNG for a binding. "none" is a valid, fully transparent image, never ""."""
    return base64.b64encode(png(spec, size)).decode("ascii")


def app_icon_png():
    """24 x 24 portal icon: opaque #F4F4F4 only, every lit pixel in an aligned 2 x 2 block."""
    r = Raster(24)
    color = bytes((APP_ICON_COLOR,) * 3 + (255,))
    for row, cells in enumerate(APP_ICON):
        for col, cell in enumerate(cells):
            if cell == "#":
                for y in (2*row, 2*row + 1):
                    for x in (2*col, 2*col + 1):
                        offset = (y * 24 + x) * 4
                        r.pixels[offset:offset + 4] = color
    return r.png()
