#!/usr/bin/env python3
"""Widget and notification bridge for Even G2, with an optional Orca voice connection."""

from __future__ import annotations

import hmac
import json
import logging
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from assistant_feed import AssistantFeed, event, hud_pages, plain
from canvas_avatars import validate_editor
from canvas_news import News
from canvas_render import CanvasRenderer
from canvas_side import describe as describe_side
from canvas_store import FREE, NOTICE_SLOT, NOTIFY_FOOTER_CHARS, CanvasStore, UnboundRecipient, parse_slot
from canvas_tiles import describe as describe_tiles
from muse_inbox import ACK_PATH, INBOX_PATH, MuseInbox, handle_inbox


BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"
STATE_FILE = BASE_DIR / "state.json"
ASSISTANT_STATE_FILE = BASE_DIR / "assistant-notifications.json"
ASSISTANT_GET = {"/api/assistant/status", "/api/assistant/notifications", "/api/assistant/events"}
ASSISTANT_POST = {"/api/assistant/notify", "/api/assistant/ask"}
CANVAS_WIDGET = "/api/canvas/widget"
CANVAS_UPDATE = "/api/canvas/update"
CANVAS_NOTIFY = "/api/canvas/notify"
# OpenWidgets 1-4 up to v0.2.0 polled ?slot=2..5 (the numbering before Home). The Even app sends
# app.json's version as X-EvenHub-Plugin-Version, so those polls keep landing on the same slot.
LEGACY_SLOT_VERSION = (0, 2, 1)
LEGACY_SLOTS = {str(slot + 1): slot for slot in FREE}
# v0.3.0 added the bottom-right avatar and the L-shaped wrap containers. An older widget, or a call
# without the header (Widget preview, curl), keeps getting body and footer in card_full / exp_full /
# card_footer / exp_footer, so its text never goes blank before the phone updates the apps.
WRAP_LAYOUT_VERSION = (0, 3, 0)
# v0.4.0 added the 80 x 100 side image (card_side / exp_side) and the left-column body beside it
# (card_side_body / exp_side_body). A 0.3.x widget gets the avatar layout without the side image.
SIDE_LAYOUT_VERSION = (0, 4, 0)
# v0.5.1 (OpenWidgets 4 only, withdrawn 2026-12-08) made the Card four 100 x 100 image tiles
# card_tile_0..3 in the middle 200 x 200 under four full-width texts (see canvas_tiles): mode "tiles" fills
# the tiles with the owner's pictures, every other mode leaves them cleared. Only a widget that sends exactly
# 0.5.1 still gets those 19 containers, so a phone not yet updated keeps working. Every other version gets
# the 22 containers of v0.4.0: 0.5.0 (four 176 x 144 tiles; the iOS Even app dropped that widget, whose
# images passed the 100 x 100 widget limit) and 0.5.2 and later, which ship the v0.4.0 layout again under a
# number above 0.5.1 so the phone moves from 0.5.1 with one "Update" tap (OpenWidgets 4 v0.5.2).
TILE_LAYOUT_VERSION = (0, 5, 1)
# A widget poll or notification ACK is small; an inline side image (a PNG of up to 256 KB, about 342 KB as
# base64) still fits this limit.
CANVAS_BODY_BYTES = 512 * 1024
# An authenticated update may carry four tile PNGs of up to 256 KB each (about 1.37 MB as base64) and text.
CANVAS_UPDATE_BODY_BYTES = 2 * 1024 * 1024
CANVAS_PUBLIC = BASE_DIR.parent / "openwidgets-widget" / "public"
# The second prefix supports existing preview links.
WIDGET_PREVIEW_PREFIXES = ("/openwidgets", "/orca-canvas")
CANVAS_ASSETS = {"index.html": "text/html; charset=utf-8", "settings.js": "text/javascript; charset=utf-8",
                 "widget/layout.json": "application/json", "widget/manifest.json": "application/json",
                 "widget/fixture.json": "application/json"}

ORCA_SESSION_ENV_VARS = {
    "ORCA_TERMINAL_HANDLE",
    "ORCA_AGENT_SESSION_ID",
    "ORCA_STRUCTURED_SESSION",
    "ORCA_AGENT_SESSION_SPAWN_TOKEN",
    "ORCA_CHAT_SCRATCH_DIR",
}

# The reply is shown on OpenWidgets Home, whose Expanded body is the v0.4.0 left column: 7 lines of 468 px
# (480 bytes), clear of the side image and avatar containers, which black out any text they overlap on
# the glasses. That is about 145 Japanese characters in one paragraph (23 full-width a line, less after
# line-break rules). A longer reply continues on free slots (see CanvasRenderer.reply), so the target
# keeps a margin below that.
HUD_INSTRUCTION = (
    "【応答ルール（Even G2 メガネ HUD 表示向け）】\n"
    "- 結論先出しで簡潔に答えてください（目安 120文字以内、最大140文字。改行や空行を入れない1段落）。\n"
    "- 詳しい情報や複数の項目は自由スロット（Slot 1〜4）に出し、返答では要点と配置先だけを簡潔に伝えてください。\n"
    "- Markdown 記号（#, *, **, `, ```, 箇条書きの - など）や表は使わず、"
    "自然なプレーンテキストのみで返答してください。\n"
    "- 質問への回答本文だけを出力してください。"
)

# Async voice mode: Even AI gets one of these at once; the real answer arrives as an OpenWidgets notification.
VOICE_ACK_TEXT = "承知しました。裏で進めて、終わったら通知でお知らせします。"
VOICE_BUSY_TEXT = "いま依頼が立て込んでいます。少し待ってからもう一度話しかけてください。"
VOICE_REPLY_TITLE = "AI reply"
VOICE_ERROR_TITLE = "AI error"
VOICE_ERROR_BODY = "処理に失敗しました。もう一度お試しください。"
# A voice reply is the Orca chat's answer, so Home (and any continuation page) shows Orca's face.
# The "AI error" notice is the bridge's own and keeps no avatar.
VOICE_EDITOR = "orca"
NOTIFY_TITLE_CHARS = 100
NOTIFY_BODY_CHARS = 1000


def load_dotenv(path: Path) -> None:
    """Load simple KEY=VALUE lines from .env into os.environ (setdefault)."""
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if key:
                os.environ.setdefault(key, value)


def bridge_port() -> int:
    port = int(os.environ.get("BRIDGE_PORT", "8787"))
    if not 0 <= port <= 65535:
        raise ValueError("BRIDGE_PORT must be between 0 and 65535")
    return port


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("openwidgets-bridge")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


LOG = setup_logging()


def env_flag(name: str, default: bool) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    LOG.warning("Ignoring invalid %s value; using %s", name, default)
    return default


class Config:
    def __init__(self) -> None:
        self.host: str = os.environ.get("BRIDGE_HOST", "127.0.0.1")
        self.port: int = bridge_port()
        self.api_token: str = os.environ.get("BRIDGE_API_TOKEN", "").strip()
        self.orca_bin: str = os.environ.get("ORCA_BIN", "").strip() or shutil.which("orca") or "orca"
        self.orca_bot: str = os.environ.get("ORCA_BOT", "example_bot").strip() or "example_bot"
        self.orca_chat_subject: str = (
            os.environ.get("ORCA_CHAT_SUBJECT", "Even G2 Voice").strip() or "Even G2 Voice"
        )
        self.orca_from_handle: str = (
            os.environ.get("ORCA_FROM_HANDLE", "even_g2_bridge").strip() or "even_g2_bridge"
        )
        self.orca_chat_id_override: str = os.environ.get("ORCA_CHAT_ID", "").strip()
        self.orca_enabled = env_flag("BRIDGE_ORCA_ENABLED", bool(
            os.environ.get("ORCA_BOT", "").strip() or self.orca_chat_id_override
        ))
        self.orca_timeout_seconds: float = float(
            os.environ.get("ORCA_TIMEOUT_SECONDS", "110")
        )
        # Fallback (standby) chat: when the primary chat fails or answers with a rate-limit / quota error,
        # the same prompt is re-sent once to this chat. Swap ORCA_CHAT_ID and ORCA_FALLBACK_CHAT_ID in .env
        # and restart to make the standby chat the primary again.
        self.orca_fallback_chat_id: str = os.environ.get("ORCA_FALLBACK_CHAT_ID", "").strip()
        self.orca_fallback_bot: str = os.environ.get("ORCA_FALLBACK_BOT", "").strip() or self.orca_bot
        self.orca_fallback_enabled: bool = env_flag("ORCA_FALLBACK_ENABLED", True)
        fallback_timeout = os.environ.get("ORCA_FALLBACK_TIMEOUT_SECONDS", "").strip()
        self.orca_fallback_timeout_seconds: float = (
            float(fallback_timeout) if fallback_timeout else self.orca_timeout_seconds
        )
        self.poll_interval_seconds: float = float(
            os.environ.get("ORCA_POLL_INTERVAL_SECONDS", "1.0")
        )
        self.sse_keepalive_seconds: float = float(
            os.environ.get("SSE_KEEPALIVE_SECONDS", "3.0")
        )
        self.default_model: str = (
            os.environ.get("DEFAULT_MODEL", self.orca_bot).strip() or "example_bot"
        )
        self.max_body_bytes: int = int(os.environ.get("MAX_BODY_BYTES", str(1024 * 1024)))
        # Answer Even AI at once and deliver the real reply as an OpenWidgets notification.
        self.async_voice_ack: bool = env_flag("BRIDGE_ASYNC_VOICE_ACK", True)
        self.home_show_question: bool = env_flag("BRIDGE_HOME_SHOW_QUESTION", True)
        # Nobody waits on the HTTP response in async mode, so the bot may take longer.
        self.async_timeout_seconds: float = float(
            os.environ.get("BRIDGE_ASYNC_TIMEOUT_SECONDS", "300")
        )
        self.voice_queue_max: int = max(1, int(os.environ.get("BRIDGE_VOICE_QUEUE_MAX", "16")))


class OrcaBridgeError(Exception):
    def __init__(self, message: str, status_code: int = 502, code: str = "orca_error") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


SESSION_HANDLE_PREFIX = "orca_session_id:"
NON_TRANSIENT_READ_CODES = frozenset({
    "agent_invalid_id",
    "agent_unknown",
    "invalid_argument",
    "unknown_option",
    "not_found",
    "permission_denied",
    "unauthorized",
    "runtime_access_denied",
    "orca_cli_missing",
    "orca_unresolvable_session",
})

# --- Fallback triggers ------------------------------------------------------------------------------
# A reply counts as an agent error only when it *starts* with a known error line (after "⚠", "Error:",
# "[API Error: ..." and similar decorations), is short, and the error phrase is not followed by words that
# explain it ("429 Too Many Requests は…", "Rate limit exceeded means…"). An ordinary answer about limits
# ("レートリミットは週枠91%使用中で…") never matches. Real examples: Orca's "Antigravity hit its usage limit."
# / "Individual quota reached. … Resets in 1h42m33s.", Codex's "You've hit your usage limit. …", Gemini's
# "⚠ RESOURCE_EXHAUSTED (code 429): …".
ERROR_REPLY_MAX_CHARS = 800
_ERROR_REPLY_PREFIXES = (
    re.compile(r"[\s\[\]()（）【】「」『』\"'`>*_#■□●◆◇▲△▶►•・⚠❌✖✗🚫⛔⏳️!！?？\-–—]+"),
    re.compile(r"(?:api\s+)?error\b\s*(?:\(\s*(?:code\s*)?\d{3}\s*\))?\s*[:：]?", re.I),
    re.compile(r"stream\s+(?:error|disconnected(?:\s+before\s+completion)?)\s*[:：]?", re.I),
    re.compile(r"(?:codex|gemini|claude|antigravity|agy|openai|anthropic)(?:\s+(?:cli|code|api))?\s*[:：]", re.I),
    re.compile(r"(?:エラー|警告)\s*[:：]?"),
)
_RATE_LIMIT_REPLY = re.compile(
    r"(?:"
    r"(?:[\w'’.-]+\s+){0,4}?(?:hit|reached|stopped\s+(?:at|on))\s+its\s+usage\s+limit"
    r"|you(?:'ve|’ve|\s+have)\s+(?:hit|reached|exceeded|run\s+out\s+of|used\s+up|exhausted)\s+(?:your|the)\s+"
    r"(?:[\w-]+\s+){0,3}?(?:limit|quota|credits?|capacity)"
    r"|(?:[\w-]+\s+){0,3}?(?:usage|rate|weekly|daily|monthly|hourly|session|5-hour|five-hour|request|token|"
    r"individual)\s+(?:limit|quota)\s+(?:has\s+been\s+|was\s+)?(?:reached|exceeded|hit|exhausted)"
    r"|rate[\s_-]?limit(?:ed\b|[\s_-]error|\s+exceeded|\s+reached)"
    r"|(?:usage|quota)[\s_-](?:exceeded|exhausted)"
    r"|exceeded\s+(?:your\s+|the\s+)?(?:current\s+)?quota"
    r"|(?:you\s+have\s+)?exhausted\s+(?:your|the)\s+(?:[\w-]+\s+){0,3}?(?:quota|credits?|capacity|usage)"
    r"|resource[\s_-]?exhausted"
    r"|(?:http\s*|status\s*|code\s*)?429(?:\s+too\s+many\s+requests|\s*[:：(]|\s*$)"
    r"|too\s+many\s+requests"
    r"|out\s+of\s+(?:usage|credits?|quota)"
    r"|insufficient[\s_-](?:quota|credits?|balance|funds)"
    r"|(?:your\s+)?credit\s+balance\s+is\s+too\s+low"
    r"|exceeded\s+retry\s+limit.{0,80}?\b429\b"
    r"|(?:[\w-]+\s+){0,2}?(?:quota|capacity)\s+(?:exceeded|exhausted|reached)"
    r"|(?:利用|使用)(?:上限|制限|枠)"
    r"(?:に達し(?:ました|ています|たため)|を超え(?:ました|ています|たため)|超過)"
    r"|レート(?:制限|リミット)(?:に達し(?:ました|ています|たため)|を超え(?:ました|ています|たため)|超過|中)"
    r"|(?:クレジット|残高|利用枠)が?不足(?:しています|しました|のため|です)"
    r"|クォータ(?:を|が)?(?:超過|上限に達し)"
    r"|リクエスト(?:数|回数)?が多すぎ"
    r"|(?:週|日|月)間?の?(?:利用)?(?:上限|制限)に達し(?:ました|ています|たため)"
    r")",
    re.I,
)
# Agent errors Orca shows as the chat's reply, e.g. "⚠ INVALID_ARGUMENT (code 400): …" or
# "Codex ended this turn with an error."
_AGENT_ERROR_REPLY = re.compile(
    r"(?:[A-Z][A-Z_]{2,}\s*\(\s*code\s*\d{3}\s*\)\s*[:：]"
    r"|(?:[\w'’.-]+\s+){0,2}?ended\s+this\s+turn\s+with\s+an\s+error)"
)
# Words right after the error phrase that mean the reply explains the error instead of being one.
_EXPLAINS_ERROR = re.compile(
    r"\s*(?:は|とは|って|という|の意味|を|が|も|と|に(?:つ|関)|is\b|are\b|means\b|refers\b|occurs\b|happens\b)",
    re.I,
)
# Keywords that mark an Orca CLI error message (already a failure) as a rate-limit / quota failure.
_RATE_LIMIT_ERROR_WORDS = re.compile(
    r"usage[\s_-]?limit|rate[\s_-]?limit|quota|\b429\b|too many requests|resource[\s_-]?exhausted|"
    r"利用上限|使用上限|レート制限|クレジット不足",
    re.I,
)


def _strip_error_prefix(text: str) -> str:
    for _ in range(8):
        before = text
        for pattern in _ERROR_REPLY_PREFIXES:
            match = pattern.match(text)
            if match:
                text = text[match.end():]
        if text == before:
            break
    return text


def reply_failure_reason(text: str) -> Optional[str]:
    """"rate_limited" or "agent_error" when the bot's reply text is an error line, else None.

    Cautious on purpose: only a short reply that starts with a known error phrase counts, so a normal
    answer about rate limits or usage never triggers a failover.
    """
    stripped = (text or "").strip()
    if not stripped:
        return "empty_reply"
    if len(stripped) > ERROR_REPLY_MAX_CHARS:
        return None
    head = _strip_error_prefix(stripped)
    for reason, pattern in (("rate_limited", _RATE_LIMIT_REPLY), ("agent_error", _AGENT_ERROR_REPLY)):
        match = pattern.match(head)
        if match and not _EXPLAINS_ERROR.match(head[match.end():]):
            return reason
    return None


def error_failure_reason(exc: OrcaBridgeError) -> str:
    """Short, non-secret label for a failed primary attempt: the error code, marked when it is a limit."""
    code = re.sub(r"[^A-Za-z0-9_.:-]", "_", str(exc.code or "orca_error"))[:60]
    if code == "orca_usage_limit" or _RATE_LIMIT_ERROR_WORDS.search(exc.message or ""):
        return "rate_limited:" + code if code != "orca_usage_limit" else code
    return code


def is_usage_limit_notice(notice: Any) -> bool:
    """True when `orchestration send` says the chat stopped at its usage limit and only queued the message."""
    return isinstance(notice, str) and "usage limit" in notice.lower()


class OrcaClient:
    """Thread-safe client that talks to a dedicated Orca bot chat via the orca CLI."""

    def __init__(self, config: Config, state_file: Path) -> None:
        self.config = config
        self.state_file = state_file
        self._lock = threading.Lock()
        self._chat_id: Optional[str] = self._load_initial_chat_id()
        # Failover counters for /health; never written to state.json.
        self._stats_lock = threading.Lock()
        self._fallback_count = 0
        self._fallback_failures = 0
        self._last_fallback_at: Optional[str] = None
        self._last_fallback_reason: Optional[str] = None
        self._last_fallback_result: Optional[str] = None

    def _clean_env(self) -> Dict[str, str]:
        return {k: v for k, v in os.environ.items()
                if k not in ORCA_SESSION_ENV_VARS and k != "BRIDGE_API_TOKEN"}

    @property
    def chat_id(self) -> Optional[str]:
        return self._chat_id

    def fallback_chat_id(self, primary_ids: Tuple[Optional[str], ...] = ()) -> Optional[str]:
        """The standby chat to fail over to, or None when failover is off, unset or the same as the primary."""
        if not self.config.orca_fallback_enabled:
            return None
        fallback = self._normalize_chat_id(self.config.orca_fallback_chat_id)
        if not fallback:
            return None
        primaries = {self._normalize_chat_id(self._chat_id)} | {self._normalize_chat_id(p) for p in primary_ids}
        if fallback in primaries:
            return None
        return fallback

    def routing_status(self) -> Dict[str, Any]:
        """Routing and failover details for authenticated health requests."""
        fallback = self._normalize_chat_id(self.config.orca_fallback_chat_id)
        with self._stats_lock:
            return {
                "orca_bot": self.config.orca_bot,
                "orca_chat_id": self._normalize_chat_id(self._chat_id),
                "orca_chat_subject": self.config.orca_chat_subject,
                "orca_fallback_bot": self.config.orca_fallback_bot,
                "orca_fallback_chat_id": fallback,
                "fallback_enabled": self.fallback_chat_id() is not None,
                "fallback_count": self._fallback_count,
                "fallback_failures": self._fallback_failures,
                "last_fallback_at": self._last_fallback_at,
                "last_fallback_reason": self._last_fallback_reason,
                "last_fallback_result": self._last_fallback_result,
            }

    def _note_fallback(self, reason: str) -> None:
        with self._stats_lock:
            self._fallback_count += 1
            self._last_fallback_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            self._last_fallback_reason = reason
            self._last_fallback_result = "pending"

    def _note_fallback_result(self, ok: bool) -> None:
        with self._stats_lock:
            self._last_fallback_result = "succeeded" if ok else "failed"
            if not ok:
                self._fallback_failures += 1

    @classmethod
    def _normalize_chat_id(cls, value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        cleaned = value.strip()
        if not cleaned or cleaned == "new":
            return None
        if cleaned.startswith(SESSION_HANDLE_PREFIX):
            cleaned = cleaned[len(SESSION_HANDLE_PREFIX):].strip()
        if not cleaned or ":" in cleaned:
            return None
        return cleaned

    @staticmethod
    def _is_invalid_session_id_error(exc: OrcaBridgeError) -> bool:
        if exc.code == "agent_invalid_id":
            return True
        msg_lower = exc.message.lower()
        return "agent_invalid_id" in msg_lower or "is not an orca session id" in msg_lower

    @classmethod
    def _is_non_transient_read_error(cls, exc: OrcaBridgeError) -> bool:
        if exc.code in NON_TRANSIENT_READ_CODES:
            return True
        msg_lower = exc.message.lower()
        return any(
            marker in msg_lower
            for marker in (
                "agent_invalid_id",
                "is not an orca session id",
                "agent_unknown",
                "invalid_argument",
                "unknown option",
                "not_found",
            )
        )

    def _load_initial_chat_id(self) -> Optional[str]:
        override = self._normalize_chat_id(self.config.orca_chat_id_override)
        if override:
            return override
        if self.state_file.is_file():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                chat_id = self._normalize_chat_id(str(data.get("chat_id", "")))
                if chat_id:
                    return chat_id
            except Exception as exc:
                LOG.warning("Failed to read state file %s: %s", self.state_file, exc)
        return None

    def _save_chat_id(self, chat_id: str) -> None:
        normalized = self._normalize_chat_id(chat_id)
        if not normalized:
            return
        self._chat_id = normalized
        try:
            payload = {
                "bot": self.config.orca_bot,
                "chat_id": normalized,
                "updated_at": int(time.time()),
            }
            tmp_path = self.state_file.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp_path, self.state_file)
        except Exception as exc:
            LOG.warning("Failed to persist state file: %s", exc)

    def _run_orca(
        self,
        args: List[str],
        stdin_text: Optional[str] = None,
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        cmd = [self.config.orca_bin] + args
        try:
            proc = subprocess.run(
                cmd,
                input=stdin_text,
                env=self._clean_env(),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError:
            raise OrcaBridgeError(
                "Orca CLI binary not found",
                status_code=502,
                code="orca_cli_missing",
            )
        except subprocess.TimeoutExpired:
            raise OrcaBridgeError(
                "Orca CLI command timed out",
                status_code=504,
                code="orca_cli_timeout",
            )

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()

        parsed: Optional[Dict[str, Any]] = None
        if stdout:
            try:
                parsed = json.loads(stdout)
            except json.JSONDecodeError:
                # Some Orca CLI commands may print diagnostic lines before JSON.
                start = stdout.find("{")
                if start != -1:
                    try:
                        parsed = json.loads(stdout[start:])
                    except json.JSONDecodeError:
                        parsed = None

        if proc.returncode != 0:
            err_msg = stderr or stdout or f"orca exited with code {proc.returncode}"
            if parsed and isinstance(parsed.get("error"), dict):
                err_code = parsed["error"].get("code", "orca_error")
                err_detail = parsed["error"].get("message", err_msg)
                raise OrcaBridgeError(
                    f"{err_code}: {err_detail}",
                    status_code=502,
                    code=str(err_code),
                )
            raise OrcaBridgeError(err_msg, status_code=502, code="orca_cli_failed")

        if parsed is None:
            raise OrcaBridgeError(
                "Orca CLI returned non-JSON output",
                status_code=502,
                code="orca_invalid_json",
            )
        if not parsed.get("ok", False):
            err = parsed.get("error") or {}
            raise OrcaBridgeError(
                f"{err.get('code', 'orca_error')}: {err.get('message', 'Unknown Orca error')}",
                status_code=502,
                code=str(err.get("code", "orca_error")),
            )
        return parsed

    def _discover_existing_chat_id(self) -> Optional[str]:
        try:
            data = self._run_orca(
                ["bot", "chats", "--bot", self.config.orca_bot, "--json"],
                timeout=15.0,
            )
        except OrcaBridgeError as exc:
            LOG.warning("Failed to list bot chats: %s", exc.message)
            return None

        chats = (data.get("result") or {}).get("chats") or []
        subject = self.config.orca_chat_subject
        best_id: Optional[str] = None
        best_activity: float = -1.0
        for idx, chat in enumerate(chats):
            if chat.get("closed") or chat.get("home"):
                continue
            title = str(chat.get("title") or "")
            if subject in title:
                cid = self._normalize_chat_id(str(chat.get("id") or ""))
                if not cid:
                    continue
                raw_ts = chat.get("lastActivityAt")
                activity = float(raw_ts) if isinstance(raw_ts, (int, float)) else float(-idx)
                if best_id is None or activity > best_activity:
                    best_id = cid
                    best_activity = activity
        return best_id

    def _send_to_chat(self, chat_selector: str, body: str) -> Tuple[str, str]:
        msg_id, to_handle, _notice = self._send_message(chat_selector, body)
        return msg_id, to_handle

    def _send_message(self, chat_selector: str, body: str, bot: Optional[str] = None) -> Tuple[str, str, str]:
        """Send body to a bot chat; returns (message id, target handle, Orca's `next` notice)."""
        args = [
            "orchestration",
            "send",
            "--to",
            f"bot:{bot or self.config.orca_bot}",
            "--chat",
            chat_selector,
            "--subject",
            self.config.orca_chat_subject,
            "--type",
            "question",
            "--from",
            self.config.orca_from_handle,
            "--body-file",
            "-",
            "--json",
            "--full",
        ]
        data = self._run_orca(args, stdin_text=body, timeout=30.0)
        result = data.get("result") or {}
        message = result.get("message") or {}
        msg_id = str(message.get("id") or "").strip()
        to_handle = str(message.get("to_handle") or "").strip()
        if not msg_id or not to_handle:
            raise OrcaBridgeError(
                "Orca send did not return message id or target session handle",
                status_code=502,
                code="orca_incomplete_send",
            )
        notice = result.get("next")
        return msg_id, to_handle, notice if isinstance(notice, str) else ""

    def _extract_chat_id(self, to_handle: str) -> Optional[str]:
        if to_handle.startswith(SESSION_HANDLE_PREFIX):
            return self._normalize_chat_id(to_handle)
        return None

    def _resolve_read_handle(
        self,
        to_handle: str,
        fallback_chat_id: Optional[str],
        req_id: str,
        chat_selector: str,
    ) -> Tuple[str, str]:
        """Resolve an `orca_session_id:<chat_id>` handle for `orca agent read`.

        Never returns a `run:...` handle; when `to_handle` is bound to a Run, falls back
        to the known/saved chat ID or re-discovers the dedicated chat via `orca bot chats`.
        """
        direct_cid = self._extract_chat_id(to_handle)
        if direct_cid:
            return f"{SESSION_HANDLE_PREFIX}{direct_cid}", direct_cid

        candidate = (
            self._normalize_chat_id(fallback_chat_id)
            or self._normalize_chat_id(self._chat_id)
            or self._discover_existing_chat_id()
        )
        if candidate:
            return f"{SESSION_HANDLE_PREFIX}{candidate}", candidate

        LOG.error(
            "[%s] Could not resolve session read_handle for to_handle=%s chat_selector=%s",
            req_id,
            to_handle,
            chat_selector,
        )
        raise OrcaBridgeError(
            f"Could not resolve Orca session ID for target handle {to_handle}",
            status_code=502,
            code="orca_unresolvable_session",
        )

    def _check_inbox_reply(self, msg_id: str, timeout: float = 15.0) -> Optional[str]:
        try:
            data = self._run_orca(
                [
                    "orchestration",
                    "inbox",
                    "--terminal",
                    self.config.orca_from_handle,
                    "--limit",
                    "50",
                    "--full",
                    "--json",
                ],
                timeout=timeout,
            )
        except OrcaBridgeError:
            return None

        messages = (data.get("result") or {}).get("messages") or []
        for m in messages:
            if m.get("from_handle") == self.config.orca_from_handle:
                continue
            payload_raw = m.get("payload") or ""
            thread_id = str(m.get("thread_id") or "")
            if msg_id in str(payload_raw) or thread_id == msg_id:
                body = str(m.get("body") or "").strip()
                if body:
                    return body
        return None

    def ask(self, prompt_body: str, req_id: str, timeout: Optional[float] = None) -> Tuple[str, str]:
        """Send prompt_body to the configured bot's dedicated chat and wait for reply text.

        When the primary chat fails (send / CLI error, timeout, failed or empty turn, usage limit) or answers
        with a rate-limit / quota error line, the same prompt is re-sent once to the fallback chat
        (ORCA_FALLBACK_CHAT_ID). One hop only; the primary chat ID in memory and state.json never changes to
        the fallback, so the next request tries the primary first again.
        """
        wait_seconds = self.config.orca_timeout_seconds if timeout is None else timeout
        with self._lock:
            primary_before = self._normalize_chat_id(self._chat_id)
            can_fail_over = self.fallback_chat_id((primary_before,)) is not None
            try:
                reply, msg_id = self._ask_primary(prompt_body, req_id, wait_seconds, can_fail_over)
            except OrcaBridgeError as exc:
                fallback = self.fallback_chat_id((primary_before,))
                if fallback is None:
                    raise
                return self._fail_over(fallback, primary_before, error_failure_reason(exc), prompt_body, req_id)
            reason = reply_failure_reason(reply)
            if reason is None:
                return reply, msg_id
            fallback = self.fallback_chat_id((primary_before,))
            if fallback is None:
                LOG.warning("[%s] Primary chat %s replied with what looks like an error (%s) msg_id=%s; "
                            "no fallback chat configured", req_id, self._chat_id or "new", reason, msg_id)
                return reply, msg_id
            return self._fail_over(fallback, primary_before, reason + "_reply", prompt_body, req_id)

    def _fail_over(self, fallback: str, primary: Optional[str], reason: str, prompt_body: str,
                   req_id: str) -> Tuple[str, str]:
        """Re-send the original prompt once to the fallback chat. Never chains to a further chat."""
        LOG.warning("[%s] Primary chat %s failed (%s); failing over to fallback chat %s",
                    req_id, primary or self._chat_id or "new", reason, fallback)
        self._note_fallback(reason)
        try:
            reply, msg_id = self._ask_fallback(fallback, prompt_body, req_id)
            fallback_reason = reply_failure_reason(reply)
            if fallback_reason is not None:
                raise OrcaBridgeError(f"Fallback chat replied with an error line ({fallback_reason})",
                                      status_code=502, code=f"orca_{fallback_reason}_reply")
        except OrcaBridgeError as exc:
            self._note_fallback_result(False)
            LOG.error("[%s] Fallback chat %s also failed (%s); giving up (1 failover max)", req_id, fallback,
                      exc.code)
            raise OrcaBridgeError(
                f"Primary chat {primary or 'new'} failed ({reason}) and fallback chat {fallback} also failed "
                f"({exc.code}): {exc.message}",
                status_code=exc.status_code,
                code="orca_fallback_failed",
            ) from exc
        self._note_fallback_result(True)
        LOG.info("[%s] Fallback chat %s answered msg_id=%s", req_id, fallback, msg_id)
        return reply, msg_id

    def _ask_primary(self, prompt_body: str, req_id: str, wait_seconds: float,
                     can_fail_over: bool) -> Tuple[str, str]:
        chat_id = self._normalize_chat_id(self._chat_id)
        if not chat_id:
            chat_id = self._discover_existing_chat_id()
            if chat_id:
                self._save_chat_id(chat_id)

        chat_selector = chat_id if chat_id else "new"
        try:
            msg_id, to_handle, notice = self._send_message(chat_selector, prompt_body)
        except OrcaBridgeError as exc:
            # With a fallback chat, a failed send fails over instead of replacing the primary with a new chat.
            if chat_selector != "new" and not can_fail_over:
                LOG.warning(
                    "[%s] Send to saved chat %s failed (%s); creating a new dedicated chat",
                    req_id,
                    chat_selector,
                    exc.code,
                )
                chat_id = None
                self._chat_id = None
                chat_selector = "new"
                msg_id, to_handle, notice = self._send_message("new", prompt_body)
            else:
                raise

        read_handle, resolved_chat_id = self._resolve_read_handle(
            to_handle=to_handle,
            fallback_chat_id=chat_id,
            req_id=req_id,
            chat_selector=chat_selector,
        )
        if resolved_chat_id != self._chat_id:
            self._save_chat_id(resolved_chat_id)

        LOG.info(
            "[%s] Sent to Orca bot=%s msg_id=%s chat_id=%s to_handle=%s read_handle=%s",
            req_id,
            self.config.orca_bot,
            msg_id,
            resolved_chat_id,
            to_handle,
            read_handle,
        )
        if is_usage_limit_notice(notice):
            # Orca queued the message in a chat stopped at its usage limit; it would not start before the reset.
            if can_fail_over:
                raise OrcaBridgeError(f"Primary chat {resolved_chat_id} stopped at its usage limit; "
                                      "the message was only queued", status_code=503, code="orca_usage_limit")
            LOG.warning("[%s] Chat %s stopped at its usage limit; the message is queued until it continues",
                        req_id, resolved_chat_id)
        return self._wait_for_reply(msg_id, to_handle, read_handle, req_id, wait_seconds, rediscover=True)

    def _ask_fallback(self, fallback: str, prompt_body: str, req_id: str) -> Tuple[str, str]:
        """Ask the fallback chat. Never rediscovers, creates or saves a chat: state.json keeps the primary."""
        bot = self.config.orca_fallback_bot
        msg_id, to_handle, notice = self._send_message(fallback, prompt_body, bot=bot)
        read_handle = f"{SESSION_HANDLE_PREFIX}{self._extract_chat_id(to_handle) or fallback}"
        LOG.info("[%s] Sent to fallback chat bot=%s msg_id=%s chat_id=%s to_handle=%s read_handle=%s",
                 req_id, bot, msg_id, fallback, to_handle, read_handle)
        if is_usage_limit_notice(notice):
            raise OrcaBridgeError(f"Fallback chat {fallback} stopped at its usage limit; the message was only queued",
                                  status_code=503, code="orca_usage_limit")
        return self._wait_for_reply(msg_id, to_handle, read_handle, req_id,
                                    self.config.orca_fallback_timeout_seconds, rediscover=False, bot=bot)

    def _wait_for_reply(self, msg_id: str, to_handle: str, read_handle: str, req_id: str, wait_seconds: float,
                        rediscover: bool, bot: Optional[str] = None) -> Tuple[str, str]:
        """Poll `orca agent read` until the turn that took msg_id ends; returns (reply text, msg_id).

        rediscover=True (primary only) re-resolves a stale chat ID once and saves the result to state.json.
        """
        deadline = time.monotonic() + max(0.0, wait_seconds)
        seen_working_after_msg = False
        seen_msg_in_entries = False
        empty_done_polls = 0
        poll_count = 0
        retried_chat_discovery = False
        skip_next_sleep = False

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if skip_next_sleep:
                skip_next_sleep = False
            else:
                sleep_for = min(self.config.poll_interval_seconds, remaining)
                if sleep_for > 0:
                    time.sleep(sleep_for)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break

            poll_count += 1
            cmd_timeout = min(15.0, max(1.0, remaining))
            try:
                read_data = self._run_orca(
                    ["agent", "read", read_handle, "--limit", "100", "--json"],
                    timeout=cmd_timeout,
                )
            except OrcaBridgeError as exc:
                if (
                    rediscover
                    and not retried_chat_discovery
                    and (self._is_invalid_session_id_error(exc) or exc.code == "agent_unknown")
                ):
                    retried_chat_discovery = True
                    rediscovered = self._discover_existing_chat_id()
                    if rediscovered:
                        new_handle = f"{SESSION_HANDLE_PREFIX}{rediscovered}"
                        LOG.warning(
                            "[%s] agent read failed (%s) for read_handle=%s (to_handle=%s); "
                            "re-resolved chat_id=%s -> read_handle=%s",
                            req_id,
                            exc.code,
                            read_handle,
                            to_handle,
                            rediscovered,
                            new_handle,
                        )
                        if rediscovered != self._chat_id:
                            self._save_chat_id(rediscovered)
                        read_handle = new_handle
                        skip_next_sleep = True
                        continue
                if self._is_non_transient_read_error(exc):
                    LOG.error(
                        "[%s] agent read fatal error (code=%s, read_handle=%s, to_handle=%s): %s",
                        req_id,
                        exc.code,
                        read_handle,
                        to_handle,
                        exc.message,
                    )
                    raise
                LOG.warning(
                    "[%s] agent read transient error (code=%s, read_handle=%s): %s",
                    req_id,
                    exc.code,
                    read_handle,
                    exc.message,
                )
                continue

            result = read_data.get("result") or {}
            state = str(result.get("state") or "").lower()
            entries = result.get("entries") or []
            limited = bool(result.get("limited", False))

            msg_idx: Optional[int] = None
            for i, entry in enumerate(entries):
                if (
                    entry.get("kind") == "message"
                    and entry.get("role") == "user"
                    and msg_id in str(entry.get("text") or "")
                ):
                    msg_idx = i

            inbox_timeout = min(10.0, max(1.0, deadline - time.monotonic()))
            if msg_idx is not None:
                seen_msg_in_entries = True
                turn_assistants: List[str] = []
                saw_turn_activity = False
                next_turn_started = False
                for entry in entries[msg_idx + 1 :]:
                    kind = entry.get("kind")
                    role = entry.get("role")
                    if kind == "message" and role == "user":
                        if turn_assistants:
                            next_turn_started = True
                            break
                        continue
                    saw_turn_activity = True
                    if kind == "message" and role == "assistant":
                        txt = str(entry.get("text") or "").strip()
                        if txt:
                            turn_assistants.append(txt)

                if state == "working" and not next_turn_started:
                    seen_working_after_msg = True

                if state == "done" or next_turn_started:
                    inbox_reply = self._check_inbox_reply(msg_id, timeout=inbox_timeout)
                    if inbox_reply:
                        return inbox_reply, msg_id
                    if turn_assistants:
                        return turn_assistants[-1], msg_id
                    empty_done_polls += 1
                    empty_limit = 2 if (seen_working_after_msg or saw_turn_activity) else 5
                    if empty_done_polls >= empty_limit:
                        raise OrcaBridgeError(
                            "Orca bot finished without producing a reply message",
                            status_code=502,
                            code="orca_empty_reply",
                        )
                elif state in ("error", "failed", "aborted"):
                    inbox_reply = self._check_inbox_reply(msg_id, timeout=inbox_timeout)
                    if inbox_reply:
                        return inbox_reply, msg_id
                    raise OrcaBridgeError(
                        f"Orca bot turn ended with state={state}",
                        status_code=502,
                        code="orca_turn_failed",
                    )
                else:
                    empty_done_polls = 0
            elif seen_msg_in_entries and limited:
                # Fallback if >100 tool entries in this turn pushed our user prompt out of the window.
                turn_assistants = []
                next_turn_started = False
                for entry in entries:
                    if entry.get("kind") == "message" and entry.get("role") == "user":
                        next_turn_started = True
                        break
                    if entry.get("kind") == "message" and entry.get("role") == "assistant":
                        txt = str(entry.get("text") or "").strip()
                        if txt:
                            turn_assistants.append(txt)
                if state == "done" or next_turn_started:
                    inbox_reply = self._check_inbox_reply(msg_id, timeout=inbox_timeout)
                    if inbox_reply:
                        return inbox_reply, msg_id
                    if turn_assistants:
                        return turn_assistants[-1], msg_id

            # Periodically check inbox in case bot replied via orchestration reply
            if poll_count % 3 == 0:
                inbox_reply = self._check_inbox_reply(msg_id, timeout=inbox_timeout)
                if inbox_reply:
                    return inbox_reply, msg_id

        raise OrcaBridgeError(
            f"Timed out waiting for {bot or self.config.orca_bot} response after "
            f"{int(wait_seconds)}s",
            status_code=504,
            code="orca_timeout",
        )


def extract_message_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                text = item.strip()
                if text:
                    parts.append(text)
            elif isinstance(item, dict):
                item_type = item.get("type")
                if item_type in (None, "text", "input_text"):
                    text = str(item.get("text") or item.get("content") or "").strip()
                    if text:
                        parts.append(text)
        return "\n".join(parts).strip()
    return ""


def build_orca_prompt(payload: Dict[str, Any], canvas_context: str = "") -> str:
    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        raise OrcaBridgeError(
            "'messages' must be a non-empty list",
            status_code=400,
            code="invalid_request_error",
        )

    parsed: List[Tuple[str, str]] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "").strip().lower()
        text = extract_message_text(m.get("content"))
        if role and text:
            parsed.append((role, text))

    if not parsed:
        raise OrcaBridgeError(
            "No non-empty message content found in 'messages'",
            status_code=400,
            code="invalid_request_error",
        )

    latest_user_idx: Optional[int] = None
    for i in range(len(parsed) - 1, -1, -1):
        if parsed[i][0] == "user":
            latest_user_idx = i
            break

    if latest_user_idx is None:
        latest_user_idx = len(parsed) - 1

    latest_utterance = parsed[latest_user_idx][1]

    system_notes = [
        text[:400] for role, text in parsed[:latest_user_idx] if role in ("system", "developer")
    ]
    # Async mode's own acknowledgements carry no content; the real replies live in the Orca chat.
    prior_turns = [
        (role, text[:300])
        for role, text in parsed[:latest_user_idx]
        if role == "user" or (role == "assistant" and text not in (VOICE_ACK_TEXT, VOICE_BUSY_TEXT))
    ][-4:]

    sections: List[str] = [HUD_INSTRUCTION]

    max_tokens = payload.get("max_tokens") or payload.get("max_completion_tokens")
    if isinstance(max_tokens, int) and 0 < max_tokens <= 200:
        sections.append(f"（補足: max_tokens={max_tokens} の指定があるため特に短く返答してください）")

    if system_notes:
        sections.append("【クライアント指定の補足指示】\n" + "\n".join(system_notes[-2:]))

    if prior_turns:
        ctx_lines = [
            f"{'ユーザー' if r == 'user' else 'アシスタント'}: {t}" for r, t in prior_turns
        ]
        sections.append("【直近の会話文脈】\n" + "\n".join(ctx_lines))

    if canvas_context:
        sections.append(canvas_context + "\n表示データは参照用です。ダッシュボードの OpenWidgets は Home と Slot 1〜4 の5つで、"
                        "Home（OpenWidgets Home）は通知・返答用（通知と音声返答が自動で表示されます）、"
                        "Slot 1〜4（OpenWidgets 1〜4）は自由スロットです（稼働=有効のものだけが眼鏡に出ています）。"
                        "ユーザーがボードの切替・更新・消去を依頼したら、openwidgets"
                        " の mode / set / clear に --slot（home または 1〜4）を付けて実行してください"
                        "（例: 「3番をタスクにして」→ openwidgets mode tasks --slot 3、「ホームをニュースに」→ --slot home）。"
                        "「N番」「スロットN」は Slot N（--slot N）です。"
                        "ボードの本文や補足には署名・区分名を付けず、書き手は --editor で指定します。"
                        "長い文章や多くの項目を複数のスロットに分けて出すときは openwidgets spread を使います"
                        "（スロットを指定しなければ有効な自由スロットだけに自動で分割。範囲指定は --slots 1-3）。")
    sections.append("【最新のユーザー発話】\n" + latest_utterance)
    return "\n\n".join(sections)


def plugin_version(version: Optional[str]) -> Optional[Tuple[int, int, int]]:
    """X-EvenHub-Plugin-Version ("0.3.0") as (0, 3, 0); None when absent or not x.y.z."""
    parts = (version or "").strip().split(".")
    if len(parts) != 3 or not all(part.isdigit() and len(part) <= 6 for part in parts):
        return None
    return tuple(int(part) for part in parts)


def legacy_plugin(version: Optional[str]) -> bool:
    """True for an X-EvenHub-Plugin-Version below 0.2.1, the slot numbering before Home."""
    parsed = plugin_version(version)
    return parsed is not None and parsed < LEGACY_SLOT_VERSION


def wrap_layout(version: Optional[str]) -> bool:
    """True for an X-EvenHub-Plugin-Version of 0.3.0 or later: the layout with the avatar containers."""
    parsed = plugin_version(version)
    return parsed is not None and parsed >= WRAP_LAYOUT_VERSION


def side_layout(version: Optional[str]) -> bool:
    """True for an X-EvenHub-Plugin-Version of 0.4.0 or later: the layout with the side image containers."""
    parsed = plugin_version(version)
    return parsed is not None and parsed >= SIDE_LAYOUT_VERSION


def inset_body_layout(version: Optional[str]) -> bool:
    # Home 0.6.4 adds settings controls and keeps the 0.6.3 widget geometry.
    return plugin_version(version) in ((0, 6, 3), (0, 6, 4))


def continued_card_layout(version: Optional[str]) -> bool:
    parsed = plugin_version(version)
    return parsed is not None and parsed >= (0, 6, 1)


def common_layout(version: Optional[str]) -> bool:
    parsed = plugin_version(version)
    return parsed is not None and parsed >= (0, 6, 0)


def tile_layout(version: Optional[str]) -> bool:
    """True only for an X-EvenHub-Plugin-Version of exactly 0.5.1: the Card of four 100 x 100 tiles card_tile_0..3.

    0.5.2 through 0.5.x (and everything from 0.4.0 to 0.5.0) have the v0.4.0 layout of 22 containers.
    """
    return plugin_version(version) == TILE_LAYOUT_VERSION


def clean_plain_text(text: str) -> str:
    """Lightly normalize whitespace without altering meaningful content."""
    text = text.replace("\r\n", "\n").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def split_for_sse(text: str, chunk_size: int = 40) -> List[str]:
    if not text:
        return []
    return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]


class VoiceJob(NamedTuple):
    req_id: str
    prompt: str
    utterance: str
    queued_at: float


class VoiceJobQueue:
    """Runs voice requests one at a time, in arrival order, on a single background thread.

    One at a time keeps consecutive requests from competing for replies in the Even G2 Voice chat.
    """

    def __init__(self, run: Callable[[VoiceJob], None], maxsize: int) -> None:
        self._run = run
        self.maxsize = maxsize
        self._jobs: queue.Queue = queue.Queue(maxsize=maxsize)
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def submit(self, job: VoiceJob) -> bool:
        """Queue a job; False when maxsize jobs are already waiting."""
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="voice-jobs", daemon=True)
                self._thread.start()
        try:
            self._jobs.put_nowait(job)
        except queue.Full:
            return False
        return True

    def pending(self) -> int:
        return self._jobs.qsize()

    def join(self) -> None:
        """Block until every queued job has finished (used by tests)."""
        self._jobs.join()

    def stop(self) -> None:
        dropped = 0
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                break
            self._jobs.task_done()
            if job is not None:
                dropped += 1
        if dropped:
            LOG.warning("voice_job status=dropped reason=shutdown count=%d", dropped)
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                try:
                    self._jobs.put_nowait(None)
                except queue.Full:
                    pass  # A daemon thread; it ends with the process.

    def _loop(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                if job is None:
                    return
                self._run(job)
            except Exception as exc:
                # The runner reports its own failures; this only keeps the thread alive.
                LOG.error("[%s] voice_job status=crashed error=%s", getattr(job, "req_id", "-"),
                          type(exc).__name__)
            finally:
                self._jobs.task_done()


class BridgeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: Tuple[str, int], config: Config, orca: Optional[OrcaClient]) -> None:
        self.config = config
        self.orca = orca
        super().__init__(server_address, BridgeRequestHandler)
        self.assistant = AssistantFeed(orca, ASSISTANT_STATE_FILE)
        self.muse_inbox = MuseInbox(BASE_DIR / "muse-inbox.json", config.api_token)
        self.voice_jobs = VoiceJobQueue(self.run_voice_job, config.voice_queue_max)
        self.canvas = None
        try:
            self.canvas = CanvasStore(BASE_DIR / "canvas-state.json")
            self.renderer = CanvasRenderer(self.canvas, News(), lambda: getattr(self.assistant, "canvas_tasks", None),
                                           home_show_question=config.home_show_question)
        except (ValueError, OSError):
            LOG.error("Canvas state unavailable")

    def redact(self, text: str, replacement: str = "[REDACTED]") -> str:
        token = self.config.api_token
        return text.replace(token, replacement) if token else text

    def remember_voice(self, utterance: str, answer: str) -> None:
        if self.canvas is None:
            return
        try:
            self.canvas.remember(self.redact(utterance, "[非表示]"), self.redact(answer, "[非表示]"))
        except Exception:
            LOG.warning("Canvas history unavailable")

    def free_slots(self) -> Optional[Dict[int, Dict[str, Any]]]:
        """The free slots as they are now, so a voice reply later knows which ones its turn changed."""
        if self.canvas is None:
            return None
        try:
            slots = self.canvas.slots()
            return {slot: slots[slot] for slot in FREE}
        except Exception:
            LOG.warning("Canvas slots unavailable")
            return None

    def notify_voice(self, req_id: str, title: str, body: str, footer: str = "", reply: bool = False,
                     before: Optional[Dict[int, Dict[str, Any]]] = None) -> bool:
        """Queue an OpenWidgets notification; Home (the notification and reply slot) shows it too.

        reply=True: a reply that Home's Expanded view cannot show whole continues on free slots that
        are unchanged since `before` (the free slots when the voice turn began); see CanvasRenderer.reply.
        """
        if self.canvas is None:
            LOG.error("[%s] voice_job status=notify_failed reason=canvas_unavailable", req_id)
            return False
        body = self.redact(body, "[非表示]").strip()
        if len(body) > NOTIFY_BODY_CHARS:
            body = body[:NOTIFY_BODY_CHARS - 1] + "…"
        try:
            item = {"title": title[:NOTIFY_TITLE_CHARS], "body": body}
            footer = " ".join(self.redact(footer, "[非表示]").split())[:NOTIFY_FOOTER_CHARS]
            if footer:
                item["footer"] = footer
            if reply:
                # The primary and fallback voice chats can belong to different bots.
                if self.config.orca_bot == self.config.orca_fallback_bot:
                    item["author"] = "Orca"
                result = self.renderer.reply(item, before, editor=VOICE_EDITOR)
            else:
                result = self.canvas.update({"notify": item})
        except Exception as exc:
            LOG.error("[%s] voice_job status=notify_failed reason=%s", req_id, type(exc).__name__)
            return False
        if reply:
            LOG.info("[%s] voice_job status=notified title=%s pending=%s continued=%s pages=%s/%s truncated=%s",
                     req_id, title, result.get("pending"),
                     ",".join(str(slot) for slot in result.get("continued", [])) or "-",
                     result.get("pages"), result.get("pages_needed"), result.get("truncated"))
        else:
            LOG.info("[%s] voice_job status=notified title=%s pending=%s", req_id, title, result.get("pending"))
        return True

    def run_voice_job(self, job: VoiceJob) -> None:
        started = time.monotonic()
        waited_ms = int((started - job.queued_at) * 1000)
        LOG.info("[%s] voice_job status=started waited_ms=%d", job.req_id, waited_ms)
        # Free slots the agent writes during this turn (openwidgets set / mode / spread) differ from
        # this snapshot afterwards; a long reply never continues on them.
        before = self.free_slots()
        try:
            answer, msg_id = self.orca.ask(job.prompt, job.req_id, timeout=self.config.async_timeout_seconds)
            reply = clean_plain_text(answer)
            if not reply:
                raise OrcaBridgeError("Orca bot returned an empty reply", code="orca_empty_reply")
        except Exception as exc:
            code = exc.code if isinstance(exc, OrcaBridgeError) else "internal_error"
            LOG.error("[%s] voice_job status=failed code=%s error=%s elapsed_ms=%d detail=%s",
                      job.req_id, code, type(exc).__name__, int((time.monotonic() - started) * 1000),
                      json.dumps(self.redact(str(exc))[:300], ensure_ascii=False))
            self.notify_voice(job.req_id, VOICE_ERROR_TITLE, VOICE_ERROR_BODY)
            return
        self.remember_voice(job.utterance, reply)
        question = " ".join((job.utterance or "").split())
        notified = self.notify_voice(job.req_id, VOICE_REPLY_TITLE, reply, "Q: " + question if question else "",
                                     reply=True, before=before)
        LOG.info("[%s] voice_job status=done msg_id=%s reply_chars=%d notified=%s elapsed_ms=%d",
                 job.req_id, msg_id, len(reply), notified, int((time.monotonic() - started) * 1000))


class BridgeRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server: BridgeHTTPServer
    _assistant_request: Optional[Tuple[str, float]] = None

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress default BaseHTTPRequestHandler stderr logs; we emit safe structured logs.
        return

    def send_response(self, code: int, message: Optional[str] = None) -> None:
        super().send_response(code, message)
        if self._assistant_request and self._assistant_request[0].startswith("/api/canvas/"):
            self.send_header("Cache-Control", "no-store")
        if self._assistant_request is not None:
            path, started = self._assistant_request
            self._assistant_request = None
            # For SSE, measure time until the response starts, before streaming events.
            LOG.info("%s %s -> %d in %dms",
                     self.command, path, code, round((time.monotonic() - started) * 1000))

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-EvenHub-Plugin-Version")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send_json(self, status_code: int, payload: Dict[str, Any], *, no_store: bool = False) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self._send_cors_headers()
        if no_store:
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _send_openai_error(self, status_code: int, message: str, err_type: str, code: str) -> None:
        self._send_json(
            status_code,
            {
                "error": {
                    "message": message,
                    "type": err_type,
                    "param": None,
                    "code": code,
                }
            },
        )

    def _check_auth(self) -> bool:
        expected = self.server.config.api_token
        if not expected:
            LOG.error("BRIDGE_API_TOKEN is empty; rejecting request")
            return False
        auth_header = self.headers.get("Authorization") or ""
        parts = auth_header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        provided = parts[1].strip()
        return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))

    def _assistant_auth(self) -> bool:
        if self._check_auth():
            return True
        self._send_openai_error(401, "Invalid or missing Bearer token",
                                "authentication_error", "invalid_api_key")
        return False

    def _assistant_error(self, status: int, message: str, code: str) -> None:
        self._send_openai_error(status, message,
                                "invalid_request_error" if status < 500 else "server_error", code)

    def _require_orca(self) -> bool:
        if self.server.orca is not None:
            return True
        self._assistant_error(503, "The optional Orca integration is disabled", "agent_not_configured")
        return False

    def _assistant_get(self, path: str) -> None:
        if not self._assistant_auth():
            return
        feed = self.server.assistant
        if path == "/api/assistant/status":
            if not self._require_orca():
                return
            try:
                status = feed.status()
            except Exception:
                self._assistant_error(503, "Orca status temporarily unavailable", "status_unavailable")
                return
            self._send_json(200, status)
            return
        query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
        since = query.get("since", [self.headers.get("Last-Event-ID") or "0"])
        try:
            if len(since) != 1 or not re.fullmatch(r"[0-9]{1,19}", since[0]):
                raise ValueError
            cursor = int(since[0])
        except ValueError:
            self._assistant_error(400, "since must be a nonnegative sequence number", "invalid_since")
            return
        if path == "/api/assistant/notifications":
            self._send_json(200, feed.since(cursor))
            return
        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self._write_sse(": connected\n\n")
            while not feed.stopped.is_set():
                batch = feed.next_batch(cursor, 15)
                if not batch["notifications"]:
                    self._write_sse(": keepalive\n\n")
                for row in batch["notifications"]:
                    cursor = row["seq"]
                    self._write_sse(f"id: {cursor}\nevent: notification\ndata: "
                                    + json.dumps(row, ensure_ascii=False) + "\n\n")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def _assistant_post(self, path: str, started: float, req_id: str) -> None:
        if not self._assistant_auth():
            return
        if path == "/api/assistant/ask" and not self._require_orca():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= min(self.server.config.max_body_bytes, 64 * 1024):
                raise ValueError
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            self._assistant_error(400, "Expected a UTF-8 JSON object within size limits", "invalid_json")
            return
        item_id = payload.get("item_id")
        if item_id is not None and (type(item_id) is not int or not 0 < item_id < 2**63):
            self._assistant_error(400, "item_id must be a positive integer", "invalid_item_id")
            return
        if path == "/api/assistant/notify":
            title, body = payload.get("title"), payload.get("body")
            priority, source = payload.get("priority"), payload.get("source")
            kind = payload.get("kind")
            if (not isinstance(title, str) or not title.strip() or len(title) > 140
                or not isinstance(body, str) or len(body) > 2000
                or priority not in ("normal", "high") or source not in ("orca", "muse", "test")
                or kind not in (None, "needs_you")):
                self._assistant_error(400, "Invalid title, body, priority, source or kind", "invalid_notification")
                return
            try:
                notification = self.server.assistant.append(event(title.strip(), body.strip(), priority,
                                                                  source, item_id, kind))
            except (OSError, UnicodeError):
                self._assistant_error(503, "Could not save notification", "notification_unavailable")
                return
            self._send_json(201, {"ok": True, "notification": notification})
            return
        question, mode = payload.get("text"), payload.get("mode", "ask")
        if not isinstance(question, str) or not question.strip() or len(question) > 4000 or mode not in ("ask", "reply"):
            self._assistant_error(400, "Invalid text or mode", "invalid_question")
            return
        context = ""
        if item_id is not None:
            purpose = "返答" if mode == "reply" else "確認"
            context = f"以下は Item #{item_id} への{purpose}です。Item の文脈を確認してください。\n"
        try:
            answer, _ = self.server.orca.ask(f"{HUD_INSTRUCTION}\n\n{context}{question.strip()}", req_id)
        except OrcaBridgeError as error:
            self._assistant_error(error.status_code, "Orca bot could not answer", error.code)
            return
        reply = plain(answer)
        if not reply:
            self._assistant_error(502, "Orca bot returned an empty reply", "empty_reply")
            return
        self._send_json(200, {"ok": True, "reply": reply, "hud_pages": hud_pages(reply),
                              "chat_id": self.server.orca.chat_id,
                              "elapsed_ms": round((time.monotonic() - started) * 1000)})

    def _path_only(self) -> str:
        return urlparse(self.path).path.rstrip("/") or "/"

    def _widget_preview_asset(self, prefix: str) -> None:
        path = urlparse(self.path).path
        if path == prefix:
            self.send_response(301)
            self.send_header("Location", f"{prefix}/")
            self.end_headers()
            return
        name = path[len(prefix) + 1:] or "index.html"
        if name not in CANVAS_ASSETS:
            self._assistant_error(404, "Unknown preview asset", "not_found")
            return
        try:
            data = (CANVAS_PUBLIC / name).read_bytes()
        except OSError:
            self._assistant_error(404, "Preview asset unavailable", "not_found")
            return
        self.send_response(200)
        self.send_header("Content-Type", CANVAS_ASSETS[name])
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _canvas_api(self, path: str) -> None:
        self._assistant_request = (path, time.monotonic())
        if path == CANVAS_UPDATE and not self._assistant_auth():
            return
        if self.server.canvas is None:
            self._assistant_error(503, "Canvas state unavailable", "unavailable")
            return
        try:
            data = {}
            if self.command == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                # The update path is authenticated before its body is read; it may carry four tiles.
                limit = (CANVAS_UPDATE_BODY_BYTES if path == CANVAS_UPDATE
                         else min(self.server.config.max_body_bytes, CANVAS_BODY_BYTES))
                if not 0 < length <= limit:
                    raise ValueError
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError
            recipient = self.headers.get("X-EvenHub-Recipient-Id")
            if path == CANVAS_WIDGET:
                token = data.get("apiToken")
                expected = self.server.config.api_token
                mapped = (expected and isinstance(token, str)
                          and hmac.compare_digest(token.encode(), expected.encode()))
                if not mapped and not self._check_auth():
                    self._assistant_error(401, "Invalid widget credential", "unauthorized")
                    return
                query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
                version = self.headers.get("X-EvenHub-Plugin-Version")
                slot = self._widget_slot(query, data, version)
                mode = query.get("mode", [None])[0]
                result = self.server.renderer.widget(mode, slot, wrap=wrap_layout(version),
                                                     side=side_layout(version), tiles=tile_layout(version),
                                                     common=common_layout(version),
                                                     continued_card=continued_card_layout(version),
                                                     inset_body=inset_body_layout(version))
                # Log which slot and widget version polled (a widget that stops polling shows up here).
                parsed = plugin_version(version)
                shown = ".".join(map(str, parsed)) if parsed else ("-" if version is None else "?")
                self._assistant_request = (f"{path} slot={slot} v={shown}", self._assistant_request[1])
                # Only a widget's own poll (the credential mapped into the body by the Even app, no
                # preview parameters) marks the slot as live. The settings page and CLI use Bearer.
                polled = bool(mapped) and mode is None and "preview" not in query
                # Only Home carries notifications; a free slot's recipient would never ACK.
                bind = recipient if slot == NOTICE_SLOT else None
                if polled or bind is not None:
                    self.server.canvas.touch(slot if polled else None, bind)
            elif path == CANVAS_NOTIFY:
                if set(data) != {"receivedIds"}:
                    raise ValueError
                result = self.server.canvas.poll(recipient, data["receivedIds"])
            elif data.get("action") == "show":
                # A client that names its editor on every request may send it here too; show writes nothing.
                if set(data) - {"action", "slot", "editor"}:
                    raise ValueError
                if "editor" in data:
                    validate_editor(data["editor"])
                slot = parse_slot(data.get("slot", NOTICE_SLOT))
                result = self.server.canvas.status(slot)
                result["current"] = self.server.renderer.contents(result, result["mode"], slot=slot)
                # An inline side image or the tiles are KBs of base64; show what they are instead.
                for board in (result["current"], *result.get("boards", {}).values()):
                    if isinstance(board, dict) and "side_image" in board:
                        board["side_image"] = describe_side(board["side_image"])
                    if isinstance(board, dict) and "tiles" in board:
                        board["tiles"] = describe_tiles(board["tiles"])
                result["slots"] = self.server.renderer.summaries()
            else:
                # Never persist the access credential, even if pasted into a board.
                if self.server.config.api_token in json.dumps(data, ensure_ascii=False):
                    raise ValueError
                if "spread" in data:
                    result = self.server.renderer.spread(data)
                else:
                    result = self.server.canvas.update(data)
        except UnboundRecipient:
            self._assistant_error(403, "Unbound notification recipient", "unbound_recipient")
            return
        except (ValueError, TypeError, RecursionError):
            self._assistant_error(400, "Invalid canvas request", "invalid_request")
            return
        except OSError:
            self._assistant_error(503, "Canvas temporarily unavailable", "unavailable")
            return
        self._send_json(200, result)

    @staticmethod
    def _widget_slot(query: Dict[str, List[str]], data: Dict[str, Any], plugin_version: Optional[str] = None):
        """The slot from ?slot=home|N or the JSON body; both may be given only if they agree. Default Home.

        A free-slot widget older than v0.2.1 still asks for ?slot=2..5; that is read as slot 1..4.
        """
        values = query.get("slot", [])
        if len(values) > 1:
            raise ValueError("Repeated slot")
        if values and values[0] in LEGACY_SLOTS and legacy_plugin(plugin_version):
            picked = {LEGACY_SLOTS[values[0]]}
        else:
            picked = {parse_slot(values[0])} if values else set()
        if "slot" in data:
            picked.add(parse_slot(data["slot"]))
        if len(picked) > 1:
            raise ValueError("Conflicting slot")
        return picked.pop() if picked else NOTICE_SLOT

    def _ask_canvas_voice(self, prompt_body, req_id):
        answer, message_id = self.server.orca.ask(prompt_body, req_id)
        self.server.remember_voice(self._voice_utterance, answer)
        return answer, message_id

    def do_OPTIONS(self) -> None:
        path = self._path_only()
        if path in ASSISTANT_GET or path in ASSISTANT_POST:
            self._assistant_request = (path, time.monotonic())
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_GET(self) -> None:
        path = self._path_only()
        for prefix in WIDGET_PREVIEW_PREFIXES:
            if path == prefix or path.startswith(f"{prefix}/"):
                self._widget_preview_asset(prefix)
                return
        if path == CANVAS_WIDGET:
            self._canvas_api(path)
            return
        if path in ASSISTANT_GET:
            self._assistant_request = (path, time.monotonic())
            self._assistant_get(path)
            return
        if path == INBOX_PATH:
            handle_inbox(self, path)
            return
        if path == "/health":
            self._send_json(HTTPStatus.OK, self._health(), no_store=True)
            return

        if path in ("/v1/models", "/models"):
            if not self._check_auth():
                LOG.warning("GET %s -> 401 unauthorized", path)
                self._send_openai_error(
                    HTTPStatus.UNAUTHORIZED,
                    "Invalid or missing Bearer token",
                    "authentication_error",
                    "invalid_api_key",
                )
                return
            if not self._require_orca():
                return
            model_id = self.server.config.default_model
            self._send_json(
                HTTPStatus.OK,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": model_id,
                            "object": "model",
                            "created": 1700000000,
                            "owned_by": "orca",
                        }
                    ],
                },
            )
            LOG.info("GET %s -> 200", path)
            return

        self._send_openai_error(
            HTTPStatus.NOT_FOUND,
            f"Unknown endpoint: {path}",
            "invalid_request_error",
            "not_found",
        )

    def _health(self) -> Dict[str, Any]:
        """Report liveness, with routing diagnostics for authenticated requests."""
        payload: Dict[str, Any] = {"ok": True}
        if not self._check_auth():
            return payload
        routing = getattr(self.server.orca, "routing_status", None)
        if callable(routing):
            try:
                payload.update(routing())
            except Exception as exc:
                LOG.warning("Routing status unavailable: %s", type(exc).__name__)
        payload["ok"] = True
        return payload

    def do_POST(self) -> None:
        started = time.monotonic()
        path = self._path_only()
        req_id = uuid.uuid4().hex[:12]

        if path in (CANVAS_WIDGET, CANVAS_NOTIFY, CANVAS_UPDATE):
            self._canvas_api(path)
            return
        if path in ASSISTANT_POST:
            self._assistant_request = (path, started)
            self._assistant_post(path, started, req_id)
            return
        if path in (INBOX_PATH, ACK_PATH):
            handle_inbox(self, path)
            return

        if path not in ("/v1/chat/completions", "/chat/completions"):
            self._send_openai_error(
                HTTPStatus.NOT_FOUND,
                f"Unknown endpoint: {path}",
                "invalid_request_error",
                "not_found",
            )
            return

        if not self._check_auth():
            LOG.warning("[%s] POST %s -> 401 unauthorized", req_id, path)
            self._send_openai_error(
                HTTPStatus.UNAUTHORIZED,
                "Invalid or missing Bearer token",
                "authentication_error",
                "invalid_api_key",
            )
            return
        if not self._require_orca():
            return

        try:
            content_length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send_openai_error(
                HTTPStatus.BAD_REQUEST,
                "Invalid Content-Length header",
                "invalid_request_error",
                "invalid_content_length",
            )
            return

        if content_length <= 0 or content_length > self.server.config.max_body_bytes:
            self._send_openai_error(
                HTTPStatus.BAD_REQUEST,
                "Request body is empty or exceeds size limit",
                "invalid_request_error",
                "invalid_body_size",
            )
            return

        raw_body = self.rfile.read(content_length)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._send_openai_error(
                HTTPStatus.BAD_REQUEST,
                "Request body must be valid UTF-8 JSON",
                "invalid_request_error",
                "invalid_json",
            )
            return

        if not isinstance(payload, dict):
            self._send_openai_error(
                HTTPStatus.BAD_REQUEST,
                "JSON root must be an object",
                "invalid_request_error",
                "invalid_json",
            )
            return

        stream = bool(payload.get("stream", False))
        model = str(payload.get("model") or self.server.config.default_model).strip()
        if not model:
            model = self.server.config.default_model

        async_ack = self.server.config.async_voice_ack
        try:
            context = ""
            if self.server.canvas is not None:
                try:
                    # The async acknowledgement must not wait on an RSS fetch; cached headlines suffice.
                    context = self.server.renderer.voice_context(fetch=not async_ack)
                except Exception:
                    LOG.warning("Canvas context unavailable")
            prompt_body = build_orca_prompt(payload, context)
            self._voice_utterance = next((extract_message_text(m.get("content")) for m in reversed(payload["messages"])
                                          if isinstance(m, dict) and m.get("role") == "user"), "")
        except OrcaBridgeError as exc:
            LOG.warning("[%s] POST %s -> %d (%s)", req_id, path, exc.status_code, exc.code)
            self._send_openai_error(exc.status_code, exc.message, "invalid_request_error", exc.code)
            return

        LOG.info(
            "[%s] POST %s stream=%s model=%s prompt_chars=%d async=%s",
            req_id,
            path,
            stream,
            model,
            len(prompt_body),
            async_ack,
        )

        if async_ack:
            self._handle_async_ack(req_id, path, model, prompt_body, stream, started)
        elif stream:
            self._handle_streaming(req_id, path, model, prompt_body, started)
        else:
            self._handle_non_streaming(req_id, path, model, prompt_body, started)

    @staticmethod
    def _completion(req_id: str, model: str, text: str) -> Dict[str, Any]:
        return {
            "id": f"chatcmpl-{req_id}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": text,
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            },
        }

    def _handle_async_ack(
        self,
        req_id: str,
        path: str,
        model: str,
        prompt_body: str,
        stream: bool,
        started: float,
    ) -> None:
        """Answer Even AI at once; the queued job delivers the real reply as a canvas notification."""
        jobs = self.server.voice_jobs
        accepted = jobs.submit(VoiceJob(req_id, prompt_body, self._voice_utterance, time.monotonic()))
        if accepted:
            LOG.info("[%s] voice_job status=queued waiting=%d", req_id, jobs.pending())
        else:
            LOG.warning("[%s] voice_job status=rejected reason=queue_full limit=%d", req_id, jobs.maxsize)
        text = VOICE_ACK_TEXT if accepted else VOICE_BUSY_TEXT
        try:
            if stream:
                completion_id = f"chatcmpl-{req_id}"
                created = int(time.time())
                self._start_sse()
                self._write_sse_chunk(completion_id, created, model, {"role": "assistant", "content": ""})
                for piece in split_for_sse(text, chunk_size=40):
                    self._write_sse_chunk(completion_id, created, model, {"content": piece})
                self._write_sse_chunk(completion_id, created, model, {}, finish_reason="stop")
                self._write_sse("data: [DONE]\n\n")
            else:
                self._send_json(HTTPStatus.OK, self._completion(req_id, model, text))
        except (BrokenPipeError, ConnectionResetError):
            LOG.warning("[%s] Client disconnected before the acknowledgement; job %s", req_id,
                        "still runs" if accepted else "was not queued")
            return
        LOG.info("[%s] POST %s stream=%s -> 200 ack=%s in %dms", req_id, path, stream,
                 "queued" if accepted else "busy", int((time.monotonic() - started) * 1000))

    def _handle_non_streaming(
        self,
        req_id: str,
        path: str,
        model: str,
        prompt_body: str,
        started: float,
    ) -> None:
        try:
            reply_text, msg_id = self._ask_canvas_voice(prompt_body, req_id)
            reply_text = clean_plain_text(reply_text)
        except OrcaBridgeError as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            LOG.error(
                "[%s] POST %s stream=False -> %d (%s) in %dms: %s",
                req_id,
                path,
                exc.status_code,
                exc.code,
                elapsed_ms,
                exc.message,
            )
            self._send_openai_error(exc.status_code, exc.message, "server_error", exc.code)
            return
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            LOG.exception("[%s] Unexpected error in %dms: %s", req_id, elapsed_ms, exc)
            self._send_openai_error(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "Internal bridge error",
                "server_error",
                "internal_error",
            )
            return

        self._send_json(HTTPStatus.OK, self._completion(req_id, model, reply_text))
        elapsed_ms = int((time.monotonic() - started) * 1000)
        LOG.info(
            "[%s] POST %s stream=False -> 200 msg_id=%s reply_chars=%d in %dms",
            req_id,
            path,
            msg_id,
            len(reply_text),
            elapsed_ms,
        )

    def _start_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()

    def _write_sse(self, text: str) -> None:
        self.wfile.write(text.encode("utf-8"))
        self.wfile.flush()

    def _write_sse_chunk(
        self,
        completion_id: str,
        created: int,
        model: str,
        delta: Dict[str, Any],
        finish_reason: Optional[str] = None,
    ) -> None:
        chunk = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": delta,
                    "finish_reason": finish_reason,
                }
            ],
        }
        self._write_sse("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n")

    def _handle_streaming(
        self,
        req_id: str,
        path: str,
        model: str,
        prompt_body: str,
        started: float,
    ) -> None:
        completion_id = f"chatcmpl-{req_id}"
        created = int(time.time())

        self._start_sse()

        done_event = threading.Event()
        holder: Dict[str, Any] = {}

        def worker() -> None:
            try:
                reply_text, msg_id = self._ask_canvas_voice(prompt_body, req_id)
                holder["reply"] = clean_plain_text(reply_text)
                holder["msg_id"] = msg_id
            except OrcaBridgeError as exc:
                holder["error"] = exc
            except Exception as exc:
                holder["error"] = OrcaBridgeError(
                    f"Internal bridge error: {exc}",
                    status_code=500,
                    code="internal_error",
                )
            finally:
                done_event.set()

        t = threading.Thread(target=worker, daemon=True)
        t.start()

        try:
            # Emit initial role chunk immediately to establish stream
            self._write_sse_chunk(completion_id, created, model, {"role": "assistant", "content": ""})

            keepalive_interval = max(1.0, self.server.config.sse_keepalive_seconds)
            while not done_event.wait(timeout=keepalive_interval):
                self._write_sse(": keepalive\n\n")

            if "error" in holder:
                exc: OrcaBridgeError = holder["error"]
                elapsed_ms = int((time.monotonic() - started) * 1000)
                LOG.error(
                    "[%s] POST %s stream=True error (%s) in %dms: %s",
                    req_id,
                    path,
                    exc.code,
                    elapsed_ms,
                    exc.message,
                )
                if exc.code == "orca_timeout":
                    fallback_msg = "応答がタイムアウトしました。もう一度お試しください。"
                else:
                    fallback_msg = "応答の取得に失敗しました。少し時間を置いて再度お試しください。"
                self._write_sse_chunk(completion_id, created, model, {"content": fallback_msg})
                self._write_sse_chunk(completion_id, created, model, {}, finish_reason="stop")
                self._write_sse("data: [DONE]\n\n")
                return

            reply_text = str(holder.get("reply") or "")
            msg_id = str(holder.get("msg_id") or "")
            for piece in split_for_sse(reply_text, chunk_size=40):
                self._write_sse_chunk(completion_id, created, model, {"content": piece})

            self._write_sse_chunk(completion_id, created, model, {}, finish_reason="stop")
            self._write_sse("data: [DONE]\n\n")

            elapsed_ms = int((time.monotonic() - started) * 1000)
            LOG.info(
                "[%s] POST %s stream=True -> 200 msg_id=%s reply_chars=%d in %dms",
                req_id,
                path,
                msg_id,
                len(reply_text),
                elapsed_ms,
            )
        except (BrokenPipeError, ConnectionResetError):
            elapsed_ms = int((time.monotonic() - started) * 1000)
            LOG.warning("[%s] Client disconnected during SSE stream after %dms", req_id, elapsed_ms)


def main() -> int:
    load_dotenv(ENV_FILE)
    config = Config()

    if not config.api_token:
        LOG.error("BRIDGE_API_TOKEN is not set in %s", ENV_FILE)
        return 1

    class RedactingFormatter(logging.Formatter):
        def format(self, record: logging.LogRecord) -> str:
            return super().format(record).replace(config.api_token, "[REDACTED]")

    for handler in LOG.handlers:
        formatter = handler.formatter
        if formatter:
            handler.setFormatter(RedactingFormatter(formatter._fmt, formatter.datefmt))

    orca_client = OrcaClient(config, STATE_FILE) if config.orca_enabled else None
    server = BridgeHTTPServer((config.host, config.port), config, orca_client)

    def handle_signal(signum: int, _frame: Any) -> None:
        LOG.info("Received signal %d; shutting down...", signum)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    LOG.info("Starting OpenWidgets bridge on http://%s:%d (Orca integration %s)",
             config.host, config.port, "enabled" if orca_client else "disabled")
    if orca_client is not None:
        LOG.info("Orca routing: bot=%s primary chat=%s subject=%s fallback chat=%s async=%s",
                 config.orca_bot, orca_client.chat_id or "new", config.orca_chat_subject,
                 orca_client.fallback_chat_id() or "-", config.async_voice_ack)
    try:
        if orca_client is not None:
            server.assistant.start()
        server.serve_forever(poll_interval=0.5)
    finally:
        server.voice_jobs.stop()
        server.assistant.stop()
        server.server_close()
        LOG.info("Server stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
