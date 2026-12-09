"""Format both HUD views and the compact Even AI context from the same snapshot.

The G2 draws every text container in one proportional font at 20 px with 28 px lines,
wraps a line that is too wide on its own, and clips overflow without an
ellipsis. Text is therefore measured here with the firmware's own glyph widths
(canvas_font_widths, from @evenrealities/pretext; never narrower than the
glasses draw) and wrapped with explicit newlines, so a container never needs
more lines than its height holds and any truncation visibly ends in "…".
"""
from datetime import datetime, timezone, timedelta
import json
import re
import time
import unicodedata

from canvas_artwork import KEYS as ART_KEYS, images as art_images, prepare as prepare_artwork
from canvas_avatars import EDITORS, NONE as NO_AVATAR, editor_face, library as avatar_library, validate_avatar
from canvas_font_widths import DEFAULT_PX, char_table, kern_table
from canvas_images import image_value, validate_icon
from canvas_side import BLANK as SIDE_BLANK, NONE as NO_SIDE, describe as describe_side, side_value, validate_side
from canvas_store import (CUT_MARK, DYNAMIC, FREE, HOME_TITLE, MODES, NOTICE_SLOT, PLACEHOLDER, REST, SLOTS,
                          TEXT_FIELDS, TILES, VOICE_PAGE, activity_of, clip, home_question_cue, keys,
                          legacy_editor, parse_slots, split_footer, slot_label, string)
from canvas_tiles import KEYS as TILE_KEYS, card_tiles, describe as describe_tiles, has_images

TEXT_BYTES = 480
ELLIPSIS = "…"
REPLY_HINT = "Hey Even で返答"
# Container widths in px, mirrored from openwidgets-widget/public/widget/layout.json.
# The 24 px icon sits at the left end of the header row, so the body is full width in every mode.
HEAD_W, EXP_HEAD_W = 222, 446
FULL_W, EXP_W = 332, 556
FULL_LINES = 7
COMMON_CARD_W, COMMON_DETAIL_W = 340, 385
COMMON_CARD_SHAPE = (COMMON_CARD_W,) * 5 + (242,) * 2
INSET_CARD_SHAPE = (321,) * 5 + (223,) * 2
INSET_DETAIL_W = 366
JST = timezone(timedelta(hours=9))
# v0.3.0 layout: an 80 x 80 avatar in the bottom-right corner of both views (Card x262 / Expanded
# x486, y200, its corner on the text area's corner at 342 / 566, 280). With an avatar the body wraps
# around it in an L: WRAP_TOP_LINES full-width lines (card_wrap_top, y46 h140), then the lines beside
# it (card_wrap_low, y186 h56) and the footer beside it (card_wrap_foot, y252), WRAP_W px wide so
# 8 px stay clear of the avatar. Without an avatar card_full / card_footer stay exactly as before.
AVATAR_PX = 80
WRAP_TOP_LINES = 5
WRAP_W, EXP_WRAP_W = 244, 468
CARD_SHAPE = (FULL_W,) * WRAP_TOP_LINES + (WRAP_W,) * (FULL_LINES - WRAP_TOP_LINES)
EXP_SHAPE = (EXP_W,) * WRAP_TOP_LINES + (EXP_WRAP_W,) * (FULL_LINES - WRAP_TOP_LINES)
WRAP_KEYS = ("wrap_top", "wrap_low", "wrap_foot")
# v0.4.0 layout: an 80 x 100 side image top right (card_side x262 / exp_side x486, y46, zOrder 2, its
# right edge on the avatar's), above the avatar with 54 px between them. With a side image the body
# is a left column of 7 lines (card_side_body / exp_side_body, y46 h196) SIDE_W / EXP_SIDE_W px wide,
# 8 px clear of the picture. The footer is card_wrap_foot beside an avatar, else the full-width
# card_footer (the bottom right is free). Only widgets of v0.4.0 or later get it.
SIDE_W, EXP_SIDE_W = WRAP_W, EXP_WRAP_W
# Historic 0.4.x/0.5.x left columns and conservative widths for shared stored pages.
BODY_W, EXP_BODY_W = SIDE_W, EXP_SIDE_W
FOOT_W, EXP_FOOT_W = WRAP_W, EXP_WRAP_W
SENDER_W = 216
STALE_AFTER = 6 * 3600
LABELS = {"brief": "掲示板", "news": "ニュース", "tasks": "タスク", "nav": "道案内", "slack": "Slack", "tiles": "画像"}
# The header icon when neither the live data nor the owner chose one ("none" included), so the
# dashboard never shows an empty square.
MODE_ICONS = {"brief": "brief", "news": "news:general", "tasks": "tasks", "nav": "arrow:up", "slack": "badge:0",
              "tiles": "brief"}
# Free slots (1-4) carry their number at the start of the header, so "3番をタスクにして" is easy.
CIRCLED = {1: "①", 2: "②", 3: "③", 4: "④"}
EMPTY_TITLE = "Empty slot"
# A page of `spread` keeps lines this short, so a page of 7 never passes TEXT_BYTES.
LINE_BYTES = 64
SPREAD_TEXT_BYTES = 24000
SPREAD_ITEMS = 200
NOTICE_BODY_CHARS = 1000
# Mode "tiles": the title when none was written, and the body when neither card nor detail was. Only a v0.5.1
# Card shows the four pictures (no installed widget since 2026-12-08: OpenWidgets 4 is back on v0.4.0, as an
# image container blacks out the text it overlaps); every other Card and every Expanded view show this text.
TILES_TITLE = "画像タイル"
TILES_NOTE = "画像タイルを保存中\n（v0.5.1 の Card 専用）"
# The 8 text containers of the v0.4.0 Card.
CARD_TEXTS = ("card_header", "card_meta", "card_full", "card_footer", "card_wrap_top", "card_wrap_low",
              "card_wrap_foot", "card_side_body")
# The 4 text containers of the v0.5.1 tile Card (all empty while it shows the owner's tiles).
TILE_CARD_TEXTS = ("card_header", "card_meta", "card_full", "card_footer")

# Kinsoku: characters that must not start a line, and ones that must not end it.
NO_START = set(
    "、。，．,.!?！？)）]］}｝」』】〕〉》”’»›〙〗〛〟"
    "・·･/：；:;ー〜～…‥"
    "ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ々ゞゝヾヽ%％°℃"
)
NO_END = set("(（[［{｛「『【〔〈《“‘«‹〘〖〚〝¥￥$＄#＃※〒")
OPEN_TO_CLOSE = {
    "(": ")", "（": "）", "[": "]", "［": "］", "{": "}", "｛": "｝",
    "「": "」", "『": "』", "【": "】", "〔": "〕", "〈": "〉", "《": "》",
    "“": "”", "‘": "’",
}
CLOSE_TO_OPEN = {close: open_ for open_, close in OPEN_TO_CLOSE.items()}
UNITS = set("迄分秒時日月年円万億兆件選個本枚台人回階番号発着歳度倍割%％")
HONORIFICS = set("おご御")
PARTICLES = set("をがはのにでとへもやか")
LIST_HEAD = re.compile(r"^[●・*+\-]?\s*[0-9０-９]+[.)．:：]$")
MID_LIST = re.compile(r"^[0-9０-９]+[.)．]\s*\S")
MODEL_CODE = re.compile(r"^(?:[vV]?[0-9]+[A-Za-z]{0,2}|[A-Z][0-9]{1,2})(?:$|[^0-9A-Za-z])")
# A row that starts one entry of a list: "1." "1)" "(1)" "A:" "①" "・" "●" "- ".
ITEM_NUM = re.compile(r"[0-9０-９]{1,3}[.)．、）:：](?![0-9０-９])|[(（][0-9０-９]{1,3}[)）]|[A-Za-z][.):：]\s")
ITEM_BULLETS = set("・･•●○◎■□◆◇▶▷►★☆✓✔▪")
# A one-line item cut ends at a word break when that loses at most ~3 full-width glyphs.
CLIP_SLACK = 60
RELATIVE = re.compile(r"あと\s*[0-9０-９]+\s*分")
CLOCK = re.compile(r"([01]?[0-9]|2[0-3])[:：]([0-5][0-9])")


# Firmware advance widths: {character: px} for every character that is not DEFAULT_PX wide, and the
# pairs where kerning widens the left glyph by 1 px (e.g. a space before a capital).
_WIDTHS = char_table()
_KERN_PLUS = kern_table()
_NO_KERN = frozenset()


def char_px(ch):
    """Advance of one character on the G2, in px (from the firmware font; a missing glyph counts 20)."""
    return _WIDTHS.get(ch, DEFAULT_PX)


def kern_px(left, right):
    """Extra px the firmware adds to left when right follows it (0 or 1; negative kerning is ignored)."""
    return 1 if right in _KERN_PLUS.get(left, _NO_KERN) else 0


def text_px(text):
    """Width of one line of text on the G2, in px (never less than the glasses draw)."""
    used = sum(map(char_px, text))
    for left, right in zip(text, text[1:]):
        if left in _KERN_PLUS and right in _KERN_PLUS[left]:
            used += 1
    return used


def _attached(ch):
    """A combining or format mark (e.g. U+3099, U+200B, U+FE0F) belongs to the character before it."""
    return bool(unicodedata.combining(ch)) or unicodedata.category(ch) in ("Mn", "Me", "Cf")


def _px_upto(text, cap, kern=True):
    """text_px(text), or cap + 1 as soon as it is known to exceed cap. kern=False sums the glyphs only."""
    used, prev = 0, ""
    for ch in text:
        used += char_px(ch) + (kern_px(prev, ch) if kern and prev else 0)
        if used > cap:
            return cap + 1
        prev = ch
    return used


def _fit_count(text, limit):
    """How many leading characters of text fit within limit px."""
    used, prev = 0, ""
    for idx, ch in enumerate(text):
        used += char_px(ch) + (kern_px(prev, ch) if prev else 0)
        if used > limit:
            return idx
        prev = ch
    return len(text)


def _ascii_alnum(ch):
    return ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9")


def _is_digit(ch):
    return ("0" <= ch <= "9") or ("０" <= ch <= "９")


def _is_circled(ch):
    code = ord(ch)
    return (0x2460 <= code <= 0x2473 or 0x24EA <= code <= 0x24FE
            or 0x2776 <= code <= 0x2793 or 0x3251 <= code <= 0x325F
            or 0x32B1 <= code <= 0x32BF)


def _is_hiragana(ch):
    return "\u3040" <= ch <= "\u309f"


def _is_katakana(ch):
    return ("\u30a0" <= ch <= "\u30ff" or "\u31f0" <= ch <= "\u31ff"
            or "\uff66" <= ch <= "\uff9f")


def _is_kanji(ch):
    code = ord(ch)
    return (0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF
            or 0xF900 <= code <= 0xFAFF or ch in "々〆〇ヶ")


def _atomic_pair(text, k):
    """True when characters around index k belong to one indivisible ASCII or numeric token."""
    a, b = text[k - 1], text[k]
    if _ascii_alnum(a) and _ascii_alnum(b):
        return True
    for idx, ch in ((k - 1, a), (k, b)):
        if 0 < idx < len(text) - 1:
            left, right = text[idx - 1], text[idx + 1]
            if ch in ":/.," and _is_digit(left) and _is_digit(right):
                return True
            if ch in ".-_'" and _ascii_alnum(left) and _ascii_alnum(right):
                return True
    return False


def _unclosed_span_px(text, max_end):
    """Pixel width of a leading bracketed group when its closing bracket falls past max_end."""
    opener = text[0] if text else ""
    closer = OPEN_TO_CLOSE.get(opener)
    if not closer:
        return None
    depth = 0
    for idx, ch in enumerate(text):
        if ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return text_px(text[:idx + 1]) if idx >= max_end else None
    return None


def _strip_break_spaces(left, right):
    kept, rest = left.rstrip(" "), right.lstrip(" ")
    had_fw = False
    # Preserve paragraph-leading "　" indents, but treat mid-line "　" as a breakable separator.
    if kept.rstrip("　") and (kept.endswith("　") or rest.startswith("　")):
        kept, rest, had_fw = kept.rstrip(" 　"), rest.lstrip(" 　"), True
    return kept, rest, (len(kept) != len(left) or len(rest) != len(right) or had_fw)


def _starts_bare_particle(text):
    """Avoid stranding a Japanese case particle (e.g. 'Even G2 / を確認') at the start of a line."""
    if not text or text[0] not in PARTICLES:
        return False
    if len(text) == 1:
        return True
    nxt = text[1]
    return (_is_kanji(nxt) or _is_katakana(nxt) or _ascii_alnum(nxt) or _is_digit(nxt)
            or nxt in " 　、。！？!?" or (nxt in "おご" and len(text) > 2 and _is_kanji(text[2])))


def _kana_tail(text):
    """A short all-hiragana ending such as "です" / "ます。" that should not sit alone after a space break."""
    core = text.rstrip("。、！？!?.")
    return 0 < len(core) <= 3 and all(_is_hiragana(ch) for ch in core) and len(text) - len(core) <= 1


def _candidate_tier(text, k, max_end, next_limit):
    """Score a break at index k (0 = forbidden, higher = more natural)."""
    if _attached(text[k]):
        return 0, "", ""
    kept, rest, had_space = _strip_break_spaces(text[:k], text[k:])
    if not kept or not rest:
        return 0, "", ""
    a, b = kept[-1], rest[0]
    if b in NO_START or a in NO_END or _is_circled(a):
        return 0, "", ""
    if kept in ("●", "・", "-", "*") or LIST_HEAD.match(kept):
        return 0, "", ""
    if not had_space:
        if _atomic_pair(text, k):
            return 0, "", ""
        if ((_is_digit(a) and b in UNITS)
                or (a in "万億兆" and b == "円")
                or (a == "番" and b == "線")
                or (a in "第約全計" and _is_digit(b))
                or (kept.endswith(("今日", "明日", "昨日")) and _is_digit(b))):
            return 0, "", ""
    # Tier 6: mid-line item markers (①②③ always; ※/bullets after space or delimiter; numbered items).
    if (_is_circled(b)
            or ((had_space or a in "。、・·/）)]」』】") and b in "※●■◆▶★")
            or (had_space and MID_LIST.match(rest))):
        return 6, kept, rest
    # Tier 5: explicit delimiters, clause punctuation, or keeping an unclosed (...) intact.
    if a in "·・･。！？!?、，；;":
        return 5, kept, rest
    if had_space and a in "/:：":
        return 5, kept, rest
    span_px = _unclosed_span_px(rest, max(0, max_end - (len(text) - len(rest))))
    if span_px is not None and span_px <= next_limit:
        return 5, kept, rest
    # Tier 4: word-separating spaces and closing brackets (demote brand+model or bare particle splits).
    if had_space:
        # A brand and its model number ("Slot 3", "Even G2", "Liberty 5") split only as a last resort.
        if a.isascii() and a.isalpha() and MODEL_CODE.match(rest):
            return 1, kept, rest
        if _starts_bare_particle(rest) or _kana_tail(rest):
            return 2, kept, rest
        return 4, kept, rest
    if a in ")）]］}｝」』】〕〉》”’":
        return (2 if _is_hiragana(b) else 4), kept, rest
    # Tier 3: unspaced slash between words/items (e.g. 充電器/バッテリー).
    if a == "/":
        return 3, kept, rest
    # Tier 2: Japanese bunsetsu (particle/ending -> content word) and script/compound boundaries.
    honorific_noun = b in "おご" and len(rest) > 1 and (_is_kanji(rest[1]) or _is_katakana(rest[1]))
    if _is_hiragana(a) and a not in HONORIFICS and (
            _is_kanji(b) or _is_katakana(b) or _ascii_alnum(b) or _is_digit(b)
            or b in OPEN_TO_CLOSE or honorific_noun):
        return 2, kept, rest
    if (_is_katakana(a) and _is_kanji(b)) or (_is_kanji(a) and _is_katakana(b)):
        return 2, kept, rest
    if (_ascii_alnum(a) and (_is_kanji(b) or _is_katakana(b))) or (
            (_is_kanji(a) or _is_katakana(a)) and _ascii_alnum(b)):
        return 2, kept, rest
    # Tier 1: neutral CJK fallback (avoid splitting katakana words or kanji+okurigana/particle).
    if (not (_is_katakana(a) and _is_katakana(b))
            and not ((_is_kanji(a) or _ascii_alnum(a)) and _is_hiragana(b))
            and not (a in HONORIFICS and (_is_kanji(b) or _is_katakana(b)))):
        return 1, kept, rest
    return 0.5, kept, rest


def _emergency_split(rest, max_end):
    cut = max_end
    while cut > 1 and (
        cut < len(rest) and (_attached(rest[cut]) or rest[cut] in NO_START)
        or rest[cut - 1] in NO_END
        or _is_circled(rest[cut - 1])
    ):
        cut -= 1
    return rest[:cut].rstrip(" "), rest[cut:].lstrip(" ")


def _paragraphs(text):
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    rows = []
    for raw in text.split("\n"):
        row = raw.strip(" ")
        # Keep one blank line between blocks; drop leading and repeated blanks.
        if row or (rows and rows[-1]):
            rows.append(row)
    while rows and not rows[-1]:
        rows.pop()
    return rows


def width_at(width):
    """A container width as a function of the line index.

    width is a px width (every line), a per-line shape such as CARD_SHAPE (lines past its end take
    its last width) or already a callable(line index) -> px.
    """
    if callable(width):
        return width
    if isinstance(width, (tuple, list)):
        shape = tuple(width)
        last = len(shape) - 1
        return lambda i: shape[min(i, last)]
    return lambda _: width


def wrap_lines(text, widths, max_lines=None, *, dense=False):
    """Wrap text into display lines. widths is a px width, a per-line shape or a callable(line index) -> px."""
    width_at_line = width_at(widths)
    lines = []
    for paragraph in _paragraphs(text):
        if max_lines is not None and len(lines) > max_lines:
            break
        if not paragraph:
            lines.append("")
            continue
        first_line = True
        rest = paragraph
        while rest:
            line_idx = len(lines)
            limit = width_at_line(line_idx)
            if text_px(rest) <= limit:
                lines.append(rest)
                break
            max_end = max(1, _fit_count(rest, limit))
            # On the final visible line, keep as much text as fits before cap() adds "…".
            if max_lines is not None and line_idx >= max_lines - 1:
                lines.append(rest[:max_end].rstrip(" "))
                lines.append(rest[max_end:].lstrip(" ") or ELLIPSIS)
                break
            if dense:
                # Last resort for a lossless fit when a natural break would take another slot.
                kept, rest = _emergency_split(rest, max_end)
                lines.append(kept)
                continue
            next_limit = width_at_line(line_idx + 1)
            scan_end = max_end
            while scan_end < len(rest) and rest[scan_end] in " 　":
                scan_end += 1
            seen = {}
            for k in range(1, min(scan_end + 1, len(rest))):
                tier, kept, tail = _candidate_tier(rest, k, max_end, next_limit)
                if tier > 0 and text_px(kept) <= limit:
                    prev = seen.get(kept)
                    if prev is None or tier > prev[0]:
                        seen[kept] = (tier, text_px(kept), _px_upto(tail, next_limit), kept, tail)
            cands = list(seen.values())
            chosen = None
            items = [c for c in cands if c[0] >= 6 and c[1] >= limit * 0.25]
            if items:
                chosen = max(items, key=lambda c: c[1])
            if chosen is None and first_line:
                two_line = [c for c in cands if c[2] <= next_limit and c[1] >= limit * 0.33 and c[0] >= 2]
                if two_line:
                    chosen = max(two_line, key=lambda c: (c[0], c[1]))
            if chosen is None:
                upper = [c for c in cands if c[1] >= limit * 0.60 and c[0] >= 2]
                if upper:
                    high = [c for c in upper if c[0] >= 3]
                    chosen = max(high, key=lambda c: (c[0] >= 5, c[1])) if high else max(upper, key=lambda c: c[1])
            if chosen is None:
                for min_tier, min_ratio in ((3, 0.0), (2, 0.35), (1, 0.0), (0.5, 0.0)):
                    pool = [c for c in cands if c[0] >= min_tier and c[1] >= limit * min_ratio]
                    if pool:
                        chosen = max(pool, key=lambda c: c[1])
                        break
            if chosen is not None:
                lines.append(chosen[3])
                rest = chosen[4]
            else:
                kept, rest = _emergency_split(rest, max_end)
                lines.append(kept)
            first_line = False
    return lines


def ellipsize(line, width):
    """Shorten one line so that it ends in "…" and still fits width."""
    line = line.rstrip()
    if line.endswith(ELLIPSIS) and text_px(line) <= width:
        return line
    kept = line[:_fit_count(line, width - char_px(ELLIPSIS))]
    trimmed = kept.rstrip(" 　、,・·/" + "".join(NO_END) + ELLIPSIS)
    out = (trimmed if trimmed else kept.rstrip(" 　" + ELLIPSIS)) + ELLIPSIS
    # Kerning between the last kept glyph and "…" can add 1 px.
    while len(out) > 1 and text_px(out) > width:
        out = out[:-2].rstrip(" 　") + ELLIPSIS
    return out


def cap(lines, count, width):
    """Keep at most count lines; mark a cut with "…" on the last visible line (width: px or shape)."""
    if len(lines) <= count:
        return list(lines)
    kept = lines[:max(count, 0)]
    while kept and not kept[-1].strip():
        kept.pop()
    if kept:
        kept[-1] = ellipsize(kept[-1], width_at(width)(len(kept) - 1))
    return kept


def wrap_cap(text, width, count):
    """Wrap text and keep at most count lines."""
    if count <= 0:
        return []
    return cap(wrap_lines(text, width, max_lines=count), count, width)


def _limit_bytes(lines, width, max_bytes):
    text = "\n".join(lines)
    if len(text.encode("utf-8")) <= max_bytes:
        return text
    raw = text.encode("utf-8")[:max_bytes - len(ELLIPSIS.encode("utf-8"))].decode("utf-8", "ignore")
    kept = raw.split("\n")
    while kept and not kept[-1].strip():
        kept.pop()
    if not kept:
        return ""
    kept[-1] = ellipsize(kept[-1], width_at(width)(len(kept) - 1))
    return "\n".join(kept)


def fit_lines(text, width, max_lines, max_bytes=TEXT_BYTES, items=False):
    """Wrap text for a multi-line container, keeping explicit newlines, and never exceed max_lines.

    width is the container width in px, or a per-line shape such as CARD_SHAPE when the body wraps
    around the avatar (each line then fits the width of its own row).
    With items=True an overflowing item list (two or more rows such as "1." / "①" / "・") is fitted
    so that every item keeps at least one line before any item gets a second one.
    """
    if max_lines <= 0:
        return ""
    if items:
        blocks = _item_blocks(text)
        if blocks is not None:
            natural = wrap_lines(text, width, max_lines=max_lines)
            if len(natural) > max_lines or len("\n".join(natural).encode("utf-8")) > max_bytes:
                return _fit_items(blocks, width, max_lines, max_bytes)
    return _limit_bytes(wrap_cap(text, width, max_lines), width, max_bytes)


def _is_item(row):
    head = row[:1]
    return bool(head) and (_is_circled(head) or head in ITEM_BULLETS
                           or (head in "-*+" and row[1:2] == " ") or bool(ITEM_NUM.match(row)))


def _item_blocks(text):
    """Split a list into blocks: an unindented or marked row starts a block, an indented row continues it.

    Returns [(rows, blank_before)], or None for ordinary prose (fewer than two item rows).
    """
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    blocks, joined, gap = [], False, False
    for raw in text.split("\n"):
        row = raw.strip(" ")
        if not row:
            joined, gap = False, bool(blocks)
            continue
        if joined and raw[:1] in " 　" and not _is_item(row.lstrip("　")):
            blocks[-1][0].append(row)
        else:
            blocks.append(([row], gap))
        joined, gap = True, False
    if sum(_is_item(rows[0]) for rows, _ in blocks) < 2:
        return None
    return blocks


def _clip_line(text, width):
    """One line ending in "…"; cut at a word break when it is nearly as long as a hard cut."""
    hard = ellipsize(text, width)
    limit = width - char_px(ELLIPSIS)
    max_end = _fit_count(text, limit)
    best = ""
    for k in range(1, min(max_end + 1, len(text))):
        tier, kept, _ = _candidate_tier(text, k, max_end, width)
        if tier >= 2 and text_px(best) < text_px(kept) <= limit:
            best = kept
    soft = ellipsize(best, width) if best else ""
    return soft if soft and text_px(soft) >= text_px(hard) - CLIP_SLACK else hard


def _rest_after(row, shown):
    """The part of row that wrap_lines placed after the given leading lines."""
    pos = 0
    for line in shown:
        pos = row.find(line, pos) + len(line)
    # A paragraph-leading "　" indent stays; only the space at a line break is dropped.
    return row[pos:].lstrip(" 　") if pos else row


def _block_lines(rows, count, width, start=0):
    """The first count lines of one item that begins on body line start; a cut item ends in "…"."""
    at = width_at(width)
    lines = []
    for row in rows:
        room = count - len(lines)
        if room <= 0:
            lines[-1] = ellipsize(lines[-1], at(start + len(lines) - 1))
            break
        # Lines before the last visible one are the natural ones; a longer row returns room + 1 lines.
        base = start + len(lines)
        wrapped = wrap_lines(row, lambda k, base=base: at(base + k), max_lines=room)
        if len(wrapped) <= room:
            lines += wrapped
            continue
        lines += wrapped[:room - 1] + [_clip_line(_rest_after(row, wrapped[:room - 1]), at(start + count - 1))]
        break
    return lines


def _shrink_bytes(lines, width, max_bytes):
    """Shorten the longest lines (never drop one) until the text fits max_bytes."""
    sizes = [len(line.encode("utf-8")) for line in lines]
    budget = max_bytes - (len(lines) - 1)
    if sum(sizes) <= budget:
        return lines
    low, high = 0, max(sizes)
    while low < high:
        mid = (low + high + 1) // 2
        if sum(min(size, mid) for size in sizes) <= budget:
            low = mid
        else:
            high = mid - 1
    at = width_at(width)
    out = []
    for idx, (line, size) in enumerate(zip(lines, sizes)):
        if size > low:
            raw = line.encode("utf-8")[:max(low - len(ELLIPSIS.encode("utf-8")), 0)].decode("utf-8", "ignore")
            line = ellipsize(raw, at(idx)) if raw.strip() else ELLIPSIS
        out.append(line)
    return out


def _core(row):
    """row without a trailing bracketed note such as "($2195・FOV51°)"."""
    closer = row[-1:]
    opener = CLOSE_TO_OPEN.get(closer)
    if not opener:
        return row
    depth = 0
    for idx in range(len(row) - 1, 0, -1):
        if row[idx] == closer:
            depth += 1
        elif row[idx] == opener:
            depth -= 1
            if depth == 0:
                return row[:idx].rstrip(" 　") or row
    return row


def _line_count(rows, width, limit):
    """Lines the rows need, counted up to limit + 1 (= "more than limit")."""
    # Every non-space glyph is drawn on some line, so their width alone can prove an overflow.
    if _px_upto("".join(rows).replace(" ", "").replace("　", ""), limit * width, kern=False) > limit * width:
        return limit + 1
    return min(limit + 1, sum(len(wrap_lines(row, width, max_lines=limit)) for row in rows))


def _fit_items(blocks, width, max_lines, max_bytes):
    """Give every item one line, then hand out second (third, ...) lines in reading order.

    An item's own text is served before its trailing bracketed note, so a short "(…)" never takes
    a line that another item needs to finish its sentence. With a per-line shape the lines are handed
    out by the first line's width and each item is then wrapped to the rows it actually lands on.
    """
    at = width_at(width)
    shaped = not isinstance(width, int)
    alloc = at(0)
    shown = blocks[:max_lines]
    need = [_line_count(rows, alloc, max_lines) for rows, _ in shown]
    core_need = []
    for (rows, _), full in zip(shown, need):
        core = _core(rows[-1])
        if core == rows[-1]:
            core_need.append(full)
        else:
            core_need.append(min(full, _line_count(rows[:-1] + [core + ELLIPSIS], alloc, max_lines)))
    sizes, grants, room = [1] * len(shown), [], max_lines - len(shown)
    for target in (core_need, need):
        depth = 2
        while room > 0 and depth <= max(target):
            for i in range(len(shown)):
                if room > 0 and target[i] >= depth > sizes[i]:
                    sizes[i] += 1
                    grants.append(i)
                    room -= 1
            depth += 1

    cache = {}

    def render():
        complete = len(blocks) <= max_lines and sizes == need
        spare = max_lines - sum(sizes)
        lines = []
        for i, (rows, gap) in enumerate(shown):
            # Blank separators come back only when every item is already shown in full.
            if complete and gap and lines and spare > 0:
                lines.append("")
                spare -= 1
            key = (i, sizes[i], len(lines) if shaped else 0)
            if key not in cache:
                cache[key] = _block_lines(rows, sizes[i], width, len(lines))
            lines += cache[key]
        if len(blocks) > max_lines:
            lines[-1] = ellipsize(lines[-1], at(len(lines) - 1))
        return lines

    lines = render()
    while grants and len("\n".join(lines).encode("utf-8")) > max_bytes:
        sizes[grants.pop()] -= 1
        lines = render()
    return _limit_bytes(_shrink_bytes(lines, width, max_bytes), width, max_bytes)


def single(text, width, max_bytes=TEXT_BYTES):
    """Fit text on one line, reserving the ellipsis width before cutting."""
    # Collapse ASCII whitespace and newlines only, so a full-width indent "　" survives.
    text = re.sub(r"[ \t\r\n\f\v]+", " ", text or "").strip(" ")
    if text_px(text) > width:
        text = ellipsize(text, width)
    return _limit_bytes([text], width, max_bytes)


def stamp(updated, now):
    """HH:MM for a fresh board; MM/DD once it is 6 hours old or from another day."""
    then, today = time.localtime(updated), time.localtime(now)
    if now - updated >= STALE_AFTER or then[:3] != today[:3]:
        return time.strftime("%m/%d", then)
    return time.strftime("%H:%M", then)


def duration(text):
    """Fixed durations only. Relative "あと N分" goes stale between polls, so it is dropped."""
    parts = re.split(r"\s*[・·、,/]\s*", RELATIVE.sub("", text or ""))
    return "・".join(part.strip() for part in parts if part.strip())


def departure_label(step, now):
    """Absolute departure and platform, with 発車済 once an HH:MM time has passed (up to 6 h)."""
    departure, platform = (step.get("departure") or "").strip(), (step.get("platform") or "").strip()
    match = CLOCK.fullmatch(departure)
    if match:
        hour, minute = int(match.group(1)), match.group(2)
        local = time.localtime(now)
        ahead = (hour * 60 + int(minute) - local.tm_hour * 60 - local.tm_min) % 1440
        departure = f"{hour}:{minute}" + ("発車済" if ahead > 1440 - 360 else "発")
    return " ".join(value for value in (departure, platform) if value)


def news_board(data, category, body_w=BODY_W, detail_w=EXP_BODY_W, rows_max=FULL_LINES):
    title = "主要ニュース" if category == "general" else "テックニュース"
    rows, icon = data["rows"], "news:" + category
    if not rows:
        message = "ニュースを取得できません\n通信回復後に再取得します。"
        return {"title": title, "card": message, "detail": message, "footer": "RSS 接続待ち", "icon": icon}
    # Card: two whole headlines (3 lines each) and a third only if it fits uncut.
    heads = [wrap_cap(headline, body_w, (rows_max - 1) // 2) for headline, _ in rows[:2]]
    if len(rows) > 2:
        third = wrap_lines(rows[2][0], body_w)
        if sum(map(len, heads)) + len(heads) + len(third) <= rows_max:
            heads.append(third)
    card = "\n\n".join("\n".join(head) for head in heads)
    footer = data["source"] + (" 保存済み" if data["status"] == "stale" else "")
    return {"title": title, "card": card, "detail": news_detail(rows, detail_w), "footer": footer, "icon": icon}


def news_detail(rows, detail_w=EXP_BODY_W):
    """Three or four numbered headlines with one summary directly under its own headline."""
    numbered = [f"{i}. {headline}" for i, (headline, _) in enumerate(rows[:4], 1)]
    heads = [wrap_lines(text, detail_w) for text in numbered]
    pick = next((i for i, (_, summary) in enumerate(rows[:3]) if summary), None)
    summary_text = "　要旨 " + rows[pick][1] if pick is not None else ""
    summary = wrap_lines(summary_text, detail_w) if pick is not None else []
    count, sizes, extra = len(heads), [min(2, len(head)) for head in heads], min(2, len(summary))
    def total():
        return sum(sizes[:count]) + (extra if pick is not None and pick < count else 0)
    while total() > FULL_LINES:
        if count > 3:
            count -= 1
        elif extra > 1:
            extra -= 1
        else:
            longest = max(range(count), key=lambda k: sizes[k])
            if sizes[longest] > 1:
                sizes[longest] -= 1
            else:
                extra = 0
    lines = []
    for i in range(count):
        lines += wrap_cap(numbered[i], detail_w, sizes[i])
        if i == pick:
            lines += wrap_cap(summary_text, detail_w, extra)
    return "\n".join(lines)


def _title(row):
    return (row.get("title") or "無題の Item").strip()


def _ask(row):
    return row.get("summary") or row.get("question") or row.get("latest_comment") or "確認をお願いします"


def task_board(tasks, body_w=BODY_W, detail_w=EXP_BODY_W, rows_max=FULL_LINES):
    if not tasks:
        return {"title": "タスク", "card": "タスクの状態を取得中", "detail": "次回更新時に再確認します。",
                "footer": "タスク取得元に未接続", "icon": "tasks"}
    pending = list(tasks.get("open_items") or [])
    needs = list(tasks.get("needs_you") or [])
    active = tasks.get("active_workers") or []
    counts = f"未完了 {len(pending)}件 · 稼働中 {len(active)}件"
    lines = []
    for k, row in enumerate(needs[:3]):
        lines.append(single("要確認 " + _title(row), detail_w))
        lines += wrap_cap("　" + _ask(row), detail_w, 2 if k == 0 else 1)
    lines += [single("・" + _title(row), detail_w) for row in pending if row.get("status") != "needs_you"]
    board = {"detail": "\n".join(lines) or "未完了のタスクはありません。", "exp_footer": counts}
    if needs:
        # The header carries the count; the body is the first item, its question, then the totals.
        first, rest = needs[0], len(needs) - 1
        head = wrap_cap(_title(first), body_w, 2)
        ask = wrap_cap(_ask(first), body_w, rows_max - 3 - len(head))
        board.update(title=f"要確認 {len(needs)}件", card="\n".join(head + [""] + ask + ["", single(counts, body_w)]),
                     footer=f"ほか要確認 {rest}件" if rest else REPLY_HINT, icon="tasks:alert")
    elif pending:
        rows = pending if len(pending) <= rows_max - 2 else pending[:rows_max - 3]
        card = [single(counts, body_w), ""] + [single("・" + _title(row), body_w) for row in rows]
        if len(rows) < len(pending):
            card.append(f"ほか {len(pending) - len(rows)}件")
        board.update(title="タスク", card="\n".join(card), footer="要確認なし", icon="tasks")
    else:
        board.update(title="タスク", card=f"未完了タスクなし\n稼働中 {len(active)}件", footer="要確認なし",
                     icon="tasks")
    return board


def _step_info(step, now):
    return " ".join(v for v in (departure_label(step, now), duration(step.get("remaining"))) if v)


def nav_board(nav, now, body_w=BODY_W, detail_w=EXP_BODY_W, rows_max=FULL_LINES):
    idx, steps = nav["index"], nav["steps"]
    step = steps[idx]
    when, spent = departure_label(step, now), duration(step.get("remaining"))
    # Absolute time and platform lead the card so a long instruction cannot push them out.
    lead, after = [], []
    if when and spent and text_px(f"{when} · {spent}") > body_w:
        lead, after = [single(when, body_w)], [single(spent, body_w)]
    elif when or spent:
        lead = [single(" · ".join(v for v in (when, spent) if v), body_w)]
    if idx + 1 < len(steps):
        following = steps[idx + 1]
        info = _step_info(following, now)
        upcoming = wrap_cap(f"次: {following['text']}" + (f"（{info}）" if info else ""), body_w, 2)
    else:
        upcoming = ["最後のステップです"]
    room = rows_max - len(lead) - len(after) - 1 - len(upcoming)
    card = lead + wrap_cap(step["text"], body_w, room) + after + [""] + upcoming
    lines = []
    for i in range(idx, len(steps)):
        head = f"{'●' if i == idx else '・'} {i+1}. {steps[i]['text']}"
        info = _step_info(steps[i], now)
        if info and text_px(f"{head}  {info}") <= detail_w:
            lines.append(f"{head}  {info}")
        else:
            lines += wrap_cap(head, detail_w, 2)
            if info:
                lines.append(single("　" + info, detail_w))
    return {"title": nav["title"] or "道案内", "card": "\n".join(card), "detail": "\n".join(lines),
            "footer": f"ステップ {idx+1} / {len(steps)}", "icon": "arrow:" + step["direction"]}


def _sender(row):
    return f"{row['sender']} · #{row['channel'].lstrip('#')}"


def slack_board(data, body_w=BODY_W, detail_w=EXP_BODY_W, rows_max=FULL_LINES):
    unread, shown = data["unread"], data["mentions"][:3]
    rest = max(0, unread - len(shown))
    footer = " · ".join(v for v in ("サンプル" if data.get("sample") else "", f"他 {rest}件" if rest else "") if v)
    title, icon = f"Slack 未処理 {unread}件", f"badge:{unread}"
    if not shown:
        return {"title": title, "card": "新着メンションなし", "detail": "新着メンションなし",
                "footer": footer, "icon": icon}
    per = {1: 3, 2: 2, 3: 1}[len(shown)]
    blocks = [[single(_sender(row), body_w)] + wrap_cap(row["summary"], body_w, per)
              for row in shown]
    if len(shown) == 1 and shown[0]["context"]:
        room = rows_max - len(blocks[0]) - 1
        blocks[0] += [""] + wrap_cap(shown[0]["context"], body_w, room)
    card = ("\n\n" if len(shown) < 3 else "\n").join("\n".join(block) for block in blocks)
    # Expanded: the sender part is capped so the summary always keeps most of the line.
    lines = []
    for row in shown:
        lines += wrap_cap(f"{single(_sender(row), SENDER_W)}  {row['summary']}", detail_w,
                          1 if len(shown) == 3 else 2)
        if row["context"]:
            room = FULL_LINES - len(lines) if len(shown) == 1 else 1
            lines += wrap_cap("　" + row["context"], detail_w, room)
    return {"title": title, "card": card, "detail": "\n".join(lines), "footer": footer, "icon": icon}


def overview(state, tasks):
    """What an empty board shows instead of a placeholder."""
    lines = ["新しい連絡はありません"]
    summary = []
    if tasks:
        summary.append(f"要確認 {len(tasks.get('needs_you') or [])}件 · 未完了 {len(tasks.get('open_items') or [])}件")
    slack = state.get("slack") or {}
    if slack and not slack.get("sample"):
        summary.append(f"Slack 未処理 {slack.get('unread', 0)}件")
    return "\n".join(lines + ([""] + summary if summary else []))


def empty_slot_text(slot):
    """What a free slot shows before anything is placed in it: English chrome, a spoken example."""
    return f"Empty ({slot_label(slot)})\n\nAsk Even AI, e.g.\n「{slot}番にニュースを出して」"


def unset_board(mode):
    """nav or slack on a free slot that has no data of its own yet."""
    if mode == "nav":
        return {"title": "道案内", "card": "ルートは未設定です。", "detail": "ルートは未設定です。",
                "footer": "", "icon": "arrow:up"}
    return {"title": "Slack", "card": "メンションは未設定です。", "detail": "メンションは未設定です。",
            "footer": "", "icon": "badge:0"}


def header(title, width, prefix="", page=""):
    """One header line: optional slot number, the title cut to fit, and a page mark that is never cut."""
    suffix = (" " + page) if page and title else page
    room = width - text_px(prefix) - text_px(suffix)
    return prefix + (single(title, room) if title else "") + suffix


def join_fit(text, tail, width):
    """text and tail on one line; text is shortened so that tail always stays whole."""
    if not tail:
        return single(text, width)
    if not text:
        return single(tail, width)
    sep = " · "
    return single(text, width - text_px(sep + tail)) + sep + tail


def flatten(text):
    """Display lines back into one line for a summary: wrapped lines rejoin, blocks and items get " / "."""
    out, cut = "", False
    for row in (text or "").split("\n"):
        row = row.strip(" 　")
        if not row:
            cut = bool(out)
            continue
        if not out:
            out = row
        elif cut or _is_item(row):
            out += " / " + row
        elif _ascii_alnum(out[-1]) and _ascii_alnum(row[0]):
            out += " " + row
        else:
            out += row
        cut = False
    return out


def ago(seconds):
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "1分以内"
    if seconds < 3600:
        return f"{seconds // 60}分前"
    if seconds < 86400:
        return f"{seconds // 3600}時間前"
    return f"{seconds // 86400}日前"


# --- splitting long text over several slots -----------------------------------------------

def _page_blocks(text, items):
    """Blocks of rows: one per list item or paragraph. A row with a full-width indent continues the
    block above it (e.g. "　要旨 ..." under a headline)."""
    blocks = []
    if items is not None:
        for item in items:
            row = re.sub(r"[ \t\r\n\f\v]+", " ", item).strip(" ")
            if row:
                blocks.append({"rows": [row if _is_item(row) else "・" + row], "item": True, "gap": False})
        return blocks
    gap = False
    for row in _paragraphs(text):
        if not row:
            gap = True
            continue
        if blocks and not gap and row.startswith("　") and not _is_item(row.lstrip("　")):
            blocks[-1]["rows"].append(row)
        else:
            blocks.append({"rows": [row], "item": _is_item(row), "gap": gap and bool(blocks)})
        gap = False
    return blocks


def _byte_pieces(line, limit=LINE_BYTES):
    """Split a wrapped row at character boundaries when it exceeds its byte budget."""
    if len(line.encode("utf-8")) <= limit:
        return [line]
    pieces, current = [], ""
    for ch in line:
        if len((current + ch).encode("utf-8")) > limit:
            pieces.append(current)
            current = ""
        current += ch
    return pieces + ([current] if current else [])


def _block_entries(block, width):
    """(line, row index, (start, end) in the row or None) for every display line of a block."""
    entries = []
    for ri, row in enumerate(block["rows"]):
        lines = wrap_lines(row, width)
        spans, pos = [], 0
        for line in lines:
            start = row.find(line, pos)
            spans.append((start, start + len(line)) if start >= 0 else None)
            pos = start + len(line) if start >= 0 else pos
        for line, span in zip(lines, spans):
            pieces = _byte_pieces(line)
            for piece in pieces:
                entries.append((piece, ri, span if len(pieces) == 1 else None))
    return entries


SENTENCE_END = set("。．！？!?…")
CLOSERS = set(")）]］」』】〕〉》”’")


def _ends_sentence(line):
    """True when a display line ends a sentence, e.g. "…です。" or "…です。」"."""
    core = line.rstrip(" 　")
    while core and core[-1] in CLOSERS:
        core = core[:-1]
    if not core:
        return False
    return core[-1] in SENTENCE_END or (core[-1] == "." and len(core) > 1 and not _is_digit(core[-2]))


def _pack(blocks, lines, dense):
    """Pages of entries (line, block, row, span); a blank separator is ("", None, None, None).

    Normal packing keeps a list item, and any paragraph that fits one page, whole on one page
    unless it can be cut at the end of a sentence; a longer paragraph continues on the next page,
    cut at a sentence end where one is near. It never leaves one line of a paragraph alone at the
    end or start of a page, and keeps blank lines between blocks. Dense packing fills every line,
    for when the normal layout needs more pages than there are slots.
    """
    pages, cur = [], []

    def flush():
        while cur and cur[-1][1] is None:
            cur.pop()
        if cur:
            pages.append(list(cur))
        cur.clear()

    def sentence_cut(entries, i, take, low):
        """The largest cut in [low, take] that ends a sentence, or None."""
        for cut in range(take, low - 1, -1):
            if cut >= 1 and _ends_sentence(entries[i + cut - 1][0]):
                return cut
        return None

    for bi, block in enumerate(blocks):
        entries = [(line, bi, ri, span) for line, ri, span in block["entries"]]
        sep = 1 if block["gap"] and cur and not dense else 0
        count = len(entries)
        if count + sep <= lines - len(cur):
            if sep:
                cur.append(("", None, None, None))
            cur.extend(entries)
            continue
        if not dense and cur and count <= lines:
            room = lines - len(cur) - sep
            cut = None if block["item"] or room < 2 else sentence_cut(entries, 0, min(room, count - 1), 2)
            if cut is None:
                flush()
                cur.extend(entries)
                continue
        i = 0
        while i < count:
            room = lines - len(cur) - sep
            if room <= 0 or (not dense and cur and room == 1 and count - i > 1):
                flush()
                sep = 0
                continue
            take = min(room, count - i)
            if not dense and i + take < count:
                # Prefer ending the page at a sentence end up to 2 lines earlier.
                take = sentence_cut(entries, i, take, max(2, take - 2)) or take
                if count - i - take == 1 and take >= 2:
                    take -= 1
            if sep:
                cur.append(("", None, None, None))
                sep = 0
            cur.extend(entries[i:i + take])
            i += take
            if i < count:
                flush()
    flush()
    return pages


def _page_text(entries, blocks):
    """The part of the source text that a page's entries show, or None when a line has no span."""
    segments = []
    for line, bi, ri, span in entries:
        if bi is None:
            segments.append(None)
            continue
        if span is None:
            return None
        if segments and segments[-1] is not None and segments[-1][:2] == [bi, ri]:
            segments[-1][3] = span[1]
        else:
            segments.append([bi, ri, span[0], span[1]])
    return "\n".join("" if seg is None else blocks[seg[0]]["rows"][seg[1]][seg[2]:seg[3]] for seg in segments)


def _rewrap(text, width, fallback):
    """text wrapped again for another body (px or per-line shape), or fallback when it needs more room."""
    if text is None:
        return fallback
    wide = "\n".join(wrap_lines(text, width))
    if len(wide.split("\n")) <= FULL_LINES and len(wide.encode("utf-8")) <= TEXT_BYTES:
        return wide
    return fallback


def expanded_pages(text, width):
    """Preserve the whole standalone detail across seven-line, 480-byte native payloads."""
    pages, lines, size = [], [], 0
    for row in wrap_lines(text, width):
        for part in _byte_pieces(row, TEXT_BYTES):
            n = len(part.encode("utf-8"))
            if len(lines) == FULL_LINES or size + bool(lines) + n > TEXT_BYTES:
                pages.append("\n".join(lines))
                lines, size = [], 0
            size += bool(lines) + n
            lines.append(part)
    if lines:
        pages.append("\n".join(lines))
    return pages


def _page_detail(entries, blocks, card, width=EXP_BODY_W):
    """The same part of the text, wrapped again for the 468 px Expanded body (7 lines at most)."""
    return _rewrap(_page_text(entries, blocks), width, card)


def paginate(text=None, items=None, pages_max=None, width=BODY_W, lines=FULL_LINES, shape=None, exp_shape=None,
             keep_source=False):
    """Split text (or a list of items) into pages that each fit one widget body without loss.

    Returns (pages, needed): pages are {"card", "detail"} with at most `lines` lines, each line at
    most `width` px (card, BODY_W = 244 by default) or exp_shape (detail, EXP_BODY_W = 468 by default)
    and every body within TEXT_BYTES. needed is the
    page count of the whole text; when it exceeds pages_max, the last kept page ends in "…".

    Pages for a board with an avatar are cut at the narrow width beside it (width=WRAP_W) and then
    wrapped again around the avatar: shape=CARD_SHAPE for the card, exp_shape=EXP_SHAPE for the
    detail. Every line then fits its own row, and also the full-width body of a v0.2 widget.
    """
    blocks = _page_blocks(text or "", items)
    for block in blocks:
        block["entries"] = _block_entries(block, width)
    raw = _pack(blocks, lines, dense=False)
    if pages_max is not None and len(raw) > pages_max:
        raw = _pack(blocks, lines, dense=True)
    needed = len(raw)
    if pages_max is not None and needed > pages_max:
        raw = raw[:pages_max]
    card_at = width_at(shape or width)
    pages = []
    for i, entries in enumerate(raw):
        source = _page_text(entries, blocks)
        card = "\n".join(line for line, *_ in entries)
        if shape is not None:
            card = _rewrap(source, shape, card)
        detail = _rewrap(source, exp_shape or EXP_BODY_W, card)
        if i == len(raw) - 1 and len(raw) < needed:
            card_lines = card.split("\n")
            card_lines[-1] = ellipsize(card_lines[-1], card_at(len(card_lines) - 1))
            # The detail is always shown in the Expanded body, even when it is the card's text.
            detail_lines = detail.split("\n")
            detail_lines[-1] = ellipsize(detail_lines[-1], width_at(exp_shape or EXP_BODY_W)(len(detail_lines) - 1))
            card, detail = "\n".join(card_lines), "\n".join(detail_lines)
        page = {"card": card, "detail": detail}
        # A generated wrap is not an author newline. Retain the original slice so a
        # differently sized native package can lay it out without changing the legacy fields.
        if keep_source and source is not None and not (i == len(raw) - 1 and len(raw) < needed):
            page["page_source"] = source
        pages.append(page)
    return pages, needed


def home_fits(text, width=EXP_BODY_W):
    """True when text shows whole in Home's Expanded body: 7 lines of 468 px (or the width given) within TEXT_BYTES."""
    lines = wrap_lines(text, width, max_lines=FULL_LINES)
    return len(lines) <= FULL_LINES and len("\n".join(lines).encode("utf-8")) <= TEXT_BYTES


_home_fits = home_fits


def _sentence_cut(text, pos):
    """True when text may be split at pos: after a sentence end ("。", "！", "。」") or at a paragraph break."""
    if pos <= 0 or pos >= len(text) or text[pos] in CLOSERS or text[pos] in SENTENCE_END:
        return False
    return text[pos] == "\n" or text[pos - 1] == "\n" or _ends_sentence(text[:pos])


def split_home(text, width=EXP_BODY_W):
    """Split a reply that Home's Expanded view cannot show whole into (head, rest).

    head is the longest leading part that fits Home's 7 lines of 468 px (the v0.4.0 left column, or
    the width given) within TEXT_BYTES, ended at a sentence end when one lies within its last 2 lines; rest is
    everything after it. Text that fits, or that cannot be split, comes back as (text, "").
    """
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ").strip()

    def home_fits(part):
        return _home_fits(part, width)

    if home_fits(text):
        return text, ""
    ends, pos = [], 0
    for line in wrap_lines(text, width, max_lines=FULL_LINES + 1)[:FULL_LINES]:
        if line:
            found = text.find(line, pos)
            if found < 0:
                break
            pos = found + len(line)
        ends.append(pos)
    count = next((n for n in range(len(ends), 0, -1) if ends[n - 1] and home_fits(text[:ends[n - 1]])), 0)
    if not count:
        return text, ""
    hard = ends[count - 1]
    if count < len(ends):
        # The next line does not fit whole (480 bytes); keep as much of it as fits, between words.
        low, high = hard, ends[count]
        while low < high:
            mid = (low + high + 1) // 2
            if home_fits(text[:mid]):
                low = mid
            else:
                high = mid - 1
        while low > hard and (_atomic_pair(text, low) or _attached(text[low]) or text[low] in NO_START
                              or text[low - 1] in NO_END):
            low -= 1
        hard = low
    low = ends[count - 3] if count > 2 else 1
    cut = next((p for p in range(hard, low - 1, -1) if _sentence_cut(text, p) and home_fits(text[:p])), hard)
    head, rest = text[:cut].rstrip(" 　\n"), text[cut:].lstrip(" \n")
    return (head, rest) if head and rest else (text, "")


def _spare(state):
    """A free slot that shows nothing of its own: empty, or a page of an earlier voice reply."""
    board = state["boards"].get("brief") or {}
    return state["mode"] == "brief" and (bool(board.get(VOICE_PAGE))
                                         or board.get("card", "").strip() in ("", PLACEHOLDER))


def reply_slots(state, before):
    """Free slots a voice reply may continue on, best first (empty slots and earlier reply pages first).

    Only active slots that are exactly as they were when the voice turn began (before: {slot: state})
    qualify, so a slot that the agent (or anyone) wrote during the turn is never overwritten.
    """
    if not before:
        return []
    live = activity_of(state["activity"])
    spare, other = [], []
    for slot in FREE:
        current = state["slots"][str(slot)]
        if live[slot]["active"] and slot in before and current == before[slot]:
            (spare if _spare(current) else other).append(slot)
    return spare + other


def lead(tail, text):
    """A footer that starts with tail, so a narrow view cuts the text after it, never the tail."""
    return f"{tail} · {text}" if text else tail


def split_body(text):
    """A body fitted to CARD_SHAPE / EXP_SHAPE as (the full-width top lines, the lines beside the avatar)."""
    lines = text.split("\n") if text else []
    return "\n".join(lines[:WRAP_TOP_LINES]), "\n".join(lines[WRAP_TOP_LINES:])


# Only a manually entered final line with a known signing tag. Bare agent names
# in the body, quotations, dates and other uses of 夜 are ordinary text.
TRAILING_SIGNATURE = re.compile(r"(?:\r?\n[ \t　]*)+(?:Muse|Orca)[ \t　]+夜[ \t　]*(?:\r?\n[ \t　]*)*\Z")


def common_note(note, page):
    return TRAILING_SIGNATURE.sub("", split_footer(note, page)[0])


class CanvasRenderer:
    def __init__(self, store, news, tasks, clock=time.time, avatars=None, *, home_show_question=True):
        self.store, self.news, self.tasks, self.clock = store, news, tasks, clock
        self._avatars = avatars
        self.home_show_question = home_show_question

    @property
    def avatars(self):
        """The avatar library (assets/avatars by default; read again whenever a file changes)."""
        return self._avatars or avatar_library()

    def contents(self, state, mode, fetch=True, slot=NOTICE_SLOT, common=False, card_lines=5, inset_body=False):
        now = self.clock()
        body_w = INSET_CARD_SHAPE[0] if inset_body else COMMON_CARD_W
        detail_w = INSET_DETAIL_W if inset_body else COMMON_DETAIL_W
        sizes = (body_w, detail_w, card_lines) if common else ()
        updated = state["updated"]
        if mode == "news":
            news = self.news.get(state["category"], fetch=fetch)
            board = news_board(news, state["category"], *sizes)
            updated = max(updated, news["at"])
        elif mode == "tasks":
            tasks = self.tasks()
            board = task_board(tasks, *sizes)
            if tasks:
                updated = max(updated, tasks.get("at", updated))
        elif mode in ("nav", "slack") and not state.get(mode):
            board = unset_board(mode)
        elif mode == "nav":
            board = nav_board(state["nav"], now, *sizes)
        elif mode == "slack":
            board = slack_board(state["slack"], *sizes)
        elif mode == TILES:
            board = {"title": TILES_TITLE, "card": "", "detail": "", "footer": "", "icon": "none"}
        else:
            board = {"title": HOME_TITLE if slot == NOTICE_SLOT else "メモ", "card": "", "detail": "",
                     "footer": "", "icon": "none"}
        override = state["boards"].get(mode, {})
        # A hand-written field replaces every computed variant of it.
        for key, variant in (("title", "exp_title"), ("footer", "exp_footer")):
            if key in override:
                board.pop(variant, None)
        live_icon = board["icon"]
        board.update(override)
        if board["icon"] == "none":
            # "none" keeps working as an input but means "no special icon": the mode's own shows.
            board["icon"] = live_icon if live_icon != "none" else MODE_ICONS[mode]
        if mode == "brief":
            if board.get("card", "").strip() in ("", PLACEHOLDER):
                if slot == NOTICE_SLOT:
                    board["card"] = overview(state, self.tasks())
                else:
                    board["card"] = empty_slot_text(slot)
                    board["empty"] = True
                    if "detail" not in override:
                        board["detail"] = ""
                    if "title" not in override:
                        board["title"] = EMPTY_TITLE
                if board.get("footer") == REPLY_HINT:
                    board["footer"] = ""
            # Kept for `openwidgets show`; Expanded no longer renders the history (all 7 lines are detail).
            board["history"] = list(state.get("history") or [])[-2:]
        elif mode == TILES and not board.get("card", "").strip():
            # The text an older widget's Card shows (never blank): the detail, else a note.
            board["card"] = board.get("detail", "").strip() or TILES_NOTE
        board["updated"] = updated
        if not board.get("detail"):
            board["detail"] = board["card"]
        return board

    def widget(self, mode=None, slot=NOTICE_SLOT, wrap=False, side=False, tiles=False, common=False,
               continued_card=False, inset_body=False):
        """Return the bindings that the requested package declares.

        common selects the 0.6.0-or-newer exported geometry and its single tiled Expanded image.
        continued_card selects the 0.6.1 body flow (five full rows, then two rows beside the avatar).
        inset_body selects the 0.6.3 body widths for both computed and owner-written text.
        Without either, the historic 0.4 response has 22 keys, except for the 0.5.1 tile contract.

        wrap=True when the polling widget has the avatar layout (X-EvenHub-Plugin-Version 0.3.0 or
        later), side=True when it also has the side image (0.4.0 or later). On the glasses an image
        container blacks out every text container it overlaps, whatever its zOrderIndex and whether it
        holds a picture, a transparent PNG or nothing.
        So the text never shares a pixel with an image container of the polling widget's layout, with
        or without a picture in it:

          widget                 body                                footer          clear of
          v0.4.0 and later       card_side_body (7 x 244, x10-254)   card_wrap_foot  side image, avatar (x262)
          v0.3.x                 card_wrap_top + _low (L, 332 / 244) card_wrap_foot  avatar (x262, y200)
          older / no header      card_full (7 x 332)                 card_footer     (no image beside it)

        (Expanded the same with exp_*: 468 px beside exp_side / exp_avatar at x486, the L 556 / 468.)
        Every other text container is "" and every picture not shown is a fully transparent PNG, so
        nothing earlier is left behind. The body never goes blank before the phone updates the apps.
        A picture that cannot be read now (a removed file) is treated as absent.

        tiles=True when the widget has the v0.5.1 tile Card (X-EvenHub-Plugin-Version exactly 0.5.1; 0.5.2–0.5.x
        are the v0.4.0 layout again and get the 22 containers above):
        exactly the 19 containers of that layout, card_tile_0..3 (100 x 100 each, the middle 200 x 200;
        see canvas_tiles), card_header / card_meta / card_full / card_footer and the 11 exp_* of v0.4.0.
        In mode "tiles" with stored pictures the tiles show those and the 4 Card texts are ""; otherwise
        the tiles are cleared ("") and the Card shows the full-width body (7 x 332) and footer, as the v0.2
        layout did (that Card has no icon, side image or avatar). Expanded is the v0.4.0 one in every mode.
        On the glasses the tiles still black out that text where they overlap it (cleared or not, whatever the
        zOrderIndex).
        """
        if tiles:
            wrap = side = True
        state = self.store.snapshot(slot)
        mode = state["mode"] if mode is None else mode
        if mode not in MODES:
            raise ValueError("Invalid mode")
        continued_card = continued_card or inset_body
        common = common or continued_card
        card_shape = INSET_CARD_SHAPE if inset_body else COMMON_CARD_SHAPE
        detail_w = INSET_DETAIL_W if inset_body else COMMON_DETAIL_W
        board = self.contents(state, mode, slot=slot, common=common, card_lines=7 if continued_card else 5,
                              inset_body=inset_body)
        title = board["title"]
        # Home keeps the original headers; a free slot leads with its number (①-④) and drops the
        # "掲示板" label, which says nothing there.
        prefix = "" if slot == NOTICE_SLOT else CIRCLED[slot]
        if mode != "brief":
            label = LABELS[mode]
        elif slot != NOTICE_SLOT:
            label = ""
        else:
            label = "通知" if state.get("notice") else LABELS[mode]
        exp_title = board.get("exp_title") or (title if label in title else " · ".join(v for v in (label, title) if v))
        page = board.get("page", "")
        meta = stamp(board["updated"], self.clock())
        footer = board.get("footer", "")
        if not self.home_show_question and slot == NOTICE_SLOT and mode == "brief" and not board.get("authored_footer"):
            cue = home_question_cue(footer)
            if cue is not None:
                board["exp_footer"] = cue
        # Owner-written text may be an item list; computed boards already fit their own lines.
        override = state["boards"].get(mode, {})
        owned = {key: mode == "brief" or key in override for key in ("card", "detail")}
        if common:
            return self.common(board, state, mode, prefix, exp_title, owned, continued_card, card_shape, detail_w)
        exp_footer = board.get("exp_footer", footer)
        # Both views carry the same 24 px header icon and, bottom right, the same 80 px avatar.
        icon = image_value(board["icon"])
        avatar = self.avatars.image_value(board.get("avatar")) if wrap or side else None
        picture = side_value(board.get("side_image")) if side else None
        response = {
            "card_img": icon, "card_header": header(title, HEAD_W, prefix, page), "card_meta": meta,
            "card_full": "", "card_footer": "",
            "card_avatar": avatar or self.avatars.blank,
            "card_wrap_top": "", "card_wrap_low": "", "card_wrap_foot": "",
            "card_side": picture or SIDE_BLANK, "card_side_body": "",
            "exp_img": icon, "exp_header": header(exp_title, EXP_HEAD_W, prefix, page), "exp_meta": meta,
            "exp_full": "", "exp_footer": "",
            "exp_avatar": avatar or self.avatars.blank,
            "exp_wrap_top": "", "exp_wrap_low": "", "exp_wrap_foot": "",
            "exp_side": picture or SIDE_BLANK, "exp_side_body": "",
        }
        if side:
            # v0.4.0: the left column and the footer beside the pictures, always (8 px clear of x262 / x486).
            response.update(card_side_body=fit_lines(board["card"], SIDE_W, FULL_LINES, items=owned["card"]),
                            card_wrap_foot=single(footer, WRAP_W),
                            exp_side_body=fit_lines(board["detail"], EXP_SIDE_W, FULL_LINES, items=owned["detail"]),
                            exp_wrap_foot=single(exp_footer, EXP_WRAP_W))
        elif wrap:
            # v0.3.x: L shape around the avatar's container, always: full-width lines above it, narrower
            # lines and the footer beside it.
            card_top, card_low = split_body(fit_lines(board["card"], CARD_SHAPE, FULL_LINES, items=owned["card"]))
            exp_top, exp_low = split_body(fit_lines(board["detail"], EXP_SHAPE, FULL_LINES, items=owned["detail"]))
            response.update(card_wrap_top=card_top, card_wrap_low=card_low, card_wrap_foot=single(footer, WRAP_W),
                            exp_wrap_top=exp_top, exp_wrap_low=exp_low, exp_wrap_foot=single(exp_footer, EXP_WRAP_W))
        else:
            # No image container beside the body: the full-width 7 lines, exactly as in the v0.2 layout.
            response.update(card_full=fit_lines(board["card"], FULL_W, FULL_LINES, items=owned["card"]),
                            card_footer=single(footer, FULL_W),
                            exp_full=fit_lines(board["detail"], EXP_W, FULL_LINES, items=owned["detail"]),
                            exp_footer=single(exp_footer, EXP_W))
        if tiles:
            stored = board.get(TILES) if mode == TILES else None
            if has_images(stored):
                card = dict.fromkeys(TILE_CARD_TEXTS, "")
            else:
                card = {"card_header": response["card_header"], "card_meta": meta,
                        "card_full": fit_lines(board["card"], FULL_W, FULL_LINES, items=owned["card"]),
                        "card_footer": single(footer, FULL_W)}
            # Only the v0.5.1 layout's own containers: nothing the widget does not declare.
            response = {**dict(zip(TILE_KEYS, card_tiles(stored))), **card,
                        **{key: value for key, value in response.items() if key.startswith("exp_")}}
        return {key: value if key in TILE_KEYS or key.endswith(("_img", "_avatar", "_side")) else clip(value, TEXT_BYTES)
                for key, value in response.items()}

    def common(self, board, state, mode, prefix, exp_title, owned, continued_card, card_shape, detail_w):
        avatar, heading, crops = art_images(board, self.avatars, mode)
        override = state["boards"].get(mode, {})
        page = board.get("page", "")
        writer = override.get("editor", legacy_editor(override))
        if mode in ("nav", "slack") and not override.keys() & (*TEXT_FIELDS, "author", "editor"):
            writer = state.get(mode + "_editor", "")
        footer = common_note(board["footer"], page) if "footer" in override else board.get("footer", "")
        exp_footer = common_note(board["exp_footer"], page) if "exp_footer" in override else board.get("exp_footer", footer)
        summary = board["card"]
        detail = board["detail"]
        if mode == TILES and summary == TILES_NOTE:
            summary = detail = "図版は展開して表示" if heading else "画像は未設定です"
        source = board.get("page_source", "")
        # Spread pages may contain generated line breaks. Only a final page whose
        # original source contains the signing line can establish a legacy signature.
        if not page or (re.fullmatch(r"(\d+)/\1", page) and TRAILING_SIGNATURE.search(source)):
            if owned["card"]:
                summary = TRAILING_SIGNATURE.sub("", summary)
            if owned["detail"]:
                detail = TRAILING_SIGNATURE.sub("", detail)
            source = TRAILING_SIGNATURE.sub("", source)
        card_fallback = summary
        if page and detail_w == INSET_DETAIL_W and source:
            summary = detail = source
        shape = card_shape if continued_card else COMMON_CARD_W
        rows = len(card_shape) if continued_card else 5
        if len(wrap_lines(summary, shape, rows)) > rows:
            summary = "\n".join(line for line in summary.splitlines() if line.strip())
        # Wrap once so kinsoku, item priority, byte limits and ellipses span the two boxes.
        lines = fit_lines(summary, shape, rows, items=owned["card"]).split("\n")
        card_top = "\n".join(lines[:5])
        card_foot = "\n".join(lines[5:]) if continued_card else single(footer, 242)
        # Older stored pages sometimes have explicit wraps for the old 468 px Expanded.
        # Their equivalent 244 px Card lines are a lossless fallback for the same page.
        if page and not home_fits(detail, detail_w) and home_fits(card_fallback, detail_w):
            detail = card_fallback
        meta = page if page and page != "1/1" else ""
        if detail_w == INSET_DETAIL_W and not page and not home_fits(detail, detail_w):
            # Use the board write time, shared by every poller. Reading never writes a cursor.
            pages = expanded_pages(detail, detail_w)
            epoch = board.get("written_at", state["updated"] if owned["detail"] else board["updated"])
            index = int(max(0, self.clock() - epoch) // 60) % len(pages)
            detail, meta = pages[index], f"{index+1}/{len(pages)}"
        else:
            detail = fit_lines(detail, detail_w, 7, items=owned["detail"])
        if continued_card:
            # Keep source notes, route steps and continuation hints with the detail when they fit.
            # A full detail page takes precedence over the optional note.
            # Keep as much of the existing one-line source note as before. It may
            # take two rows at the new width when the body has that space.
            note = single(exp_footer, COMMON_DETAIL_W)
            if detail_w != COMMON_DETAIL_W and text_px(note) > detail_w:
                note = "\n".join(wrap_lines(note, detail_w))
            if note and note not in detail.splitlines():
                with_note = "\n".join(part for part in (detail, note) if part)
                if home_fits(with_note, detail_w):
                    detail = with_note
                else:
                    # A full detail page still needs its destination when free slots are nonconsecutive.
                    next_slot = re.search(r"Next: Slot ([1-4])\b", exp_footer)
                    if next_slot:
                        destination = "→" + CIRCLED[int(next_slot[1])]
                        compact = meta + destination
                        meta = compact if text_px(compact) <= 78 else destination
                    elif "Truncated" in exp_footer and not meta:
                        meta = "会話へ"
        updated = board.get("written_at", board["updated"]) if mode in ("brief", TILES) else board["updated"]
        if mode == "brief" and state.get("notice"):
            updated = state["notice"].get("at", updated)
        time_label = ""
        if updated and not board.get("empty"):
            time_label = datetime.fromtimestamp(updated, JST).strftime("%m/%d %H:%M")
        byline = time_label + " · " + writer.capitalize() if time_label and writer in EDITORS else time_label
        return {
            "card_header": header(board["title"], COMMON_CARD_W, prefix),
            "card_side_body": card_top,
            "card_wrap_foot": card_foot, "card_byline": byline,
            "card_avatar": avatar, "exp_header": header(exp_title, COMMON_DETAIL_W, prefix),
            "exp_side_body": detail,
            "exp_wrap_foot": byline, "exp_meta": single(meta, 78), "exp_art_heading": "",
            **dict(zip(ART_KEYS, crops)),
        }

    def summaries(self, fetch=True, slots=None, boards=None):
        """One compact row per slot for `openwidgets show` and the Even AI context."""
        slots = slots or self.store.slots()
        live = self.store.activity()
        now = self.clock()
        rows = []
        for slot in SLOTS:
            state = slots[slot]
            board = (boards or {}).get(slot) or self.contents(state, state["mode"], fetch, slot=slot)
            seen = live[slot]["last_seen"]
            row = {"slot": slot, "role": "notice" if slot == NOTICE_SLOT else "free",
                   "state": live[slot]["state"], "active": live[slot]["active"], "forced": live[slot]["forced"],
                   "last_seen": seen, "seen_ago": ago(now - seen) if seen is not None else "",
                   "mode": state["mode"], "title": clip(board["title"], 100),
                   "summary": clip(flatten(board["card"]), 160),
                   "page": board.get("page", ""), "empty": bool(board.get("empty")),
                   "avatar": board.get("avatar", NO_AVATAR),
                   "side_image": describe_side(board.get("side_image", NO_SIDE)),
                   "tiles": describe_tiles(board.get(TILES)) if state["mode"] == TILES else "none",
                   "updated": board["updated"]}
            rows.append(row)
        return rows

    def voice_context(self, fetch=True):
        slots = self.store.slots()
        state = slots[NOTICE_SLOT]
        mode = state["mode"]
        board = self.contents(state, mode, fetch)
        context = {"モード": mode, "タイトル": clip(board["title"], 100), "Card": clip(board["card"], 210)}
        if board["detail"] and board["detail"] != board["card"]:
            context["Expanded"] = clip(board["detail"], 350)
        context["更新"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(board["updated"]))
        context["上の詳細"] = "Home（通知・返答）"
        labels = {"active": "有効", "inactive": "オフ", "never": "未接続"}
        rows, active = [], []
        for row in self.summaries(fetch, slots, {NOTICE_SLOT: board}):
            if row["slot"] in DYNAMIC and row["active"]:
                active.append(row["slot"])
            state_text = labels[row["state"]] + (f"・{row['seen_ago']}受信" if row["seen_ago"] else "")
            if row["forced"]:
                state_text += "・手動"
            entry = {"スロット": slot_label(row["slot"]), "指定": f"--slot {row['slot']}",
                     "用途": "通知・返答" if row["role"] == "notice" else "自由", "稼働": state_text}
            if row["empty"]:
                entry["表示"] = "Empty"
            else:
                entry.update({"モード": row["mode"], "タイトル": clip(row["title"], 60),
                              "要約": clip(row["summary"], 90)})
                if row["page"]:
                    entry["ページ"] = row["page"]
            rows.append(entry)
        context["全スロット"] = rows
        context["有効な自由スロット"] = active or "なし（spread は Slot 1〜4 へ配置）"
        return "【OpenWidgets の表示データ】\n" + json.dumps(context, ensure_ascii=False)

    def reply(self, notify, before=None, editor=None):
        """Queue a voice reply's notification and show the reply on Home, as `notify` alone would.

        editor ("orca" for the bridge's voice replies) puts that editor's normal face on Home and on
        every continuation page, unless notify gives its own avatar (as `update` does).

        When the reply does not fit Home's Expanded view (7 lines of the 468 px left column, TEXT_BYTES), Home shows
        the first part with "Next: Slot N" and the rest goes to free slots, one page each ("2/3"),
        chosen by reply_slots(): active and unchanged since `before` (the free slots when the voice
        turn began). Other free slots keep what they show. With no such slot Home shows the reply cut,
        with a "Truncated · see chat" footer. The notification always carries the whole reply.
        """
        keys(notify, ("title", "body", "footer", "author", "avatar", "side_image", "expanded_image"))
        body = string(notify.get("body"), required=True)[:NOTICE_BODY_CHARS]
        if "side_image" in notify:
            notify = {**notify, "side_image": validate_side(notify["side_image"])}
        validate_avatar(notify.get("avatar", NO_AVATAR))
        face = editor_face(editor) if editor is not None else None
        # Choose the Home/continuation break for the narrowest supported Expanded body.
        room = INSET_DETAIL_W
        if home_fits(body, room):
            result = self.store.update({"notify": notify, **({"editor": editor} if editor is not None else {})},
                                       voice_reply=True)
            result.update(continued=[], pages=1, pages_needed=1, truncated=False)
            return result
        title = string(notify.get("title", ""))[:100] or "通知"
        question = string(notify.get("footer", ""), 400)
        head, rest = split_home(body, room)
        prepared = {**notify, "expanded_image": prepare_artwork(notify["expanded_image"])} if "expanded_image" in notify else notify

        def apply(s, now):
            self.store.queue_notice(s, prepared, now, face=face, editor=editor, voice_reply=True)
            home = s["slots"][str(NOTICE_SLOT)]["boards"]["brief"]
            targets = reply_slots(s, before) if rest else []
            if not targets:
                home["footer"] = lead(CUT_MARK, question)
                return {"ok": True, "pending": len(s["queue"]), "continued": [], "pages": 1,
                        "pages_needed": 1 + bool(rest), "truncated": True}
            pages, needed = paginate(rest, pages_max=len(targets), exp_shape=COMMON_DETAIL_W, keep_source=True)
            # A slightly narrower Home may leave one extra line for its continuation.
            # If that would replace an occupied board, first try tighter line breaks in the
            # previous/empty slot. The 244 px card remains readable by every legacy package.
            if needed > 1 and any(not _spare(s["slots"][str(slot)]) for slot in targets[1:len(pages)]):
                dense = "\n".join(wrap_lines(rest, BODY_W, max_lines=FULL_LINES, dense=True))
                if len(dense.splitlines()) <= FULL_LINES and len(dense.encode()) <= TEXT_BYTES:
                    pages = [{"card": dense, "detail": _rewrap(rest, COMMON_DETAIL_W, dense), "page_source": rest}]
                    needed = 1
            used = sorted(targets[:len(pages)], key=SLOTS.index)
            total = 1 + needed
            home.update(card=head, detail=head, footer=lead("Next: " + slot_label(used[0]), question),
                        page=f"1/{total}")
            for i, (slot, page) in enumerate(zip(used, pages)):
                if i + 1 < len(pages):
                    tail = "Next: " + slot_label(used[i + 1])
                else:
                    tail = f"Truncated ({total} pages)" if needed > len(pages) else ""
                st = s["slots"][str(slot)]
                st["mode"], st["updated"] = "brief", now
                st["boards"]["brief"] = {"title": title, **page,
                                         "footer": lead(tail, question) if tail else question, "icon": "brief",
                                         "page": f"{i + 2}/{total}", VOICE_PAGE: True, "written_at": now}
                if editor:
                    st["boards"]["brief"]["editor"] = editor
                # The continuation pages show the reply's avatar, as Home does.
                if home.get("author"):
                    st["boards"]["brief"]["author"] = home["author"]
                shown = home.get("avatar")
                if shown:
                    st["boards"]["brief"]["avatar"] = shown
            return {"ok": True, "pending": len(s["queue"]), "continued": used, "pages": 1 + len(pages),
                    "pages_needed": total, "truncated": needed > len(pages)}
        return self.store.transaction(apply)

    def spread(self, payload):
        """Split long text or many items over free slots, one page per slot, with "1/3" page marks.

        "editor" ("muse" / "orca") puts that editor's normal face on every page (and on Home for
        "notify") unless the spread (or the notification) gives its own avatar.
        """
        keys(payload, ("spread", "notify", "editor"))
        face = editor_face(payload["editor"]) if "editor" in payload else None
        spec = payload["spread"]
        keys(spec, ("title", "text", "items", "slots", "rest", "footer", "icon", "avatar", "side_image", "author", "expanded_image"))
        if ("text" in spec) == ("items" in spec):
            raise ValueError("Give text or items")
        text, items = spec.get("text"), spec.get("items")
        if text is not None:
            text = string(text, SPREAD_TEXT_BYTES, required=True)
        else:
            if not isinstance(items, list) or not 0 < len(items) <= SPREAD_ITEMS:
                raise ValueError("Invalid items")
            items = [string(item, 2000, required=True) for item in items]
            if len("\n".join(items).encode("utf-8")) > SPREAD_TEXT_BYTES:
                raise ValueError("Items too long")
        title = string(spec.get("title", ""), 400)
        footer = string(spec.get("footer", ""), 400)
        icon = spec.get("icon", "brief")
        validate_icon(icon)
        avatar = validate_avatar(spec["avatar"]) if "avatar" in spec else (face or NO_AVATAR)
        side = validate_side(spec.get("side_image", NO_SIDE))
        author = string(spec.get("author", ""), 128)
        art = prepare_artwork(spec["expanded_image"]) if "expanded_image" in spec else None
        rest = spec.get("rest", "auto")
        if rest not in REST:
            raise ValueError("Invalid rest")
        if "slots" in spec:
            targets, auto, fallback = parse_slots(spec["slots"]), False, False
        else:
            (targets, fallback), auto = self.store.active_dynamic(), True
        if not targets:
            raise ValueError("No free slot to use")
        # Preserve the historic 244/385 px payload and its source for the inset layout.
        pages, needed = paginate(text, items, pages_max=len(targets), exp_shape=COMMON_DETAIL_W, keep_source=True)
        footer_w = FOOT_W
        truncated = needed > len(pages)
        boards = []
        for i, page in enumerate(pages):
            if i + 1 < len(pages):
                tail = "Next: " + slot_label(targets[i + 1])
            else:
                tail = f"Truncated ({needed} pages)" if truncated else ""
            board = {"title": title, **page,
                     "footer": join_fit(footer, tail, footer_w), "icon": icon, "page": f"{i + 1}/{needed}"}
            if avatar != NO_AVATAR:
                board["avatar"] = avatar
            if side != NO_SIDE:
                board["side_image"] = side
            if author:
                board["author"] = author
            if art is not None:
                board["expanded_image"] = art
            boards.append(board)
        result = self.store.write_pages(targets, boards, rest, payload.get("notify"), face, payload.get("editor"))
        result.update(targets=targets, pages=len(pages), pages_needed=needed, truncated=truncated,
                      auto=auto, fallback=fallback)
        return result
