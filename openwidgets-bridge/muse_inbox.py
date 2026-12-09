"""Durable, single-consumer Muse inbox served by the threaded bridge."""

import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


INBOX_PATH = "/api/muse/inbox"
ACK_PATH = INBOX_PATH + "/ack"
MAX_PENDING = 256
FIELD_LIMITS = {"subject": 200, "body": 8000, "in_reply_to": 200}
MESSAGE_ID = re.compile(r"msg_([0-9]{18})")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class InboxFull(ValueError):
    pass


def cursor_us(value):
    """Return an exclusive cursor in microseconds, even after its message was acked."""
    if not isinstance(value, str) or not 0 < len(value) <= 64:
        raise ValueError("Invalid since cursor")
    match = MESSAGE_ID.fullmatch(value)
    if match:
        return int(match[1])
    if re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,9})?", value):
        return Decimal(value) * 1_000_000
    try:
        # The launchd Python (3.9) only parses 3/6 fractional digits and colonized offsets.
        iso = value[:-1] + "+00:00" if value.endswith("Z") else value
        iso = re.sub(r"(?<=:[0-9]{2})[.,]([0-9]+)", lambda m: "." + m[1][:6].ljust(6, "0"), iso)
        iso = re.sub(r"([+-][0-9]{2})([0-9]{2})$", r"\1:\2", iso)
        stamp = datetime.fromisoformat(iso)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (stamp - EPOCH) // timedelta(microseconds=1)
    except (ValueError, OverflowError):
        raise ValueError("Invalid since cursor") from None


def timestamp(stamp):
    return (EPOCH + timedelta(microseconds=stamp)).isoformat(timespec="microseconds")


class MuseInbox:
    def __init__(self, path, token):
        self.path = path
        self._token = token
        self._lock = threading.Lock()
        self._state = None

    def _validate_message(self, row):
        for name, limit in FIELD_LIMITS.items():
            value = row[name]
            if not isinstance(value, str) or len(value) > limit or (name == "body" and not value.strip()):
                raise ValueError("Invalid message fields")
        for value in row.values():
            if self._token and self._token in value:
                raise ValueError("Message contains a protected credential")
            value.encode("utf-8")  # JSON also accepts lone surrogate escapes.

    def _load(self):
        if self._state is not None:
            return self._state
        try:
            with self.path.open(encoding="utf-8") as source:
                state = json.load(source)
            latest, rows = state["last_us"], state["messages"]
            if type(latest) is not int or latest < 0 or not isinstance(rows, list) or len(rows) > MAX_PENDING:
                raise ValueError
            timestamp(latest)
            previous = 0
            for row in rows:
                if set(row) != {"id", "created_at", *FIELD_LIMITS}:
                    raise ValueError
                match = MESSAGE_ID.fullmatch(row["id"])
                if not match or not previous < int(match[1]) <= latest:
                    raise ValueError
                previous = int(match[1])
                if row["created_at"] != timestamp(previous):
                    raise ValueError
                self._validate_message(row)
        except FileNotFoundError:
            state = {"last_us": 0, "messages": []}
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            # Preserve malformed state and avoid disclosing its contents.
            raise OSError("Muse inbox state unavailable") from None
        self._state = state
        return state

    def _save(self, latest, messages):
        state = {"last_us": latest, "messages": messages}
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".muse-inbox-", delete=False) as target:
                temp_path = Path(target.name)
                os.fchmod(target.fileno(), 0o600)
                json.dump(state, target, ensure_ascii=False, separators=(",", ":"))
                target.flush()
                os.fsync(target.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        self._state = state

    def send(self, fields):
        if not isinstance(fields, dict) or fields.keys() - FIELD_LIMITS.keys():
            raise ValueError("Invalid message fields")
        with self._lock:
            state = self._load()
            rows = state["messages"]
            # Retain the high-water mark across ACKs, restarts and backward clock steps.
            stamp = max(time.time_ns() // 1000, state["last_us"] + 1)
            row = {"id": f"msg_{stamp:018d}", "created_at": timestamp(stamp),
                   **{key: fields.get(key, "") for key in FIELD_LIMITS}}
            self._validate_message(row)
            if len(rows) >= MAX_PENDING:
                raise InboxFull("Muse inbox is full")
            self._save(stamp, [*rows, row])
            return {"ok": True, "message": row.copy(), "pending": len(rows) + 1}

    def list(self, since=None):
        cutoff = cursor_us(since) if since is not None else 0
        with self._lock:
            rows = [row.copy() for row in self._load()["messages"] if int(row["id"][4:]) > cutoff]
        return {"ok": True, "messages": rows, "count": len(rows)}

    def ack(self, ids):
        if not isinstance(ids, list) or len(ids) > MAX_PENDING:
            raise ValueError("Invalid ids")
        for item in ids:
            if not isinstance(item, str) or not 0 < len(item) <= 200 or (self._token and self._token in item):
                raise ValueError("Invalid ids")
        wanted = set(ids)
        with self._lock:
            state = self._load()
            rows = state["messages"]
            acked = [row["id"] for row in rows if row["id"] in wanted]
            if acked:
                self._save(state["last_us"], [row for row in rows if row["id"] not in wanted])
            return {"ok": True, "acked": acked, "remaining": len(rows) - len(acked)}


def handle_inbox(handler, path):
    handler._assistant_request = (path, time.monotonic())
    if not handler._assistant_auth():
        return
    inbox = handler.server.muse_inbox
    try:
        if handler.command == "GET":
            # Tolerate literal '+' in ISO offsets as well as clients that send '%2B'.
            raw_query = urlsplit(handler.path).query.replace("+", "%2B")
            query = parse_qs(raw_query, keep_blank_values=True, max_num_fields=4)
            if set(query) - {"since"} or len(query.get("since", [])) > 1:
                raise ValueError
            result = inbox.list(query.get("since", [None])[0])
        else:
            length = int(handler.headers.get("Content-Length") or 0)
            if not 0 < length <= min(handler.server.config.max_body_bytes, 128 * 1024):
                raise ValueError
            data = json.loads(handler.rfile.read(length).decode("utf-8"))
            if path == ACK_PATH:
                if not isinstance(data, dict) or set(data) != {"ids"}:
                    raise ValueError
                result = inbox.ack(data["ids"])
            else:
                result = inbox.send(data)
    except InboxFull:
        handler._assistant_error(409, "Muse inbox is full", "inbox_full")
        return
    except (ValueError, RecursionError):
        handler._assistant_error(400, "Invalid Muse inbox request", "invalid_request")
        return
    except OSError:
        handler._assistant_error(503, "Muse inbox temporarily unavailable", "unavailable")
        return
    handler._send_json(200, result)
