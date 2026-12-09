# OpenWidgets for Even G2

[日本語](README.md) | English

OpenWidgets puts text, photos and charts on the Even G2 dashboard. Show a short summary on the card and open the expanded view for details or a picture.

**Start with one widget.** The dashboard has five slots shared with built-in widgets and other apps. OpenWidgets can use one to five available slots through Home and four independently configurable numbered widgets. [English setup guide](orca-canvas-widget/distribution/setup.en.md)

- **Install a widget** using a build supplied by your administrator, or deploy your own bridge and build a package for its HTTPS address. [Installation steps](orca-canvas-widget/distribution/setup.en.md)
- **Design a layout** by downloading Layout Studio and opening the HTML file in your browser. Start with a blank layout or an example, preview both views and export your design. The optional setup script downloads the Even Realities icon collection for offline use. [Layout Studio](orca-canvas-widget/distribution/tools/layout-studio/index.html) · [Icon setup](orca-canvas-widget/distribution/setup.en.md#use-layout-studio)
- **Edit from an agent** by installing the OpenWidgets skill and giving it the bridge credentials and the slots it may update. [OpenWidgets skill](orca-canvas-widget/distribution/skills/openwidgets/SKILL.md)

The widget package contains the phone settings page and dashboard layouts. The bridge stores updates and serves the data fetched by each widget. [Widget source](orca-canvas-widget/) · [Bridge source](openwidgets-bridge/)

Widget updates work without Orca. To speak to your agent in Even AI, register its service as an Even Custom Agent. Your agent can implement an adapter if it needs one. [Set up a Custom Agent](orca-canvas-widget/distribution/setup.en.md#connect-an-even-ai-custom-agent)
