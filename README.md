# OpenWidgets for Even G2

日本語 | [English](README.en.md)

**このリポジトリからOpenWidgetsをビルドしてEven G2実機に導入するには、Even Hubの開発者機能が必要です。** スマホのEven Realitiesアプリと同じアカウントでEven Hubにサインインしてください。[Even Hub公式手順](https://hub.evenrealities.com/docs/get-started/quickstart)

- Even G2のダッシュボードに文章・写真・グラフを表示し、空きに合わせて1〜5枠使えます。
- ブリッジはPython 3.10以降の標準ライブラリだけで動きます。追加のPythonパッケージは不要です。
- レイアウトスタジオで、CardとExpandedの見え方を実機なしで確認できます。

[日本語の導入ガイド](openwidgets-widget/distribution/setup.md) · [ウィジェットの使い方](openwidgets-widget/distribution/README.md)

![レイアウトスタジオでCardとExpandedをプレビューしながらコンテナを編集する画面](docs/images/layout-studio.png)

## 構成

[ブリッジ](openwidgets-bridge/)が更新を受け取り、内容と通知を保存します。[ウィジェット](openwidgets-widget/)は、Even Realitiesアプリを通じてそのブリッジからデータを取得し、G2に表示します。エージェントからの編集には[更新API](openwidgets-widget/distribution/skills/openwidgets/references/update-api.md)や[OpenWidgetsスキル](openwidgets-widget/distribution/skills/openwidgets/SKILL.md)が使えます。音声連携は[Even AIのCustom Agent](openwidgets-widget/distribution/setup.md#even-aiのcustom-agentを接続する)で設定します。

## クイックスタート

### Even G2が手元にある

[接続先と1枠を用意する](openwidgets-widget/distribution/setup.md#自分で接続先と1枠を用意する)に沿って、iPhoneから届くHTTPS接続先を設定し、Node.jsとnpmで `.ehpk` を作ります。自分のEven Hub開発者アカウントのPrivate buildsから導入し、まず1枠でCardとExpandedを確認します。

### 実機なしで試す

ソースを取得して `openwidgets-widget/distribution/tools/layout-studio/index.html` をブラウザで開くと、テンプレートの編集とプレビューを試せます。同じソースでブリッジをローカル起動できます。

```sh
git clone https://github.com/naisu-08/OpenWidgets.git
cd OpenWidgets/openwidgets-bridge
(umask 077; set -C; python3 -c 'import secrets; print("BRIDGE_PORT=8788\nBRIDGE_API_TOKEN=" + secrets.token_urlsafe(32))' > .env)
python3 -u server.py
```

起動したら、別のターミナルで同じディレクトリに移動し、応答を確認します。

```sh
curl -fsS http://127.0.0.1:8788/health
./openwidgets show --slot 1
```

ブラウザでウィジェットの設定画面と表示サンプルを試す場合は、[設定画面のビルド手順](openwidgets-bridge/README.md#preview-widget-settings-in-a-browser)を参照してください。

## プライバシー

ブリッジは自分で運用します。表示する内容や通知の状態はそのブリッジに保存され、Evenアプリは設定したHTTPS接続先から表示データを取得します。OpenWidgetsから開発者のサーバーにデータは送信されません。ニュース取得には公開RSSを使い、音声連携を使う場合はEven AIで選んだエージェントに依頼が届きます。

## ライセンス

[MIT License](LICENSE) · [第三者のライセンスと素材の出典](THIRD_PARTY_NOTICES.md)
