"""Muse inbox persistence and bridge/CLI contract, isolated from the live bridge."""

import contextlib
import http.client
import io
import json
import os
import runpy
import secrets
import stat
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import server
from muse_inbox import ACK_PATH, INBOX_PATH, InboxFull, MuseInbox


class InboxTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "muse-inbox.json"
        self.token = secrets.token_hex(24)
        self.inbox = MuseInbox(self.path, self.token)

    def reopen(self):
        return MuseInbox(self.path, self.token)

    def test_private_persistence_fifo_and_exclusive_cursors(self):
        with patch("muse_inbox.time.time_ns", return_value=1_796_601_600_123_456_000):
            first = self.inbox.send({"subject": "件名", "body": "一件目"})["message"]
            second = self.inbox.send({"body": "二件目", "in_reply_to": first["id"]})["message"]
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(self.reopen().list(), {"ok": True, "messages": [first, second], "count": 2})
        local = datetime.fromisoformat(first["created_at"]).astimezone(timezone(timedelta(hours=9)))
        for cursor in (first["id"], local.isoformat(), "2026-12-07T00:00:00.123456Z",
                       "2026-12-07T09:00:00.123456789+0900", "1796601600.123456"):
            self.assertEqual(self.reopen().list(cursor)["messages"], [second])
        self.assertEqual(self.inbox.list("1796601600")["count"], 2)
        self.assertEqual(self.inbox.list(second["id"])["count"], 0)

    def test_ack_removes_body_and_preserves_cursor_after_restart(self):
        with patch("muse_inbox.time.time_ns", return_value=1_796_601_600_000_000_000):
            msg_id = self.inbox.send({"body": "delete after ACK"})["message"]["id"]
            ack = self.inbox.ack(["unknown", msg_id, msg_id])
            self.assertEqual(ack, {"ok": True, "acked": [msg_id], "remaining": 0})
            self.assertNotIn("delete after ACK", self.path.read_text())
            again = self.reopen()
            self.assertEqual(again.ack([msg_id]), {"ok": True, "acked": [], "remaining": 0})
            next_row = again.send({"body": "next"})["message"]
        self.assertGreater(next_row["id"], msg_id)
        self.assertEqual(again.list(msg_id)["messages"], [next_row])

    def test_secret_fields_bounds_and_full_queue(self):
        first = self.inbox.send({"body": "original"})["message"]
        saved = self.path.read_bytes()
        for name in ("subject", "body", "in_reply_to"):
            with self.assertRaises(ValueError) as error:
                self.inbox.send({"body": "x", name: "before " + self.token + " after"})
            self.assertFalse(self.token in str(error.exception))
        with self.assertRaises(ValueError):
            self.inbox.ack([self.token])
        for data in ({}, {"body": " \t"}, {"body": "x" * 8001}, {"body": []},
                     {"body": "x", "subject": "あ" * 201}, {"body": "x", "in_reply_to": "a" * 201},
                     {"body": "x", "extra": self.token}, {"body": chr(0xd800)}):
            with self.assertRaises(ValueError):
                self.inbox.send(data)
        self.assertEqual(self.path.read_bytes(), saved)
        with patch("muse_inbox.MAX_PENDING", 1):
            with self.assertRaises(InboxFull):
                self.inbox.send({"body": "second"})
            self.inbox.ack([first["id"]])
            self.assertEqual(self.inbox.send({"body": "あ" * 8000})["pending"], 1)

    def test_failed_atomic_write_preserves_memory_and_disk(self):
        original = self.inbox.send({"body": "original"})["message"]
        with patch("muse_inbox.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.inbox.send({"body": "retry"})
            with self.assertRaises(OSError):
                self.inbox.ack([original["id"]])
        self.assertEqual(self.inbox.list()["messages"], [original])
        self.assertEqual(self.reopen().list(), self.inbox.list())
        self.assertEqual(list(self.path.parent.glob(".muse-inbox-*")), [])
        self.assertEqual(self.inbox.ack([original["id"]])["remaining"], 0)

    def test_unreadable_state_cannot_be_replaced_by_new_message(self):
        self.inbox.send({"body": "original"})
        self.path.write_text("bad JSON")
        with self.assertRaises(OSError):
            self.reopen().send({"body": "replacement"})
        self.assertEqual(self.path.read_text(), "bad JSON")

    def test_concurrent_sends_and_ack_retries(self):
        with ThreadPoolExecutor(max_workers=8) as workers:
            sent = list(workers.map(lambda i: self.inbox.send({"body": str(i)}), range(20)))
            ids = sorted(entry["message"]["id"] for entry in sent)
            self.assertEqual(len(set(ids)), 20)
            self.assertEqual([row["id"] for row in self.reopen().list()["messages"]], ids)
            acks = list(workers.map(self.inbox.ack, [ids[:12], ids[8:]]))
        self.assertEqual(sorted(acks[0]["acked"] + acks[1]["acked"]), ids)
        self.assertEqual(self.reopen().list()["count"], 0)


class InboxHTTPTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.token = secrets.token_hex(24)
        config = server.Config()
        config.api_token = self.token
        with patch.object(server, "BASE_DIR", self.dir), patch.object(server, "ASSISTANT_STATE_FILE", self.dir / "feed"):
            self.httpd = server.BridgeHTTPServer(("127.0.0.1", 0), config, None)
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.voice_jobs.stop)
        self.addCleanup(self.httpd.shutdown)

    def call(self, path, data=None, auth=True, recipient=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = "Bearer " + self.token
        if recipient:
            headers["X-EvenHub-Recipient-Id"] = recipient
        try:
            body = json.dumps(data).encode() if data is not None else None
            conn.request("POST" if body is not None else "GET", path, body, headers)
            response = conn.getresponse()
            return response.status, json.load(response)
        finally:
            conn.close()

    def test_auth_send_list_ack(self):
        for path, data in [(INBOX_PATH, None), (INBOX_PATH, {"body": "request"}), (ACK_PATH, {"ids": []})]:
            self.assertEqual(self.call(path, data, auth=False)[0], 401)
        status, sent = self.call(INBOX_PATH, {"body": "回答"})
        self.assertEqual((status, sent["ok"], sent["pending"]), (200, True, 1))
        row = sent["message"]
        self.assertEqual((row["subject"], row["in_reply_to"]), ("", ""))
        self.assertEqual(self.call(INBOX_PATH), (200, {"ok": True, "count": 1, "messages": [row]}))
        for since in (row["id"], row["created_at"], str(datetime.fromisoformat(row["created_at"]).timestamp())):
            self.assertEqual(self.call(INBOX_PATH + "?" + urlencode({"since": since}))[1]["count"], 0)
        self.assertEqual(self.call(INBOX_PATH + "?since=" + row["created_at"])[1]["count"], 0)
        for expected in ([row["id"]], []):
            status, ack = self.call(ACK_PATH, {"ids": ["missing", row["id"]]})
            self.assertEqual((status, ack), (200, {"ok": True, "acked": expected, "remaining": 0}))
        self.assertEqual(self.call(INBOX_PATH), (200, {"ok": True, "messages": [], "count": 0}))

    def test_bad_input_and_secrets_do_not_escape(self):
        with self.assertLogs(server.LOG, level="INFO") as logs:
            for key in ("subject", "body", "in_reply_to"):
                status, error = self.call(INBOX_PATH, {"body": "x", key: self.token})
                self.assertEqual(status, 400)
                self.assertFalse(self.token in json.dumps(error))
            for query in ("since=", "since=not-a-date", "since=1&since=2", "since=" + self.token):
                self.assertEqual(self.call(INBOX_PATH + "?" + query)[0], 400)
            for data in (None, "wrong", [False], ["x"] * 257):
                self.assertEqual(self.call(ACK_PATH, {"ids": data})[0], 400)
        self.assertFalse(self.token in "\n".join(logs.output))
        self.assertFalse((self.dir / "muse-inbox.json").exists())
        with patch("muse_inbox.MAX_PENDING", 1):
            self.assertEqual(self.call(INBOX_PATH, {"body": "one"})[0], 200)
            self.assertEqual(self.call(INBOX_PATH, {"body": "two"})[0], 409)

    def test_existing_canvas_widget_update_notify(self):
        status, widget = self.call(server.CANVAS_WIDGET, {"apiToken": self.token}, auth=False, recipient="home")
        self.assertEqual((status, widget["card_header"]), (200, "Home"))
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"notify": {"body": "確認"}})[0], 200)
        status, result = self.call(server.CANVAS_NOTIFY, {"receivedIds": []}, auth=False, recipient="home")
        notice = result["notification"]
        self.assertEqual((status, notice["available"], notice["description"]), (200, True, "確認"))
        self.assertEqual(self.call(INBOX_PATH)[1]["messages"], [])

    def test_cli_send_file_list_and_ack(self):
        cli = Path(__file__).with_name("muse-inbox")
        source = self.dir / "reply.txt"
        source.write_text("本文\n二行目", encoding="utf-8")
        connect = http.client.HTTPConnection

        def local(host, port, timeout):
            self.assertEqual((host, port), ("127.0.0.1", 8787))
            return connect(host, self.httpd.server_port, timeout=timeout)

        def run(*args):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), patch.object(sys, "argv", [str(cli), *args]), \
                    patch.dict(os.environ, BRIDGE_API_TOKEN=self.token), patch.object(server, "load_dotenv"), \
                    patch.object(http.client, "HTTPConnection", local):
                runpy.run_path(str(cli), run_name="__main__")
            result = stdout.getvalue()
            self.assertFalse(self.token in result)
            return result

        sent = json.loads(run("send", "--body-file", str(source), "--subject", "件名", "--in-reply-to", "item_1"))
        row = sent["message"]
        self.assertEqual(row["body"], source.read_text())
        self.assertIn(row["id"], run("list"))
        self.assertEqual(json.loads(run("list", "--json", "--since", row["created_at"]))["count"], 0)
        self.assertEqual(json.loads(run("ack", row["id"]))["remaining"], 0)


if __name__ == "__main__":
    unittest.main()
