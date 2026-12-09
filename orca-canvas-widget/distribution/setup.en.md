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

You'll need Python 3, Node.js with npm (the project was tested with Node 22), an HTTPS origin reachable from your iPhone and editor, and an Even Hub developer account.

1. In `openwidgets-bridge/`, create a private `.env` with a fresh token. This command preserves an existing file. The server uses its default loopback listener on port 8787.

   ```sh
   (umask 077; set -C; python3 -c 'import secrets; print("BRIDGE_API_TOKEN=" + secrets.token_urlsafe(32))' > .env)
   python3 -u server.py
   ```

2. Configure your HTTPS reverse proxy or tunnel to forward to the bridge. From the public origin, verify that `GET /health` responds and that `GET /api/canvas/widget` accepts your token in the `Authorization: Bearer` header. Widget updates work independently of the Even AI voice integration.
3. In `orca-canvas-widget/`, set the following values before packaging. Keep the token for entry in the phone settings.

   | File | Set |
   | --- | --- |
   | `app.json` | Your own `package_id` and your HTTPS origin in the network permission's `whitelist` |
   | `src/settings.js` | `api` to your origin followed by `/api/canvas/` |
   | `public/widget/manifest.json` | `data.endpoint` and `data.request.url` to your full HTTPS URL ending in `/api/canvas/widget`, and `notify.endpoint` to the URL ending in `/api/canvas/notify` |

4. Run the following in `orca-canvas-widget/` to build Slot 4. The packaging script appends the slot number to the request URL and derives the slot package ID from the Home package ID.

   ```sh
   npm ci
   npm run build
   node scripts/build-slots.mjs --only 4
   ```

   The output is `dist/openwidgets-slot4.ehpk`. To build Home, use `npm run pack` (output `openwidgets.ehpk`). To build all four numbered widgets, use `npm run pack:slots`.
5. Upload the chosen package as a private build under your Even Hub developer account. Then follow the [phone installation and first update](#install-a-managed-build) using your bridge token. Notifications require an installed Home build and notification permission.

## Use Layout Studio

Download [Layout Studio](tools/layout-studio/index.html) and open the HTML file in a browser. Choose **EN** in the toolbar to switch the interface and exported instructions to English. Start from a blank canvas or an example and preview both the card and expanded view. Export the layout or copy its instructions for whoever will apply it to your widget.

To use the optional Even Realities icon collection, run this command from the repository root. The setup script fetches the SVG artwork and creates a local copy of Studio with the icons embedded.

```sh
python3 orca-canvas-widget/distribution/skills/openwidgets/scripts/setup_studio_icons.py
```

Open `orca-canvas-widget/distribution/tools/layout-studio/index-with-icons.html`, select an image area and open the icon picker. This copy works offline after setup. The icons belong to Even Realities. [Even Hub design guidelines](https://hub.evenrealities.com/docs/build/design-guidelines) · [Icon collection and license](https://github.com/JustinasLa/evenhub-app-ui#license)

To use Codex for setup and updates, copy the entire [openwidgets skill folder](skills/openwidgets/) into your project's `.agents/skills/` or your personal `~/.agents/skills/`. Ask Codex to set up OpenWidgets Layout Studio. For widget updates, configure the same bridge and credentials and tell Codex which slots it may edit.
