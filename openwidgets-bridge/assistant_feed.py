"""Status and resumable notification feed for OrcaGlass."""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOG = logging.getLogger("openwidgets-bridge")
OPEN = {"needs_you", "in_progress", "waiting", "planned"}
ACTIVE_WORK = {"starting", "working", "running", "queued", "pending", "waiting", "needs_you"}
RETAINED = 100
POLL_SECONDS = 10


def plain(text: str) -> str:
    text = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|>\s?)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[*`]", "", text).strip()


def short(value: Any, maximum: int) -> str:
    value = " ".join(plain(str(value or "")).split())
    return value if len(value) <= maximum else value[:maximum - 1] + "…"


def question_summary(value: Any) -> str:
    if isinstance(value, dict):
        questions = value.get("questions") or []
        return short(" / ".join(str(question["prompt"]) for question in questions
                                if isinstance(question, dict) and question.get("prompt"))
                     or value.get("context"), 300)
    return short(value, 300)


def hud_pages(value: str) -> list[str]:
    """A conservative four-row budget. A full-width grapheme uses two columns."""
    rows = []
    for paragraph in plain(value).splitlines():
        line = ""
        width = 0
        for ch in paragraph:
            char_width = 0 if unicodedata.category(ch) in {"Mn", "Me", "Cf"} else (
                2 if unicodedata.east_asian_width(ch) in {"F", "W", "A"} else 1
            )
            if width + char_width > 40:
                rows.append(line.rstrip())
                line = ""
                width = 0
            if line or not ch.isspace():
                line += ch
                width += char_width
        rows.append(line.rstrip())
    return ["\n".join(rows[i:i + 4]) for i in range(0, len(rows), 4)]


def stamp(value: Any = None) -> str:
    seconds = value / 1000 if isinstance(value, (int, float)) else time.time()
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="milliseconds")


def event(title: str, body: str, priority: str, source: str, item_id: int | None,
          kind: str | None = None, at: Any = None) -> dict:
    return {
        "id": uuid.uuid4().hex, "timestamp": stamp(at), "source": source, "priority": priority,
        "title": title, "body": body, "hud_text": plain(title + "\n" + body), "item_id": item_id,
        "kind": kind,
    }


class AssistantFeed:
    def __init__(self, orca, path: Path):
        self.orca = orca
        self.path = path
        self.changed = threading.Condition()
        self.stopped = threading.Event()
        self.refresh_lock = threading.Lock()
        self.cached_status = None
        self.seq = 0
        self.events = []
        self.items = {}
        self.initialized = False
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.events = saved["notifications"][-RETAINED:]
            self.seq = max([int(saved["latest_seq"])] + [int(e["seq"]) for e in self.events])
            self.items = saved["items"]
            self.initialized = saved["initialized"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            LOG.warning("Could not read assistant notification state")
        self.thread = threading.Thread(target=self.watch, name="assistant-watch", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopped.set()
        with self.changed:
            self.changed.notify_all()

    def persist(self, seq, events, items, initialized):
        data = {"latest_seq": seq, "notifications": events, "items": items, "initialized": initialized}
        path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".assistant-", delete=False) as output:
                path = Path(output.name)
                json.dump(data, output, ensure_ascii=False, separators=(",", ":"))
            os.replace(path, self.path)
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def commit(self, pending, snapshot=None):
        with self.changed:
            items = self.items if snapshot is None else snapshot
            initialized = self.initialized or snapshot is not None
            if not pending and items == self.items and initialized == self.initialized:
                return []
            added = [dict(row, seq=self.seq + i) for i, row in enumerate(pending, 1)]
            seq = self.seq + len(added)
            retained = (self.events + added)[-RETAINED:]
            self.persist(seq, retained, items, initialized)
            self.seq, self.events, self.items, self.initialized = seq, retained, items, initialized
            self.changed.notify_all()
            return added

    def append(self, notification):
        return self.commit([notification])[0]

    def since(self, seq):
        with self.changed:
            return self.batch(seq)

    def next_batch(self, seq, timeout):
        with self.changed:
            self.changed.wait_for(lambda: self.seq > seq or self.stopped.is_set(), timeout)
            return self.batch(seq)

    def batch(self, seq):
        earliest = self.events[0]["seq"] if self.events else self.seq + 1
        return {
            "notifications": [row for row in self.events if row["seq"] > seq],
            "latest_seq": self.seq,
            "oldest_seq": earliest if self.events else None,
            "truncated": seq < earliest - 1,
        }

    def cli(self, *args):
        return self.orca._run_orca(["bot", *args, "--environment", "local", "--json"], timeout=8)["result"]

    def list_items(self):
        args = ("item", "list", "--bot", self.orca.config.orca_bot, "--all", "--limit", "100")
        rows = []
        cursors = set()
        page = self.cli(*args)
        while True:
            rows.extend(page["items"])
            cursor = page.get("nextCursor")
            if not cursor:
                return rows
            if cursor in cursors:
                raise ValueError("Repeated Item list cursor")
            cursors.add(cursor)
            page = self.cli(*args, "--cursor", cursor)

    def activity(self, item, cursor=None):
        args = ("item", "show", str(item["uid"]))
        if cursor:
            args += ("--after", cursor)
        return self.cli(*args)["events"]

    def collect(self):
        with self.refresh_lock:
            items = self.list_items()
            snapshot, notifications = {}, []
            for item in items:
                uid, state, cursor = item["uid"], item["status"], item.get("lastEventId")
                previous = self.items.get(uid, {})
                newest_comment = previous.get("comment", "")
                last_cursor = previous.get("cursor")
                if cursor != last_cursor and (self.initialized or state == "needs_you"):
                    try:
                        activity = self.activity(item, last_cursor)
                    except Exception as error:
                        LOG.warning("Assistant Item activity unavailable (%s)", type(error).__name__)
                        # Keep the last processed cursor so the feed can retry next cycle.
                        cursor = last_cursor
                    else:
                        if activity:
                            cursor = activity[-1]["id"]
                        for row in activity:
                            kind, data = row["kind"], row.get("data") or {}
                            item_id = item["number"]
                            title = short(item["title"], 120)
                            at = row.get("at")
                            if kind == "commented":
                                newest_comment = short(data.get("text"), 500) or question_summary(data.get("ask"))
                                if self.initialized:
                                    question = isinstance(data.get("ask"), dict)
                                    notifications.append(event(f"コメント {title}", newest_comment,
                                                               "high" if question else "normal",
                                                               "orca", item_id, "comment", at))
                            target = str(data.get("to") or data.get("status") or "").replace("-", "_")
                            origin = str(data.get("from") or "").replace("-", "_")
                            if self.initialized and kind in {"status", "made"} and target != origin:
                                if target == "needs_you":
                                    body = question_summary(item.get("question")) or newest_comment or short(item.get("description"), 360)
                                    notifications.append(event(f"要確認 {title}", body or "確認をお願いします",
                                                               "high", "orca", item_id, "needs_you", at))
                                elif target == "done":
                                    body = short(item.get("closeNote") or title, 360)
                                    notifications.append(event(f"完了 {title}", body, "normal", "orca", item_id, "done", at))
                snapshot[uid] = {"cursor": cursor, "comment": newest_comment}
            notifications.sort(key=lambda row: row["timestamp"])
            self.commit(notifications, snapshot)
            workers = self.cli("work", "list", "--bot", self.orca.config.orca_bot)["items"]
            open_items, needs_you = [], []
            for item in items:
                state = item["status"]
                if state not in OPEN:
                    continue
                payload = {
                    "id": item["number"], "title": item["title"], "status": state,
                    "updated_at": stamp(item["updatedAt"]),
                }
                open_items.append(payload)
                if state == "needs_you":
                    question = question_summary(item.get("question"))
                    comment = snapshot[item["uid"]]["comment"]
                    needs_you.append(dict(payload, question=question or None, latest_comment=comment or None,
                                          summary=question or comment or short(item.get("description"), 180)))
            active = [
                {"id": row["id"], "title": row.get("title") or row.get("agent") or "",
                 "state": row["state"], "agent": row.get("agent"), "started_at": stamp(row["startedAt"])}
                for row in workers if row.get("state") in ACTIVE_WORK
            ]
            summary = [f"要確認 {len(needs_you)}件", f"未完了 {len(open_items)}件", f"稼働中 {len(active)}件"]
            if needs_you:
                summary.append(short(needs_you[0]["title"], 20))
            # Canvas uses the same live item/work poll as the assistant feed.
            self.canvas_tasks = {"open_items": open_items, "needs_you": needs_you, "active_workers": active,
                                 "done": sum(row["status"] == "done" for row in items), "at": time.time()}
            self.cached_status = {"open_items": open_items, "needs_you": needs_you, "active_workers": active,
                                  "hud_summary": "\n".join(summary), "updated_at": stamp()}

    def status(self):
        if self.cached_status is None:
            self.collect()
        return self.cached_status

    def watch(self):
        while not self.stopped.is_set():
            try:
                self.collect()
            except Exception as error:
                LOG.warning("Assistant status refresh failed (%s)", type(error).__name__)
            self.stopped.wait(POLL_SECONDS)
