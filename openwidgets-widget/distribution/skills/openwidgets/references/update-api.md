# OpenWidgetsの更新API

OpenWidgets 0.6.3の作例と互換性のある接続先を対象とします。枠の用途、表示名、文章量、画像欄は使っているレイアウトに合わせてください。例では `OPENWIDGETS_BASE_URL` に設定済みのHTTPS接続先、`OPENWIDGETS_API_TOKEN` にその接続先用のトークンが設定されているものとします。トークンは端末の資格情報管理から渡してください。

## 保存前に枠を確認する

`POST /api/canvas/update` に `{"action":"show","slot":4}` を送ります。現在の表示と `slots` の一覧、稼働状況が返ります。これは読み取り操作です。対応するCLIが設定済みなら `openwidgets show` または `openwidgets show --slot 4` を使えます。

## カード文・拡張本文・画像を同時に更新する

1回の `POST /api/canvas/update` に `slot`、`mode`、`title`、`card`、`detail`、`expanded_image` を入れます。Homeは `"home"`、自由枠は1〜4で指定します。下の例は4番に書き込みます。実行前に書き換えてよい枠か確認してください。

```sh
python3 - demo.png <<'PY' | curl -fsS --max-time 15 \
  -H "Authorization: Bearer ${OPENWIDGETS_API_TOKEN:?}" \
  -H 'Content-Type: application/json' \
  --data-binary @- "${OPENWIDGETS_BASE_URL%/}/api/canvas/update"
import base64
import json
import sys
from pathlib import Path

png = Path(sys.argv[1]).read_bytes()
if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > 256 * 1024:
    raise SystemExit("256 KiB以下のPNGを指定してください")

print(json.dumps({
    "slot": 4,
    "mode": "brief",
    "title": "雨の日の持ち物",
    "card": "折りたたみ傘",
    "detail": "出かける前に折りたたみ傘をバッグへ。",
    "expanded_image": "data:image/png;base64," + base64.b64encode(png).decode("ascii"),
}, ensure_ascii=False))
PY
```

- `expanded_image` にはローカルのPNGをBase64のデータURLで渡します。現行ブリッジではPNGは256 KiB以下、各辺1024 px以下です。0.6.3の作例ではブリッジが縦横比を保って160×200 pxに収め、80×100 pxの4枚にしてウィジェットへ返します。配信URLを参照したい場合は、画像を先に取得してから同じ形式で送ります。
- 対応する `editor` は現行ブリッジで `"orca"` と `"muse"` です。該当する場合はJSONの最上位に指定すると、日時に名前が付き、標準の顔も選ばれます。そのほかのクライアントは `editor` を省略できます。顔を選ぶ場合はインストール済みの `avatar` 名を使います。
- 本文を更新して同じ画像を出し続けたい場合も、本文と一緒に `expanded_image` を送ります。画像を明示的に消す値は `"none"` です。
- 複数枠を一括保存する場合は `{"slots":{"1":{…},"2":{…}}}` の各値に同じ編集項目を入れます。個々の枠に `editor` を入れず、共通で指定する場合は最上位に置きます。iPhone上の各ウィジェットには、それぞれの取得時に反映されます。

CLIが接続済みなら、同じ更新を `openwidgets set --slot 4 --mode brief --title '雨の日の持ち物' --card '折りたたみ傘' --detail '出かける前に折りたたみ傘をバッグへ。' --expanded-image-file demo.png` で行えます。

## 通知

通知を依頼されたときは、同じ更新APIに `{"notify":{"title":"お知らせ","body":"内容を確認してください。"}}` を送ります。Homeに表示され、端末向けの通知キューに入ります。通信が途中で失敗して結果が不明なときは、二重通知を避けるために状態を確認してから再送を判断します。

## 反映の確認

- 保存が成功すると `ok: true` が返ります。対象の `action: show` で更新後のタイトルと本文を確認できます。
- 配信する内容は、同じBearer認証で `GET /api/canvas/widget?slot=4&preview=1` を呼び出して確認します。0.6.3のレイアウトを再現するには `X-EvenHub-Plugin-Version: 0.6.3` を付けます。拡張画像は `exp_art_0`〜`exp_art_3` に含まれます。
- 通常の取得間隔は60秒です。保存確認やプレビューだけで眼鏡への到達時刻は分かりません。[Even Hubの更新仕様](https://hub.evenrealities.com/docs/build/widgets#data-and-refresh-behavior)
