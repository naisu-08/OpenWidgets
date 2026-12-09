# Set up OpenWidgets

[日本語](setup.md) | English

You'll need an Even G2 paired with the Even Realities app (2.5.0 or later) and one free dashboard slot. The dashboard has five slots shared across built-in widgets and apps. Start with one OpenWidgets package and add others as space allows. [Even Hub widget guide](https://hub.evenrealities.com/docs/build/widgets)

## Install a managed build

1. Get the installation instructions, HTTPS bridge address, matching token and widget name from your administrator. Each package already contains its bridge address.
2. For a private build uploaded under your account, open **Private builds** in the Even app. For an invited beta, accept the invitation and open **Beta tester**. Install the designated widget. [Private testing](https://hub.evenrealities.com/docs/test/private-testing) · [Beta testing](https://hub.evenrealities.com/docs/test/beta-testing)
3. Open the widget settings, enter the token, tap **Test connection**, then **Save to Even**. If the test fails, check that your iPhone can reach the bridge and that the token belongs to the address built into the package.
4. Close settings and add the widget to the dashboard in the Even app. Check the card, then open its expanded view.
5. Send a test update to a slot you may edit. Set `OPENWIDGETS_BASE_URL` to the HTTPS origin and supply `OPENWIDGETS_API_TOKEN` through your credential manager. This example targets Slot 4. Change `4` to your installed slot (1–4), or use the JSON string `"home"` for Home.

   ```sh
   curl -fsS -H "Authorization: Bearer ${OPENWIDGETS_API_TOKEN:?}" \
     -H 'Content-Type: application/json' \
     --data '{"slot":4,"mode":"brief","title":"Shopping","card":"Bring a bag","detail":"Pick up bread and milk."}' \
     "${OPENWIDGETS_BASE_URL%/}/api/canvas/update"
   ```

   A successful write returns `ok: true`. On the next refresh (normally every 60 seconds), check for “Bring a bag” on the card and the shopping list in the expanded view. To include a picture, send a PNG as an `expanded_image` data URL in the same update. [PNG example and update API (Japanese)](skills/openwidgets/references/update-api.md)

## Host a bridge and build a widget

In the GitHub repository, choose **Code → Download ZIP** and extract the files, or clone the repository with Git. Use this source to build an installable `.ehpk` for your own HTTPS address.

You'll need Python 3, Node.js with npm (the project was tested with Node 22), an HTTPS origin reachable from your iPhone and editor, and an Even Hub developer account.

1. In `openwidgets-bridge/`, create a private `.env` with a fresh token. This command preserves an existing file. The server uses its default loopback listener on port 8787.

   ```sh
   (umask 077; set -C; python3 -c 'import secrets; print("BRIDGE_API_TOKEN=" + secrets.token_urlsafe(32))' > .env)
   python3 -u server.py
   ```

2. Configure your HTTPS reverse proxy or tunnel to forward to the bridge. From the configured HTTPS origin, verify that `GET /health` responds and that `GET /api/canvas/widget` accepts your token in the `Authorization: Bearer` header. Widget updates work independently of the Even AI voice integration.
3. In `openwidgets-widget/`, set the following values before packaging. Keep the token for entry in the phone settings.

   | File | Set |
   | --- | --- |
   | `app.json` | Your own `package_id` and your HTTPS origin in the network permission's `whitelist` |
   | `src/settings.js` | `api` to your origin followed by `/api/canvas/` |
   | `public/widget/manifest.json` | `data.endpoint` and `data.request.url` to your full HTTPS URL ending in `/api/canvas/widget`, and `notify.endpoint` to the URL ending in `/api/canvas/notify` |

4. Run the following in `openwidgets-widget/` to build Slot 4. The packaging script appends the slot number to the request URL and derives the slot package ID from the Home package ID.

   ```sh
   npm ci
   npm run build
   node scripts/build-slots.mjs --only 4
   ```

   The output is `dist/openwidgets-slot4.ehpk`. To build Home, use `npm run pack` (output `openwidgets.ehpk`). To build all four numbered widgets, use `npm run pack:slots`. To get a QR code for the bridge's preview, run `npm run qr -- --url https://widgets.example.org/openwidgets/` using your HTTPS origin.
5. Register the chosen package as a private build under your Even Hub developer account. For a new package ID, follow [Even Hub's first-build registration](https://hub.evenrealities.com/docs/cli/apps#evenhub-create). Then follow the [phone installation and first update](#install-a-managed-build) using your bridge token. Notifications require an installed Home build and notification permission.

The Home and Slot 1–4 packages include the [Even Hub SDK's MIT license](../public/licenses/even_hub_sdk.txt).

## Use Layout Studio

Download [Layout Studio](tools/layout-studio/index.html) and open the HTML file in a browser. Choose **EN** in the toolbar to switch the interface and exported instructions to English. When creating a project, compare the Card and Expanded previews under **Templates**. Choose **Template 1** (the default), **Template 2**, or **Blank**. Card appears above Expanded in the preview. Use **+ Add** in the left pane to start another layout pattern from the selected one. In **Export**, select one or more target widgets for each pattern. The project JSON file includes every pattern and its widget assignments. Instructions and PNG previews use the selected pattern.

To use the optional Even Realities icon collection, run this command from the repository root. The setup script fetches the SVG artwork and creates a local copy of Studio with the icons embedded.

```sh
python3 openwidgets-widget/distribution/skills/openwidgets/scripts/setup_studio_icons.py
```

Open `openwidgets-widget/distribution/tools/layout-studio/index-with-icons.html`, select an image container and open the icon picker. This copy works offline after setup. The icons belong to Even Realities. [Even Hub design guidelines](https://hub.evenrealities.com/docs/build/design-guidelines) · [Icon collection and license](https://github.com/JustinasLa/evenhub-app-ui#license)

To use Codex for setup and updates, copy the entire [openwidgets skill folder](skills/openwidgets/) into your project's `.agents/skills/` or your personal `~/.agents/skills/`. Ask Codex to set up OpenWidgets Layout Studio. For widget updates, configure the same bridge and credentials and tell Codex which slots it may edit.

## Connect an Even AI Custom Agent

Register your agent’s compatible service directly in Even App. If it needs an adapter, your agent can implement one using the contract below. Widget editing works independently. Give the agent the widget bridge address, API token and slots it may edit. [OpenWidgets update API](skills/openwidgets/references/update-api.md)

1. In **Even AI → Settings → Agent configuration → Custom agent**, enter a name, the full private URL ending in `/v1/chat/completions` and the service’s connection token. Use a URL the phone can reach directly on your LAN or private network.
2. **Save** checks `GET /v1/models`. Return HTTP 200 and JSON such as `{"object":"list","data":[{"id":"my-agent"}]}`. Chat uses `POST /v1/chat/completions` on the same service. Require the same bearer token on both routes.
3. Read the question from `messages` and return HTTP 200 with `Content-Type: application/json` and text in `choices[0].message.content`. Even sends `model: openclaw` and `x-openclaw-agent-id: main`. Map them to the values your agent expects when needed.
4. Even sends only the current question. Resume one stable session per saved connection. OpenClaw can use a fixed `user` and Hermes a fixed `X-Hermes-Session-Id`. A Claude Code or Codex adapter can save and resume the CLI session or thread ID. To test, tell the selected agent a phrase and ask it to repeat the phrase in a second message.

[Even’s Custom Agent Setup Guide](https://support.evenrealities.com/hc/en-us/articles/18505639031055-Custom-Agent-Setup-Guide)
