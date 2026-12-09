#!/usr/bin/env python3
"""Build an offline Layout Studio with SVGs from JustinasLa/evenhub-app-ui.

Upstream collection: https://github.com/JustinasLa/evenhub-app-ui
Icons are fetched at setup from the fixed revision below.
"""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
import xml.etree.ElementTree as ET


COMMIT = "2d980c4aa80681f474154860e8ace388726b57b4"
URL = "https://codeload.github.com/JustinasLa/evenhub-app-ui/tar.gz/" + COMMIT
DIGEST = "f56be1427eee83b1026a5f5c406b218731bfb40a6d59a676eb9036636d569bc3"
PREFIX = f"evenhub-app-ui-{COMMIT}/skills/evenhub-app-ui/assets/icons/"
MARKER = "<!-- studio-icons -->"
NS = "http://www.w3.org/2000/svg"
GROUPS = {
    "Edit & Settings Icons": "編集・設定", "Feature & Function Icons": "機能",
    "Guide System": "操作ガイド", "Health Feature Icon": "健康",
    "Menu Bar Icons": "メニュー", "Navigate Feature Icon": "ナビ",
    "Status Icons": "状態",
}
LABELS = {
    "Weather": "天気", "News": "ニュース", "Calendar": "予定",
    "Checklist": "チェックリスト", "Notification": "通知", "QuickNote": "メモ",
    "Location": "現在地", "Compass": "方位", "Bluetooth": "ブルートゥース",
    "Battery_Full": "バッテリー満充電", "Steps": "歩数", "Heart rate": "心拍数",
    "Sleep": "睡眠", "Temperature": "温度", "Time Counting": "タイマー",
    "Message": "メッセージ", "Settings": "設定", "Search": "検索",
}
ATTRS = {
    "svg": {"viewBox", "width", "height", "fill"}, "g": {"opacity", "clip-path"},
    "path": {"d", "fill", "fill-rule", "clip-rule"}, "defs": set(),
    "clipPath": {"id"}, "rect": {"width", "height", "x", "y", "fill", "transform"},
}
PALETTE = {
    "none": "none", "#232323": "#ffffff", "#7B7B7B": "#aaaaaa",
    "#FEF991": "#777777", "#FF453A": "#bbbbbb", "#E4E4E4": "#888888",
    "white": "#181818",
}


def normalized_svg(data):
    if b"<!" in data or b"<?" in data:
        raise ValueError("unexpected XML declaration")
    root = ET.fromstring(data)
    if root.tag != f"{{{NS}}}svg" or "viewBox" not in root.attrib:
        raise ValueError("missing SVG viewBox")
    for element in root.iter():
        tag = element.tag.removeprefix(f"{{{NS}}}")
        if element.tag != f"{{{NS}}}{tag}" or tag not in ATTRS or element.attrib.keys() - ATTRS[tag]:
            raise ValueError(f"unexpected SVG markup in {tag}")
        for key, value in element.attrib.items():
            if key == "fill":
                if value not in PALETTE:
                    raise ValueError(f"unexpected SVG fill {value}")
                element.set(key, PALETTE[value])
            elif key == "clip-path" and not re.fullmatch(r"url\(#clip[\w-]+\)", value):
                raise ValueError("expected local clip reference")
        if (element.text or "").strip() or (element.tail or "").strip():
            raise ValueError("unexpected SVG text")
        element.text = element.tail = None
    ET.register_namespace("", NS)
    return ET.tostring(root, encoding="unicode")


def fetch_catalog():
    with urlopen(URL, timeout=45) as response:
        data = response.read(2 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("download does not match pinned archive SHA-256")
    icons = []
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive:
            if not member.name.startswith(PREFIX) or not member.name.endswith(".svg"):
                continue
            parts = member.name[len(PREFIX):].split("/")
            if (len(parts) != 2 or parts[0] not in GROUPS or
                    not re.fullmatch(r"[A-Za-z0-9 _-]+\.svg", parts[1]) or
                    not member.isfile() or member.name in seen or member.size > 128 * 1024):
                raise ValueError(f"unexpected icon member {member.name}")
            seen.add(member.name)
            name = parts[1][:-4]
            with archive.extractfile(member) as stream:
                icon = {"name": name, "group": GROUPS[parts[0]], "svg": normalized_svg(stream.read())}
            if name in LABELS:
                icon["label"] = LABELS[name]
            icons.append(icon)
    if len(icons) != 193:
        raise ValueError(f"expected 193 icons, received {len(icons)}")
    rank = {name: index for index, name in enumerate(LABELS)}
    return sorted(icons, key=lambda item: (rank.get(item["name"], len(rank)), item["group"], item["name"]))


def build(studio, output):
    if studio.resolve() == output.resolve() or (output.exists() and studio.samefile(output)):
        raise ValueError("choose an output path different from the base Studio")
    template = studio.read_text(encoding="utf-8")
    if template.count(MARKER) != 1:
        raise ValueError(f"base Studio must contain exactly one {MARKER}")
    icons = fetch_catalog()
    payload = json.dumps(icons, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    document = template.replace(MARKER, f'<script id="studio-icons" type="application/json">{payload}</script>')
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", dir=output.parent, encoding="utf-8", delete=False) as temp:
            temp_path = Path(temp.name)
            temp.write(document)
        os.chmod(temp_path, studio.stat().st_mode & 0o777)
        os.replace(temp_path, output)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    print(f"Wrote {output} with {len(icons)} icons")


def main():
    default_studio = Path(__file__).resolve().parents[3] / "tools/layout-studio/index.html"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studio", type=Path, default=default_studio, help="base Layout Studio HTML")
    parser.add_argument("--output", type=Path, help="derived HTML (default: sibling index-with-icons.html)")
    args = parser.parse_args()
    try:
        build(args.studio, args.output or args.studio.with_name("index-with-icons.html"))
    except (OSError, ValueError, ET.ParseError, tarfile.TarError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
