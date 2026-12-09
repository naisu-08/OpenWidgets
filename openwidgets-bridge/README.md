# OpenWidgets bridge

The Python bridge stores board edits and serves widget data and notifications for the five Even G2 dashboard widgets. The renderer reads widget resources from the sibling `openwidgets-widget/public` directory.

## Run locally

Use Python 3.10 or later. The bridge uses the Python standard library.

1. Copy `.env.example` to `.env`.
2. Generate a token with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'` and set `BRIDGE_API_TOKEN` in `.env`. Use the same token in the widget settings.
3. Run `python3 server.py` from this directory. The default address is `127.0.0.1:8787`. A widget on another device needs an authenticated HTTPS route to the bridge.
4. In another terminal, run `./openwidgets set --slot 1 --mode brief --title Hello --card 'First widget'` and `./openwidgets show --slot 1`. Add this directory to PATH for agents that invoke `openwidgets` by name. Run `./openwidgets --help` for other board operations.

To change the port, set `BRIDGE_PORT` in `.env`. The server and the local `openwidgets` and `muse-inbox` commands all use that setting.

`GET /health` returns `{"ok": true}` for liveness checks. When Orca is enabled, it also returns routing and failover details to requests with the valid `Authorization: Bearer` token.

If upgrading from an older checkout, stop the bridge and move its `.env` and local state files into `openwidgets-bridge/`. Update the service's launch path or working directory before restarting it. Local state can include `canvas-state.json`, `state.json`, `assistant-notifications.json`, and `muse-inbox.json`.

## Preview widget settings in a browser

With Node.js and npm installed, run these commands from the repository root to build the settings page.

```sh
cd openwidgets-widget
npm ci
npm run build
```

While the bridge is running, open `http://127.0.0.1:8787/openwidgets/` (use the port configured for your bridge) to view the settings page and sample widget content.

## Optional Even Custom Agent

To use your own agent for voice, register its service in Even App and give the agent access to the widget API for board edits. The setup guide describes the two HTTP routes, authentication, reply format and session continuity an adapter must provide. [Even Custom Agent contract](../openwidgets-widget/distribution/setup.en.md#connect-an-even-ai-custom-agent)

### Optional Orca voice integration

For the bundled Orca voice integration, install the Orca CLI and configure `ORCA_BOT` or `ORCA_CHAT_ID`. Either setting enables the integration when `BRIDGE_ORCA_ENABLED` is omitted. Set `BRIDGE_ORCA_ENABLED=0` to disable it explicitly. The bridge finds `orca` on PATH or uses `ORCA_BIN`. With asynchronous Orca voice enabled, the bridge acknowledges each request and delivers the bot's answer to Home as a notification. Configure an optional standby chat with `ORCA_FALLBACK_CHAT_ID`. Board data, notification history, inbox messages, and chat routing state are created locally at runtime.

## Widget images

Avatars are optional. To add your own artwork, create a PNG at `assets/avatars/<editor>/<expression>.png`. Use `normal.png` for the default portrait of a named editor. Without a local portrait, the editor byline still appears. The bridge reloads changed images. Weather symbols and built-in arrows can also be used as side images.

## Tests

Run `python3 -m unittest discover` in this directory. The tests use temporary storage, a fake Orca client where needed, and loopback HTTP servers on ephemeral ports.
