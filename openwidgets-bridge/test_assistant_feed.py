"""Exercise Item transitions and notification persistence without writing real Orca Items."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from assistant_feed import AssistantFeed, event, hud_pages, question_summary


class FakeOrca:
    config = SimpleNamespace(orca_bot="fake")

    def __init__(self):
        self.status = "planned"
        self.events = [{"id": "e1", "kind": "made", "at": 1795880000000,
                        "data": {"status": self.status}}]

    def _run_orca(self, args, timeout):
        item = {"uid": "example", "number": 7, "status": self.status,
                "lastEventId": self.events[-1]["id"], "title": "表示の確認", "description": "",
                "updatedAt": self.events[-1]["at"], "question": None}
        command = args[1:3]
        if command == ["item", "list"]:
            result = {"items": [item], "nextCursor": None}
        elif command == ["item", "show"]:
            events = self.events
            if "--after" in args:
                cursor = args[args.index("--after") + 1]
                events = events[next(i + 1 for i, row in enumerate(events) if row["id"] == cursor):]
            result = {"events": events}
        elif command == ["work", "list"]:
            result = {"items": [
                {"id": "active", "state": "working", "startedAt": 1795880000000},
                {"id": "closed", "state": "completed", "startedAt": 1795880000000}
            ]}
        else:
            raise AssertionError(command)
        return {"result": result}


class AssistantFeedTests(unittest.TestCase):
    def test_transitions_and_restart(self):
        orca = FakeOrca()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notifications.json"
            feed = AssistantFeed(orca, path)
            feed.collect()
            self.assertEqual(feed.since(0)["notifications"], [])
            self.assertEqual([row["id"] for row in feed.status()["active_workers"]], ["active"])

            orca.status = "needs_you"
            orca.events += [
                {"id": "e2", "kind": "commented", "at": 1795880100000,
                 "data": {"text": "色を選んでください"}},
                {"id": "e3", "kind": "status", "at": 1795880100001,
                 "data": {"from": "planned", "to": "needs_you"}},
            ]
            feed.collect()
            self.assertEqual(feed.status()["needs_you"][0]["summary"], "色を選んでください")
            self.assertEqual([row["kind"] for row in feed.since(0)["notifications"]], ["comment", "needs_you"])

            restarted = AssistantFeed(orca, path)
            orca.status = "done"
            orca.events.append({"id": "e4", "kind": "status", "at": 1795880200000,
                                "data": {"from": "needs_you", "to": "done"}})
            restarted.collect()
            restarted.collect()
            self.assertEqual(restarted.status()["open_items"], [])
            self.assertEqual([row["kind"] for row in restarted.since(2)["notifications"]], ["done"])
            self.assertEqual(restarted.append(event("テスト", "", "normal", "test", None))["seq"], 4)

    def test_retention_and_page_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = AssistantFeed(FakeOrca(), Path(tmp) / "notifications.json")
            feed.commit([event("テスト", "", "normal", "test", None) for _ in range(105)])
            page = feed.since(0)
            self.assertTrue(page["truncated"])
            self.assertEqual(page["oldest_seq"], 6)
            self.assertEqual(len(page["notifications"]), 100)
        pages = hud_pages("日" * 81)
        self.assertEqual([len(page.splitlines()) for page in pages], [4, 1])
        self.assertEqual(question_summary({"questions": [{"prompt": "どちらにしますか"}]}), "どちらにしますか")


if __name__ == "__main__":
    unittest.main()
