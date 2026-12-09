# OpenWidgets for Even G2

日本語 | [English](README.en.md)

OpenWidgetsは、Even G2のダッシュボードに文章・写真・グラフを表示するウィジェットです。何をどの枠に表示するか、文章量や画像の有無を、利用者が用途に合わせて決められます。

Even G2のダッシュボードには、標準ウィジェットや他のアプリと共用の枠が最大5つあります。
OpenWidgetsは空き枠に合わせて1〜5個使えます。
[Even Hubのウィジェット仕様](https://hub.evenrealities.com/docs/build/widgets#preview-and-test)

## 使い始める

[導入ガイド](orca-canvas-widget/distribution/setup.md)に沿って、まず1枠でカードと拡張表示を確認します。
パッケージは、利用するHTTPS接続先を指定してビルドします。

- [ウィジェットのソース](orca-canvas-widget/)には、Even Hubアプリの設定画面と、表示枠を定義するファイルがあります。
- [ブリッジのソース](openwidgets-bridge/)には、ウィジェットが表示するデータの更新と取得を扱うサーバーがあります。
- [レイアウトスタジオ](orca-canvas-widget/distribution/tools/layout-studio/index.html)は、ダウンロードしたHTMLをブラウザで開いて使います。白紙または作例から始められます。
- [OpenWidgetsスキル](orca-canvas-widget/distribution/skills/openwidgets/SKILL.md)は、導入済みの環境でエージェントにウィジェットを編集させる場合に追加できます。

[利用者向けガイド](orca-canvas-widget/distribution/README.md)に、枠の使い方とレイアウトの作例をまとめています。

Orcaをインストールせずにウィジェットを更新できます。Even AIで同じエージェントと話すには、使いたいエージェントのサービスをEven公式のCustom Agentに登録します。必要なアダプターは接続仕様に沿って各エージェントで実装できます。[Custom Agentの設定](orca-canvas-widget/distribution/setup.md#even-aiのcustom-agentを接続する)
