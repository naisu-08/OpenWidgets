# OpenWidgets for Even G2

[日本語](README.md) | English

**Building OpenWidgets from this repository and installing it on your Even G2 requires Even Hub developer access.** Sign in to Even Hub with the same account you use in the Even Realities app. [Even Hub quickstart](https://hub.evenrealities.com/docs/get-started/quickstart)

- Show text, photos and charts in one to five available slots on the Even G2 dashboard.
- Run the bridge on Python 3.10 or later using only the standard library. It needs zero extra Python packages.
- Preview Card and Expanded in Layout Studio with a web browser.

[English setup guide](openwidgets-widget/distribution/setup.en.md)

![Layout Studio showing both Card and Expanded previews and the container editor](docs/images/layout-studio.png)

## How it fits together

The [bridge](openwidgets-bridge/) receives updates and stores the content and notifications. The [widget](openwidgets-widget/) gets its display data from the bridge through the Even Realities app and shows it on the G2. Agents can use the [update API](openwidgets-widget/distribution/skills/openwidgets/references/update-api.md) or the [OpenWidgets skill](openwidgets-widget/distribution/skills/openwidgets/SKILL.md). Configure voice requests separately through an [Even AI Custom Agent](openwidgets-widget/distribution/setup.en.md#connect-an-even-ai-custom-agent).

## Quick start

### With Even G2

Follow [Host a bridge and build a widget](openwidgets-widget/distribution/setup.en.md#host-a-bridge-and-build-a-widget) to set up an HTTPS endpoint reachable from your iPhone. Build an `.ehpk` with Node.js and npm, then use Private builds under your own Even Hub developer account to install it. Start with one slot and check both Card and Expanded.

### Without Even G2

Get the source and open `openwidgets-widget/distribution/tools/layout-studio/index.html` in your browser to edit and preview a template. To run the bridge locally, use the same source.

```sh
git clone https://github.com/naisu-08/OpenWidgets.git
cd OpenWidgets/openwidgets-bridge
(umask 077; set -C; python3 -c 'import secrets; print("BRIDGE_PORT=8788\nBRIDGE_API_TOKEN=" + secrets.token_urlsafe(32))' > .env)
python3 -u server.py
```

Check the running bridge from the same directory in a second terminal.

```sh
curl -fsS http://127.0.0.1:8788/health
./openwidgets show --slot 1
```

To see the widget settings and sample content in a browser, [build the settings preview](openwidgets-bridge/README.md#preview-widget-settings-in-a-browser).

## Privacy

You host the bridge. It stores widget content and notification state on your system, and the Even app fetches display data from the HTTPS endpoint you configure. OpenWidgets sends no data to servers operated by the OpenWidgets developers. News mode fetches public RSS feeds, and optional voice requests go to the agent you configure in Even AI.

## License

[MIT License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
