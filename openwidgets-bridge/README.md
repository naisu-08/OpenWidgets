# OpenWidgets bridge

The Python bridge connects the five Even G2 dashboard widgets to a local Orca bot. It serves widget data and notifications, stores board edits, and accepts OpenAI-compatible chat completions at `/v1/chat/completions`. The renderer reads widget resources from the sibling `orca-canvas-widget/public` directory.

## Run locally

Use Python 3.10 or later. The bridge uses the Python standard library. Install the Orca CLI and configure a bot for voice requests.

1. Copy `.env.example` to `.env` and set `ORCA_BOT` to your bot handle. The bridge finds `orca` on PATH or uses `ORCA_BIN`.
2. Generate a token with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'` and set `BRIDGE_API_TOKEN` in `.env`. Use the same token in the widget settings.
3. Run `python3 server.py` from this directory. The default address is `127.0.0.1:8787`. A widget on another device needs an authenticated HTTPS route to the bridge.
4. In another terminal, run `./openwidgets set --slot 1 --mode brief --title Hello --card 'First widget'` and `./openwidgets show --slot 1`. Add this directory to PATH for agents that invoke `openwidgets` by name. Run `./openwidgets --help` for other board operations.

With asynchronous voice enabled, the bridge acknowledges each request and delivers the bot's answer to Home as a notification. Configure an optional standby chat with `ORCA_FALLBACK_CHAT_ID`. Board data, notification history, inbox messages, and chat routing state are created locally at runtime.

The bundled avatar names use generic geometric faces. To customize an expression, replace its PNG under `assets/avatars/<editor>/<expression>.png`. The bridge reloads changed images. Weather symbols and built-in arrows can also be used as side images.

## Tests

Run `python3 -m unittest discover` in this directory. The tests use temporary storage, a fake Orca client where needed, and loopback HTTP servers on ephemeral ports.
