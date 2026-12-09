"""Contracts of the owner's common layout, including the delivery path."""
import base64
import json
import random
import unittest
from pathlib import Path

import server
import canvas_avatars
import tempfile
import threading
import urllib.request
import urllib.error
from unittest.mock import Mock, patch
from canvas_artwork import BLANK, CARD_BLANK, KEYS, images
from canvas_avatars import decode_png, encode_png
from canvas_render import expanded_pages, home_fits, text_px
from canvas_side import inline_value
from canvas_tiles import place
from canvas_store import CanvasStore, SLOTS

ROOT = Path(__file__).resolve().parent.parent / "openwidgets-widget"
LAYOUT = json.loads((ROOT / "public/widget/layout.json").read_text())
MANIFEST = json.loads((ROOT / "public/widget/manifest.json").read_text())


def crossing(w=160, h=200):
    """A circle, a diagonal, and two black-on-light crossings spanning both crop edges."""
    pixels = bytearray()
    for y in range(h):
        for x in range(w):
            ring = 46**2 < (x - w//2)**2 + (y - h//2)**2 < 50**2
            if ring or abs(y - (h/2 + (x - w/2)*0.65)) < 3:
                pixels.extend((255, 255, 255, 255))
            elif 8 < x < w-8 and abs(y - h//2) < 6 or 8 < y < h-8 and abs(x - w//2) < 6:
                pixels.extend((120, 190, 80, 160))
            else:
                pixels.extend((255, 30, 80, 0))
    return encode_png(w, h, pixels)


def assembled(payload):
    result = bytearray(160 * 200 * 4)
    for i, key in enumerate(KEYS):
        w, h, piece = decode_png(base64.b64decode(payload[key], validate=True))
        assert (w, h) == (80, 100)
        for row in range(h):
            dst = ((i//2*h + row)*160 + i%2*w)*4
            result[dst:dst+w*4] = piece[row*w*4:(row+1)*w*4]
    return result


class CommonLayoutTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        temp = Path(tmp.name)
        avatar_root = temp / "avatars"
        avatar_patch = patch.object(canvas_avatars, "ROOT", avatar_root)
        avatar_patch.start()
        self.addCleanup(avatar_patch.stop)
        for editor, names in {"muse": ("normal", "happy", "sleep"), "orca": ("normal",)}.items():
            folder = avatar_root / editor
            folder.mkdir(parents=True)
            for name in names:
                (folder / (name + ".png")).write_bytes(encode_png(1, 1, bytes([255] * 4)))
        self.config = server.Config()
        self.config.api_token = "test-credential"
        with patch.object(server, "BASE_DIR", temp), patch.object(server, "ASSISTANT_STATE_FILE", temp / "assistant"):
            self.httpd = server.BridgeHTTPServer(("127.0.0.1", 0), self.config, None)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.voice_jobs.stop)
        thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(self.httpd.shutdown)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def call(self, path, data=None, version=None, bearer=True, method=None):
        headers = {"Content-Type": "application/json"}
        if bearer:
            headers["Authorization"] = "Bearer " + self.config.api_token
        if version is not None:
            headers["X-EvenHub-Plugin-Version"] = version
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(self.url + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else {}), resp.headers
        except urllib.error.HTTPError as err:
            return err.code, {}, err.headers

    def get(self, slot="home", version="0.6.3"):
        status, payload, _ = self.call(server.CANVAS_WIDGET + f"?slot={slot}&preview=1", version=version)
        self.assertEqual(status, 200)
        return payload

    def test_dashboard_without_an_orca_connection(self):
        with patch.dict(server.os.environ, {}, clear=True):
            self.assertFalse(server.Config().orca_enabled)
        with patch.dict(server.os.environ, {"ORCA_CHAT_ID": "existing-chat"}, clear=True):
            self.assertTrue(server.Config().orca_enabled)
            with patch.dict(server.os.environ, {"BRIDGE_ORCA_ENABLED": "false"}):
                self.assertFalse(server.Config().orca_enabled)

        question = {"model": "openclaw", "messages": [{"role": "user", "content": "Hello"}]}
        self.assertEqual(self.call("/v1/models", bearer=False)[0], 401)
        self.assertEqual(self.call("/v1/models")[0], 503)
        self.assertEqual(self.call("/v1/chat/completions", question)[0], 503)
        update = {"slot": 4, "mode": "brief", "title": "Test board", "card": "Agent-neutral update"}
        self.assertEqual(self.call(server.CANVAS_UPDATE, update)[0], 200)
        self.assertIn("Test board", self.get("4")["card_header"])

    def test_health_only_exposes_orca_routing_to_authenticated_clients(self):
        routing = {"orca_bot": "test-bot", "orca_chat_id": "test-primary", "fallback_enabled": True}
        orca = Mock()
        orca.routing_status.return_value = routing
        with patch.object(self.httpd, "orca", orca):
            status, payload, headers = self.call("/health", bearer=False)
            self.assertEqual((status, payload), (200, {"ok": True}))
            self.assertEqual(headers["Cache-Control"], "no-store")

            req = urllib.request.Request(self.url + "/health", headers={"Authorization": "Bearer incorrect"})
            with urllib.request.urlopen(req, timeout=5) as response:
                self.assertEqual(json.load(response), {"ok": True})
            orca.routing_status.assert_not_called()

            status, payload, headers = self.call("/health")
            self.assertEqual((status, payload), (200, {"ok": True, **routing}))
            self.assertEqual(headers["Cache-Control"], "no-store")
            orca.routing_status.assert_called_once_with()

    def test_editor_without_local_avatars(self):
        with patch.object(canvas_avatars, "ROOT", canvas_avatars.ROOT / "missing"):
            for editor in ("muse", "orca"):
                self.assertEqual(self.call(server.CANVAS_UPDATE, {"card": "Hello", "editor": editor})[0], 200)
                view = self.get()
                self.assertTrue(view["card_byline"].endswith(" · " + editor.title()))
                self.assertEqual(view["card_avatar"], CARD_BLANK)
                self.assertTrue(all(view[key] == BLANK for key in KEYS))

    def test_widget_preview_paths(self):
        for prefix in ("/openwidgets", "/orca-canvas"):
            with self.subTest(prefix=prefix):
                url = self.url + prefix
                with urllib.request.urlopen(url, timeout=5) as response:
                    self.assertEqual(response.geturl(), url + "/")
                    self.assertEqual(response.read(), (ROOT / "public/index.html").read_bytes())
                status, layout, _ = self.call(prefix + "/widget/layout.json")
                self.assertEqual(status, 200)
                self.assertEqual(layout, LAYOUT)

    def bounds(self, payload):
        self.assertEqual(set(payload), set(MANIFEST["bindings"]))
        for view, width in (("card", 352), ("expanded", 576)):
            boxes = LAYOUT[view]
            rectangles = []
            for box in boxes["textObject"] + boxes["imageObject"]:
                name = box["containerName"]
                x, y, w, h = (box[k] for k in ("xPosition", "yPosition", "width", "height"))
                self.assertTrue(0 <= x < x + w <= width and 0 <= y < y + h <= 288, name)
                for l, t, r, b in rectangles:
                    self.assertFalse(l < x+w and x < r and t < y+h and y < b, name)
                rectangles.append((x,y,x+w,y+h))
                if box in boxes["textObject"]:
                    value = payload[name]
                    self.assertLessEqual(len(value.encode()), 512)
                    self.assertLessEqual(28 * len(value.splitlines()), h, name)
                    self.assertTrue(all(text_px(line) <= w for line in value.splitlines()), name)
                else:
                    self.assertEqual(decode_png(base64.b64decode(payload[name]))[:2], (w,h))
        self.assertLess(len(json.dumps(payload, ensure_ascii=False).encode()), 256000)

    def test_coordinates_pixels_and_snapshot(self):
        tiles = sorted(LAYOUT["expanded"]["imageObject"], key=lambda box: box["containerName"])
        def rect(box):
            return tuple(box[k] for k in ("xPosition", "yPosition", "width", "height"))

        self.assertEqual([rect(b) for b in tiles], [
            (402, 44, 80, 100), (482, 44, 80, 100), (402, 144, 80, 100), (482, 144, 80, 100),
        ])
        self.assertEqual(rect(LAYOUT["card"]["imageObject"][0]), (252, 190, 90, 90))
        exp_text = {box["containerName"]: rect(box) for box in LAYOUT["expanded"]["textObject"]}
        self.assertEqual(exp_text["exp_art_heading"], (403, 10, 159, 28))
        self.assertEqual(exp_text["exp_side_body"], (29, 42, 366, 200))
        self.assertEqual(exp_text["exp_meta"], (403, 252, 160, 28))
        for w, h in ((160, 200), (213, 173)):
            png = crossing(w, h)
            payload = {"expanded_image": inline_value(png), "mode": "brief", "card": "要約",
                       "detail": "経路の説明", "author": "Kana", "editor": "orca", "avatar": "muse:happy"}
            self.assertEqual(self.call(server.CANVAS_UPDATE, payload)[0], 200)
            view = self.get()
            self.bounds(view)
            expected = place(*decode_png(png), 160, 200, dither=True)
            self.assertEqual(assembled(view), expected)
            self.assertRegex(view["card_byline"], r"^\d\d/\d\d \d\d:\d\d · Orca$")
            self.assertEqual(view["card_byline"], view["exp_wrap_foot"])
            self.assertEqual(view["exp_art_heading"], "")
            self.assertEqual(view["exp_meta"], "")
            self.assertNotEqual(view["card_avatar"], CARD_BLANK)
        class ChangingAsset:
            calls = 0
            def source(self, name):
                self.calls += 1
                return crossing(80 + self.calls, 80)
        assets = ChangingAsset()
        card, heading, crops = images({"avatar":"muse:normal"}, assets, "brief")
        self.assertEqual((assets.calls, heading), (1, "Muse"))
        self.assertEqual(assembled(dict(zip(KEYS, crops))), place(*decode_png(crossing(81,80)), 160, 200, dither=True))
        self.assertEqual(decode_png(base64.b64decode(card))[2], place(*decode_png(crossing(81,80)), 90,90,dither=True))

    def test_editor_and_image_presence_are_independent(self):
        update = lambda data: self.call(server.CANVAS_UPDATE, data)[0]
        self.assertEqual(update({"card":"old", "author":"Kana", "editor":"muse"}), 200)
        self.assertTrue(self.get()["card_byline"].endswith(" · Muse"))
        self.assertEqual(self.get()["exp_art_heading"], "")
        self.assertNotEqual(self.get()["exp_art_0"], BLANK)
        self.assertEqual(update({"card":"new", "editor":"orca", "avatar":"none"}), 200)
        view = self.get()
        self.assertTrue(all(view[k] == BLANK for k in KEYS))
        self.assertEqual(view["card_avatar"], CARD_BLANK)
        self.assertRegex(view["card_byline"], r"^\d\d/\d\d \d\d:\d\d · Orca$")
        self.assertEqual(update({"expanded_image":"invalid PNG"}), 400)
        self.assertEqual(self.get(), view)
        self.assertEqual(update({"avatar":"muse:normal", "expanded_image":"none"}), 200)
        self.assertTrue(all(self.get()[k] == BLANK for k in KEYS))

    def test_signature_is_removed_only_from_display(self):
        card = "12/08 夜の予定\n\nMuse 夜"
        detail = "予定は夜\nOrca 夜間当番\nOrca　夜"
        self.httpd.canvas.update({"card":card, "detail":detail, "footer":"Muse"})
        saved = self.httpd.canvas.path.read_bytes()
        for version in ("0.6.0", "0.6.1", "0.6.2", "0.6.3"):
            view = self.get(version=version)
            self.assertEqual(view["card_side_body"], "12/08 夜の予定")
            self.assertEqual(view["card_wrap_foot"], "")
            self.assertEqual(view["exp_side_body"], "予定は夜\nOrca 夜間当番")
            self.assertRegex(view["card_byline"], r"^\d\d/\d\d \d\d:\d\d · Muse$")
            self.assertEqual(view["exp_wrap_foot"], view["card_byline"])
        self.assertEqual(self.get(version="0.5.2")["exp_wrap_foot"], "Muse")
        self.assertEqual(self.httpd.canvas.path.read_bytes(), saved)
        raw = self.httpd.canvas.snapshot()["boards"]["brief"]
        self.assertEqual((raw["card"],raw["detail"],raw["footer"]), (card,detail,"Muse"))

    def test_source_notes_dates_and_prose_are_preserved(self):
        for genuine in ("Muse 夜の連絡", "担当は Muse 夜", "「Orca 夜」", "夜", "Muse", "Muse 夜\n翌朝"):
            self.httpd.canvas.update({"card":genuine, "detail":genuine, "footer":"出典 Muse 夜"})
            view = self.get()
            self.assertEqual(view["card_side_body"], genuine)
            self.assertEqual(view["exp_side_body"], genuine+"\n出典 Muse 夜")
            self.assertRegex(view["exp_wrap_foot"], r"^\d\d/\d\d \d\d:\d\d$")
        self.httpd.canvas.update({"card":"案内", "detail":"駅の出口", "footer":"Next: Slot 4\nOrca 夜"})
        self.assertEqual(self.get()["exp_side_body"], "駅の出口\nNext: Slot 4")

    def test_writer_follows_text_and_survives_restart_and_picture_patches(self):
        self.httpd.canvas.clock = lambda: 1796728740  # 2026-12-08 20:19 JST
        def write(expected, **fields):
            self.assertEqual(self.call(server.CANVAS_UPDATE, fields)[0], 200)
            view = self.get()
            self.assertEqual((view["card_byline"], view["exp_wrap_foot"]), (expected, expected))
        ts = "12/08 20:19"
        write(ts+" · Muse", card="初稿", footer="Muse")
        write(ts, card="匿名で更新")  # The old separate footer still exists in storage.
        write(ts+" · Orca", card="第二稿", editor="orca", author="Muse", avatar="muse:happy")
        write(ts+" · Orca", avatar="muse:sleep", side_image="arrow:right", expanded_image="none", editor="muse")
        board = CanvasStore(self.httpd.canvas.path).snapshot()["boards"]["brief"]
        self.assertEqual((board["editor"],board["author"],board["avatar"]), ("orca","Muse","muse:sleep"))
        write(ts+" · Muse", detail="第三稿", author="Muse")
        write(ts, card="第四稿", author="Kana", footer="出典")
        write(ts, avatar="orca:normal", editor="orca")

    def test_stale_home_question_is_hidden_only_in_expanded(self):
        store, renderer = self.httpd.canvas, self.httpd.renderer
        question = "Q: 元の質問ですか？"
        renderer.reply({"body": "前の回答", "footer": question}, editor="orca")
        # A partial edit dismisses the notice but inherits its unmarked, pre-upgrade footer.
        answer = "Q: 次は？\n資料を確認。"
        store.update({"title": "昼 午後の段取り", "card": "午後の予定", "detail": answer,
                      "editor": "muse", "avatar": "muse:happy", "expanded_image": inline_value(crossing())})
        store.update({"slot": 2, "detail": "別の枠", "footer": question})
        self.assertIsNone(store.snapshot()["notice"])
        saved = store.path.read_bytes()
        controls = {slot: self.get(slot) for slot in (1, 2, 3, 4)}
        for version, field, visible, hidden in (
            ("0.6.3", "exp_side_body", answer+"\n"+question, answer),
            ("0.6.2", "exp_side_body", answer+"\n"+question, answer),
            ("0.5.2", "exp_wrap_foot", question, ""), ("0.3.0", "exp_wrap_foot", question, ""),
            (None, "exp_footer", question, ""),
        ):
            with self.subTest(version=version):
                renderer.home_show_question = True
                before = self.get(version=version)
                self.assertEqual(before[field], visible)
                renderer.home_show_question = False
                self.assertEqual(self.get(version=version), {**before, field: hidden})
        self.assertEqual({slot: self.get(slot) for slot in controls}, controls)
        self.assertEqual(store.path.read_bytes(), saved)

    def test_authored_footnotes_survive_even_when_they_quote_the_voice_format(self):
        self.httpd.renderer.home_show_question = False
        store = self.httpd.canvas
        for note in ("出典は？", "注 · Q: 誰？", "Q: 質問票", "Next: Slot 3 · Q: 質問票"):
            with self.subTest(note=note):
                store.update({"detail": "本文？", "footer": note})
                store.update({"title": "追記"})
                self.assertEqual(self.get()["exp_side_body"], "本文？\n"+note)
        store.update({"notify": {"body": "質問票", "footer": "Q: 著者の注"}})
        self.assertEqual(self.get()["exp_side_body"], "質問票\nQ: 著者の注")

    def test_home_question_hiding_keeps_split_and_truncation_cues(self):
        store, renderer = self.httpd.canvas, self.httpd.renderer
        renderer.home_show_question = False
        store.touch(3)
        reply = {"body": "海"*126+"終", "footer": "Q: Next: Slot 1 とは？"}
        result = renderer.reply(reply, store.slots())
        self.assertEqual(result["continued"], [3])
        self.assertEqual(self.get()["exp_meta"], "1/2→③")
        self.assertEqual(self.get(version="0.5.2")["exp_wrap_foot"], "Next: Slot 3")
        self.assertEqual(self.get(3)["exp_side_body"], "終\n"+reply["footer"])
        self.assertEqual(self.get(3)["exp_meta"], "2/2")
        result = renderer.reply(reply, {})
        self.assertTrue(result["truncated"])
        self.assertEqual(self.get(version="0.5.2")["exp_wrap_foot"], "Truncated · see chat")
        # The incoming question mentions another slot. Only a generated cue directs the reader there.
        self.assertNotIn("→①", self.get()["exp_meta"])
        self.assertEqual(store.snapshot()["notice"]["body"], reply["body"])

    def test_known_editor_reaches_batch_spread_notice_and_voice(self):
        self.httpd.canvas.update({"editor":"muse","slots":{"1":{"card":"本文"},"2":{"avatar":"muse:happy"}}})
        self.assertTrue(self.get(1)["card_byline"].endswith(" · Muse"))
        self.assertEqual(self.get(2)["card_byline"], "")
        status, response, _ = self.call(server.CANVAS_UPDATE, {"editor":"orca",
            "spread":{"text":"海"*150,"slots":[2,3],"author":"Muse","avatar":"none"},
            "notify":{"title":"通知","body":"全文","author":"Muse","avatar":"muse:happy"}})
        self.assertEqual((status, response["slots"]), (200,[2,3]))
        for slot in ("home",2,3):
            self.assertTrue(self.get(slot)["exp_wrap_foot"].endswith(" · Orca"))
        self.httpd.canvas.touch(4)
        self.assertTrue(self.httpd.notify_voice("test","返答","海"*130,reply=True,before=self.httpd.canvas.slots()))
        for slot in ("home",4):
            self.assertTrue(self.get(slot)["card_byline"].endswith(" · Orca"))
        self.assertEqual(self.httpd.canvas.snapshot()["notice"]["body"], "海"*130)
        self.assertTrue(self.httpd.notify_voice("test","AI error","返答なし"))
        self.assertRegex(self.get()["card_byline"], r"^\d\d/\d\d \d\d:\d\d$")

    def test_unlabelled_image_preserves_tile_mode_guidance(self):
        self.httpd.canvas.update({"mode":"tiles","image":inline_value(crossing())})
        view = self.get()
        self.assertEqual((view["card_side_body"],view["exp_art_heading"]), ("図版は展開して表示",""))
        self.assertNotEqual(view["exp_art_0"], BLANK)
        self.httpd.canvas.update({"expanded_image":"none"})
        view = self.get()
        self.assertEqual((view["card_side_body"],view["exp_art_heading"]), ("画像は未設定です",""))
        self.assertEqual([view[k] for k in KEYS], [BLANK]*4)

    def test_paged_notes_keep_directions_and_other_source_text(self):
        for note, writer in (("Muse 夜","Muse"),("Muse X 1/4","")):
            _, result, _ = self.call(server.CANVAS_UPDATE,
                {"spread":{"text":"海"*150,"slots":[1,3],"footer":note}})
            self.assertEqual(result["slots"], [1,3])
            for slot in result["slots"]:
                view = self.get(slot)
                board = self.httpd.canvas.snapshot(slot)["boards"]["brief"]
                self.assertIn(note, board["footer"])
                if writer:
                    self.assertTrue(view["exp_wrap_foot"].endswith(" · "+writer))
                    self.assertNotIn(note, view["exp_side_body"])
                else:
                    self.assertRegex(view["exp_wrap_foot"], r"^\d\d/\d\d \d\d:\d\d$")
                    self.assertIn(note, view["exp_side_body"])
                if slot == 1:
                    self.assertIn("Next: Slot 3", view["exp_side_body"])
        # An ordinary note with similar wording remains exactly as the caller wrote it.
        self.httpd.canvas.update({"card":"次", "footer":"Muse · Next: Slot 3"})
        self.assertEqual(self.get()["exp_side_body"], "次\nMuse · Next: Slot 3")

    def test_structured_route_writer_changes_only_when_content_changes(self):
        route = {"steps":[{"direction":"left","text":"左折"},{"direction":"up","text":"直進"}]}
        self.httpd.canvas.update({"mode":"nav","nav":route,"editor":"muse"})
        self.assertTrue(self.get()["exp_wrap_foot"].endswith(" · Muse"))
        self.assertNotIn("editor",self.httpd.canvas.snapshot()["nav"])
        self.httpd.canvas.update({"step":1,"editor":"orca"})
        self.assertTrue(self.get()["exp_wrap_foot"].endswith(" · Muse"))
        self.httpd.canvas.update({"card":"今夜の案内","editor":"orca"})
        self.assertTrue(self.get()["exp_wrap_foot"].endswith(" · Orca"))
        self.httpd.canvas.update({"mode":"nav"})
        self.assertTrue(self.get()["exp_wrap_foot"].endswith(" · Muse"))
        self.httpd.canvas.update({"nav":route})
        self.assertRegex(self.get()["exp_wrap_foot"], r"^\d\d/\d\d \d\d:\d\d$")

    def test_overflow_and_paged_meaning(self):
        words = ["項目" + str(i) + " 詳細と備考 " + "予定"*8 for i in range(15)]
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"spread":{"items":words,"slots":[1,2,3,4]}})[0], 200)
        for i in range(1, 5):
            view = self.get(i)
            self.bounds(view)
            if self.httpd.canvas.snapshot(i)["boards"]["brief"].get("page"):
                self.assertRegex(view["exp_meta"], r"^\d+/\d+(?:→[①②③④])?$")
                stored = self.httpd.canvas.snapshot(i)["boards"]["brief"]["detail"]
                compact = lambda text: "".join(text.split())
                self.assertTrue(compact(view["exp_side_body"]).startswith(compact(stored)))
        detail = "古"*22 + "\n" + "長"*22
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"card":"要約\n"*7 + "終", "detail":detail*5})[0], 200)
        view = self.get()
        self.bounds(view)
        self.assertTrue(view["card_wrap_foot"].endswith("…"))
        self.assertRegex(view["exp_meta"], r"^1/[2-9]")
        self.assertFalse(view["exp_side_body"].endswith("…"))

    def test_card_body_flows_through_both_widths(self):
        # 16 full-width characters * 5 lines, then 11 per line beside the 90 px avatar.
        body = "山"*80 + "川"*22
        for avatar in ("orca:normal", "none"):
            self.assertEqual(self.call(server.CANVAS_UPDATE,
                {"card":body, "detail":"詳細", "footer":"出典", "avatar":avatar})[0], 200)
            view = self.get()
            self.bounds(view)
            self.assertEqual(view["card_side_body"].splitlines(), ["山"*16]*5)
            self.assertEqual(view["card_wrap_foot"].splitlines(), ["川"*11]*2)
            self.assertEqual(view["exp_side_body"], "詳細\n出典")
            wide = self.get(version="0.6.2")
            self.assertEqual(wide, self.get(version="0.6.1"))
            self.assertEqual(wide["card_side_body"].splitlines()[0], "山"*17)
            self.assertEqual(wide["card_wrap_foot"].splitlines()[0], "川"*12)
            for name in ("card_header", "exp_header", "card_byline", "exp_wrap_foot", "card_avatar", *KEYS):
                self.assertEqual(view[name], wide[name])
            legacy = self.get(version="0.6.0")
            self.assertEqual(legacy["card_wrap_foot"], "出典")
            self.assertTrue(legacy["card_side_body"].endswith("…"))
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"card":"短い本文", "footer":"出典"})[0], 200)
        self.assertEqual(self.get()["card_wrap_foot"], "")
        # Continuity holds for paragraph breaks, not just long unbroken lines.
        body = "\n".join(f"行{i}" for i in range(1,8))
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"card":body})[0], 200)
        view = self.get()
        self.assertEqual(view["card_side_body"]+"\n"+view["card_wrap_foot"], body)
        top = next(b for b in LAYOUT["card"]["textObject"] if b["containerName"] == "card_side_body")
        self.assertEqual((top["xPosition"],top["yPosition"],top["width"],top["height"]), (29,46,321,140))
        foot = next(b for b in LAYOUT["card"]["textObject"] if b["containerName"] == "card_wrap_foot")
        self.assertEqual((foot["xPosition"],foot["yPosition"],foot["width"],foot["height"]), (29,186,223,56))

    def test_reply_crosses_only_the_new_expanded_boundary(self):
        # Seven rows hold 133 Japanese glyphs at 385 px and 126 at 366 px.
        body = "海"*126 + "終"
        self.assertTrue(home_fits(body, 385))
        self.assertFalse(home_fits(body, 366))
        self.httpd.canvas.touch(3)
        before = self.httpd.canvas.slots()
        reply = {"title":"境界", "body":body, "avatar":"orca:normal"}
        result = self.httpd.renderer.reply(reply, before)
        self.assertEqual((result["continued"], result["truncated"]), ([3], False))
        home, tail = self.get(), self.get(3)
        self.bounds(home)
        self.bounds(tail)
        self.assertEqual(home["exp_side_body"].splitlines(), ["海"*18]*7)
        self.assertEqual(tail["exp_side_body"], "終")
        self.assertEqual(home["exp_meta"], "1/2→③")
        self.assertEqual(tail["exp_meta"], "2/2")
        self.assertEqual(self.httpd.canvas.snapshot("home")["notice"]["body"], body)
        self.assertEqual(self.httpd.canvas.snapshot(1), before[1])

    def test_spread_reflows_original_text_for_both_releases(self):
        body = "海"*52 + "終"
        self.assertEqual(self.call(server.CANVAS_UPDATE,
            {"spread":{"text":body, "slots":[2]}})[0], 200)
        new = self.get(2)
        self.bounds(new)
        self.assertEqual(new["exp_side_body"].splitlines(), ["海"*18, "海"*18, "海"*16+"終"])
        self.assertEqual(self.get(2, "0.6.2")["exp_side_body"].splitlines(), ["海"*19, "海"*19, "海"*14+"終"])
        self.assertEqual(self.httpd.canvas.snapshot(2)["boards"]["brief"]["page_source"], body)
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"slot":2, "card":"新しい原稿", "detail":"短い詳細"})[0], 200)
        self.assertNotIn("page_source", self.httpd.canvas.snapshot(2)["boards"]["brief"])
        self.assertEqual(self.get(2)["exp_side_body"], "短い詳細")

    def test_standalone_detail_cycles_by_elapsed_time_across_recipients(self):
        clock = [1201.0]
        self.httpd.canvas.clock = self.httpd.renderer.clock = lambda: clock[0]
        text = "海"*126 + "終"
        slot = 2
        url = server.CANVAS_WIDGET + "?slot=2"
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"slot":slot, "card":"要約", "detail":text})[0], 200)
        before = self.httpd.canvas.slots()
        def poll(recipient):
            import urllib.request
            request = urllib.request.Request(self.url+url, data=json.dumps({"apiToken":self.config.api_token}).encode(),
                headers={"X-EvenHub-Plugin-Version":"0.6.3","X-EvenHub-Recipient-Id":recipient})
            with urllib.request.urlopen(request) as result:
                return json.load(result)
        first = poll("A")
        self.assertEqual(first["exp_side_body"].splitlines(), ["海"*18]*7)
        self.assertEqual(first["exp_meta"], "1/2")
        clock[0] += 59
        self.assertEqual(first, poll("B"))
        self.assertEqual(first, self.get(slot))
        clock[0] += 1
        second = poll("B")
        self.assertEqual(second["exp_side_body"], "終")
        self.assertEqual(second["exp_meta"], "2/2")
        self.assertEqual(second, poll("A"))
        old = self.get(slot, "0.6.2")
        self.assertEqual(old["exp_side_body"].replace("\n",""), text)
        self.assertEqual(old["exp_meta"], "")
        clock[0] += 60
        self.assertEqual(first, self.get(slot))
        self.assertEqual(self.httpd.canvas.slots(), before)
        clock[0] += 60
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"slot":slot, "detail":"山"*126+"末"})[0], 200)
        self.assertEqual(self.get(slot)["exp_meta"], "1/2")
        self.assertEqual(self.get(slot)["exp_side_body"].splitlines(), ["山"*18]*7)
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"slot":slot, "detail":"短い本文"})[0], 200)
        single = self.get(slot)
        clock[0] += 300
        self.assertEqual(single, self.get(slot))
        self.assertEqual(single["exp_meta"], "")

    def test_long_detail_pages_preserve_source_order_and_byte_budget(self):
        # One narrow-glyph row exceeds the per-payload byte limit. Multiple Japanese
        # paragraphs exercise seven-line limits independently from the byte limit.
        body = "海山川"*100 + "\n" + "\u200b"*700 + "終"
        pages = expanded_pages(body, 366)
        self.assertGreater(len(pages), 2)
        self.assertEqual("".join(pages).replace("\n",""), body.replace("\n",""))
        for page in pages:
            self.assertLessEqual(len(page.encode()), 480)
            self.assertLessEqual(len(page.split("\n")), 7)
            self.assertTrue(all(text_px(row) <= 366 for row in page.split("\n")))
        # A note that was one full row at 385 px remains complete at 366 px.
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"card":"概要", "detail":"詳細", "footer":"山"*19})[0], 200)
        self.assertEqual(self.get()["exp_side_body"].splitlines(), ["詳細","山"*18,"山"])

    def test_packages_poll_and_noisy_response_bound(self):
        rng = random.Random(601)
        art = encode_png(160, 200, rng.randbytes(160*200*4))
        self.assertEqual(self.call(server.CANVAS_UPDATE, {"expanded_image":inline_value(art), "avatar":"orca:normal",
            "title":"W"*2000, "card":"漢字"*600, "detail":"right · "*400, "footer":"footer "*400})[0], 200)
        for slot in SLOTS:
            url = server.CANVAS_WIDGET + ("" if slot == "home" else f"?slot={slot}")
            self.assertEqual(self.call(url, version="0.6.3", bearer=False)[0], 401)
            status, body, headers = self.call(url, {"apiToken":self.config.api_token}, version="0.6.3", bearer=False)
            self.assertEqual(status, 200)
            self.bounds(body)
            self.assertLess(int(headers["Content-Length"]), 256000)
            self.assertGreater(self.httpd.canvas.activity()[slot]["last_seen"], 0)
            old = self.get(slot, "0.4.0")
            self.assertEqual(self.get(slot, "0.5.2"), old)
            self.assertEqual((len(old), len(self.get(slot, "0.5.1"))), (22, 19))
        self.assertEqual(self.get(4, "0.6.2"), self.get(4, "0.6.1"))
        self.assertTrue(all(k not in body for k in ("notification", "recipient", "apiToken")))
