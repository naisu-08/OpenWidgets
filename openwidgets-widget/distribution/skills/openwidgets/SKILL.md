---
name: openwidgets
description: Prepare and update OpenWidgets cards, expanded views, images, and notifications on Even G2, or set up the Layout Studio with Even Realities icons. Use for explicit OpenWidgets or G2 dashboard requests that refer to this integration.
---

# OpenWidgets

設定済みのEven G2のダッシュボードへ、読みやすい文章と画像を載せる。操作は [更新API](references/update-api.md) を参照する。

## レイアウトスタジオにアイコンを追加する

レイアウトスタジオをセットアップするときは、同梱の `scripts/setup_studio_icons.py` をPython 3で実行する。スキルを別のフォルダーに入れている場合は `--studio` に配布版の `tools/layout-studio/index.html` を渡す。スクリプトは公開SVG集の指定版を取得し、`index-with-icons.html` を元のHTMLの隣に生成する。生成したHTMLを開き、画像コンテナの「アイコンを選ぶ」で使えることを確認する。

生成したHTMLにはEven Realitiesの素材が含まれる。Gitや公開配布の成果物には、権利者から再配布の許可を確認できた場合に限り含める。ネットに接続できない場合は同梱の `index.html` を使える。

## 枠と内容を決める

- ユーザーの依頼と、この環境に設定された枠の用途を優先する。お任せのときは稼働状況と現在の内容から枠を選ぶ。現行の接続先がHomeを通知・返答にも使う場合は、その枠が自動で更新されることを考慮する。
- 言語、要約の粒度、拡張本文の長さ、画像・顔・署名の有無は依頼に合わせる。指定がなければ、カードには短い要約、拡張表示には必要な補足を載せる。文章量は対象レイアウトの文字コンテナに合わせる。
- 画像を使う場合は、レイアウトに合うサイズと縦横比で用意する。対応する画像欄や編集者指定は接続先の仕様を確認する。[更新API](references/update-api.md)に0.6.3の作例がある。配置や見た目の指定を現行のレイアウトで表現できない場合は、編集できる範囲を伝える。

## 更新を確認する

1. 設定済みの接続先と対象スロットを確認する。利用できる場合は `openwidgets show` で各枠の表示と稼働状況を読む。
2. 依頼された内容をそろえ、1スロットへの1回の更新にまとめる。本文と画像の両方を載せるときは同じ更新に入れる。複数枠を使うときは、対応する接続先で `slots` を使える。
3. 保存後に接続先の結果を確認し、更新した枠を伝える。端末への配信時刻を尋ねられた場合は、保存の時刻と端末取得の時刻を区別する。

更新や通知はユーザーが依頼したときに実行する。ボードだけを編集する依頼では通常のスロット更新を使う。現行ブリッジの通知はHomeの表示にも反映される。
