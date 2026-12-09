# Third-party notices

The [OpenWidgets MIT license](LICENSE) covers the project's original software and is included in each widget package at `licenses/openwidgets.txt`. The following components carry their own notices.

## Even Hub SDK

The widget settings page bundles `@evenrealities/even_hub_sdk` 0.0.16. Its MIT license credits **Copyright (c) 2025 Yangshun Tay**. Widget packages include the upstream license at `licenses/even_hub_sdk.txt`. [License in this repository](openwidgets-widget/public/licenses/even_hub_sdk.txt) · [Upstream package](https://www.npmjs.com/package/@evenrealities/even_hub_sdk/v/0.0.16)

## Even Realities Pretext

Layout Studio embeds an adaptation of `@evenrealities/pretext` 0.1.4 that exposes the text on each wrapped line. The bridge also uses glyph-width and kerning data derived from the package. The upstream package declares the MIT license. The Studio bundle includes the MIT text and credits Even Realities. The upstream README credits Cheng Lou’s `@chenglou/pretext` as inspiration. [Upstream package and README](https://www.npmjs.com/package/@evenrealities/pretext/v/0.1.4) · [Cheng Lou’s Pretext](https://github.com/chenglou/pretext) · [Bundled notice and adaptation](openwidgets-widget/distribution/tools/layout-studio/embed_pretext.py) · [Bridge metrics generator](openwidgets-bridge/tools/gen_canvas_font_widths.py)

## Inter

Layout Studio embeds the Inter 4.1 variable font, copyright (c) 2016 The Inter Project Authors, under the SIL Open Font License 1.1. The standalone HTML includes the complete font license. [Upstream font license](https://github.com/rsms/inter/blob/v4.1/LICENSE.txt)

## Optional Even Realities icons

The optional icon setup script fetches SVG artwork from a pinned revision of JustinasLa’s evenhub-app-ui collection and embeds it in a locally generated copy of Layout Studio. The upstream project attributes the artwork to Even Realities and reserves its MIT grant for the skill text and script. [Upstream attribution and license scope](https://github.com/JustinasLa/evenhub-app-ui/blob/2d980c4aa80681f474154860e8ace388726b57b4/README.md#license)

## Bundled PNG artwork

The six pictograms under `openwidgets-bridge/assets/side/weather/` were drawn by the original OpenWidgets weather generator, `make_side_assets.py`. The generator reproduced the bundled weather PNGs byte for byte.

The numbered widget icons are drawn by the OpenWidgets slot builder. The geometric avatar PNGs under `openwidgets-bridge/assets/avatars/` came from the initial distribution import. Their authorship and redistribution terms still need confirmation.
