"""Single-owner OpenWidgets state for five dashboard widgets. All mutations are copy-on-write and atomic.

Home ("home", the OpenWidgets Home widget) is the notification and reply slot: every notification
also becomes its board. Slots 1-4 (OpenWidgets 1-4) are free slots, each with its own mode and
boards. Earlier files are migrated on load: the single-slot file (one board at the top level)
becomes Home, and the version 2 file that numbered the slots 1-5 is renumbered to Home and 1-4.
"""
import copy
import hashlib
import json
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path

from canvas_avatars import EDITORS, NONE as NO_AVATAR, editor_face, validate_avatar
from canvas_artwork import prepare as prepare_artwork
from canvas_side import NONE as NO_SIDE, validate_side
from canvas_images import DIRECTIONS, validate_icon
from canvas_tiles import (has_images as has_tiles, prepare as prepare_tile_set, stored as stored_tiles,
                          summary as tile_summary, upgrade as upgrade_tiles)

# "tiles" (v0.5.1) shows four 100 x 100 pictures in the middle of the Card of a v0.5.1 widget (see
# canvas_tiles); older widgets, and Expanded, show the board's text.
MODES = ("brief", "news", "tasks", "nav", "slack", "tiles")
# The earlier initial board text; treated as an empty board wherever it is still stored.
PLACEHOLDER = "ないすさんへの連絡をここに表示します。"
TEXT_FIELDS = ("title", "card", "detail", "footer")
FIELDS = (*TEXT_FIELDS, "icon")
DAY = 86400
QUEUE_TTL = 7 * DAY
BINDING_TTL = 30 * DAY
VERSION = 3
HOME = "home"
# Home first, then the free slots; JSON and the state file use "home" and "1".."4" as keys.
FREE = (1, 2, 3, 4)
SLOTS = (HOME, *FREE)
NOTICE_SLOT = HOME
DYNAMIC = FREE
# Version 2 numbered the slots 1-5: slot 1 was Home and slots 2-5 are now 1-4.
V2_SLOTS = {"1": HOME, "2": "1", "3": "2", "4": "3", "5": "4"}
# Home's default title before the OpenWidgets rename; a stored copy is renamed on migration.
OLD_HOME_TITLE = "連絡掲示板"
HOME_TITLE = "Home"
# Continuation marks that `spread` stored in page footers before the rename, in the old numbering
# (free slots 2-5 as ②-⑤). Only that code wrote them, so they are renamed wherever they are found.
OLD_NEXT = re.compile(r"続き→([②③④⑤])$")
OLD_CUT = re.compile(r"続き省略（全([0-9]+)ページ）$")
SLOT_KEYS = ("mode", "category", "updated", "boards", "history", "nav", "slack")
# "avatar" ("none" or a registered "<char>:<expr>", see canvas_avatars) is the bottom-right picture
# of a board. It belongs to the message it is written with: a write of any of FIELDS without one
# shows the editor's normal face when the request names its editor, and otherwise hides the earlier
# avatar; an avatar alone changes only the picture. An explicit avatar ("none" included) wins.
AVATAR = "avatar"
# "editor" ("muse" or "orca"): who makes the request, given once at its top level (update, slots,
# spread, notify). The openwidgets CLI sends "orca"; the bridge's voice replies are Orca's too.
EDITOR = "editor"
LEGACY_SIGNATURE = re.compile(r"(Muse|Orca)(?:[ \t　]+夜)?")
PAGE_CUE = re.compile(r"Next: Slot [1-4]|Truncated \([0-9]+ pages\)")
# Old Home boards have no footer provenance. Match the one-line voice format exactly,
# including the only two cues the bridge can put before the question on Home.
CUT_MARK = "Truncated · see chat"
NOTIFY_FOOTER_CHARS = 100
HOME_QUESTION = re.compile(rf"(?:(Next: Slot [1-4]|{re.escape(CUT_MARK)}) · )?(Q: \S+(?: \S+)*)")
# "side_image" (v0.4.0, see canvas_side) is the 80 x 100 picture top right, above the avatar: "none",
# a preset ("arrow:right"), a registered "<group>:<name>" or an inline PNG, stored normalized. It
# follows the avatar's rule: a write of any of FIELDS without one hides the earlier picture (no old
# map stays beside new text); a side_image alone changes only the picture.
SIDE = "side_image"
ART = "expanded_image"
PICTURES = (AVATAR, SIDE, ART)
# Mode "tiles" (v0.5.1, see canvas_tiles): "tiles" (4 PNGs) or "image" (one PNG cut into 4), with an
# optional "layout" ("2x2-center", the default; "2x2-full" is accepted and drawn as 2x2-center). They are
# normalized to four 100 x 100 PNGs before any lock is taken and stored as boards["tiles"]["tiles"] =
# {"layout": "2x2-center", "images"}; v0.5.0's 176 x 144 tiles are converted on load (migrate). Unlike
# the pictures above they are the board's content: writing its text keeps them; new tiles, all-empty
# tiles or "clear" replace them.
TILES = "tiles"
TILE_INPUTS = ("tiles", "image", "layout")
# The prepared tiles inside an edit; never a request key (update() checks keys against UPDATE_KEYS).
TILE_SET = "_tiles"
UPDATE_KEYS = ("mode", "category", "clear", "nav", "step", "slack", *FIELDS, "author", *PICTURES, *TILE_INPUTS)
NOTICE_KEYS = ("title", "body", "footer", "author", *PICTURES)
# Liveness is judged against the newest poll of any slot, never against the wall clock: when the
# Even app stops, every slot goes quiet together and the last known set of visible slots is kept.
ACTIVE_WINDOW = 300   # a slot this far behind the newest poll (5 missed 60 s polls) is off
RESUME_GAP = 150      # no poll from any slot for this long means the app was paused
REST = ("auto", "clear", "keep")
# A free-slot board key marking a page that continues a voice reply shown on Home (see
# CanvasRenderer.reply); hand-written text on that board removes it, as it removes "page".
VOICE_PAGE = "voice"
FORCE = ("on", "off", "auto")


class UnboundRecipient(Exception):
    pass


def clip(text, limit=480):
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit-3].decode("utf-8", "ignore") + "…"


def string(value, maximum=4000, *, required=False):
    if not isinstance(value, str) or len(value.encode("utf-8")) > maximum or (required and not value.strip()):
        raise ValueError("Invalid text field")
    return value.strip()


def keys(value, allowed):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError("Invalid object fields")


def parse_slot(value, allowed=SLOTS):
    """A slot from JSON ("home" or 1) or a query string ("home", "Home" or "1")."""
    if isinstance(value, str):
        text = value.strip()
        if text.lower() == HOME:
            value = HOME
        elif text.isdigit() and len(text) == 1:
            value = int(text)
    if not (value == HOME if isinstance(value, str) else type(value) == int) or value not in allowed:
        raise ValueError("Invalid slot")
    return value


def slot_label(slot):
    """How every screen and the CLI name a slot: "Home" or "Slot 1".."Slot 4"."""
    return "Home" if slot == HOME else f"Slot {slot}"


def parse_slots(value, allowed=DYNAMIC):
    """Slots from [1, 2], "1-3", "1,3,4", "home,1-4" or one slot, in slot order without repeats."""
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        text = str(value).replace(" ", "")
        if not text or len(text) > 32:
            raise ValueError("Invalid slots")
        picked = []
        for part in text.split(","):
            low, sep, high = part.partition("-")
            if sep:
                low, high = parse_slot(low, allowed), parse_slot(high, allowed)
                if HOME in (low, high) or low > high:
                    raise ValueError("Invalid slots")
                picked += range(low, high + 1)
            else:
                picked.append(parse_slot(low, allowed))
    elif isinstance(value, list) and 0 < len(value) <= len(SLOTS):
        picked = [parse_slot(item, allowed) for item in value]
    else:
        raise ValueError("Invalid slots")
    return sorted(set(picked), key=SLOTS.index)


def initial_slot(slot, now):
    if slot == NOTICE_SLOT:
        return {
            "mode": "brief", "category": "general", "updated": now,
            # An empty board shows a live overview; the reply hint appears only with a question.
            "boards": {"brief": {"title": HOME_TITLE, "icon": "none"}},
            "history": [],
            # Fixed durations only: a relative "あと N分" would be wrong one poll later.
            "nav": {"title": "サンプル・東京駅", "index": 0, "steps": [
                {"direction": "train", "text": "中央線快速 高尾行に乗車", "departure": "10:15",
                 "platform": "2番線", "remaining": "乗車4分"},
                {"direction": "right", "text": "御茶ノ水で降り、聖橋口へ右", "departure": "", "platform": "",
                 "remaining": "徒歩1分"},
                {"direction": "up", "text": "聖橋を渡って直進", "departure": "", "platform": "", "remaining": "徒歩3分"}]},
            "slack": {"sample": True, "unread": 2, "mentions": [
                {"sender": "佐藤", "channel": "企画", "summary": "原稿の確認をお願いします", "context": "明日の定例で使います。"},
                {"sender": "田中", "channel": "開発", "summary": "リリース準備完了", "context": "チェックリストを更新しました。"}]},
            "notice": None,
        }
    # A free slot starts empty; nav and slack show "not set" until data arrives for this slot.
    return {"mode": "brief", "category": "general", "updated": now, "boards": {}, "history": [],
            "nav": None, "slack": None}


def initial_activity():
    return {"seen": {}, "session": None, "previous": None, "forced": {}}


def initial(now):
    return {"version": VERSION, "slots": {str(n): initial_slot(n, now) for n in SLOTS},
            "activity": initial_activity(), "queue": [], "recipients": {}}


def renumber_v2(state):
    """Version 2 numbered the slots 1-5; Home was 1. Renumber the boards and the liveness records."""
    state["slots"] = {V2_SLOTS[name]: board for name, board in state["slots"].items() if name in V2_SLOTS}
    activity = state.get("activity")
    if isinstance(activity, dict):
        for key in ("seen", "forced"):
            if isinstance(activity.get(key), dict):
                activity[key] = {V2_SLOTS[name]: value for name, value in activity[key].items() if name in V2_SLOTS}
    home = state["slots"].get(HOME)
    brief = home.get("boards", {}).get("brief") if isinstance(home, dict) else None
    if isinstance(brief, dict) and brief.get("title") == OLD_HOME_TITLE:
        brief["title"] = HOME_TITLE


def is_v2(state):
    """A file from before Home: slots keyed "1".."5" (version 2, or no version yet)."""
    slots = state.get("slots")
    version = state.get("version", 2)
    return (isinstance(slots, dict) and HOME not in slots and type(version) == int and version <= 2
            and any(name in V2_SLOTS for name in slots))


def renew_page_footers(state):
    """Rewrite stored "続き→③" / "続き省略（全Nページ）" page footers as "Next: Slot 2" / "Truncated (N pages)"."""
    changed = False
    for slot in FREE:
        current = state["slots"].get(str(slot))
        boards = current.get("boards") if isinstance(current, dict) else None
        board = boards.get("brief") if isinstance(boards, dict) else None
        footer = board.get("footer") if isinstance(board, dict) and "page" in board else None
        if not isinstance(footer, str):
            continue
        found = OLD_NEXT.search(footer)
        if found:
            tail = f"Next: Slot {'②③④⑤'.index(found.group(1)) + 1}"
        else:
            found = OLD_CUT.search(footer)
            if not found:
                continue
            tail = f"Truncated ({found.group(1)} pages)"
        head = footer[:found.start()]
        head = head[:-3] if head.endswith(" · ") else head
        # Imported here: canvas_render imports this module. The head is shortened so the tail fits.
        from canvas_render import FOOT_W, join_fit
        board["footer"] = join_fit(head, tail, FOOT_W)
        changed = True
    return changed


def migrate(state, now):
    """Bring a stored state up to Home + slots 1-4. Returns True when anything changed."""
    if not isinstance(state, dict):
        raise ValueError("Invalid canvas state")
    changed = False
    if not isinstance(state.get("slots"), dict):
        # The single-slot file kept the one board at the top level: it becomes Home unchanged.
        state["slots"] = {HOME: {key: state.pop(key) for key in SLOT_KEYS if key in state}}
        changed = True
    elif is_v2(state):
        renumber_v2(state)
        changed = True
    for slot in SLOTS:
        fresh = initial_slot(slot, now)
        current = state["slots"].setdefault(str(slot), fresh)
        if not isinstance(current, dict):
            raise ValueError("Invalid canvas slot")
        for key, value in fresh.items():
            if key not in current:
                current[key] = value
                changed = True
    activity = state.setdefault("activity", initial_activity())
    for key, value in initial_activity().items():
        if key not in activity:
            activity[key] = value
            changed = True
    for key in ("queue", "recipients"):
        if key not in state:
            state[key] = [] if key == "queue" else {}
            changed = True
    if renew_page_footers(state):
        changed = True
    if upgrade_slot_tiles(state):
        changed = True
    if state.get("version") != VERSION:
        state["version"] = VERSION
        changed = True
    return changed


def upgrade_slot_tiles(state):
    """Bring every slot's stored tiles to the v0.5.1 form (four 100 x 100); True when anything changed.

    The v0.5.0 bridge kept "2x2-full" tiles of 176 x 144, which a v0.5.1 Card cannot show; they become the
    same picture fitted into 200 x 200. Tiles that cannot be read are dropped (the board's text stays).
    """
    changed = False
    for slot in SLOTS:
        boards = state["slots"][str(slot)].get("boards")
        board = boards.get(TILES) if isinstance(boards, dict) else None
        if not isinstance(board, dict) or TILES not in board:
            continue
        current = upgrade_tiles(board[TILES])
        if current is board[TILES]:
            continue
        if current is None:
            board.pop(TILES)
        else:
            board[TILES] = current
        changed = True
    return changed


def validate_nav(nav):
    keys(nav, ("title", "index", "steps"))
    steps, index = nav.get("steps"), nav.get("index", 0)
    if not isinstance(steps, list) or not 1 <= len(steps) <= 100 or type(index) != int or not 0 <= index < len(steps):
        raise ValueError("Invalid route or step index")
    clean = []
    for step in steps:
        keys(step, ("direction", "text", "departure", "platform", "remaining"))
        if step.get("direction") not in DIRECTIONS:
            raise ValueError("Invalid direction")
        clean.append(dict(direction=step["direction"], text=string(step.get("text"), required=True),
                          **{key: string(step.get(key, "")) for key in ("departure", "platform", "remaining")}))
    return {"title": string(nav.get("title", "道案内")), "index": index, "steps": clean}


def validate_slack(data):
    keys(data, ("unread", "mentions", "sample"))
    rows, count = data.get("mentions"), data.get("unread")
    if not isinstance(rows, list) or len(rows) > 100 or type(count) != int or not 0 <= count <= 9999999:
        raise ValueError("Invalid unread count or mentions")
    if type(data.get("sample", False)) != bool:
        raise ValueError("Invalid sample flag")
    mentions = []
    for row in rows:
        keys(row, ("sender", "channel", "summary", "context"))
        mentions.append({key: string(row.get(key, ""), required=key != "context")
                         for key in ("sender", "channel", "summary", "context")})
    return {"unread": count, "mentions": mentions, "sample": data.get("sample", False)}


def recipient_key(value):
    if not isinstance(value, str) or not value.strip() or len(value.encode()) > 512:
        raise ValueError("Missing or invalid recipient ID")
    return hashlib.sha256(value.encode()).hexdigest()


def activity_of(activity):
    """Per-slot liveness from the stored poll times: {slot: {"active", "state", "last_seen", "forced"}}.

    A slot is active while it is at most ACTIVE_WINDOW behind the newest poll of any slot. After a
    pause of the whole app (no poll for RESUME_GAP), a slot that has not polled again yet keeps the
    state it had when the app stopped, for ACTIVE_WINDOW after the first poll of the new session.
    """
    seen = activity.get("seen") or {}
    latest = max(seen.values(), default=None)
    session, previous = activity.get("session"), activity.get("previous")
    result = {}
    for slot in SLOTS:
        at = seen.get(str(slot))
        if at is None:
            auto, state = False, "never"
        elif latest - at <= ACTIVE_WINDOW:
            auto, state = True, "active"
        elif (session is not None and previous is not None and at < session
              and latest - session <= ACTIVE_WINDOW and previous - at <= ACTIVE_WINDOW):
            auto, state = True, "active"
        else:
            auto, state = False, "inactive"
        forced = (activity.get("forced") or {}).get(str(slot))
        if forced in ("on", "off"):
            auto, state = forced == "on", "active" if forced == "on" else "inactive"
        result[slot] = {"active": auto, "state": state, "last_seen": at, "forced": forced}
    return result


def notice_board(title, body, footer, avatar=NO_AVATAR, side=NO_SIDE):
    board = {"title": title or "通知", "card": body, "detail": body, "footer": footer, "icon": "badge:0"}
    if avatar != NO_AVATAR:
        board[AVATAR] = avatar
    if side != NO_SIDE:
        board[SIDE] = side
    return board


def split_footer(note, page=False):
    """Return the note and any separate byline, preserving generated page directions."""
    candidate, cue = note, ""
    if page:
        left, sep, right = note.partition(" · ")
        if sep and PAGE_CUE.fullmatch(right):
            candidate, cue = left, right
        elif sep and PAGE_CUE.fullmatch(left):
            candidate, cue = right, left
    match = LEGACY_SIGNATURE.fullmatch(candidate.strip())
    return (cue, match[1].lower()) if match else (note, "")


def home_question_cue(footer):
    """Return the generated cue (empty for a short reply), or None for a regular note."""
    match = HOME_QUESTION.fullmatch(footer)
    if match and len(match[2]) <= NOTIFY_FOOTER_CHARS:
        return match[1] or ""
    return None


def legacy_editor(board):
    author = board.get("author", "").strip().lower()
    return author if author in EDITORS else split_footer(board.get("footer", ""), board.get("page"))[1]


def prepare_side(item):
    """item with its side_image (if any) in stored form, normalized before any lock is taken.

    An inline PNG of up to 1024 px takes about a second to fit into 80 x 100; doing it here keeps
    the widget polls and other writers from waiting on it. Anything else is returned unchanged.
    """
    if isinstance(item, dict) and ART in item:
        item = {**item, ART: prepare_artwork(item[ART])}
    if isinstance(item, dict) and SIDE in item:
        return {**item, SIDE: validate_side(item[SIDE])}
    return item


def prepare_tiles(item):
    """item with "tiles" / "image" / "layout" replaced by the normalized tiles (TILE_SET).

    Like prepare_side, done before any lock: four PNGs of up to 1024 px take a few seconds.
    """
    if not isinstance(item, dict) or not any(key in item for key in TILE_INPUTS):
        return item
    if "tiles" not in item and "image" not in item:
        raise ValueError("layout needs tiles or image")
    rest = {key: value for key, value in item.items() if key not in TILE_INPUTS}
    rest[TILE_SET] = prepare_tile_set(item.get("tiles"), item.get("image"), item.get("layout"))
    return rest


def prepare_edit(item):
    return prepare_tiles(prepare_side(item))


class CanvasStore:
    def __init__(self, path, clock=time.time):
        self.path, self.clock, self.lock = Path(path), clock, threading.RLock()
        if self.path.exists():
            raw = self.path.read_text(encoding="utf-8")
            self.state = json.loads(raw)
            if not isinstance(self.state, dict):
                raise ValueError("Invalid canvas state")
            if not isinstance(self.state.get("slots"), dict):
                legacy = "v1"
            elif is_v2(self.state):
                legacy = "v2"
            else:
                legacy = None
            if migrate(self.state, clock()):
                if legacy:
                    # Keep the file as it was once, so the previous bridge version can be restored.
                    self.backup(raw, legacy)
                self.save(self.state)
        else:
            self.state = initial(clock())
            self.save(self.state)

    def backup(self, raw, tag="v1"):
        target = self.path.with_name(f"{self.path.stem}.{tag}-backup.json")
        if target.exists():
            return
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(raw)

    def save(self, state):
        with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, prefix=".canvas-", encoding="utf-8",
                                         delete=False) as f:
            try:
                json.dump(state, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
                f.close()
                os.replace(f.name, self.path)
            finally:
                Path(f.name).unlink(missing_ok=True)

    def transaction(self, operation):
        with self.lock:
            state = copy.deepcopy(self.state)
            now = self.clock()
            self.prune(state, now)
            result = operation(state, now)
            if state != self.state:
                self.save(state)
                self.state = state
            return result

    @staticmethod
    def prune(state, now):
        recipients = state["recipients"]
        for name in list(recipients):
            if now - recipients[name]["seen"] >= BINDING_TTL:
                del recipients[name]
        kept = []
        for event in state["queue"]:
            if now - event["at"] >= QUEUE_TTL:
                continue
            if event["targets"] is not None:
                event["targets"] = [key for key in event["targets"] if key in recipients]
                if not event["targets"]:
                    continue
            kept.append(event)
        state["queue"] = kept

    # --- reading --------------------------------------------------------------------------

    def snapshot(self, slot=NOTICE_SLOT):
        """One slot's display state (mode, category, updated, boards, history, nav, slack, ...)."""
        with self.lock:
            return copy.deepcopy(self.state["slots"][str(parse_slot(slot))])

    def slots(self):
        with self.lock:
            return {slot: copy.deepcopy(self.state["slots"][str(slot)]) for slot in SLOTS}

    def activity(self):
        with self.lock:
            return activity_of(self.state["activity"])

    def active_dynamic(self):
        """Free slots to fill when none were named: (slots, fallback).

        Only the free slots seen recently are used. Before any free slot has polled, or when none
        is active, every free slot that was not switched off by hand is used and fallback is True.
        """
        live = self.activity()
        picked = [slot for slot in DYNAMIC if live[slot]["active"]]
        if picked:
            return picked, False
        return [slot for slot in DYNAMIC if live[slot]["forced"] != "off"], True

    def status(self, slot=NOTICE_SLOT):
        slot = parse_slot(slot)
        def read(s, _):
            return {**copy.deepcopy(s["slots"][str(slot)]), "slot": slot, "pending": len(s["queue"]),
                    "activity": {str(n): row for n, row in activity_of(s["activity"]).items()}}
        return self.transaction(read)

    # --- widget polls and notifications -----------------------------------------------------

    def bind(self, recipient):
        self.touch(None, recipient)

    def touch(self, slot=None, recipient=None):
        """Record one widget poll of slot (liveness) and bind its notification recipient, atomically."""
        key = recipient_key(recipient) if recipient is not None else None
        if slot is not None:
            slot = parse_slot(slot)
        def record(s, now):
            if key is not None:
                if key not in s["recipients"] and len(s["recipients"]) >= 128:
                    raise ValueError("Recipient limit reached")
                rec = s["recipients"].setdefault(key, {"seen": now, "acked": [], "offered": None})
                rec["seen"] = now
                for event in s["queue"]:
                    if event["targets"] is None:
                        event["targets"] = [key]
            if slot is not None:
                activity = s["activity"]
                latest = max(activity["seen"].values(), default=None)
                if latest is not None and now - latest > RESUME_GAP:
                    activity["session"], activity["previous"] = now, latest
                activity["seen"][str(slot)] = now
        self.transaction(record)

    def poll(self, recipient, received):
        key = recipient_key(recipient)
        if not isinstance(received, list) or len(received) > 64 or any(
                not isinstance(i, str) or not i.strip() or len(i.encode("utf-16-le")) > 512 for i in received):
            raise ValueError("Invalid receivedIds")
        def deliver(s, now):
            rec = s["recipients"].get(key)
            if not rec:
                raise UnboundRecipient("Unbound recipient")
            rec["seen"] = now
            if rec["offered"] and rec["offered"] in received:
                accepted = rec["offered"]
                for event in s["queue"]:
                    if event["id"] == accepted and key in (event["targets"] or []):
                        event["targets"].remove(key)
                rec["acked"] = (rec["acked"] + [accepted])[-256:]
                rec["offered"] = None
                self.prune(s, now)
            for event in s["queue"]:
                if key in (event["targets"] or []):
                    rec["offered"] = event["id"]
                    return {"notification": {"available": True, "id": event["id"],
                                             "title": event["title"], "description": event["body"]}}
            rec["offered"] = None
            return {"notification": {"available": False}}
        return self.transaction(deliver)

    # --- editing ------------------------------------------------------------------------------

    def update(self, payload, *, voice_reply=False):
        """Edit one slot ("slot", default "home") or several at once ("slots": {"2": {...}}), atomically.

        "notify" queues a notification for the glasses and, unless the same request writes Home
        itself, also shows it on Home. "activity" switches liveness by hand: {"4": "off"}.
        "editor" ("muse" / "orca") names who writes: each board whose text this request writes, and
        Home for "notify", shows that editor's normal face unless the write gives its own avatar.
        """
        keys(payload, (*UPDATE_KEYS, "slot", "slots", "notify", "activity", EDITOR))
        if not payload or set(payload) == {EDITOR}:
            raise ValueError("Empty update")
        face = editor_face(payload[EDITOR]) if EDITOR in payload else None
        if "slots" in payload:
            if "slot" in payload or set(payload) & set(UPDATE_KEYS):
                raise ValueError("Use either slots or one slot's fields")
            batch = payload["slots"]
            if not isinstance(batch, dict) or not batch:
                raise ValueError("Invalid slots")
            edits = []
            for name, edit in batch.items():
                keys(edit, UPDATE_KEYS)
                if not edit:
                    raise ValueError("Empty slot update")
                edits.append((parse_slot(name), prepare_edit(edit)))
        else:
            edit = prepare_edit({key: payload[key] for key in UPDATE_KEYS if key in payload})
            slot = parse_slot(payload.get("slot", NOTICE_SLOT))
            if "slot" in payload and not edit:
                raise ValueError("Nothing to change in the slot")
            edits = [(slot, edit)] if edit else []
        if "notify" in payload:
            payload = {**payload, "notify": prepare_side(payload["notify"])}
        forced = payload.get("activity")
        if forced is not None:
            if not isinstance(forced, dict) or not forced:
                raise ValueError("Invalid activity")
            forced = {str(parse_slot(name)): value for name, value in forced.items()}
            if any(value not in FORCE for value in forced.values()):
                raise ValueError("Invalid activity")
        def apply(s, now):
            for slot, edit in edits:
                self.apply_slot(s["slots"][str(slot)], slot, edit, now, face, payload.get(EDITOR))
            if forced:
                for name, value in forced.items():
                    if value == "auto":
                        s["activity"]["forced"].pop(name, None)
                    else:
                        s["activity"]["forced"][name] = value
            if "notify" in payload:
                self.queue_notice(s, payload["notify"], now,
                                  show=all(slot != NOTICE_SLOT for slot, _ in edits), face=face,
                                  editor=payload.get(EDITOR), voice_reply=voice_reply)
            result = {"ok": True, "pending": len(s["queue"])}
            tiles = {slot: tile_summary(edit[TILE_SET]) for slot, edit in edits if TILE_SET in edit}
            if "slots" in payload:
                result["slots"] = {str(slot): s["slots"][str(slot)]["mode"] for slot, _ in edits}
                if tiles:
                    result["tiles"] = {str(slot): row for slot, row in tiles.items()}
            else:
                slot = edits[0][0] if edits else NOTICE_SLOT
                result.update(slot=slot, mode=s["slots"][str(slot)]["mode"])
                if tiles:
                    result["tiles"] = tiles[slot]
            return result
        return self.transaction(apply)

    @staticmethod
    def apply_slot(st, slot, payload, now, face=None, editor=None):
        """Apply one slot's edit. face: the editor's avatar for a text write that gives none (or None)."""
        payload = prepare_tiles(payload)
        mode = payload.get("mode", st["mode"])
        if mode not in MODES or payload.get("category", st["category"]) not in ("general", "tech"):
            raise ValueError("Invalid mode or category")
        if "clear" in payload:
            if payload != {"clear": True} or payload["clear"] is not True:
                raise ValueError("Clear must be used alone")
            if slot == NOTICE_SLOT:
                st["mode"], st["boards"]["brief"], st["history"], st["notice"] = "brief", {}, [], None
            else:
                st.clear()
                st.update(initial_slot(slot, now))
        else:
            st["mode"], st["category"] = mode, payload.get("category", st["category"])
            # Switching to a computed mode drops its hand-written board; brief and tiles keep theirs.
            if "mode" in payload and mode not in ("brief", TILES) and set(payload) <= {"mode", "category"}:
                st["boards"].pop(mode, None)
            if TILE_SET in payload:
                if mode != TILES:
                    raise ValueError("Tiles need mode tiles")
                board = st["boards"].setdefault(TILES, {})
                if has_tiles(payload[TILE_SET]):
                    board[TILES] = stored_tiles(payload[TILE_SET])
                else:
                    board.pop(TILES, None)
            if "nav" in payload:
                st["nav"] = validate_nav(payload["nav"])
                st["boards"].pop("nav", None)
            if "step" in payload:
                idx = payload["step"]
                if not st.get("nav") or type(idx) != int or not 0 <= idx < len(st["nav"]["steps"]):
                    raise ValueError("Invalid step")
                st["nav"]["index"] = idx
                st["boards"].pop("nav", None)
            if "slack" in payload:
                st["slack"] = validate_slack(payload["slack"])
                st["boards"].pop("slack", None)
            for source in ("nav", "slack"):
                if source in payload:
                    if editor:
                        st[source + "_editor"] = editor
                    else:
                        st.pop(source + "_editor", None)
            fields = {k: string(payload[k]) for k in FIELDS if k in payload}
            if "icon" in fields:
                validate_icon(fields["icon"])
            avatar = validate_avatar(payload[AVATAR]) if AVATAR in payload else None
            side = validate_side(payload[SIDE]) if SIDE in payload else None
            if fields:
                board = st["boards"].setdefault(mode, {})
                previous = board.get("card", "")
                if mode == "brief" and "card" in fields and previous not in ("", PLACEHOLDER) and fields["card"] != previous:
                    st["history"] = (st["history"] + [clip(previous, 160)])[-2:]
                # Hand-written text ends a page that `spread` or a voice reply placed here.
                board.pop("page", None)
                board.pop("page_source", None)
                board.pop(VOICE_PAGE, None)
                board.update(fields)
                # A new message shows only the avatar and side image written with it, or else the
                # face of the editor who wrote it.
                for key in PICTURES:
                    board.pop(key, None)
                if avatar is None and face:
                    board[AVATAR] = face
                if slot == NOTICE_SLOT and mode == "brief":
                    st["notice"] = None
                    if "footer" in fields:
                        # An explicit note can quote even the exact voice format. Edits to
                        # other fields keep the existing footer and its provenance together.
                        if home_question_cue(fields["footer"]) is not None:
                            board["authored_footer"] = True
                        else:
                            board.pop("authored_footer", None)
            if fields or "author" in payload:
                board = st["boards"].setdefault(mode, {})
                if "author" in payload:
                    board["author"] = string(payload["author"], 128)
                elif "card" in fields or "detail" in fields or "title" in fields:
                    board.pop("author", None)
                if fields.keys() & TEXT_FIELDS:
                    if editor:
                        board[EDITOR] = editor
                    else:
                        board.pop(EDITOR, None)
                        # Partial edits keep the raw note. A signature left over from an earlier
                        # write cannot identify the writer of this one.
                        supplied = legacy_editor(payload)
                        if supplied != legacy_editor(board):
                            board[EDITOR] = supplied
            if ART in payload:
                st["boards"].setdefault(mode, {})[ART] = payload[ART]
            for key, value, none in ((AVATAR, avatar, NO_AVATAR), (SIDE, side, NO_SIDE)):
                if value is not None:
                    board = st["boards"].setdefault(mode, {})
                    if value == none:
                        board.pop(key, None)
                    else:
                        board[key] = value
        if mode in ("brief", TILES) and st["boards"].get(mode) and set(payload).intersection((*FIELDS, "author", *PICTURES, TILE_SET)):
            st["boards"][mode]["written_at"] = now
        st["updated"] = now

    @staticmethod
    def queue_notice(s, item, now, show=True, face=None, editor=None, voice_reply=False):
        """Queue item for the glasses and, with show, put it on Home with its avatar (or face, see update)."""
        keys(item, NOTICE_KEYS)
        if len(s["queue"]) >= 256:
            raise ValueError("Queue full")
        title = string(item.get("title", ""))[:100]
        body = string(item.get("body"), required=True)[:1000]
        footer = string(item.get("footer", ""), 400)
        # The avatar is shown on Home with the message; the glasses' notification itself is text only.
        avatar = validate_avatar(item[AVATAR]) if AVATAR in item else (face or NO_AVATAR)
        side = validate_side(item.get(SIDE, NO_SIDE))
        s["queue"].append({"id": uuid.uuid4().hex, "at": now, "title": title, "body": body,
                           "targets": list(s["recipients"]) or None})
        author = string(item.get("author", ""), 128)
        if not show:
            return
        # Home is the notification and reply slot: it shows the newest message in full.
        st = s["slots"][str(NOTICE_SLOT)]
        previous = st["boards"].get("brief", {}).get("card", "")
        if st.get("notice") is None and previous not in ("", PLACEHOLDER):
            # A hand-written board stays in the history; earlier notifications do not pile up there.
            st["history"] = (st["history"] + [clip(previous, 160)])[-2:]
        st["mode"] = "brief"
        st["boards"]["brief"] = notice_board(title, body, footer, avatar, side)
        shown = st["boards"]["brief"]
        if not voice_reply and home_question_cue(footer) is not None:
            shown["authored_footer"] = True
        shown["written_at"] = now
        if editor:
            shown[EDITOR] = editor
        if author:
            shown["author"] = author
        if ART in item:
            shown[ART] = item[ART]
        st["notice"] = {"title": title, "body": body, "at": now}
        st["updated"] = now

    def write_pages(self, slots, pages, rest="auto", notify=None, face=None, editor=None):
        """Put prepared pages into slots in order; slots left over follow rest (auto / clear / keep).

        auto clears a left-over slot only while it still shows a page of an earlier spread. face is
        the editor's avatar for notify when it gives none (the pages carry their own).
        """
        if rest not in REST or not slots or len(pages) > len(slots) or not pages:
            raise ValueError("Invalid pages")
        for slot in slots:
            parse_slot(slot, DYNAMIC)
        prepared = prepare_side(notify)
        def apply(s, now):
            for slot, page in zip(slots, pages):
                st = s["slots"][str(slot)]
                st["mode"], st["updated"] = "brief", now
                st["boards"]["brief"] = dict(page, written_at=now)
                if editor:
                    st["boards"]["brief"][EDITOR] = editor
            cleared = []
            for slot in slots[len(pages):]:
                st = s["slots"][str(slot)]
                if rest == "clear" or (rest == "auto" and "page" in st["boards"].get("brief", {})):
                    st.clear()
                    st.update(initial_slot(slot, now))
                    cleared.append(slot)
            if notify is not None:
                self.queue_notice(s, prepared, now, face=face, editor=editor)
            return {"ok": True, "slots": list(slots[:len(pages)]), "cleared": cleared, "pending": len(s["queue"])}
        return self.transaction(apply)

    def remember(self, utterance, answer):
        def append(s, now):
            st = s["slots"][str(NOTICE_SLOT)]
            if st["mode"] == "brief" and st["boards"].get("brief"):
                st["history"] = (st["history"] + [clip(utterance, 75) + " → " + clip(answer, 100)])[-2:]
                st["updated"] = now
        self.transaction(append)
