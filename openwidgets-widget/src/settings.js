import { waitForEvenAppBridge } from "@evenrealities/even_hub_sdk";

const api = "https://widgets.example.org/api/canvas/";
// Match the version of the settings preview to the packaged widget's native poll.
const LAYOUT_VERSION = document.documentElement.dataset.layoutVersion || "0.6.3";
// Home (no data-slot) is the notification widget and sends no slot, exactly as before.
// The OpenWidgets 1-4 builds set <html data-slot="N"> so this page edits and previews slot N.
const packageSlot = Number(document.documentElement.dataset.slot || "0");
let selectedSlot = packageSlot;
let requestId = 0;
const $ = (selector) => document.querySelector(selector);
const input = $("#token");
const msg = $("#msg");
let sdk, saved = "", layout, response, view = "card", busy = false;
let activeMode = null;

function draw() {
  const available = Boolean(layout && response);
  $("#screen").hidden = !available;
  for (const button of document.querySelectorAll("[data-view]")) button.disabled = !available;
  if (!available) {
    $("#hud").replaceChildren();
    return;
  }
  const width = view === "card" ? 352 : 576;
  const screen = $("#screen"), hud = $("#hud");
  screen.style.width = width + "px";
  const scale = screen.clientWidth / width;
  screen.style.height = 288 * scale + "px";
  Object.assign(hud.style, { width: width + "px", height: "288px", transform: "scale(" + scale + ")" });
  const children = [];
  for (const [kind, objects] of [["text", layout[view].textObject], ["image", layout[view].imageObject || []]]) {
    for (const box of objects) {
      const value = response[box.containerName];
      if (typeof value !== "string" || !value) continue;
      const el = document.createElement(kind === "text" ? "div" : "img");
      if (kind === "text") el.textContent = value;
      else { el.src = "data:image/png;base64," + value; el.alt = ""; }
      Object.assign(el.style, {left: box.xPosition+"px", top: box.yPosition+"px",
        width: box.width+"px", height: box.height+"px", zIndex: String(box.zOrderIndex)});
      children.push([box.zOrderIndex, el]);
    }
  }
  hud.replaceChildren(...children.sort((a, b) => a[0] - b[0]).map(([, el]) => el));
}
async function call(endpoint, token, body) {
  const options = { method: body ? "POST" : "GET", redirect: "error", cache: "no-store",
                    headers: { Authorization: "Bearer " + token, "X-EvenHub-Plugin-Version": LAYOUT_VERSION } };
  if (body) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const result = await fetch(api + endpoint, options);
  if (!result.ok) throw new Error(result.status === 401 ? "Check the token." : "Cannot connect (HTTP " + result.status + ").");
  return result.json();
}
function controls() {
  $("#save").disabled = busy || !sdk;
  $("#connect").disabled = busy;
  for (const button of document.querySelectorAll("[data-mode]")) button.disabled = busy || !activeMode;
}
function showMode(mode) {
  activeMode = mode ?? null;
  for (const button of document.querySelectorAll("[data-mode]")) {
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
  }
}

async function change(action, mode) {
  if (busy && action !== "select") return;
  const id = ++requestId;
  const slot = selectedSlot;
  const targetLabel = !packageSlot && slot ? "Slot " + slot + " · " : "";
  const token = input.value.trim() || saved;
  let confirmedMode;
  if (action === "select") {
    response = null;
    showMode(null);
    $("#preview-title").textContent = targetLabel + (token ? "Loading preview…" : "Preview unavailable");
    draw();
  }
  if (!token) {
    busy = false;
    controls();
    msg.textContent = "Enter the bridge token.";
    if (action !== "select") input.focus();
    return;
  }
  busy = true;
  // A user can browse another widget during a read. Finish writes before switching.
  $("#target").disabled = action === "mode" || action === "save";
  controls();
  msg.textContent = "Connecting…";
  try {
    const body = mode ? { mode } : { action: "show" };
    if (slot) body.slot = slot;
    const state = await call("update", token, body);
    if (id !== requestId) return;
    confirmedMode = state.mode;
    const widget = await call(slot ? "widget?slot=" + slot : "widget", token);
    if (id !== requestId) return;
    if (action === "save") {
      if (!await sdk.setLocalStorage("apiToken", token)) throw new Error("Could not save to Even.");
      saved = token;
      if (input.value.trim() === token) input.value = "";
      input.placeholder = "Saved";
    }
    response = widget;
    $("#preview-title").textContent = targetLabel + "Now showing";
    showMode(confirmedMode);
    draw();
    msg.textContent = action === "save" ? "Saved. You can close settings and return to the widget." :
      mode ? "Display mode updated." : "Connected to the bridge.";
  } catch (error) {
    if (id !== requestId) return;
    response = null;
    showMode(confirmedMode);
    $("#preview-title").textContent = targetLabel + "Preview unavailable";
    draw();
    const detail = error instanceof TypeError ? "Cannot connect. Check the bridge address and network connection." : error.message;
    msg.textContent = mode && confirmedMode ? "Display mode updated. Preview unavailable. " + detail : detail;
  } finally {
    if (id === requestId) {
      busy = false;
      $("#target").disabled = false;
      controls();
    }
  }
}
if (!packageSlot) {
  $(".target").hidden = false;
  $("#target").onchange = () => {
    selectedSlot = Number($("#target").value);
    change("select");
  };
}
$("#connect").onclick = () => change("test");
$("#save").onclick = () => change("save");
for (const button of document.querySelectorAll("[data-mode]")) button.onclick = () => {
  if (button.getAttribute("aria-pressed") !== "true") change("mode", button.dataset.mode);
};
for (const button of document.querySelectorAll("[data-view]")) button.onclick = () => {
  view = button.dataset.view;
  for (const b of document.querySelectorAll("[data-view]")) b.setAttribute("aria-pressed", String(b === button));
  draw();
};
window.addEventListener("resize", draw);
async function start() {
  controls();
  draw();
  try {
    const [geometry, sample] = await Promise.all(["layout","fixture"].map(async name =>
      (await fetch("./widget/" + name + ".json")).json()));
    layout = geometry;
    if (requestId === 0) response = sample.response;
    draw();
  } catch { msg.textContent = "Cannot load the preview definition."; }
  if (typeof window.flutter_inappwebview?.callHandler === "function") await loadSettings();
  else {
    msg.textContent = "Open this page in the Even app to save settings.";
    window.addEventListener("flutterInAppWebViewPlatformReady", loadSettings, { once: true });
  }
}
async function loadSettings() {
  try {
    sdk = await waitForEvenAppBridge();
    saved = await sdk.getLocalStorage("apiToken") || "";
    if (saved) {
      input.placeholder = "Saved";
      if (!input.value) await change("test");
    } else if (!busy) msg.textContent = "Save the token to connect the widget.";
  } catch { if (!busy) msg.textContent = "Could not load Even settings."; }
  finally { controls(); }
}
start();
