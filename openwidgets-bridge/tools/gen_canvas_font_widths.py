#!/usr/bin/env python3
"""Regenerate canvas_font_widths.py from @evenrealities/pretext (the G2 firmware font metrics).

    npm pack @evenrealities/pretext@0.1.4 && tar xzf evenrealities-pretext-0.1.4.tgz
    python3 -I tools/gen_canvas_font_widths.py package/dist/font_measure.js > canvas_font_widths.py
    python3 -I tools/gen_canvas_font_widths.py --reference package/dist/font_measure.js \
        > tools/pretext-0.1.4-reference.json

--reference writes the firmware widths of a fixed sample (ASCII, Japanese, symbols, every emoji
glyph, marks and every glyph the pre-pretext estimate undercounted) and every +1 px kerning pair;
test_canvas checks char_px() and text_px() against it. With PRETEXT_JS=<font_measure.js> set,
test_canvas also checks every glyph of the package itself.

The package is read as data only (its JSON font table); nothing from it is executed. The bridge
never needs the package at run time: the generated module holds everything char_px() uses.
"""
import json
import sys
import unicodedata

DEFAULT_PX = 20
PLACEHOLDER_PX = 4   # the firmware's advance for a printable code point that has no glyph
MARKS = ("Mn", "Me", "Cf")


class Pretext:
    """A port of @evenrealities/pretext's getAdvW / getKernAdj / getAdvWPx (LVGL font metrics)."""

    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            src = f.read()
        start = src.index("{", src.index("const fontData"))
        end = src.index("\nconst fonts = fontData.fonts;")
        self.data = json.loads(src[start:end].rstrip().rstrip(";"))
        self.fonts = self.data["fonts"]
        for font in self.fonts:
            if "glyphs" in font:
                font["_glyphs"] = {int(k): v for k, v in font["glyphs"].items()}
            if font["name"] == "cn" and font.get("ranges"):
                # The cn font covers its ranges at default_adv_w, apart from its exceptions.
                exceptions = {int(k): v for k, v in (font.get("exceptions") or {}).items()}
                font["_glyphs"] = {cp: exceptions.get(cp, font.get("default_adv_w") or 0)
                                   for a, b in font["ranges"] for cp in range(a, b + 1)}
            if font.get("kern"):
                kern = font["kern"]
                kern["_left"] = {int(k): v for k, v in kern["cp_to_left"].items()}
                kern["_right"] = {int(k): v for k, v in kern["cp_to_right"].items()}

    def raw(self, cp):
        for font in self.fonts:
            if "_glyphs" in font and cp in font["_glyphs"]:
                return font["_glyphs"][cp]
        return 0

    def present(self):
        found = set()
        for font in self.fonts:
            found |= set(font.get("_glyphs", ()))
        return found

    def kern(self, cp, nxt):
        for font in self.fonts:
            kern = font.get("kern")
            if not kern:
                continue
            left, right = kern["_left"].get(cp), kern["_right"].get(nxt)
            if left is not None and right is not None:
                return kern["values"][(left - 1) * kern["right_cnt"] + (right - 1)]
            if "_glyphs" in font and cp in font["_glyphs"]:
                break
        return 0

    def adv(self, cp, nxt=0):
        raw = self.raw(cp)
        if raw == 0 and cp >= 32:
            return PLACEHOLDER_PX
        return (raw + (self.kern(cp, nxt) if nxt > 0 else 0) + 8) >> 4

    def width(self, text):
        cps = [ord(ch) for ch in text]
        return sum(self.adv(cp, cps[i + 1] if i + 1 < len(cps) else 0) for i, cp in enumerate(cps))

    def wrap(self, text, max_width):
        """measureTextWrap(): the firmware's own line widths for text in a max_width px container."""
        cps = [ord(ch) for ch in text]
        widths, line, last_break, break_width, i = [], 0, -1, 0, 0
        while i < len(cps):
            cp = cps[i]
            if cp == 10:
                widths.append(line)
                line, last_break, i = 0, -1, i + 1
                continue
            if line == 0 and cp == 32:
                i += 1
                continue
            adv = self.adv(cp, cps[i + 1] if i + 1 < len(cps) else 0)
            if line + adv > max_width:
                if cp == 32:
                    widths.append(line)
                    line, last_break, i = 0, -1, i + 1
                elif last_break != -1:
                    widths.append(break_width)
                    line, i, last_break = 0, last_break + 1, -1
                else:
                    widths.append(line)
                    line, last_break, i = adv, -1, i + 1
            else:
                line += adv
                if cp in (32, 45) or 0x2E80 <= cp <= 0x9FFF or 0xF900 <= cp <= 0xFAFF or 0xAC00 <= cp <= 0xD7AF:
                    last_break, break_width = i, line - adv if cp == 32 else line
                i += 1
        widths.append(line)
        return widths


def build(pretext):
    present = pretext.present()
    widths = {}
    for cp in range(0, 0x110000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        if cp in present or cp < 32:
            px = pretext.adv(cp)
        elif unicodedata.category(chr(cp)) in MARKS:
            px = PLACEHOLDER_PX   # combining / format marks without a glyph draw the 4 px placeholder
        else:
            continue              # no glyph: kept at DEFAULT_PX, safely above the 4 px placeholder
        if px != DEFAULT_PX:
            widths[cp] = px
    plus = {}
    for font in pretext.fonts:
        kern = font.get("kern")
        if not kern:
            continue
        for left in kern["_left"]:
            for right in kern["_right"]:
                extra = pretext.adv(left, right) - pretext.adv(left)
                if extra > 0:
                    if extra != 1:
                        raise SystemExit(f"unexpected kerning of {extra} px for {left:x}+{right:x}")
                    plus.setdefault(left, set()).add(right)
    return widths, plus


def spans(cps):
    out = []
    for cp in sorted(cps):
        if out and out[-1][1] == cp - 1:
            out[-1][1] = cp
        else:
            out.append([cp, cp])
    return ["%x" % a if a == b else "%x-%x" % (a, b) for a, b in out]


def wrapped(words, indent, width=96):
    lines, line = [], ""
    for word in words:
        if line and len(indent) + len(line) + 1 + len(word) > width - 2:
            lines.append(line)
            line = word
        else:
            line = (line + " " + word) if line else word
    lines.append(line)
    return "\n".join(f'{indent}"{text}{" " if i + 1 < len(lines) else ""}"' for i, text in enumerate(lines))


def main(path):
    pretext = Pretext(path)
    widths, plus = build(pretext)
    by_px = {}
    for cp, px in widths.items():
        by_px.setdefault(px, []).append(cp)
    print('"""Advance widths of the Even G2 firmware text font, used by canvas_render.char_px().')
    print()
    print("Generated by tools/gen_canvas_font_widths.py from @evenrealities/pretext 0.1.4 (MIT), the")
    print("firmware's own LVGL font metrics. Do not edit by hand; regenerate when the firmware font changes.")
    print()
    print(f"Every code point is DEFAULT_PX ({DEFAULT_PX} px, the CJK width) wide unless WIDTHS lists it. A code")
    print("point the firmware has no glyph for draws a 4 px placeholder; it stays at DEFAULT_PX here (safely")
    print("wider), except combining and format marks (Mn/Me/Cf), which are listed at their exact 4 px.")
    print("KERN_PLUS lists the pairs where the firmware's kerning widens the left glyph by 1 px (for")
    print("example a space before a capital); negative kerning is ignored, so measurements never fall short.")
    print('"""')
    print()
    print('SOURCE = "@evenrealities/pretext 0.1.4"')
    print(f"LINE_HEIGHT = {pretext.data['line_height']}")
    print(f"DEFAULT_PX = {DEFAULT_PX}")
    print()
    print("# px -> code points (hex, \"first-last\" for a range) of that width.")
    print("WIDTHS = {")
    for px in sorted(by_px):
        print(f"    {px}: (")
        print(wrapped(spans(by_px[px]), "        "))
        print("    ),")
    print("}")
    print()
    print("# left code point (hex) -> right code points (hex) after which the left glyph is 1 px wider.")
    print("KERN_PLUS = {")
    for left in sorted(plus):
        print(f'    "{left:x}": (')
        print(wrapped(spans(plus[left]), "        "))
        print("    ),")
    print("}")
    print()
    print('''
def _code_points(spec):
    for span in spec.split():
        first, _, last = span.partition("-")
        yield from range(int(first, 16), int(last or first, 16) + 1)


def char_table():
    """{character: px} for every character that is not DEFAULT_PX wide."""
    return {chr(cp): px for px, spec in WIDTHS.items() for cp in _code_points(spec)}


def kern_table():
    """{left character: set of right characters} for the +1 px kerning pairs."""
    return {chr(int(left, 16)): frozenset(chr(cp) for cp in _code_points(spec)) for left, spec in KERN_PLUS.items()}'''.lstrip("\n"))


# Glyphs the conservative estimate used before pretext (char_px up to 2026-12-07) drew narrower
# than the firmware: "#", "~", the soft hyphen, U+3099/U+309A and the 24 px emoji, among others.
UNDERCOUNTED = (
    "23 7e ad 409 20a9 263a 2728 2764 3099 309a 1f339 1f382 1f388 1f389 1f440 1f449 1f44c 1f44d 1f44f "
    "1f495 1f496 1f497 1f499 1f49a 1f49b 1f49c 1f49e 1f4aa 1f4af 1f525 1f5a4 1f600 1f601 1f602 1f604 "
    "1f605 1f606 1f609 1f60a 1f60b 1f60d 1f60e 1f60f 1f610 1f612 1f614 1f618 1f61a 1f622 1f629 1f62d "
    "1f633 1f642 1f644 1f64f 1f90d 1f90e 1f914 1f917 1f923 1f926 1f937 1f970 1f973 1f97a"
)
SAMPLE = (
    "あいうえおかがきぎくぐっゃゅょゎアイウエオカガキギッャュョヴヵヶー々〆〇、。・「」『』（）【】〔〕〈〉《》"
    "〜～…‥！？：；％＆＃＠＊＋－＝／＼￥＄０１２３４５６７８９ＡＢＣＧＺａｂｃｚ"
    "漢字仮名日本語文章測定確認曜日春夏秋冬図書館文字幅標準通知読書"
    "ｱｲｳｴｵｶﾞﾟｰ①②③④⑤⑥⑦⑧⑨⑩⑳●○◎■□◆◇▶▷►★☆✓✔▪•·°℃€£¥₩©®™§¶†‡←→↑↓⇒※〒♪♥"
    "éèêëàâäçñöüßÉÀÇØÆΩαβγπμДЖЯжяЉ가한글—–‐‑‒―‘’“”′″"
    "\u00a0\u00ad\u0301\u0308\u200b\u200c\u200d\u2060\ufe0e\ufe0f\ufeff\u3000\u3099\u309a"
    "🍣🍏🚀🤖\U00020000"
)


def reference(pretext):
    present = pretext.present()
    chars = {chr(cp) for cp in range(0x20, 0x7f)} | set(SAMPLE)
    chars |= {chr(int(cp, 16)) for cp in UNDERCOUNTED.split()}
    emoji = next(font for font in pretext.fonts if font["name"] == "evenemoji")
    chars |= {chr(cp) for cp in emoji["_glyphs"] if cp >= 0x80}
    widths = {ch: {"px": pretext.adv(ord(ch)), "glyph": ord(ch) in present} for ch in sorted(chars)}
    _, plus = build(pretext)
    pairs = sorted(chr(left) + chr(right) for left, rights in plus.items() for right in rights)
    return {"source": "@evenrealities/pretext 0.1.4 (getAdvWPx without a following glyph)",
            "line_height": pretext.data["line_height"],
            "undercounted": "".join(chr(int(cp, 16)) for cp in UNDERCOUNTED.split()),
            "widths": widths, "kern_plus": pairs}


if __name__ == "__main__":
    if sys.argv[1] == "--reference":
        print(json.dumps(reference(Pretext(sys.argv[2])), ensure_ascii=False, indent=1))
    else:
        main(sys.argv[1])
