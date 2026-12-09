#!/usr/bin/env node
// Builds OpenWidgets 1-4, the four notification-free free-slot widgets, from OpenWidgets Home
// (app.json + public/) and packs each with the pinned Even Hub CLI:
//
//   dist/slots/slotN/app.json          name "OpenWidgets N", package id below
//   dist/slots/slotN/listing.json      name / tagline / description for `evenhub update` (not packed)
//   dist/slots/slotN/public/           settings page + widget assets + SDK license
//   dist/openwidgets-slotN.ehpk
//
// Each widget polls https://…/api/canvas/widget?slot=N (N = 1-4), so the bridge serves that slot.
// Home keeps its own openwidgets.ehpk (`npm run pack`), which this script never touches.
//
// Slot package ids append .slot1 through .slot4 to the Home id or OPENWIDGETS_PACKAGE_PREFIX.
// Run with `npm run pack:slots`; set SLOT_VERSION=x.y.z to bump the version for a new upload.
//
// v0.5.1 tile Card (the "blackboard" test), for chosen slots only:
//
//   node scripts/build-slots.mjs --tiles-slot 4 --only 4        (npm run pack:slot4-tiles)
//
// --tiles-slot N builds OpenWidgets N as TILES_VERSION (default 0.5.1) whose Card is 8 containers:
// four 100 x 100 images card_tile_0..3 making one 200 x 200 picture in the middle (origin 76,44;
// containerID and zOrder 1-4) under four texts card_header / card_meta / card_full / card_footer
// (containerID and zOrder 5-8). Mode "tiles" fills the images with the owner's pictures (the texts
// empty); every other mode leaves them transparent and shows the full-width text. Expanded keeps the
// v0.4.0 layout (8 texts, 3 images, ids 1-11).
//
// Standard 0.6.x builds share Home's exported layout. Older side-image builds and the
// optional 0.5.1 tile experiment use the archived 0.4.0 bindings as their baseline.
// --only N[,N] rebuilds just the selected slots and preserves the other packages.
import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { deflateSync } from "node:zlib";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SLOTS = [1, 2, 3, 4];
const VERSION = process.env.SLOT_VERSION || JSON.parse(readFileSync(join(ROOT, "app.json"), "utf8")).version;
const PREFIX = (process.env.OPENWIDGETS_PACKAGE_PREFIX || "").trim() || JSON.parse(readFileSync(join(ROOT, "app.json"), "utf8")).package_id;
const CIRCLED = { 1: "\u2460", 2: "\u2461", 3: "\u2462", 4: "\u2463" };
const SDK = "0.0.16";
const OUT = join(ROOT, "dist");
const CLI = join(ROOT, "node_modules", "@evenrealities", "evenhub-cli", "main.js");
const DEFAULT_TEXT_BYTES = 32;
const TILES_VERSION = process.env.TILES_VERSION || "0.5.1";
// Widget image containers: 20-100 px a side (the Even Hub widget documentation). The plugin limit
// that `evenhub pack` and the server check (288 x 144) is wider, but the iOS Even app rejects a
// widget beyond 100 x 100 (v0.5.0's 176 x 144 tiles, 2026-12-08).
const IMAGE_W = [20, 100];
const IMAGE_H = [20, 100];
// The v0.5.1 tile Card: 4 tiles of 100 x 100 in the middle 200 x 200 (origin 76,44), ids and zOrder
// 1-4, then these texts with ids and zOrder 5-8 (no header icon any more: the header starts at x10).
const TILE_CARD = {
  size: [100, 100], origin: [76, 44],
  texts: [
    { containerName: "card_header", xPosition: 10, yPosition: 8, width: 252, height: 28 },
    { containerName: "card_meta", xPosition: 270, yPosition: 8, width: 72, height: 28 },
    { containerName: "card_full", xPosition: 10, yPosition: 46, width: 332, height: 196 },
    { containerName: "card_footer", xPosition: 10, yPosition: 252, width: 332, height: 28 },
  ],
};
const TILE_NAMES = [0, 1, 2, 3].map((n) => `card_tile_${n}`);

function options(argv) {
  const picked = { tiles: new Set(), only: null };
  const slots = (text) => String(text || "").split(",").map((part) => {
    const n = Number(part.trim());
    if (!SLOTS.includes(n)) fail(`unknown slot ${part}`);
    return n;
  });
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    const value = () => { if (i + 1 >= argv.length) fail(`${arg} needs a value`); return argv[++i]; };
    if (arg === "--tiles-slot") slots(value()).forEach((n) => picked.tiles.add(n));
    else if (arg === "--only") picked.only = new Set(slots(value()));
    else if (arg === "--tile-geometry") fail("--tile-geometry was removed in v0.5.1: the tiles are always 100 x 100");
    else fail(`unknown option ${arg}`);
  }
  return picked;
}

const read = (path) => readFileSync(join(ROOT, path), "utf8");
const readJson = (path) => JSON.parse(read(path));
const bytes = (text) => Buffer.byteLength(text, "utf8");
const fail = (message) => { console.error("build-slots: " + message); process.exit(1); };

// --- 24 x 24 portal icon: a framed slot number, #F4F4F4 only, every lit pixel in a 2 x 2 block ---
const FRAME = [
  ".##########.",
  "#..........#",
  "#..........#",
  "#..........#",
  "#..........#",
  "#..........#",
  "#..........#",
  "#..........#",
  "#..........#",
  "#..........#",
  "#..........#",
  ".##########.",
];
const DIGITS = {
  1: ["..##..", "####..", "..##..", "..##..", "..##..", "..##..", "..##..", "######"],
  2: ["######", "....##", "....##", "######", "##....", "##....", "##....", "######"],
  3: ["######", "....##", "....##", ".#####", "....##", "....##", "....##", "######"],
  4: ["##..##", "##..##", "##..##", "######", "....##", "....##", "....##", "....##"],
};

function iconCells(slot) {
  const cells = FRAME.map((row) => row.split(""));
  DIGITS[slot].forEach((row, y) => row.split("").forEach((cell, x) => {
    if (cell === "#") cells[y + 2][x + 3] = "#";
  }));
  return cells.map((row) => row.join(""));
}

const CRC = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
function crc32(buffer) {
  let c = 0xffffffff;
  for (const byte of buffer) c = CRC[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const head = Buffer.alloc(8);
  head.writeUInt32BE(data.length, 0);
  head.write(type, 4, "ascii");
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([head.subarray(4), data])), 0);
  return Buffer.concat([head, data, crc]);
}
function iconPng(slot) {
  const size = 24;
  const rows = Buffer.alloc(size * (1 + size * 4));
  iconCells(slot).forEach((cells, cy) => cells.split("").forEach((cell, cx) => {
    if (cell !== "#") return;
    for (const y of [2 * cy, 2 * cy + 1]) for (const x of [2 * cx, 2 * cx + 1]) {
      rows.set([244, 244, 244, 255], y * (1 + size * 4) + 1 + x * 4);
    }
  }));
  const header = Buffer.alloc(13);
  header.writeUInt32BE(size, 0);
  header.writeUInt32BE(size, 4);
  header.set([8, 6, 0, 0, 0], 8);
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header), chunk("IDAT", deflateSync(rows, { level: 9 })), chunk("IEND", Buffer.alloc(0))]);
}

// --- per-slot files ------------------------------------------------------------------------
function packageId(slot) {
  return `${PREFIX}.slot${slot}`;
}

function slotApp(base, slot, version = VERSION) {
  return {
    ...base,
    package_id: packageId(slot),
    name: `OpenWidgets ${slot}`,
    version,
    permissions: base.permissions.map((permission) => ({
      ...permission,
      desc: `Fetches what to show in Slot ${slot} from the owner's own bridge and switches its display mode.`,
    })),
  };
}

function slotListing(slot) {
  const more = slot < SLOTS.at(-1) ? ` Long text continues on the next slot ("Next: Slot ${slot + 1}").` : "";
  return {
    name: `OpenWidgets ${slot}`,
    tagline: `OpenWidgets free slot ${slot}, no notifications`,
    description: `OpenWidgets ${slot} is Slot ${slot} of OpenWidgets: a dashboard board that your own AI agent `
      + "fills through your own bridge with a brief, news, tasks, directions or Slack mentions, refreshed about "
      + "every 60 seconds. It never sends notifications; those go to OpenWidgets Home." + more,
  };
}

function slotSample(base, slot, tiles = null) {
  if ("exp_art_0" in base.response) {
    const name = `OpenWidgets ${slot}`;
    const empty = `Empty (Slot ${slot})`;
    return { config: { ...base.config }, response: { ...base.response, card_header: name, exp_header: name,
      card_side_body: empty, exp_side_body: empty } };
  }
  const response = tiles ? tileResponse(base.response, slot, tiles) : base.response;
  return {
    config: { ...base.config },
    response: {
      ...response,
      card_header: `${CIRCLED[slot]}Empty slot`, card_meta: "--:--", card_full: `Empty (Slot ${slot})`,
      card_footer: "Your AI agent sets this",
      exp_header: `OpenWidgets ${slot}`, exp_meta: "--:--", exp_full: `Empty (Slot ${slot})`,
      exp_footer: "Free slot \u00b7 no notifications",
    },
  };
}

function slotManifest(base, slot, tiles = null) {
  const manifest = structuredClone(base);
  manifest.icon = "icon.png";
  // Free slots never notify: only slot 1 polls /api/canvas/notify.
  delete manifest.notify;
  const url = `${base.data.request.url}?slot=${slot}`;
  manifest.data.endpoint = url;
  manifest.data.request.url = url;
  if (tiles) {
    // The tile Card keeps only its four texts besides the tiles (no card_img / card_avatar / card_side
    // / card_wrap_* / card_side_body).
    const keep = (name) => !name.startsWith("card_") || tiles.texts.includes(name);
    const remap = (map, value) => Object.fromEntries([
      ...TILE_NAMES.map((name) => [name, value(name)]),
      ...Object.entries(map).filter(([name]) => keep(name)),
    ]);
    manifest.bindings = remap(manifest.bindings, (name) => ({ from: `data.${name}` }));
    manifest.data.responseMap = remap(manifest.data.responseMap, (name) => `$.${name}`);
  }
  manifest.defaultData = slotSample(base.defaultData, slot, tiles);
  return manifest;
}

// --- v0.5.1 tile Card ------------------------------------------------------------------------
function tileGeometry() {
  const { size: [w, h], origin: [x0, y0] } = TILE_CARD;
  const boxes = TILE_NAMES.map((containerName, n) => ({
    containerID: n + 1, containerName,
    xPosition: x0 + (n % 2) * w, yPosition: y0 + Math.floor(n / 2) * h,
    width: w, height: h, zOrderIndex: n + 1,
  }));
  return { name: "center", size: [w, h], boxes, texts: TILE_CARD.texts.map((box) => box.containerName) };
}

function tileLayout(base, tiles) {
  const layout = structuredClone(base);
  const first = tiles.boxes.length + 1;
  layout.card = {
    containerTotalNum: TILE_CARD.texts.length + tiles.boxes.length,
    // Texts above every tile: containerID and zOrder 5-8, right after the tiles' 1-4.
    textObject: TILE_CARD.texts.map(({ containerName, xPosition, yPosition, width, height }, n) => ({
      containerID: first + n, containerName, xPosition, yPosition, width, height, zOrderIndex: first + n, content: "",
    })),
    imageObject: tiles.boxes.map((box) => ({ ...box })),
  };
  return layout;
}

function tilePng(width, height, paint = null) {
  const stride = 1 + width * 4;
  const rows = Buffer.alloc(height * stride);
  if (paint) paint((x, y) => rows.set([244, 244, 244, 255], y * stride + 1 + x * 4));
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 6, 0, 0, 0], 8);
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header), chunk("IDAT", deflateSync(rows, { level: 9 })), chunk("IEND", Buffer.alloc(0))]);
}

function tileResponse(response, slot, tiles) {
  const [w, h] = tiles.size;
  const keep = Object.entries(response).filter(([name]) => !name.startsWith("card_") || tiles.texts.includes(name));
  // Sample tiles: four valid, fully transparent 100 x 100 PNGs.
  const blank = tilePng(w, h).toString("base64");
  return Object.fromEntries([...TILE_NAMES.map((name) => [name, blank]), ...keep]);
}

function slotIndex(html, slot, version) {
  const swaps = [
    ['<html lang="en">', `<html lang="en" data-slot="${slot}" data-layout-version="${version}">`],
    ["<title>OpenWidgets Home</title>", `<title>OpenWidgets ${slot}</title>`],
    ["<h1>OpenWidgets Home</h1>", `<img src="./widget/icon.png" alt=""><h1>OpenWidgets ${slot}</h1>`],
    [/<p id="slot-note">[^<]*<\/p>/,
     `<p id="slot-note">Slot ${slot} \u00b7 free slot, no notifications. Your AI agent switches what it shows.</p>`],
  ];
  for (const [from, to] of swaps) {
    const count = typeof from === "string" ? html.split(from).length - 1 : (html.match(new RegExp(from, "g")) || []).length;
    if (count !== 1) fail(`public/index.html: expected exactly one ${from}`);
    html = html.replace(from, to);
  }
  return html;
}

function check(slot, app, manifest, layout, listing) {
  const where = `slot ${slot}`;
  if (!/^[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)+$/.test(app.package_id)) fail(`${where}: bad package_id`);
  if ([...app.name].length > 20) fail(`${where}: name longer than 20 characters`);
  if (/even/i.test(app.name)) fail(`${where}: name must not contain "Even"`);
  if (listing.name !== app.name) fail(`${where}: listing name differs from app.json`);
  if ([...listing.tagline].length > 50) fail(`${where}: tagline longer than 50 characters`);
  if ([...listing.description].length > 1024) fail(`${where}: description longer than 1024 characters`);
  if (!manifest.data.request.url.endsWith(`?slot=${slot}`)) fail(`${where}: data URL must end in ?slot=${slot}`);
  if (!/^\d+\.\d+\.\d+$/.test(app.version)) fail(`${where}: version must be x.y.z`);
  if ("notify" in manifest) fail(`${where}: notify must be absent`);
  for (const interval of [manifest.data.interval, manifest.interval.seconds]) {
    if (!Number.isInteger(interval) || interval < 60) fail(`${where}: interval below 60 s`);
  }
  if (manifest.data.interval !== manifest.interval.seconds) fail(`${where}: intervals differ`);
  // Even Hub rejects a page whose containers share a zOrderIndex (larger values are in front).
  for (const [name, view] of Object.entries(layout)) {
    const boxes = [...view.textObject, ...(view.imageObject || [])];
    const order = boxes.map((box) => box.zOrderIndex);
    if (new Set(order).size !== order.length) fail(`${where}: ${name} repeats a zOrderIndex`);
    if (new Set(boxes.map((box) => box.containerID)).size !== boxes.length) fail(`${where}: ${name} repeats a containerID`);
    // Widget limits per view: 8 texts, 4 images, 12 containers, all inside the view.
    if (view.textObject.length > 8 || (view.imageObject || []).length > 4 || boxes.length > 12
        || view.containerTotalNum !== boxes.length) fail(`${where}: ${name} container counts`);
    // containerID and zOrderIndex are 1..N without gaps, as in every layout the phone has accepted
    // (v0.4.0: 1-11). v0.5.0's ids 2-5, 7-9, 11-15 (beyond 12) are refused.
    const series = (values) => JSON.stringify([...values].sort((a, b) => a - b))
      === JSON.stringify(boxes.map((_, n) => n + 1));
    if (!series(boxes.map((box) => box.containerID))) fail(`${where}: ${name} containerIDs are not 1..${boxes.length}`);
    if (!series(order)) fail(`${where}: ${name} zOrderIndex values are not 1..${boxes.length}`);
    for (const box of boxes) {
      if (![box.xPosition, box.yPosition, box.width, box.height].every(Number.isInteger)) {
        fail(`${where}: ${name} ${box.containerName} has a non-integer position or size`);
      }
    }
    const right = name === "card" ? 352 : 576;
    for (const box of boxes) {
      if (box.xPosition < 0 || box.yPosition < 0 || box.xPosition + box.width > right || box.yPosition + box.height > 288) {
        fail(`${where}: ${name} ${box.containerName} leaves the view`);
      }
    }
    for (const box of view.imageObject || []) {
      if (box.width < IMAGE_W[0] || box.width > IMAGE_W[1] || box.height < IMAGE_H[0] || box.height > IMAGE_H[1]) {
        fail(`${where}: ${name} ${box.containerName} is ${box.width} x ${box.height}`);
      }
    }
  }
  const names = Object.values(layout).flatMap((view) =>
    [...view.textObject, ...(view.imageObject || [])].map((box) => box.containerName));
  const texts = new Set(Object.values(layout).flatMap((view) => view.textObject.map((box) => box.containerName)));
  for (const keys of [manifest.bindings, manifest.data.responseMap, manifest.defaultData.response]) {
    if (JSON.stringify(Object.keys(keys).sort()) !== JSON.stringify([...names].sort())) {
      fail(`${where}: bindings, responseMap and defaultData must name every container`);
    }
  }
  for (const name of texts) {
    if (bytes(manifest.defaultData.response[name]) > DEFAULT_TEXT_BYTES) {
      fail(`${where}: defaultData ${name} exceeds ${DEFAULT_TEXT_BYTES} UTF-8 bytes`);
    }
  }
  // Every sample image is a PNG whose IHDR (CRC checked) has its container's exact size.
  for (const view of Object.values(layout)) {
    for (const box of view.imageObject || []) {
      const [w, h] = pngSize(manifest.defaultData.response[box.containerName], `${where}: defaultData ${box.containerName}`);
      if (w !== box.width || h !== box.height) {
        fail(`${where}: defaultData ${box.containerName} is ${w} x ${h}, its container ${box.width} x ${box.height}`);
      }
    }
  }
}

function pngSize(value, where) {
  const data = Buffer.from(String(value || ""), "base64");
  const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  if (data.length < 33 || !data.subarray(0, 8).equals(signature) || data.toString("ascii", 12, 16) !== "IHDR") {
    fail(`${where} is not a PNG`);
  }
  if (crc32(data.subarray(12, 29)) !== data.readUInt32BE(29)) fail(`${where}: IHDR CRC`);
  return [data.readUInt32BE(16), data.readUInt32BE(20)];
}

function main() {
  const opts = options(process.argv.slice(2));
  const tiles = tileGeometry();
  const app = readJson("app.json");
  const manifest = readJson("public/widget/manifest.json");
  const layout = read("public/widget/layout.json");
  const [major, minor] = VERSION.split(".").map(Number);
  const oldStandard = major === 0 && minor < 6;
  const historic = opts.tiles.size || oldStandard;
  const oldManifest = historic && readJson("scripts/widget-v040/manifest.json");
  const oldLayout = historic && read("scripts/widget-v040/layout.json");
  const html = read("public/index.html");
  const targets = SLOTS.filter((slot) => !opts.only || opts.only.has(slot));
  if (!targets.length) fail("--only picks no slot");
  if (opts.only) for (const slot of targets) rmSync(join(OUT, "slots", `slot${slot}`), { recursive: true, force: true });
  else rmSync(join(OUT, "slots"), { recursive: true, force: true });
  const built = [];
  for (const slot of targets) {
    const tiled = opts.tiles.has(slot) ? tiles : null;
    const version = tiled ? TILES_VERSION : VERSION;
    const dir = join(OUT, "slots", `slot${slot}`);
    const pub = join(dir, "public");
    mkdirSync(join(pub, "widget"), { recursive: true });
    mkdirSync(join(pub, "licenses"), { recursive: true });
    const slotAppJson = slotApp(app, slot, version);
    const legacy = tiled || oldStandard;
    const baseManifest = legacy ? oldManifest : manifest;
    let baseLayout = legacy ? oldLayout : layout;
    if (version === "0.6.2") baseLayout = read("scripts/widget-v062/layout.json");
    if (version === "0.6.0" || version === "0.6.1") baseLayout = read("scripts/widget-v061/layout.json");
    if (version === "0.6.0") {
      const firstCommon = JSON.parse(baseLayout);
      for (const box of firstCommon.card.textObject) {
        if (box.containerName === "card_side_body") box.height = 142;
        if (box.containerName === "card_wrap_foot") Object.assign(box, { yPosition: 188, height: 54 });
      }
      baseLayout = JSON.stringify(firstCommon, null, 2) + "\n";
    }
    const slotManifestJson = slotManifest(baseManifest, slot, tiled);
    const slotLayout = tiled ? JSON.stringify(tileLayout(JSON.parse(baseLayout), tiled), null, 2) + "\n" : baseLayout;
    const listing = slotListing(slot);
    check(slot, slotAppJson, slotManifestJson, JSON.parse(slotLayout), listing);
    writeFileSync(join(dir, "app.json"), JSON.stringify(slotAppJson, null, 2) + "\n");
    writeFileSync(join(dir, "listing.json"), JSON.stringify(listing, null, 2) + "\n");
    writeFileSync(join(pub, "index.html"),
      slotIndex(html, slot, version));
    copyFileSync(join(ROOT, "public", "settings.js"), join(pub, "settings.js"));
    for (const license of ["openwidgets.txt", "even_hub_sdk.txt"]) {
      copyFileSync(join(ROOT, "public", "licenses", license), join(pub, "licenses", license));
    }
    writeFileSync(join(pub, "widget", "manifest.json"), JSON.stringify(slotManifestJson, null, 2) + "\n");
    writeFileSync(join(pub, "widget", "layout.json"), slotLayout);
    writeFileSync(join(pub, "widget", "fixture.json"),
      JSON.stringify(slotManifestJson.defaultData, null, 2) + "\n");
    writeFileSync(join(pub, "widget", "icon.png"), iconPng(slot));
    const target = join(OUT, `openwidgets-slot${slot}.ehpk`);
    rmSync(target, { force: true });
    const run = spawnSync(process.execPath, [CLI, "pack", join(dir, "app.json"), pub, "--sdk-ver", SDK, "-o", target],
      { cwd: ROOT, encoding: "utf8" });
    if (run.status !== 0) {
      process.stderr.write(run.stdout + run.stderr);
      fail(`evenhub pack failed for slot ${slot}`);
    }
    const data = readFileSync(target);
    const row = { slot, package_id: slotAppJson.package_id, name: slotAppJson.name, version,
      file: relative(ROOT, target), icon: relative(ROOT, join(pub, "widget", "icon.png")),
      bytes: data.length, sha256: createHash("sha256").update(data).digest("hex") };
    if (tiled) row.card = { tiles: tiled.name, tile: tiled.size.join("x"), containers: JSON.parse(slotLayout).card.containerTotalNum };
    built.push(row);
  }
  const infoPath = join(OUT, "slots", "build-info.json");
  let rows = built;
  if (opts.only) {
    // Keep the rows of the slots not rebuilt now (their packages are unchanged).
    let earlier = [];
    try { earlier = JSON.parse(readFileSync(infoPath, "utf8")).packages || []; } catch { earlier = []; }
    rows = [...earlier.filter((row) => !targets.includes(row.slot)), ...built].sort((a, b) => a.slot - b.slot);
  }
  writeFileSync(infoPath, JSON.stringify({ sdk: SDK, packages: rows }, null, 2) + "\n");
  for (const row of built) {
    console.log(`${row.file}  ${row.package_id}  "${row.name}"  v${row.version}  ${row.bytes} B  sha256 ${row.sha256}`);
  }
}

main();
