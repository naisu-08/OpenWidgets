# OpenWidgetsの導入ガイド

日本語 | [English](setup.en.md)

Even G2のダッシュボードには、標準ウィジェットや他のアプリと共用の枠が最大5つあります。OpenWidgetsは空き枠に合わせて1〜5個使えます。まず1枠を入れ、カードにテスト用の文章が出て、拡張表示で補足と画像を読めることを確認します。[Even Hubのウィジェット仕様](https://hub.evenrealities.com/docs/build/widgets#preview-and-test)

| 手元にあるもの | 始めるところ |
| --- | --- |
| 管理者から受け取ったOpenWidgetsのインストール案内、HTTPS接続先、トークン | [1枠を導入する](#1枠を導入する) |
| OpenWidgetsのソース一式。HTTPS接続先やウィジェットはこれから用意する | [自分で接続先と1枠を用意する](#自分で接続先と1枠を用意する) |

すでにEven AIのカスタムエージェントを設定している場合は、その接続先がOpenWidgetsの `/api/canvas/*` に対応しているか確認してください。

## 1枠を導入する

1. Even G2をEven Realitiesアプリ（2.5.0以降）に接続します。空いているダッシュボード枠が1つあることを確認します。[Even Hubのウィジェット仕様](https://hub.evenrealities.com/docs/build/widgets)
2. 管理者の案内から、手元のHTTPS接続先に対応したOpenWidgetsを1本インストールします。自分のEven HubアカウントにアップロードしたPrivateビルドはEvenアプリのPrivate buildsから、招待されたBetaビルドは招待受諾後にBeta testerからインストールします。[Private Testing](https://hub.evenrealities.com/docs/test/private-testing)・[Beta Testing](https://hub.evenrealities.com/docs/test/beta-testing)
3. インストールしたウィジェットの設定を開き、対応するトークンを入力します。**Test connection**で接続を確認し、**Save to Even**で保存します。iPhoneがそのHTTPS接続先に届くことと、パッケージに組み込まれた接続先が合っていることを確認してください。現行版の設定画面で入力するのはトークンです。
4. 設定を閉じ、Evenアプリでウィジェットをダッシュボードに追加します。設定画面のプレビューで見えた内容を、カードと拡張表示の両方で確認します。[ウィジェットのプレビューと追加](https://hub.evenrealities.com/docs/build/widgets#preview-and-test)
5. 編集側でも、同じ接続先とトークンを設定します。[更新のサンプル](skills/openwidgets/references/update-api.md#カード文拡張本文画像を同時に更新する)に手元のPNGを渡し、`slot` をインストールした枠に合わせて送ります。保存結果が `ok: true` になり、次の取得でカードに要約、拡張表示に補足と画像が出れば接続完了です。更新間隔は現行版で通常60秒です。

## 自分で接続先と1枠を用意する

GitHubのリポジトリで **Code → Download ZIP** を選んで展開するか、Gitでクローンします。このソースから自分の接続先を設定して、インストール用の `.ehpk` を作ります。リポジトリの `openwidgets-bridge/` がブリッジ、`openwidgets-widget/` がウィジェットの作業フォルダーです。ブリッジにはPython 3、パッケージの作成にはNode.jsとnpm、インストールにはEven Hub開発者アカウントを使います。検証ではNode.js 22系と現行の0.6.3レイアウトを使いました。

### ブリッジを起動する

1. ブリッジの作業コピーで新しい `.env` を作ります。現行環境の設定や状態は引き継がず、`BRIDGE_API_TOKEN` にはこの環境専用のトークンを使います。次のコマンドは `.env` がある場合に上書きを防ぎます。

   ```sh
   (umask 077; set -C; {
     printf 'BRIDGE_HOST=127.0.0.1\nBRIDGE_PORT=8787\n'
     printf 'BRIDGE_API_TOKEN='
     python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
   } > .env)
   ```

2. `python3 -u server.py` で起動します。別のターミナルで `curl -fsS http://127.0.0.1:8787/health` を実行し、HTTPで応答することを確認します。8787が使用中なら、空いているポートを `BRIDGE_PORT` に指定し、確認URLと転送先も合わせます。Even AIの音声連携は、ウィジェットの導入後にも設定できます。
3. iPhoneと編集側の両方がアクセスできるHTTPS接続先を用意し、そのアクセスをブリッジのポート8787に転送します。HTTPS経由の `/health` と、トークンを使った `/api/canvas/widget` の読み取りを確認します。接続先の例は `https://widgets.example.org` です。

### 利用する接続先でパッケージを作る

ウィジェットの作業コピーで、次の値をすべて手元のHTTPS接続先にそろえます。トークンはパッケージに入れず、インストール後に入力します。

| ファイル | 変更する項目 |
| --- | --- |
| `app.json` | `package_id` を自分が管理するIDに変更し、ネットワーク許可 `permissions[].whitelist` にHTTPS接続先のオリジンを指定 |
| `src/settings.js` | `api` に同じ接続先の `/api/canvas/` を指定 |
| `public/widget/manifest.json` | `data.endpoint` と `data.request.url` を `/api/canvas/widget` に、`notify.endpoint` を `/api/canvas/notify` に設定 |

旧版・タイル版をビルドする場合は `scripts/widget-v040/manifest.json` の接続先も変更します。Home は `npm run pack`、4枠すべては `npm run pack:slots` で作成できます。ブリッジが配信するQRプレビューには `npm run qr -- --url https://widgets.example.org/openwidgets/` を使い、例の接続先を自分のものに置き換えます。

`data.request.url` にスロット番号を付けずに設定します。パッケージを作るときに指定した番号が追加されます。以下はSlot 4を1本作る例です。SlotのIDはHomeのIDに `.slot4` などを加えたものです。接頭辞は `OPENWIDGETS_PACKAGE_PREFIX` で変更できます。

```sh
npm ci
npm run build
node scripts/build-slots.mjs --only 4
```

できた `dist/openwidgets-slot4.ehpk` を、自分のEven HubアカウントでPrivateビルドとして登録します。新しいパッケージIDで初めて登録する場合は、[Even Hubの初回登録手順](https://hub.evenrealities.com/docs/cli/apps#evenhub-create)を参照してください。登録後は[1枠を導入する](#1枠を導入する)の手順で、スマートフォンの設定・接続・初回表示を確認できます。通知を試す場合は別途Homeのビルドと通知許可が必要です。表示の確認にはQRプレビューも使えます。通知の確認にはインストール済みビルドを使います。[Private Testing](https://hub.evenrealities.com/docs/test/private-testing)・[Widget preview](https://hub.evenrealities.com/docs/build/widgets#preview-and-test)

HomeとSlot 1〜4のパッケージには、[Even Hub SDKのMITライセンス原文](../public/licenses/even_hub_sdk.txt)が入ります。

## 好みを設定して使い始める

- 1枠で表示できたら、天気、タスク、画像付きニュースなど必要な用途にだけ追加の枠を使います。顔の有無、文章量、使う言語は用途に合わせて指定します。
- 文字や画像の配置を考えるときは、同梱の[レイアウトスタジオ](tools/layout-studio/index.html)をブラウザで開きます。カードと拡張表示を上下に見ながら、左の「＋ 追加」で同じプロジェクトにレイアウト案を増やせます。「書き出し」では各パターンに複数のウィジェットを割り当てられます。実機への適用を依頼する際は、案を選んで指示文を書き出します。
- Codexに編集を任せる場合は、[`openwidgets`スキルのフォルダー](skills/openwidgets/SKILL.md)をリポジトリの `.agents/skills/` か `~/.agents/skills/` に置きます。更新APIと同じ接続先、資格情報、使ってよい枠を知らせます。たとえば「4番を買い物メモに使う。カードは短く、顔は表示しない」と指定できます。[Codexのスキル導入手順](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

### スタジオにEven Realitiesのアイコンを追加する

リポジトリのルートから次のコマンドを実行します。セットアップ時に公開SVG集から素材を取得し、`openwidgets-widget/distribution/tools/layout-studio/index-with-icons.html` を生成します。

```sh
python3 openwidgets-widget/distribution/skills/openwidgets/scripts/setup_studio_icons.py
```

生成したHTMLを開き、画像コンテナを選んで「アイコンを選ぶ」を押します。素材はセットアップ時に一度取得し、生成後はオフラインで使えます。Codexには「OpenWidgetsのレイアウトスタジオをセットアップして」と依頼できます。

生成したHTMLは手元で使います。元のHTMLは配布版として使えます。アイコンの著作権はEven Realitiesにあります。[Even Hub公式デザインガイド](https://hub.evenrealities.com/docs/build/design-guidelines)・[SVG集の出典とライセンス](https://github.com/JustinasLa/evenhub-app-ui#license)

## 表示が出ないとき

| 症状 | 確認する場所 |
| --- | --- |
| 「Check the token.」が出る | 入力したトークンと接続先の組み合わせ |
| 接続がタイムアウトする | iPhoneからのHTTPS到達性と、パッケージの接続先・ネットワーク許可 |
| 保存成功後も同じ内容が出る | 書き込んだ枠の番号、ダッシュボードへの追加、Evenアプリの次の取得 |
| 本文だけ出る | 同じ更新に `expanded_image` が入っているか、拡張表示を開いているか |

## Even AIのCustom Agentを接続する

対応するエージェントは、そのサービスをEvenアプリに直接登録できます。アダプターが必要な場合は、以下の仕様を使いたいエージェントに渡して実装を任せられます。ウィジェットの更新は音声接続から独立しています。編集も任せる場合は、エージェントにウィジェット用ブリッジのURLとAPIトークン、編集してよい枠を渡します。[OpenWidgetsの更新API](skills/openwidgets/references/update-api.md)

1. Evenアプリの **Even AI → Settings → Agent configuration → Custom agent** に、名前、末尾が `/v1/chat/completions` の完全なURL、サービスの接続トークンを入力します。スマートフォンから届くLANまたはプライベートネットワーク上のURLを使い、リダイレクト先を直接指定します。
2. **Save** を押すと `GET /v1/models` が呼ばれます。HTTP 200で、たとえば `{"object":"list","data":[{"id":"my-agent"}]}` を返します。質問は同じサービスの `POST /v1/chat/completions` に届きます。両方の経路で同じBearerトークンを検証します。
3. `messages` から質問を読み取り、HTTP 200、`Content-Type: application/json` で、回答のテキストを `choices[0].message.content` に入れて返します。Evenは `model: openclaw` と `x-openclaw-agent-id: main` を送ります。接続先のエージェントに合わせて読み替えられます。
4. Evenから届くのは毎回の質問だけなので、保存した接続ごとに同じ会話を再開します。OpenClawなら `user`、Hermesなら `X-Hermes-Session-Id` を固定します。Claude CodeやCodexのアダプターなら、CLIのセッションIDやスレッドIDを保存して再開します。登録したエージェントに短い言葉を覚えてもらい、次の質問でその言葉を聞けば確認できます。

[Even公式のCustom Agent設定ガイド](https://support.evenrealities.com/hc/en-us/articles/18505639031055-Custom-Agent-Setup-Guide)
