"use strict";

// Everything shown from the API goes through textContent, never innerHTML: names are typed by people.

const TOKEN_KEY = "fr-admin-token";
const PARTS = { database: "Records", redis: "Cache", queue: "Photo queue", storage: "Photo storage", worker: "Recognition service" };
const LONGEST_SIDE = 2560;
// Live pictures: large enough to register a face from, small enough to send several a second.
const LIVE_SIDE = 1280;
const LIVE_MIN_GAP_MS = 120;
// With "Record to Activity" on: at most one picture a second, like a camera that sends when it sees somebody.
const RECORD_EVERY_MS = 1000;
// Boxes older than this are taken away: the person has probably moved.
const LIVE_STALE_MS = 1500;
// New alerts are asked for this often; the server's answer says up to when it looked.
const ALERT_POLL_MS = 4000;
const SOUND_KEY = "fr-alert-sound";
// The groups are named on the Settings page; these three are there to begin with, and keep their colours.
const BUILT_IN_GROUPS = ["blocked", "vip", "staff"];
const NO_GROUP = "_none";  // the People list's choice of people in no group: never a group's key
let groupList = [];  // every group, the most urgent first, as /dashboard/api/groups gives them

function groupOf(key) {
  return groupList.find((group) => group.key === key);
}
function groupName(key) {
  return groupOf(key)?.name || "A deleted group";
}
function categoryName(key) {
  if (key === "known") return "Known person";
  if (key === "unknown") return "Unknown person";
  if (key === "blocked") return `${groupName(key)} person`;
  return groupName(key);
}
function groupClass(key) {
  return BUILT_IN_GROUPS.includes(key) ? key : "custom";
}
function groupChip(key) {
  const hidden = groupOf(key)?.hidden;
  return el("span", { class: `chip group ${groupClass(key)}${hidden ? " hidden" : ""}`, title: hidden ? "A hidden group" : "" },
    groupName(key));
}
function personGroups(person) {
  return person.groups || (person.group ? [person.group] : []);
}

async function loadGroups() {
  groupList = await api("/dashboard/api/groups");
  fillGroupChoices();
}

// The lists to choose a group from: Activity's filter and the ZIP import.
function fillGroupChoices() {
  for (const [id, first, last] of [["filter-group", "Any group"], ["import-group", "No group"],
    ["people-group", "All groups", [NO_GROUP, "In no group"]]]) {
    const select = $(id);
    const before = select.value;
    select.replaceChildren(el("option", { value: "" }, first),
      ...groupList.map((group) => el("option", { value: group.key }, group.name + (group.hidden ? " (hidden)" : ""))),
      ...(last ? [el("option", { value: last[0] }, last[1])] : []));
    select.value = groupList.some((group) => group.key === before) || (last && before === last[0]) ? before : "";
  }
  $("filter-hidden-box").hidden = !groupList.some((group) => group.hidden);
  if ($("filter-hidden-box").hidden) $("filter-hidden").checked = false;
}

const $ = (id) => document.getElementById(id);

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children) {
    if (child !== null && child !== undefined) node.append(child);
  }
  return node;
}

function say(id, text, kind = "") {
  const node = $(id);
  node.textContent = text;
  node.className = kind;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---- Talking to the API ----

class ApiError extends Error {
  constructor(status, message, retryAfter) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

function detailText(detail) {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail.message === "string") return detail.message;
  if (Array.isArray(detail)) return detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
  return "";
}

async function api(path, { method = "GET", body, signingIn = false, onHeaders } = {}) {
  const headers = {};
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) headers["X-Admin-Token"] = token;
  if (typeof body === "string") headers["Content-Type"] = "application/json";
  let answer;
  try {
    answer = await fetch(path, { method, body, headers, cache: "no-store" });
  } catch {
    throw new ApiError(0, "The server cannot be reached. Check that it is running.");
  }
  const text = await answer.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!answer.ok) {
    const detail = detailText(data && data.detail) || text.slice(0, 200) || answer.statusText;
    const error = new ApiError(answer.status, detail, answer.headers.get("Retry-After"));
    if (answer.status === 401 && !signingIn) signedOut(notSignedIn(token));
    if (answer.status === 403 && detail === "choose a new password first") askNewPassword();
    throw error;
  }
  if (onHeaders) onHeaders(answer.headers);
  return data;
}

function notSignedIn(token) {
  if (token) return "That access key was not accepted.";
  return me ? "You were signed out: after 30 minutes without use, or because your account was changed. Sign in again." : "";
}

function sentence(text) {
  const trimmed = String(text).trim();
  if (!trimmed) return trimmed;
  const capital = trimmed[0].toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(capital) ? capital : capital + ".";
}

function explain(error) {
  return sentence(reason(error));
}

function reason(error) {
  if (!(error instanceof ApiError)) return String(error.message || error);
  switch (error.status) {
    case 0: return error.message;
    case 401: return "Not signed in.";
    case 403: return /^this needs the role/.test(error.message) ? "Your account's role does not allow this." : sentence(error.message);
    case 409: return error.message;
    case 413: return "The file is too large. " + error.message;
    case 415: return "This file cannot be used: " + error.message;
    case 422: return error.message;
    case 429: return `Too many tries. Wait ${error.retryAfter || "a few"} seconds, then try again.`;
    case 502:
    case 503: return "Part of the system is unavailable right now: " + error.message;
    default: return `Something went wrong (${error.status}): ${error.message}`;
  }
}

// ---- Signing in ----

const ROLE_RANK = { viewer: 0, operator: 1, admin: 2 };
const ROLE_NAMES = { viewer: "Viewer", operator: "Operator", admin: "Administrator" };
let me = null; // who is signed in: { username, display_name, role, via, must_change_password }

function can(role) {
  return Boolean(me) && ROLE_RANK[me.role] >= ROLE_RANK[role];
}

// Hides what the role cannot do. The server refuses it anyway; this only keeps the page tidy.
function showForRole() {
  document.body.classList.toggle("can-operate", can("operator"));
  document.body.classList.toggle("can-admin", can("admin"));
  $("account-name").textContent = me ? me.display_name : "";
  $("account-role").textContent = me ? ROLE_NAMES[me.role] : "";
  $("account-initials").textContent = me ? initials(me.display_name) : "";
  for (const input of $("settings-form").querySelectorAll("input")) input.disabled = !can("admin");
  for (const row of $("settings-things").children) showIgnored(row);  // an ignored row's ticks stay off
}

function signedOut(message = "") {
  stopLive();
  stopAlerts();
  me = null;
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  $("alerts-open").hidden = $("sound-toggle").hidden = $("account-open").hidden = $("menu-toggle").hidden = true;
  showNav(false);
  sessionStorage.removeItem(TOKEN_KEY);
  $("app").hidden = $("new-password").hidden = true;
  $("sign-out").hidden = true;
  $("sign-in").hidden = false;
  say("sign-in-error", message, "error");
  $("username").focus();
}

async function start() {
  try {
    me = await api("/dashboard/api/me", { signingIn: true });
  } catch (error) {
    if (error.status === 401) return signedOut(notSignedIn(sessionStorage.getItem(TOKEN_KEY)));
    if (error.status === 503) return signedOut("No access key is set up on the server yet. Set ADMIN_API_TOKEN in the .env file and restart the server.");
    return signedOut(explain(error));
  }
  $("sign-out").hidden = false;
  if (me.must_change_password) return askNewPassword();
  $("sign-in").hidden = $("new-password").hidden = true;
  $("app").hidden = false;
  $("alerts-open").hidden = $("sound-toggle").hidden = $("account-open").hidden = $("menu-toggle").hidden = false;
  showForRole();
  showSoundSetting();
  try {
    await loadGroups();
  } catch { /* the names of groups are shown once they can be read */ }
  startAlerts();
  // A page this role cannot see is not opened again after signing in as somebody else.
  const tab = document.querySelector(`#sidebar [data-tab="${currentTab}"]`);
  openTab(tab && getComputedStyle(tab).display !== "none" ? currentTab : "home");
}

$("account-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter || event.currentTarget.querySelector("button:not([type=button])");
  button.disabled = true;
  sessionStorage.removeItem(TOKEN_KEY);
  try {
    await api("/dashboard/api/sign-in", { method: "POST", signingIn: true, body: JSON.stringify({
      username: $("username").value.trim(), password: $("password").value,
    }) });
    $("password").value = "";
    say("sign-in-error", "");
    await start();
  } catch (error) {
    $("password").value = "";
    say("sign-in-error", error.status === 401 ? "Wrong user name or password." : explain(error), "error");
  } finally {
    button.disabled = false;
  }
});

$("sign-in-form").addEventListener("submit", (event) => {
  event.preventDefault();
  sessionStorage.setItem(TOKEN_KEY, $("token").value.trim());
  $("token").value = "";
  say("sign-in-error", "");
  start();
});

$("sign-out").addEventListener("click", async () => {
  if (!sessionStorage.getItem(TOKEN_KEY)) {
    try { await api("/dashboard/api/sign-out", { method: "POST", signingIn: true }); } catch { /* signed out anyway */ }
  }
  signedOut("Signed out.");
});

function askNewPassword() {
  stopLive();
  $("app").hidden = $("sign-in").hidden = true;
  $("new-password").hidden = false;
  $("new-password-user").value = me ? me.username : "";
  say("new-password-message", "");
  $("new-password-current").focus();
}

$("new-password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const wanted = $("new-password-new").value;
  if (wanted !== $("new-password-again").value) return say("new-password-message", "The two new passwords are different.", "error");
  const button = event.submitter || event.currentTarget.querySelector("button:not([type=button])");
  button.disabled = true;
  try {
    await api("/dashboard/api/me/password", { method: "POST", body: JSON.stringify({
      current_password: $("new-password-current").value, new_password: wanted,
    }) });
    $("new-password-form").reset();
    await start();
  } catch (error) {
    say("new-password-message", explain(error), "error");
  } finally {
    button.disabled = false;
  }
});

$("new-password-cancel").addEventListener("click", () => {
  $("new-password-form").reset();
  if (!me || me.must_change_password) $("sign-out").click();
  else start();
});

$("account-open").addEventListener("click", () => {
  $("account-display").textContent = me.display_name;
  $("account-username").textContent = me.via === "account" ? me.username : "None: signed in with the access key";
  $("account-role-name").textContent = ROLE_NAMES[me.role];
  $("account-password").hidden = me.via !== "account";
  for (const radio of $("theme-choice").querySelectorAll("input")) radio.checked = radio.value === themeChoice();
  $("account-dialog").showModal();
});
$("account-close").addEventListener("click", () => $("account-dialog").close());
$("account-password").addEventListener("click", () => { $("account-dialog").close(); askNewPassword(); });

// ---- Health ----

async function showHealth() {
  const list = $("health");
  let report;
  try {
    const answer = await fetch("/healthz", { cache: "no-store" });
    report = await answer.json();
  } catch {
    list.replaceChildren(el("li", { class: "failed", title: "The server does not answer" }, "Server not reachable"));
    return;
  }
  const checks = report.checks || {};
  const down = Object.entries(PARTS).filter(([key]) => checks[key] !== "ok").map(([, label]) => label);
  const details = Object.entries(PARTS).map(([key, label]) => `${label}: ${checks[key] === "ok" ? "running" : "not running"}`).join("\n");
  let text = "All systems running";
  if (down.length === 1 && checks.worker !== "ok") text = "Recognition paused: photos are waiting";
  else if (down.length) text = `Attention needed: ${down.join(", ")}`;
  list.replaceChildren(el("li", { class: down.length ? "failed" : "ok", title: details }, text));
}

// ---- Tabs ----

let currentTab = "home";

function openTab(name) {
  currentTab = name;
  for (const tab of document.querySelectorAll("#sidebar [data-tab]")) {
    if (tab.dataset.tab === name) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
    $("tab-" + tab.dataset.tab).hidden = tab.dataset.tab !== name;
  }
  showNav(false);
  window.scrollTo({ top: 0 });
  if (name !== "live") stopLive();
  if (name === "home") loadHome();
  // Groups may have been changed by somebody else meanwhile.
  if (name === "people") loadGroups().catch(() => {}).finally(() => loadPeople());
  if (name === "history") loadGroups().catch(() => {}).finally(() => refreshActivity());
  if (name === "strangers") loadStrangers();
  if (name === "settings" || name === "groups") loadSettings();
  if (name === "users") loadUsers();
  if (name === "access") loadAccess();
}

for (const tab of document.querySelectorAll("#sidebar [data-tab]")) {
  tab.addEventListener("click", () => openTab(tab.dataset.tab));
}
$("nav-alerts").addEventListener("click", () => { showNav(false); $("alerts-open").click(); });

// On a narrow screen the pages are in a list that slides in from the menu button.
function showNav(open) {
  document.body.classList.toggle("nav-open", open);
  $("menu-toggle").setAttribute("aria-expanded", String(open));
  $("scrim").hidden = !open;
}
$("menu-toggle").addEventListener("click", () => showNav(!document.body.classList.contains("nav-open")));
$("scrim").addEventListener("click", () => showNav(false));
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (document.body.classList.contains("nav-open")) showNav(false);
  for (const open of document.querySelectorAll("details.row-menu[open], details.group-picker[open]")) open.open = false;
});

// ---- Light and dark ----

const THEME_KEY = "fr-theme";
const THEME_NAMES = { system: "Match computer", light: "Light", dark: "Dark" };
const darkComputer = window.matchMedia("(prefers-color-scheme: dark)");

function themeChoice() {
  const chosen = document.documentElement.dataset.themeChoice;
  return chosen in THEME_NAMES ? chosen : "system";
}

function useTheme(chosen) {
  const root = document.documentElement;
  root.dataset.themeChoice = chosen;
  root.dataset.theme = chosen === "dark" || (chosen === "system" && darkComputer.matches) ? "dark" : "light";
  try { localStorage.setItem(THEME_KEY, chosen); } catch { /* kept until the page closes */ }
  $("theme-label").textContent = THEME_NAMES[chosen];
  $("theme-toggle").title = `Appearance: ${THEME_NAMES[chosen]}. Click to change.`;
  if (lastHours.length && !$("tab-home").hidden) drawChart(lastHours);  // the chart's colours are drawn in
}
// Match computer, then Light, then Dark.
$("theme-toggle").addEventListener("click", () => {
  const order = ["system", "light", "dark"];
  useTheme(order[(order.indexOf(themeChoice()) + 1) % order.length]);
});
$("theme-choice").addEventListener("change", (event) => useTheme(event.target.value));
darkComputer.addEventListener("change", () => { if (themeChoice() === "system") useTheme("system"); });
$("theme-label").textContent = THEME_NAMES[themeChoice()];
document.addEventListener("click", (event) => {
  const go = event.target.closest("[data-go]");
  if (go) openTab(go.dataset.go);
});

// ---- Photos ----

// Through a canvas, so that the photo is sent the way it is shown (turned as the phone meant it)
// and any picture the browser can open becomes a JPEG.
async function toJpeg(source) {
  const picture = source instanceof Blob ? await createImageBitmap(source) : source;
  const width = picture.videoWidth || picture.width;
  const height = picture.videoHeight || picture.height;
  const scale = Math.min(1, LONGEST_SIDE / Math.max(width, height));
  const canvas = el("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.95));
  if (!blob) throw new Error("This picture cannot be read by the browser.");
  return { blob, bitmap: await createImageBitmap(blob) };
}

function percent(value) {
  return `${Math.round(value * 100)}%`;
}

function seconds(ms) {
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function faceKind(face) {
  if (face.matched) return "known";
  return face.clear === false ? "unclear" : "unknown";
}

function faceLabel(face) {
  if (face.matched) return face.display_name || "Known person";
  return face.clear === false ? "Not clear" : "Unknown";
}

function drawFaces(bitmap, faces, things = []) {
  const canvas = $("photo-canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const g = canvas.getContext("2d");
  g.drawImage(bitmap, 0, 0);
  drawThings(g, bitmap.width, bitmap.height, things);
  drawBoxes(g, bitmap.width, bitmap.height, faces, faceLabel);
}

// ---- Things and animals: a dog, a car, a backpack, a person whose face is not seen ----

function thingName(thing) {
  const name = thing.name || String(thing.kind || "thing").replace(/_/g, " ");
  return name[0].toUpperCase() + name.slice(1);
}

// "Dog", "Car ×2": how a kind is tagged in lists.
function thingTag(thing) {
  const most = Number(thing.most_at_once) || 1;
  return thingName(thing) + (most > 1 ? ` ×${most}` : "");
}

// What a photo's things add up to: "dog, car ×2".
function thingSummary(things) {
  const counts = new Map();
  for (const thing of things || []) {
    const key = thing.name || thing.kind;
    counts.set(key, (counts.get(key) || 0) + (Number(thing.most_at_once) || 1));
  }
  return [...counts].map(([name, count]) => (count > 1 ? `${name} ×${count}` : name)).join(", ");
}

// Dashed and in a colour of their own, so that they are not taken for faces; the tag sits at the bottom,
// so that a person's box does not cover the name of their face.
function drawThings(g, width, height, things) {
  if (!things || !things.length) return;
  const colour = getComputedStyle(document.documentElement).getPropertyValue("--box-thing").trim();
  const line = Math.max(2, Math.round(Math.max(width, height) / 450));
  const size = Math.max(12, Math.round(Math.max(width, height) / 62));
  g.font = `600 ${size}px -apple-system, "Segoe UI", system-ui, sans-serif`;
  g.textBaseline = "top";
  for (const thing of things) {
    if (!Array.isArray(thing.bbox) || thing.bbox.length !== 4) continue;
    const [x1, y1, x2, y2] = thing.bbox;
    g.strokeStyle = colour;
    g.lineWidth = line;
    g.setLineDash([line * 5, line * 2]);
    g.strokeRect(x1, y1, x2 - x1, y2 - y1);
    g.setLineDash([]);
    const sure = typeof thing.confidence === "number" ? `  ${percent(thing.confidence)}` : "";
    const text = (thing.name || thing.kind) + sure;
    const tag = g.measureText(text).width + size * 0.6;
    const top = y2 - size * 1.5 >= y1 ? y2 - size * 1.5 : y2;
    g.fillStyle = colour;
    g.fillRect(x1 - line / 2, top, tag, size * 1.5);
    g.fillStyle = "#0b0f13";
    g.fillText(text, x1 + size * 0.3, top + size * 0.25);
  }
}

// One line of a list of what is in a photo.
function thingItem(thing) {
  const parts = [el("strong", {}, thingName(thing))];
  if (typeof thing.confidence === "number") parts.push(el("span", { class: "detail" }, `${percent(thing.confidence)} sure`));
  if (thing.category_name) parts.push(el("span", { class: "detail" }, thing.category_name));
  return el("li", { class: "thing" }, ...parts);
}

function drawBoxes(g, width, height, faces, label) {
  const style = getComputedStyle(document.documentElement);
  const line = Math.max(2, Math.round(Math.max(width, height) / 400));
  const size = Math.max(13, Math.round(Math.max(width, height) / 55));
  g.font = `600 ${size}px -apple-system, "Segoe UI", system-ui, sans-serif`;
  g.textBaseline = "top";
  for (const face of faces) {
    if (!Array.isArray(face.bbox) || face.bbox.length !== 4) continue;
    const [x1, y1, x2, y2] = face.bbox;
    const kind = faceKind(face);
    const colour = style.getPropertyValue("--box-" + kind).trim();
    g.strokeStyle = colour;
    g.lineWidth = line;
    g.setLineDash(kind === "unclear" ? [line * 3, line * 2] : []);
    g.strokeRect(x1, y1, x2 - x1, y2 - y1);
    const text = label(face) + (face.matched && face.similarity != null ? `  ${percent(face.similarity)}` : "");
    const tag = g.measureText(text).width + size * 0.6;
    const top = y1 - size * 1.5 >= 0 ? y1 - size * 1.5 : y2;
    g.setLineDash([]);
    g.fillStyle = colour;
    g.fillRect(x1 - line / 2, top, tag, size * 1.5);
    g.fillStyle = "#0b0f13";
    g.fillText(text, x1 + size * 0.3, top + size * 0.25);
  }
}

function describePhoto(result) {
  switch (result.match_status) {
    case "matched": {
      const names = (result.faces || []).filter((f) => f.matched).map((f) => f.display_name);
      return ["Identified: " + names.join(", "), "success"];
    }
    case "unknown": return ["No known person in this photo.", ""];
    case "no_face": return [(result.things || []).length ? "No face in this photo." : "No face or known thing was found in this photo.", ""];
    case "failed": return ["The photo could not be processed.", "error"];
    case "timeout":
    case "pending": return ["Still processing…", ""];
    default: return [`Result: ${result.match_status}`, ""];
  }
}

function showPhotoResult(result, bitmap) {
  const faces = (result.faces || []).slice().sort((a, b) => ["known", "unknown", "unclear"].indexOf(faceKind(a)) - ["known", "unknown", "unclear"].indexOf(faceKind(b)));
  const things = result.things || [];
  drawFaces(bitmap, faces, things);
  const [text, kind] = describePhoto(result);
  const seen = things.length ? ` Also seen: ${thingSummary(things)}.` : "";
  const kept = result.saved === false ? " Not saved." : result.saved && !["timeout", "pending"].includes(result.match_status) ? " Saved to Activity." : "";
  say("photo-status", text + seen + kept, kind);
  $("photo-faces").replaceChildren(...faces.map((face) => {
    const parts = [el("strong", {}, faceLabel(face))];
    if (face.matched && face.similarity != null) {
      const needed = typeof result.min_similarity === "number" ? ` (a match needs ${percent(result.min_similarity)})` : "";
      parts.push(el("span", { class: "detail" }, `${percent(face.similarity)} match${needed}`));
    } else if (face.clear === false) {
      parts.push(el("span", { class: "detail" }, "too small, blurred or turned away"));
    }
    if (face.quality != null) parts.push(el("span", { class: "detail" }, `image quality ${percent(face.quality)}`));
    return el("li", { class: faceKind(face) }, ...parts);
  }), ...things.map(thingItem));
  const t = result.timing_ms;
  const timing = $("photo-timing");
  timing.replaceChildren();
  if (t) {
    timing.append("Response time ", el("strong", {}, seconds(t.total)), ` (upload ${seconds(t.upload)}, processing ${seconds(t.recognition)})`);
  }
  $("photo-raw").textContent = JSON.stringify(result, null, 2);
}

async function tryPhoto(source) {
  const card = $("photo-result");
  card.hidden = false;
  say("photo-status", "Preparing the photo…");
  $("photo-faces").replaceChildren();
  $("photo-timing").textContent = "";
  $("photo-raw").textContent = "";
  let photo;
  try {
    photo = await toJpeg(source);
  } catch (error) {
    return say("photo-status", "This picture cannot be opened. Try a JPEG or PNG.", "error");
  }
  drawFaces(photo.bitmap, []);
  say("photo-status", "Processing…");
  card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  const form = new FormData();
  form.append("frame", photo.blob, "photo.jpg");
  form.append("save", String($("photo-save").checked));
  let result;
  try {
    result = await api("/dashboard/api/photo", { method: "POST", body: form });
  } catch (error) {
    return say("photo-status", explain(error), "error");
  }
  showPhotoResult(result, photo.bitmap);
  // The recognition took longer than the server waited: keep asking for a while.
  for (let i = 0; i < 60 && (result.match_status === "timeout" || result.match_status === "pending"); i++) {
    await sleep(2000);
    try {
      const later = await api(`/dashboard/api/photo/${encodeURIComponent(result.request_id)}`);
      result = { ...result, ...later, timing_ms: null };
    } catch (error) {
      return say("photo-status", explain(error), "error");
    }
    showPhotoResult(result, photo.bitmap);
  }
  if (result.match_status === "pending") {
    say("photo-status", "No result after 2 minutes. Check the system status at the top.", "error");
  }
}

$("photo-file").addEventListener("change", (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (file) tryPhoto(file);
});

// ---- This computer's camera ----

let cameraStream = null;

function closeCamera() {
  if (cameraStream) cameraStream.getTracks().forEach((track) => track.stop());
  cameraStream = null;
  $("camera").hidden = true;
}

$("camera-start").addEventListener("click", async () => {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    return say("photo-status", "The browser offers no camera here. It only does on https:// or on this computer (localhost).", "error");
  }
  try {
    cameraStream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 } }, audio: false });
  } catch {
    $("photo-result").hidden = false;
    return say("photo-status", "The camera could not be opened. Allow it in the browser, or choose a photo instead.", "error");
  }
  $("camera-video").srcObject = cameraStream;
  $("camera").hidden = false;
});

$("camera-take").addEventListener("click", () => {
  const video = $("camera-video");
  if (video.videoWidth) tryPhoto(video);
});

$("camera-stop").addEventListener("click", closeCamera);

// ---- Live camera ----

let live = null; // { stream, last, timer, rate } while the camera runs

function liveLabel(face) {
  if (face.matched) return face.display_name || "Known person";
  return face.clear === false ? "Not clear" : "Unknown";
}

function stopLive(message = "") {
  if (!live) return;
  live.stream.getTracks().forEach((track) => track.stop());
  clearTimeout(live.timer);
  live = null;
  $("live-video").srcObject = null;
  $("live-stage").hidden = true;
  $("live-stop").hidden = true;
  $("live-start").hidden = false;
  $("live-faces").replaceChildren();
  $("live-recording").hidden = true;
  $("live-timing").textContent = "";
  say("live-status", "");
  say("live-message", message);
}

async function startLive(deviceId) {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    return say("live-status", "The browser offers no camera here. It only does on https:// or on this computer (localhost).", "error");
  }
  stopLive();
  let stream;
  try {
    const video = deviceId ? { deviceId: { exact: deviceId } } : { width: { ideal: 1280 }, height: { ideal: 720 } };
    stream = await navigator.mediaDevices.getUserMedia({ video, audio: false });
  } catch {
    return say("live-status", "The camera could not be opened. Allow it in the browser, and close other programs that use it.", "error");
  }
  const session = { stream, last: null, timer: 0, rate: 0, id: crypto.randomUUID() };
  live = session;
  $("live-video").srcObject = stream;
  $("live-stage").hidden = false;
  $("live-start").hidden = true;
  $("live-stop").hidden = false;
  say("live-message", "");
  say("live-status", "Starting…");
  showRecording();
  listCameras(stream);
  liveLoop(session);
}

async function listCameras(stream) {
  const picker = $("live-camera");
  const cameras = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput");
  const current = stream.getVideoTracks()[0]?.getSettings().deviceId;
  picker.replaceChildren(...cameras.map((camera, i) => {
    const option = el("option", { value: camera.deviceId }, camera.label || `Camera ${i + 1}`);
    option.selected = camera.deviceId === current;
    return option;
  }));
  picker.hidden = cameras.length < 2;
}

// One canvas for every live picture, and no second decoding: this runs several times a second.
const liveCanvas = el("canvas");

async function grabFrame(video) {
  const scale = Math.min(1, LIVE_SIDE / Math.max(video.videoWidth, video.videoHeight));
  liveCanvas.width = Math.round(video.videoWidth * scale);
  liveCanvas.height = Math.round(video.videoHeight * scale);
  liveCanvas.getContext("2d").drawImage(video, 0, 0, liveCanvas.width, liveCanvas.height);
  const [blob, bitmap] = await Promise.all([
    new Promise((resolve) => liveCanvas.toBlob(resolve, "image/jpeg", 0.85)),
    createImageBitmap(liveCanvas),
  ]);
  if (!blob) throw new Error("no picture");
  return { blob, bitmap };
}

async function liveLoop(session) {
  const video = $("live-video");
  while (live === session) {
    if (document.hidden || !video.videoWidth) {
      await sleep(250);
      continue;
    }
    const began = performance.now();
    let frame;
    try {
      frame = await grabFrame(video);
    } catch {
      await sleep(250);
      continue;
    }
    const form = new FormData();
    form.append("frame", frame.blob, "live.jpg");
    form.append("viewer", session.id);
    let result;
    try {
      result = await api("/dashboard/api/live", { method: "POST", body: form });
    } catch (error) {
      if (live !== session) return;
      if (error.status === 401) return stopLive();
      // The cameras come first: while their photos wait, the live view does.
      const cameras = error.status === 503 && /cameras/.test(error.message);
      const busy = error.status === 503 && /busy/.test(error.message);
      const wait = (Number(error.retryAfter) || (busy || cameras ? 1 : 3)) * 1000;
      say("live-status", cameras ? "Paused while the cameras catch up; it goes on by itself…"
        : busy ? "The server is busy; retrying…" : explain(error), busy || cameras ? "" : "error");
      await sleep(wait);
      continue;
    }
    if (live !== session) return;
    const took = performance.now() - began;
    session.rate = session.rate ? session.rate * 0.8 + (1000 / took) * 0.2 : 1000 / took;
    session.last = { ...frame, faces: result.faces || [], things: result.things || [] };
    showLive(session, result, took);
    recordLive(session, frame.blob, session.last.faces, session.last.things);
    // Each open live view gets its share of the server's live pictures; the answer says when.
    await sleep(Math.max(0, LIVE_MIN_GAP_MS - (performance.now() - began), Number(result.next_in_ms) || 0));
  }
}

// Sent like a camera's photo, without waiting: the live boxes do not slow down while it is stored.
function recordLive(session, blob, faces, things) {
  if (!$("live-record").checked || session.sending || (!faces.length && !things.length)) return;
  const now = performance.now();
  if (now < (session.nextRecord || 0)) return;
  session.nextRecord = now + RECORD_EVERY_MS;
  session.sending = true;
  const form = new FormData();
  form.append("frame", blob, "live.jpg");
  api("/dashboard/api/live/record", { method: "POST", body: form })
    .then(() => {
      if (live !== session) return;
      session.recorded = (session.recorded || 0) + 1;
      if (session.recordFailed) say("live-message", "");
      session.recordFailed = false;
      showRecording();
    })
    .catch((error) => {
      if (live !== session) return;
      if (error.status === 401) return stopLive();
      session.recordFailed = true;
      if (error.status === 429) session.nextRecord = performance.now() + (Number(error.retryAfter) || 5) * 1000;
      say("live-message", "A picture could not be recorded: " + explain(error), "error");
    })
    .finally(() => { session.sending = false; });
}

function showRecording() {
  const tag = $("live-recording");
  tag.hidden = !(live && $("live-record").checked);
  if (tag.hidden) return;
  const count = live.recorded || 0;
  tag.textContent = count ? `Recording · ${count} picture${count === 1 ? "" : "s"} sent` : "Recording · waiting for a face, an animal or a thing";
}

$("live-record").addEventListener("change", showRecording);

function showLive(session, result, took) {
  const { bitmap, faces, things } = session.last;
  const canvas = $("live-boxes");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const g = canvas.getContext("2d");
  g.clearRect(0, 0, canvas.width, canvas.height);
  drawThings(g, bitmap.width, bitmap.height, things);
  drawBoxes(g, bitmap.width, bitmap.height, faces, liveLabel);
  clearTimeout(session.timer);
  session.timer = setTimeout(() => g.clearRect(0, 0, canvas.width, canvas.height), LIVE_STALE_MS);

  const known = faces.filter((f) => f.matched).map((f) => f.display_name);
  const strangers = faces.filter((f) => !f.matched && f.clear !== false).length;
  const parts = [];
  if (known.length) parts.push("Identified: " + known.join(", "));
  if (strangers) parts.push(`${strangers} unknown`);
  const people = parts.length ? parts.join(" · ") : faces.length ? "Faces not clear enough" : "No face in view";
  say("live-status", things.length ? `${people} · Seen: ${thingSummary(things)}` : parts.length ? people : `${people}.`,
    known.length ? "success" : "");

  const t = result.timing_ms || {};
  $("live-timing").replaceChildren("Response time ", el("strong", {}, seconds(Math.round(took))),
    ` · ${session.rate.toFixed(1)} updates per second`);

  $("live-faces").replaceChildren(...faces.map((face) => {
    const parts = [el("strong", {}, liveLabel(face))];
    if (face.matched && face.similarity != null) parts.push(el("span", { class: "detail" }, `${percent(face.similarity)} match`));
    else if (face.clear === false) parts.push(el("span", { class: "detail" }, "move closer or into better light"));
    if (face.clear !== false) {
      parts.push(el("button", { class: "quiet", onclick: () => askToRegister(face) }, face.matched ? "Add this photo" : "Add person"));
    }
    return el("li", { class: faceKind(face) }, ...parts);
  }), ...things.map(thingItem));
}

$("live-boxes").addEventListener("click", (event) => {
  if (!live || !live.last) return;
  const canvas = event.currentTarget;
  const x = (event.offsetX / canvas.clientWidth) * canvas.width;
  const y = (event.offsetY / canvas.clientHeight) * canvas.height;
  const face = live.last.faces.find((f) => Array.isArray(f.bbox) && x >= f.bbox[0] && x <= f.bbox[2] && y >= f.bbox[1] && y <= f.bbox[3]);
  if (face && can("operator")) askToRegister(face);
});

$("live-start").addEventListener("click", () => startLive());
$("live-stop").addEventListener("click", () => stopLive("Camera stopped."));
$("live-camera").addEventListener("change", (event) => startLive(event.target.value));

// The picture and face that were clicked, kept while the camera goes on.
let chosen = null;

// ``picture`` is { bitmap, blob } for the live camera, or { bitmap, eventId } for a photo in the history.
async function askToRegister(face, picture = live && live.last) {
  if (!picture) return;
  chosen = { ...picture, face };
  const [x1, y1, x2, y2] = face.bbox;
  const margin = Math.max(x2 - x1, y2 - y1) * 0.3;
  const side = Math.max(x2 - x1, y2 - y1) + 2 * margin;
  const crop = $("live-face").getContext("2d");
  crop.fillStyle = "#000";
  crop.fillRect(0, 0, 160, 160);
  crop.drawImage(chosen.bitmap, (x1 + x2) / 2 - side / 2, (y1 + y2) / 2 - side / 2, side, side, 0, 0, 160, 160);

  $("live-dialog-title").textContent = face.matched ? `Add this photo to ${face.display_name}` : "Add this person";
  $("live-name").value = "";
  $("live-separate").checked = false;
  say("live-dialog-message", "");
  const picker = $("live-person");
  picker.replaceChildren(el("option", { value: "" }, "Loading…"));
  $("live-person-search").value = "";
  document.querySelector(`input[name=live-who][value=${face.matched ? "known" : "new"}]`).checked = true;
  $("live-dialog").showModal();
  (face.matched ? picker : $("live-name")).focus();
  try {
    picker.replaceChildren();
    const found = await fillLivePerson(face.matched ? { identity_id: face.identity_id, display_name: face.display_name } : null);
    if (found && !found.length && !face.matched) picker.replaceChildren(el("option", { value: "" }, "No people added yet"));
  } catch (error) {
    say("live-dialog-message", explain(error), "error");
  }
}

const fillLivePerson = personPicker($("live-person"), $("live-person-search"));
$("live-person-search").addEventListener("input", () => { document.querySelector("input[name=live-who][value=known]").checked = true; });
$("live-name").addEventListener("input", () => { document.querySelector("input[name=live-who][value=new]").checked = true; });
$("live-person").addEventListener("change", () => { document.querySelector("input[name=live-who][value=known]").checked = true; });
$("live-cancel").addEventListener("click", () => $("live-dialog").close());

$("live-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!chosen) return;
  const isNew = document.querySelector("input[name=live-who]:checked").value === "new";
  const name = $("live-name").value.trim();
  const person = $("live-person").value;
  const picked = $("live-person").selectedOptions[0];
  if (isNew && !name) return say("live-dialog-message", "Enter their name.", "error");
  if (!isNew && !person) return say("live-dialog-message", "Choose who this is.", "error");
  const form = new FormData();
  if (chosen.blob) form.append("frame", chosen.blob, "live.jpg");
  form.append("box", chosen.face.bbox.join(","));
  if (isNew) {
    form.append("display_name", name);
    form.append("separate_person", String($("live-separate").checked));
  } else {
    form.append("identity_id", person);
  }
  const button = $("live-save");
  button.disabled = true;
  say("live-dialog-message", "Saving…");
  try {
    const path = chosen.eventId ? `/dashboard/api/events/${chosen.eventId}/register` : "/dashboard/api/live/register";
    const result = await api(path, { method: "POST", body: form });
    const who = isNew ? name : picked.textContent;
    $("live-dialog").close();
    const done = isNew && result.created ? `${who} was added` : `A photo was added to ${who}`;
    if (chosen.eventId) {
      const visitNamed = Boolean(result.visit && result.visit.named);
      say("event-message", `${done}. They will be identified from now on` +
        (visitNamed ? `, and this visit now shows ${who}.` : "."), "success");
      if (visitNamed) {
        listsChanged = true;  // it may leave Unknown visitors
        refreshShownEvent(chosen.eventId);
      }
      showOtherVisits(result.identity_id, who, result.others || [], result.match_min_similarity);
      showEventFaces(chosen.eventId, chosen.bitmap, { keepMessage: true });
    } else {
      say("live-message", `${done}. They will be identified from now on.`, "success");
    }
  } catch (error) {
    say("live-dialog-message", explain(error), "error");
  } finally {
    button.disabled = false;
  }
});

// ---- Videos ----

function personLine(entry, possible) {
  const name = entry.display_name || "Known person";
  const parts = [el("strong", {}, possible ? `Possibly ${name}` : name)];
  if (entry.hits != null) parts.push(el("span", { class: "detail" }, `seen in ${entry.hits} photo${entry.hits === 1 ? "" : "s"}`));
  const score = entry.max_similarity ?? entry.similarity;
  if (typeof score === "number") parts.push(el("span", { class: "detail" }, `best match ${percent(score)}`));
  return el("li", { class: possible ? "unknown" : "known" }, ...parts);
}

// A time into a clip: 0:03.5, 1:12.0.
function clock(ms) {
  const tenths = Math.round(Math.max(0, ms) / 100);
  const minutes = Math.floor(tenths / 600);
  return `${minutes}:${((tenths - minutes * 600) / 10).toFixed(1).padStart(4, "0")}`;
}

// 6: a face of a list is fetched when it comes near the screen, not all at once: a search can list hundreds.
const faceLoader = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    faceLoader.unobserve(entry.target);
    entry.target.loadFace?.();
  }
}, { rootMargin: "300px" }) : null;

// Puts the face at ``path`` in place of ``holder`` once it is near the screen, if ``current()`` still says so.
function loadFace(holder, path, alt, current, urls) {
  holder.loadFace = () => apiBlob(path).then((blob) => {
    if (!current()) return;
    const url = URL.createObjectURL(blob);
    urls().push(url);
    holder.replaceWith(el("img", { src: url, alt }));
  }, (error) => { holder.textContent = error.status === 404 ? "Photo deleted" : "Not shown"; });
  if (faceLoader) faceLoader.observe(holder); else holder.loadFace();
}

function stretchText(segment) {
  return segment.end_ms > segment.start_ms ? `${clock(segment.start_ms)}–${clock(segment.end_ms)}` : clock(segment.start_ms);
}

// The faces of the video's result, cut out of its frames; dropped with the result.
let videoUrls = [];
let videoShown = null;

function forgetVideoPictures() {
  for (const url of videoUrls) URL.revokeObjectURL(url);
  videoUrls = [];
}

// The people of a video, from their tracks: each known person once (they may have left and come back),
// each unknown person on their own, numbered in the order they appeared.
function videoPeople(visit) {
  const tracks = visit.appearances || [];
  const people = [];
  for (const entry of visit.identities || []) {
    const own = tracks.filter((t) => t.confirmed && t.identity_id === entry.identity_id);
    if (own.length) people.push({ kind: "known", name: entry.display_name || "Known person", entry, tracks: own });
  }
  const strangers = tracks.filter((t) => !t.confirmed).sort((a, b) => a.first_ms - b.first_ms);
  strangers.forEach((track, i) => people.push({
    kind: "unknown",
    name: strangers.length === 1 ? "Unknown person" : `Unknown person ${i + 1}`,
    possibly: track.identity_id ? track.display_name || "a known person" : null,
    tracks: [track],
  }));
  for (const person of people) {
    person.sightings = person.tracks.flatMap((t) => t.sightings.map((s) => ({ ...s, track_id: t.track_id })))
      .sort((a, b) => a.offset_ms - b.offset_ms);
    person.segments = person.tracks.flatMap((t) => t.segments.map((g) => ({ ...g, track_id: t.track_id })))
      .sort((a, b) => a.start_ms - b.start_ms);
  }
  return people;
}

// The things and animals of a video, a line each, as the people: a kind is one "track".
function thingPeople(visit) {
  return (visit.thing_times || []).map((times) => {
    const track_id = `thing:${times.kind}`;
    return {
      kind: "thing", thing: times.kind, name: thingTag(times), tracks: [],
      sightings: (times.sightings || []).map((s) => ({ ...s, track_id, clear: true })),
      segments: (times.segments || []).map((g) => ({ ...g, track_id })),
    };
  });
}

// The sighting to show for a stretch: the best match, else a clear face, else its middle; for a thing, the surest.
function bestSighting(person, segment) {
  const within = person.sightings.filter((s) => s.track_id === segment.track_id &&
    s.frame >= segment.first_frame && s.frame <= segment.last_frame);
  if (person.kind === "thing") return within.reduce((a, b) => ((b.confidence || 0) > (a?.confidence || 0) ? b : a), null);
  const scored = within.filter((s) => typeof s.similarity === "number");
  if (scored.length) return scored.reduce((a, b) => (b.similarity > a.similarity ? b : a));
  const clear = within.filter((s) => s.clear);
  const pool = clear.length ? clear : within;
  return pool[Math.floor(pool.length / 2)];
}

const MAX_SNAPSHOTS = 8;

function seenLine(visit, clip, person, people) {
  const length = Math.max(clip.duration_seconds * 1000, ...person.sightings.map((s) => s.offset_ms), 1);
  const show = (sighting, button) => showMoment(visit, people, person, sighting, button);

  const head = el("div", { class: "seen-head" }, el("strong", {}, person.name));
  if (person.entry?.max_similarity != null) head.append(el("span", { class: "detail" }, `best match ${percent(person.entry.max_similarity)}`));
  if (person.possibly) head.append(el("span", { class: "detail" }, `possibly ${person.possibly}`));
  head.append(el("span", { class: "detail" }, `in ${person.sightings.length} frame${person.sightings.length === 1 ? "" : "s"}, ` +
    `first at ${clock(person.sightings[0].offset_ms)}, last at ${clock(person.sightings.at(-1).offset_ms)}`));

  const timeline = el("div", { class: "timeline", role: "group", "aria-label": `When ${person.name} is on screen` });
  const moments = el("div", { class: "moments" });
  const snaps = el("div", { class: "snaps" });
  // Each frame stands for the time until the next one was taken.
  const step = (clip.sampled_every_seconds || 0.5) * 1000;
  person.segments.forEach((segment, i) => {
    const best = bestSighting(person, segment);
    if (!best) return;
    const left = (segment.start_ms / length) * 100;
    const width = Math.min(100 - left, ((segment.end_ms - segment.start_ms + step) / length) * 100);
    const words = `${person.name} at ${stretchText(segment)}`;
    const bar = el("button", { title: words, "aria-label": words, onclick: (event) => show(best, event.currentTarget) });
    // Through the style object: the page's security policy refuses style attributes.
    bar.style.left = `${left}%`;
    bar.style.width = `${width}%`;
    timeline.append(bar);
    moments.append(el("button", { class: "quiet", "aria-label": `Show ${words}`, onclick: (event) => show(best, event.currentTarget) },
      stretchText(segment)));
    if (i < MAX_SNAPSHOTS) snaps.append(snapshot(visit, person, best, show));
  });
  const times = person.segments.length;
  const parts = [head, timeline, el("div", { class: "detail" }, `On screen ${times} time${times === 1 ? "" : "s"}:`), moments, snaps];
  if (times > MAX_SNAPSHOTS) {
    parts.push(el("span", { class: "detail" }, `${person.kind === "thing" ? "Pictures" : "Faces"} of the first ${MAX_SNAPSHOTS} times are shown; click any time above for the others.`));
  }
  return el("li", { class: `${person.kind} seen`, "data-tracks": person.tracks.map((t) => t.track_id).join(" ") }, ...parts);
}

function snapshot(visit, person, sighting, show) {
  const holder = el("span", { class: "missing" }, "…");
  const button = el("button", { title: `${person.name} at ${clock(sighting.offset_ms)}`, onclick: () => show(sighting, button) },
    holder, el("span", { class: "when" }, clock(sighting.offset_ms)));
  const shownFor = videoShown;
  const cut = person.kind === "thing" ? `thing=${encodeURIComponent(person.thing)}` : `track=${encodeURIComponent(sighting.track_id)}`;
  loadFace(holder, `/dashboard/api/events/${visit.event_id}/frames/${sighting.frame}/photo?${cut}`,
    `${person.name} at ${clock(sighting.offset_ms)}`, () => videoShown === shownFor, () => videoUrls);
  return button;
}

// One moment of the video: the frame with a box on everybody in it, and the video moved there.
let momentClicks = 0;  // the frame of the latest click is the one shown, whichever arrives first

async function showMoment(visit, people, person, sighting, button) {
  const click = ++momentClicks;
  for (const chosen of document.querySelectorAll("#video-people .chosen, #video-found .chosen")) chosen.classList.remove("chosen");
  button?.classList.add("chosen");
  const preview = $("video-preview");
  if (!preview.hidden && Number.isFinite(preview.duration)) {
    preview.pause();
    preview.currentTime = Math.min(preview.duration, sighting.offset_ms / 1000);
  }
  const figure = $("video-moment");
  const caption = $("video-moment-caption");
  figure.hidden = false;
  const match = person.kind === "thing" ? (typeof sighting.confidence === "number" ? `, ${percent(sighting.confidence)} sure` : "")
    : typeof sighting.similarity === "number" ? `, ${percent(sighting.similarity)} match` : "";
  const words = `${clock(sighting.offset_ms)} into the video · frame ${sighting.frame + 1} of ${visit.frame_count} · ${person.name}${match}`;
  caption.textContent = "Loading the frame…";
  const shownFor = videoShown;
  let bitmap;
  try {
    bitmap = await createImageBitmap(await apiBlob(`/dashboard/api/events/${visit.event_id}/frames/${sighting.frame}/photo`));
  } catch (error) {
    if (click === momentClicks) caption.textContent = `${words}. ${error instanceof ApiError ? explain(error) : "This frame cannot be shown."}`;
    return;
  }
  if (videoShown !== shownFor || click !== momentClicks) return;
  const things = people.filter((someone) => someone.kind === "thing").flatMap((someone) => someone.sightings
    .filter((s) => s.frame === sighting.frame).map((s) => ({ bbox: s.bbox, name: thingName(someone), confidence: s.confidence })));
  const faces = people.filter((someone) => someone.kind !== "thing").flatMap((someone) => someone.sightings.filter((s) => s.frame === sighting.frame).map((s) => ({
    bbox: s.bbox, matched: someone.kind === "known", clear: s.clear,
    display_name: someone.name, similarity: someone.kind === "known" ? s.similarity : null, label: someone.name,
  })));
  const canvas = $("video-moment-canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const g = canvas.getContext("2d");
  g.drawImage(bitmap, 0, 0);
  drawThings(g, bitmap.width, bitmap.height, things);
  drawBoxes(g, bitmap.width, bitmap.height, faces, (face) => face.label);
  caption.textContent = words;
  figure.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

// The video last checked, for comparing it with the reference photos again.
let lastVideo = null;

function showVideoResult(visit, clip, started) {
  const people = videoPeople(visit);
  lastVideo = { visit, clip, people };
  $("video-found-box").hidden = true;
  updateRefButtons();
  const everyone = [...people, ...thingPeople(visit)];
  const lines = everyone.map((person) => seenLine(visit, clip, person, everyone));
  if (!people.length) {
    // A visit saved before the times were kept: only who, and how often.
    lines.push(...(visit.identities || []).map((entry) => personLine(entry, false)));
  }
  const shownTracks = new Set(people.flatMap((p) => p.tracks.map((t) => t.identity_id)));
  lines.push(...(visit.possible_identities || []).filter((e) => !shownTracks.has(e.identity_id)).map((e) => personLine(e, true)));
  const strangers = visit.unknown_track_count || 0;
  if (strangers && !people.some((p) => p.kind === "unknown")) {
    lines.push(el("li", { class: "unknown" }, el("strong", {}, `${strangers} unknown ${strangers === 1 ? "person" : "people"}`),
      el("span", { class: "detail" }, `at most ${visit.max_unknowns_in_one_frame || strangers} in one photo`)));
  }
  if (visit.unclear_face_sightings) {
    lines.push(el("li", { class: "unclear" }, el("strong", {}, `${visit.unclear_face_sightings} unclear face${visit.unclear_face_sightings === 1 ? "" : "s"}`),
      el("span", { class: "detail" }, "too small, blurred or turned away")));
  }
  $("video-people").replaceChildren(...lines);
  const hint = $("video-hint");
  hint.hidden = !everyone.length;
  hint.textContent = `The bars show when each person, animal or thing is on screen. Click a bar, a time or a picture to see that frame and move the video there. ` +
    `One frame was checked every ${clip.sampled_every_seconds} s, so times are to within ${clip.sampled_every_seconds} s.`;
  const found = (visit.identities || []).length;
  say("video-status", visit.summary ? "Seen: " + visit.summary.replace(/\bunknowns\b/g, "unknown people") : (found ? "Done." : "No known person in this video."), found ? "success" : "");
  const timing = $("video-timing");
  timing.replaceChildren("Response time ", el("strong", {}, seconds(Math.round(performance.now() - started))),
    ` (upload ${seconds(clip.timing_ms.upload)}, ${clip.frame_count} frames from ${clip.duration_seconds} s of video)`);
}

// ---- People to look for in a video ----

const MAX_REF_PHOTOS = 20;
const refPeople = [];

function refPhotoCount() {
  return refPeople.reduce((sum, person) => sum + person.photos.length, 0);
}

function refLabel(person) {
  return person.name.value.trim() || `Person ${refPeople.indexOf(person) + 1}`;
}

function updateRefButtons() {
  const compare = $("video-ref-compare");
  compare.hidden = !lastVideo || !refPhotoCount();
  for (const person of refPeople) person.name.placeholder = `Person ${refPeople.indexOf(person) + 1}`;
}

function addRefPerson() {
  const person = { photos: [] };
  person.name = el("input", { type: "text", maxlength: "100", "aria-label": "Name of the person to look for", autocomplete: "off" });
  person.strip = el("div", { class: "ref-photos" });
  const input = el("input", { type: "file", accept: "image/jpeg,image/png", multiple: "", hidden: "" });
  input.addEventListener("change", async () => {
    const files = [...input.files];
    input.value = "";
    await addRefPhotos(person, files);
  });
  const remove = el("button", { type: "button", class: "quiet remove" }, "Remove");
  person.row = el("div", { class: "ref-person" }, person.name,
    el("label", { class: "button" }, "Add photos", input), person.strip, remove);
  remove.addEventListener("click", () => {
    for (const photo of person.photos) URL.revokeObjectURL(photo.url);
    refPeople.splice(refPeople.indexOf(person), 1);
    person.row.remove();
    if (!refPeople.length) addRefPerson();
    updateRefButtons();
  });
  refPeople.push(person);
  $("video-refs").append(person.row);
  updateRefButtons();
  return person;
}

async function addRefPhotos(person, files) {
  for (const file of files) {
    if (refPhotoCount() >= MAX_REF_PHOTOS) {
      say("video-ref-message", `At most ${MAX_REF_PHOTOS} photos in all.`, "error");
      break;
    }
    let prepared;
    try {
      prepared = await toJpeg(file);
    } catch {
      say("video-ref-message", `${file.name} cannot be opened as a photo.`, "error");
      continue;
    }
    const photo = { blob: prepared.blob, name: file.name || "photo.jpg", url: URL.createObjectURL(prepared.blob) };
    const remove = el("button", { type: "button", title: "Take this photo out", "aria-label": `Take ${photo.name} out` }, "×");
    const figure = el("figure", {}, el("img", { src: photo.url, alt: photo.name }), remove);
    remove.addEventListener("click", () => {
      person.photos.splice(person.photos.indexOf(photo), 1);
      URL.revokeObjectURL(photo.url);
      figure.remove();
      updateRefButtons();
    });
    person.photos.push(photo);
    person.strip.append(figure);
  }
  updateRefButtons();
}

$("video-ref-add").addEventListener("click", () => addRefPerson().name.focus());
$("video-ref-compare").addEventListener("click", () => compareWithRefs());
addRefPerson();

let comparisons = 0;  // only the answer to the latest comparison is shown

async function compareWithRefs() {
  const video = lastVideo;
  if (!video || !video.visit.event_id) return;
  const mine = ++comparisons;
  const form = new FormData();
  for (const person of refPeople) {
    for (const photo of person.photos) {
      form.append("photos", photo.blob, photo.name);
      form.append("labels", refLabel(person));
    }
  }
  say("video-ref-message", "Comparing your photos with the people in the video…");
  let answer;
  try {
    answer = await api(`/dashboard/api/events/${video.visit.event_id}/compare`, { method: "POST", body: form });
  } catch (error) {
    if (mine === comparisons && lastVideo === video) say("video-ref-message", explain(error), "error");
    return;
  }
  if (lastVideo !== video || mine !== comparisons) return;  // another video, or newer photos, meanwhile
  showRefMatches(video, answer);
  const found = answer.people.filter((p) => p.matches.some((m) => m.likely)).length;
  say("video-ref-message", `Done: ${found} of ${answer.people.length} ${answer.people.length === 1 ? "person" : "people"} found in the video.`,
    found ? "success" : "");
}

// Who in the video each person to look for is: marked on their rows, and listed above them.
function showRefMatches(video, answer) {
  const rows = [...document.querySelectorAll("#video-people li.seen")];
  for (const chip of document.querySelectorAll("#video-people .chip.ref")) chip.remove();
  const rowOf = (trackId) => rows.find((row) => row.dataset.tracks.split(" ").includes(trackId));
  const personOf = (trackId) => video.people.find((p) => p.tracks.some((t) => t.track_id === trackId));
  const lines = answer.people.map((wanted) => {
    const unused = wanted.photos.filter((photo) => !photo.used);
    const notes = wanted.photos.filter((photo) => photo.used && photo.problem);
    const likely = wanted.matches.filter((m) => m.likely);
    const shown = likely.length ? likely : wanted.matches.slice(0, 1);
    const parts = [el("div", { class: "seen-head" }, el("strong", {}, wanted.label),
      el("span", { class: "detail" }, `${wanted.photos.length - unused.length} of ${wanted.photos.length} photo${wanted.photos.length === 1 ? "" : "s"} used`))];
    if (!shown.length) parts.push(el("span", { class: "detail" }, "Not found in this video."));
    for (const found of shown) {
      const person = personOf(found.track_id);
      const row = rowOf(found.track_id);
      if (!person) continue;
      const words = found.likely ? `Matches your photos of ${wanted.label}` : `Possibly ${wanted.label}`;
      row?.querySelector(".seen-head")?.append(el("span", { class: `chip ref ${found.likely ? "" : "possible"}` },
        `${words} · ${percent(found.similarity)}`));
      const moments = el("div", { class: "moments" });
      for (const segment of person.segments) {
        const best = bestSighting(person, segment);
        if (!best) continue;
        const time = el("button", { class: "quiet", "aria-label": `Show ${wanted.label} at ${stretchText(segment)}` }, stretchText(segment));
        time.addEventListener("click", () => showMoment(video.visit, video.people, person, best, time));
        moments.append(time);
      }
      parts.push(el("span", { class: "detail" },
        `${found.likely ? "Found" : "Possibly"}: ${person.name}, ${percent(found.similarity)} match · on screen ${person.segments.length} time${person.segments.length === 1 ? "" : "s"}:`),
        moments);
    }
    for (const photo of unused) parts.push(el("span", { class: "detail" }, `${photo.file}: ${photo.problem}.`));
    for (const photo of notes) parts.push(el("span", { class: "detail" }, `${photo.file}: ${photo.problem}.`));
    return el("li", { class: likely.length ? "known" : (shown.length ? "unclear" : "") }, ...parts);
  });
  $("video-found").replaceChildren(...lines);
  $("video-found-box").hidden = false;
}

async function tryVideo(file) {
  const mine = videoShown = {};
  lastVideo = null;
  updateRefButtons();
  forgetVideoPictures();
  $("video-result").hidden = false;
  $("video-people").replaceChildren();
  $("video-moment").hidden = true;
  $("video-hint").hidden = true;
  $("video-timing").textContent = "";
  $("video-raw").textContent = "";
  const preview = $("video-preview");
  if (preview.src) URL.revokeObjectURL(preview.src);
  preview.hidden = false;
  preview.onerror = () => { preview.hidden = true; };
  preview.src = URL.createObjectURL(file);
  const progress = $("video-progress");
  progress.hidden = true;
  say("video-status", "Sending the video…");
  const started = performance.now();
  const form = new FormData();
  form.append("video", file, file.name || "clip.mp4");
  let clip;
  try {
    clip = await api("/dashboard/api/video", { method: "POST", body: form });
  } catch (error) {
    if (videoShown === mine) say("video-status", explain(error), "error");
    return;
  }
  if (videoShown !== mine) return;  // another video was chosen while this one was sent
  progress.hidden = false;
  progress.max = clip.frame_count;
  progress.value = 0;
  say("video-status", `Processing ${clip.frame_count} frames, one every ${clip.sampled_every_seconds} s…` + (clip.warning ? ` Note: ${clip.warning}.` : ""));
  const deadline = performance.now() + 10 * 60 * 1000;
  while (performance.now() < deadline) {
    await sleep(1000);
    let visit;
    try {
      visit = await api(`/dashboard/api/video/${encodeURIComponent(clip.visit_id)}?request_id=${encodeURIComponent(clip.request_ids[0])}`);
    } catch (error) {
      if (videoShown === mine) say("video-status", explain(error), "error");
      return;
    }
    if (videoShown !== mine) return;  // another video was chosen meanwhile
    if (visit.status === "finalized") {
      progress.hidden = true;
      $("video-raw").textContent = JSON.stringify({ ...clip, ...visit }, null, 2);
      showVideoResult(visit, clip, started);
      if (refPhotoCount()) compareWithRefs();
      return;
    }
    progress.value = visit.frames_done || 0;
  }
  if (videoShown === mine) say("video-status", "No result after 10 minutes. Check the system status at the top.", "error");
}

$("video-file").addEventListener("change", (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (file) tryVideo(file);
});

// ---- Dropping files ----

function dropZone(zone, accepts, use) {
  zone.addEventListener("dragover", (event) => { event.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (event) => {
    event.preventDefault();
    zone.classList.remove("over");
    const file = [...event.dataTransfer.files].find((f) => f.type.startsWith(accepts));
    if (file) use(file);
  });
}

dropZone($("photo-drop"), "image/", tryPhoto);
dropZone($("video-drop"), "video/", tryVideo);

// ---- People ----

async function uploadPhoto(path, file, fields = {}) {
  const form = new FormData();
  for (const [key, value] of Object.entries(fields)) form.append(key, value);
  form.append("frame", (await toJpeg(file)).blob, "photo.jpg");
  return api(path, { method: "POST", body: form });
}

// ---- People ----

// The People table loads this many at a time; lists to choose a person from show this many, and typing
// a few letters of the name finds the others. With 20,000 people, all of them at once were 6 MB.
const PEOPLE_PAGE = 100;
const PICK_MAX = 50;

async function findPeople(search, { limit = PICK_MAX, offset = 0, onHeaders, group = "", sort = "name" } = {}) {
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (search) query.set("search", search);
  if (group) query.set("group", group);
  if (sort !== "name") query.set("sort", sort);
  return api(`/dashboard/api/people?${query}`, { onHeaders });
}

function later(action, ms = 250) {
  let timer = 0;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => action(...args), ms); };
}

// A list to choose a person from, narrowed by the text typed in `input`. `first` are options that always
// come first (such as "Anybody"). What is chosen stays chosen while the list is narrowed.
function personPicker(select, input, first = []) {
  let asked = 0;
  let wanted = null;  // asked for, and not shown yet: a later fill must not lose it
  async function fill(chosen) {
    if (chosen) wanted = chosen;
    const mine = ++asked;
    const current = select.selectedOptions[0];
    chosen = wanted || (current && current.value ? { identity_id: current.value, display_name: current.textContent } : null);
    const found = await findPeople(input.value.trim());
    if (mine !== asked) return null;
    wanted = null;
    const options = found.map((person) => el("option", { value: person.identity_id }, person.display_name));
    if (chosen && !found.some((person) => person.identity_id === chosen.identity_id)) {
      options.unshift(el("option", { value: chosen.identity_id }, chosen.display_name));
    }
    select.replaceChildren(...first.map(([value, label]) => el("option", { value }, label)), ...options);
    select.value = chosen ? chosen.identity_id : (first.length ? first[0][0] : (options[0]?.value ?? ""));
    return found;
  }
  input.addEventListener("input", later(() => fill().catch(() => {})));
  return fill;
}

let peopleShown = 0;
let peopleAsked = 0;

async function loadPeople({ keepMessage = false, more = false } = {}) {
  const mine = ++peopleAsked;
  const search = $("people-search").value.trim();
  const group = $("people-group").value;
  let list;
  let total = 0;
  try {
    list = await findPeople(search, { limit: PEOPLE_PAGE, offset: more ? peopleShown : 0, group, sort: $("people-sort").value,
      onHeaders: (headers) => { total = Number(headers.get("X-Total-Count")) || 0; } });
  } catch (error) {
    return say("people-message", explain(error), "error");
  }
  if (mine !== peopleAsked) return;  // a newer search answered first
  const rows = list.map(personRow);
  if (more) $("people").append(...rows);
  else $("people").replaceChildren(...rows);
  peopleShown = (more ? peopleShown : 0) + list.length;
  const left = total - peopleShown;
  $("people-more").hidden = left <= 0;
  $("people-more").textContent = `Show ${Math.min(left, PEOPLE_PAGE)} more`;
  const inGroup = group === NO_GROUP ? " in no group" : group ? ` in ${groupName(group)}` : "";
  if (!total) say("people-message", search ? `Nobody${inGroup} has “${search}” in their name.` : inGroup ? `Nobody${inGroup}.` : "No people added yet.");
  else if (!keepMessage) say("people-message", "");
  $("people-count").textContent = !total ? "" : peopleShown < total
    ? `${peopleShown.toLocaleString()} of ${total.toLocaleString()}` : total.toLocaleString();
  if (!more) showConsentMissing();
}

async function showConsentMissing() {
  const note = $("consent-missing");
  if (!can("operator")) return void (note.hidden = true);
  let missing = 0;
  try {
    missing = (await api("/dashboard/api/people/consent-missing")).missing;
  } catch {
    return;
  }
  note.hidden = !missing;
  note.textContent = missing === 1
    ? "1 person has no consent recorded. Record it from ⋯ in their row."
    : `${missing.toLocaleString()} people have no consent recorded. Record it from ⋯ in their row.`;
}

function personRow(person) {
  const picker = el("input", { type: "file", accept: "image/*", hidden: "" });
  picker.addEventListener("change", async () => {
    const file = picker.files[0];
    picker.value = "";
    if (!file) return;
    say("people-message", `Adding a photo of ${person.display_name}…`);
    try {
      const result = await uploadPhoto(`/identities/${person.identity_id}/enroll`, file);
      say("people-message", `Photo added. ${person.display_name} now has ${result.photo_count ?? "more"} photo${result.photo_count === 1 ? "" : "s"}.`, "success");
      loadPeople({ keepMessage: true });
    } catch (error) {
      say("people-message", explain(error), "error");
    }
  });
  const lastSeen = timeCell(person.last_seen);
  lastSeen.classList.add("when", "opt");
  if (person.first_seen) lastSeen.title = `Last seen ${fullTime.format(new Date(person.last_seen))}\nFirst seen ${fullTime.format(new Date(person.first_seen))}`;
  const added = timeCell(person.registered_at);
  added.classList.add("when", "opt", "added");
  // The less used actions are in a list that opens from ⋯.
  const menu = el("details", { class: "row-menu", "data-needs": "operator" },
    el("summary", { "aria-label": `More for ${person.display_name}`, title: "More" }, "⋯"),
    el("div", { class: "menu" },
      el("button", { type: "button", onclick: () => { menu.open = false; openConsent(person); } }, "Consent"),
      el("button", { type: "button", onclick: () => { menu.open = false; picker.click(); } }, "Add a photo"),
      el("button", { type: "button", class: "destructive", "data-needs": "admin",
        onclick: () => { menu.open = false; askToRemove(person); } }, "Remove…")));
  return el("tr", {},
    el("td", {}, el("span", { class: "who" }, avatar(person), el("strong", {}, person.display_name))),
    el("td", {}, groupPicker(person)),
    el("td", {}, consentChip(person)),
    el("td", { class: "num opt" }, String(person.photos)),
    el("td", { class: "num visits", "data-label": person.visits === 1 ? "visit" : "visits" }, String(person.visits)),
    lastSeen,
    added,
    el("td", { class: "actions" },
      el("button", { class: "quiet small-button", onclick: () => showPersonHistory(person) }, "History"),
      menu, picker));
}

const CONSENT_METHODS = { written: "Signed a form", digital: "Agreed online", verbal: "Said so", other: "Another way" };

function consentChip(person) {
  const consent = person.consent;
  if (!consent || consent.action !== "given") return el("span", { class: "chip warn" }, "Not recorded");
  return el("span", { class: "chip done", title: `${fullTime.format(new Date(consent.recorded_at))}, by ${consent.recorded_by}` },
    CONSENT_METHODS[consent.method] || "Given");
}

// ---- Consent ----

let consentOf = null;

async function openConsent(person) {
  consentOf = person;
  $("consent-name").textContent = person.display_name;
  $("consent-form").reset();
  say("consent-message", "Loading…");
  $("consent-entries").replaceChildren();
  $("consent-dialog").showModal();
  try {
    showConsent(await api(`/dashboard/api/people/${person.identity_id}/consent`));
    say("consent-message", "");
  } catch (error) {
    say("consent-message", explain(error), "error");
  }
}

function showConsent(record) {
  const words = { given: "Gave consent", withdrawn: "Withdrew consent" };
  $("consent-entries").replaceChildren(...(record.entries.length ? record.entries.map((entry) => el("tr", {},
    timeCell(entry.recorded_at),
    el("td", {}, words[entry.action] || entry.action),
    el("td", {}, CONSENT_METHODS[entry.method] || "–"),
    el("td", {}, entry.purpose || ""),
    el("td", {}, entry.notes || ""),
    el("td", {}, entry.recorded_by))) : [el("tr", {}, el("td", { colspan: "6", class: "muted" }, "Nothing recorded yet."))]));
}

$("consent-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const person = consentOf;
  try {
    const record = await api(`/dashboard/api/people/${person.identity_id}/consent`, { method: "POST", body: JSON.stringify({
      action: "given", method: $("consent-method").value,
      purpose: $("consent-purpose").value.trim() || null, notes: $("consent-notes").value.trim() || null,
    }) });
    showConsent(record);
    $("consent-form").reset();
    say("consent-message", "Recorded.", "success");
    loadPeople({ keepMessage: true });
  } catch (error) {
    say("consent-message", explain(error), "error");
  }
});

$("consent-withdraw").addEventListener("click", async () => {
  const person = consentOf;
  if (!window.confirm(`${person.display_name} withdrew consent: remove them now? Their face data, photos and name in Activity are deleted. This cannot be undone.`)) return;
  try {
    await api(`/dashboard/api/people/${person.identity_id}/consent`, { method: "POST", body: JSON.stringify({
      action: "withdrawn", notes: $("consent-notes").value.trim() || null,
    }) });
    $("consent-dialog").close();
    say("people-message", `${person.display_name} withdrew consent and was removed, with their photos.`, "success");
  } catch (error) {
    say("consent-message", explain(error), "error");
  }
  loadPeople({ keepMessage: true });
});

$("consent-close").addEventListener("click", () => $("consent-dialog").close());

// ---- Many people from a ZIP ----

$("import-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = $("import-file").files[0];
  if (!file) return;
  const button = event.submitter || event.currentTarget.querySelector("button:not([type=button])");
  button.disabled = true;
  const form = new FormData();
  form.append("archive", file, file.name);
  form.append("consent_method", $("import-consent").value);
  form.append("consent_confirmed", String($("import-confirm").checked));
  if ($("import-group").value) form.append("group", $("import-group").value);
  say("import-message", "Adding them… a few seconds per photo.");
  $("import-report").replaceChildren();
  try {
    const result = await api("/dashboard/api/people/import", { method: "POST", body: form });
    const t = result.totals;
    say("import-message", `${t.people} ${t.people === 1 ? "person" : "people"} done: ${t.created} new, ${t.photos_added} photo${t.photos_added === 1 ? "" : "s"} added.` +
      (t.problems ? ` ${t.problems} file${t.problems === 1 ? " was" : "s were"} not used; see below.` : ""), t.problems ? "error" : "success");
    const problems = [
      ...result.people.flatMap((p) => p.problems.map((x) => [x.file, sentence(x.problem)])),
      ...result.skipped.map((x) => [x.file, sentence(x.reason)]),
    ];
    if (problems.length) {
      $("import-report").replaceChildren(el("table", {},
        el("thead", {}, el("tr", {}, el("th", {}, "File"), el("th", {}, "Not used because"))),
        el("tbody", {}, ...problems.map(([file, why]) => el("tr", {}, el("td", {}, file), el("td", {}, why))))));
    }
    $("import-form").reset();
    loadPeople({ keepMessage: true });
  } catch (error) {
    say("import-message", explain(error), "error");
  } finally {
    button.disabled = false;
  }
});

$("people-search").addEventListener("input", later(() => loadPeople()));
$("people-group").addEventListener("change", () => loadPeople());
$("people-sort").addEventListener("change", () => loadPeople());

// Adding people opens above the list, one way at a time.
function showPeoplePanel(id, open) {
  for (const [panel, button] of [["people-add", "people-add-open"], ["people-import", "people-import-open"]]) {
    const shown = panel === id && open;
    $(panel).hidden = !shown;
    $(button).setAttribute("aria-expanded", String(shown));
  }
  if (open) $(id).querySelector("input, select").focus();
}
$("people-add-open").addEventListener("click", () => showPeoplePanel("people-add", $("people-add").hidden));
$("people-import-open").addEventListener("click", () => showPeoplePanel("people-import", $("people-import").hidden));
for (const close of document.querySelectorAll("[data-close]")) {
  close.addEventListener("click", () => showPeoplePanel(close.dataset.close, false));
}
$("people-more").addEventListener("click", () => loadPeople({ more: true }));

function showPersonHistory(person) {
  clearFilters();
  choosePerson(person, { load: false });
  openTab("history");
}

function askToRemove(person) {
  const dialog = $("remove-dialog");
  $("remove-name").textContent = person.display_name;
  $("remove-erase").checked = false;
  dialog.returnValue = "";
  dialog.onclose = async () => {
    if (dialog.returnValue !== "remove") return;
    const erase = $("remove-erase").checked;
    try {
      await api(`/identities/${person.identity_id}?erase=${erase}`, { method: "DELETE" });
      say("people-message", erase ? `${person.display_name} was removed, with their photos.` : `${person.display_name} was removed.`, "success");
    } catch (error) {
      say("people-message", explain(error), "error");
    }
    loadPeople({ keepMessage: true });
  };
  dialog.showModal();
}

$("register-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = $("register-name").value.trim();
  const files = [...$("register-files").files];
  if (!name || !files.length) return;
  const button = event.submitter || event.currentTarget.querySelector("button:not([type=button])");
  button.disabled = true;
  try {
    say("register-message", `Adding ${name}…`);
    const first = await uploadPhoto("/identities/register", files[0], {
      display_name: name, separate_person: String($("register-separate").checked),
    });
    const problems = [];
    for (const [i, file] of files.slice(1).entries()) {
      say("register-message", `Adding photo ${i + 2} of ${files.length}…`);
      try {
        await uploadPhoto(`/identities/${first.identity_id}/enroll`, file);
      } catch (error) {
        problems.push(`photo ${i + 2} (${file.name}): ${explain(error)}`);
      }
    }
    const method = $("register-consent").value;
    if (method) {
      try {
        await api(`/dashboard/api/people/${first.identity_id}/consent`, { method: "POST", body: JSON.stringify({ action: "given", method }) });
      } catch (error) {
        problems.push(`Their consent was not recorded: ${explain(error)}`);
      }
    }
    const done = first.created ? `${name} was added.` : `A photo was added to ${name}, who was already known.`;
    if (problems.length) say("register-message", `${done} Not used: ${problems.join(" ")}`, "error");
    else say("register-message", done, "success");
    $("register-form").reset();
    loadPeople({ keepMessage: true });
  } catch (error) {
    say("register-message", explain(error), "error");
  } finally {
    button.disabled = false;
  }
});

$("people-refresh").addEventListener("click", loadPeople);

// ---- Times ----

const fullTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });
const timeOfDay = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });
const relative = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });

function ago(iso) {
  const seconds = (new Date(iso) - Date.now()) / 1000;
  const steps = [[60, "second"], [60, "minute"], [24, "hour"], [7, "day"], [4.35, "week"], [12, "month"], [Infinity, "year"]];
  let value = seconds;
  for (const [size, unit] of steps) {
    if (Math.abs(value) < size) return relative.format(Math.round(value), unit);
    value /= size;
  }
  return fullTime.format(new Date(iso));
}

function timeCell(iso) {
  if (!iso) return el("td", { class: "muted" }, "never");
  return el("td", { title: fullTime.format(new Date(iso)) }, ago(iso));
}

// ---- Events: pictures and cards ----

async function apiBlob(path) {
  const headers = {};
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) headers["X-Admin-Token"] = token;
  let answer;
  try {
    answer = await fetch(path, { headers, cache: "no-store" });
  } catch {
    throw new ApiError(0, "The server cannot be reached. Check that it is running.");
  }
  if (!answer.ok) {
    let detail = answer.statusText;
    try { detail = detailText((await answer.json()).detail) || detail; } catch { /* not JSON */ }
    if (answer.status === 401) signedOut(notSignedIn(token));
    throw new ApiError(answer.status, detail, answer.headers.get("Retry-After"));
  }
  return answer.blob();
}

// Small photos, fetched once each, when they come into view.
const thumbs = new Map();
const thumbWatcher = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    thumbWatcher.unobserve(entry.target);
    showThumb(entry.target);
  }
}, { rootMargin: "200px" });

async function showThumb(frame) {
  const id = frame.dataset.event;
  if (!thumbs.has(id)) {
    if (thumbs.size > 500) {
      for (const url of thumbs.values()) url.then((u) => u && URL.revokeObjectURL(u));
      thumbs.clear();
    }
    thumbs.set(id, apiBlob(`/dashboard/api/events/${id}/photo?size=small`).then((b) => URL.createObjectURL(b), () => null));
  }
  const url = await thumbs.get(id);
  if (!url) return frame.replaceChildren(el("span", {}, "Photo deleted"));
  const picture = el("img", { src: url, alt: "" });
  picture.addEventListener("error", () => frame.replaceChildren(el("span", {}, "Photo cannot be shown")));
  frame.replaceChildren(picture);
}

function thumbFor(row) {
  const frame = el("span", { class: "thumb", "data-event": row.event_id });
  if (row.has_photo) thumbWatcher.observe(frame);
  else frame.append(el("span", {}, "No photo"));
  return frame;
}

function chips(row) {
  const list = [];
  for (const person of row.people) {
    const name = person.display_name || "Removed person";
    if (person.rejected) {
      list.push(el("span", { class: "chip wrong", title: "Marked as not this person" }, name));
    } else {
      const score = typeof person.similarity === "number" ? ` · ${percent(person.similarity)}` : "";
      list.push(el("span", { class: "chip known" }, name + score));
      for (const key of personGroups(person)) list.push(groupChip(key));
    }
  }
  if (row.strangers) list.push(el("span", { class: "chip stranger" }, row.strangers === 1 ? "Unknown" : `${row.strangers} unknown`));
  const things = (row.things || []).map((thing) => el("span", { class: "chip thing", title: `${thingTag(thing)}: ${(thing.category_name || "").toLowerCase()}` }, thingTag(thing)));
  if (!list.length && !things.length) {
    list.push(el("span", { class: "chip" }, row.unclear ? "Faces not clear" : row.recognition_status === "no_face" ? "Nothing recognised" : "No known person"));
  }
  list.push(...things);
  if (row.ignored) list.push(el("span", { class: "chip done" }, "reviewed"));
  return list;
}

// Where a visit came from, in words, when not from a camera: the camera's name says the rest.
const SOURCE_WORDS = { photo: "photo check", video: "video check" };

// `clock`: the time of day first, as in a log under a day's heading; otherwise how long ago.
function eventCard(row, { clock = false } = {}) {
  const where = [row.camera_name, SOURCE_WORDS[row.source]].filter(Boolean).join(" · ");
  const when = new Date(row.observed_at);
  return el("button", { type: "button", class: "event-card", onclick: () => openEvent(row) },
    thumbFor(row),
    el("span", { class: "event-text" },
      clock ? el("span", { class: "log-time" }, timeOfDay.format(when)) : "",
      el("span", { class: "chips" }, ...chips(row)),
      el("span", { class: "muted", title: fullTime.format(when) }, clock ? where : `${where} · ${ago(row.observed_at)}`)));
}

function eventTitle(row) {
  const names = row.people.filter((p) => !p.rejected).map((p) => p.display_name || "a removed person");
  if (row.strangers) names.push(row.strangers === 1 ? "an unknown person" : `${row.strangers} unknown people`);
  if (!names.length && (row.things || []).length) return thingName({ name: thingSummary(row.things) });
  if (!names.length) return row.recognition_status === "no_face" ? "Nothing recognised" : "No known person";
  const text = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0];
  return text[0].toUpperCase() + text.slice(1);
}

// ---- One event ----

let shown = null; // the event in the window

async function openEvent(row) {
  shown = row;
  forgetEventPictures();
  $("event-seen").hidden = true;
  $("event-moment").hidden = true;
  if (Array.isArray(row.visitSeen)) {
    showEventSeen(row);
  } else if (row.kind === "visit") {
    // The list has no times; the visit's own answer has. (A search result's ``seen`` is only the face searched for.)
    api(`/dashboard/api/events/${row.event_id}`).then((detail) => {
      row.visitSeen = detail.seen || [];
      row.visitThings = detail.things_seen || [];
      if (shown === row) showEventSeen(row);
    }, () => { /* the visit still shows without its times */ });
  }
  const dialog = $("event-dialog");
  $("event-others").hidden = true;
  $("event-others").replaceChildren();
  $("event-compare").hidden = true;
  $("event-compare").replaceChildren();
  showEventText(row);
  say("event-message", row.has_photo ? "Loading the photo…" : "This visit has no photo.");
  const canvas = $("event-canvas");
  canvas.width = canvas.height = 0;
  if (!dialog.open) dialog.showModal();
  if (!row.has_photo) return;
  let bitmap;
  try {
    bitmap = await createImageBitmap(await apiBlob(`/dashboard/api/events/${row.event_id}/photo`));
  } catch (error) {
    if (!(error instanceof ApiError)) return say("event-message", "This photo cannot be shown: the file is damaged.", "error");
    return say("event-message", explain(error), error.status === 404 ? "" : "error");
  }
  if (shown !== row) return;
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  canvas.getContext("2d").drawImage(bitmap, 0, 0);
  showEventFaces(row.event_id, bitmap);
}

// ---- When each person of a visit was seen ----

let eventUrls = [];

function forgetEventPictures() {
  for (const url of eventUrls) URL.revokeObjectURL(url);
  eventUrls = [];
}

// Who a track is, as the visit's people say now: a name corrected with "Not …" is no longer theirs.
function trackPerson(row, times, strangerNumber) {
  const person = times.identity_id ? row.people.find((p) => p.identity_id === times.identity_id) : null;
  if (person && !person.rejected) return { name: person.display_name || "A removed person", known: true };
  if (person) return { name: `Not ${person.display_name || "a removed person"}`, known: false };
  return { name: strangerNumber ? `Unknown person ${strangerNumber}` : "Unknown person", known: false };
}

// Set each time the times are shown: a face still on its way from an earlier showing is dropped.
let eventSeenShown = null;

function showEventSeen(row) {
  eventSeenShown = {};
  const seen = row.visitSeen || [];
  const things = row.visitThings || [];
  const all = [...seen, ...things];
  const box = $("event-seen");
  // A single photo, or a visit from before times were kept, has nothing to show here.
  box.hidden = !all.length || !all.some((times) => (times.visit_frames || 0) > 1);
  if (box.hidden) return;
  const strangers = seen.filter((times) => !times.identity_id);
  const length = Math.max(1, ...all.map((times) => times.last_ms));
  const frames = all[0].visit_frames;
  $("event-seen-hint").textContent = `Times from the visit's first photo; the visit has ${frames} photo${frames === 1 ? "" : "s"}, ` +
    `${clock(length)} from first to last. Click a bar, a time or a ${things.length ? "picture" : "face"} to see that photo.`;
  $("event-seen-people").replaceChildren(...seen.map((times) => {
    const number = strangers.length > 1 ? strangers.indexOf(times) + 1 : 0;
    return eventSeenLine(row, times, trackPerson(row, times, number), length);
  }), ...things.map((times) => eventSeenLine(row, times, { name: thingTag(times), thing: times.kind }, length)));
}

function eventSeenLine(row, times, person, length) {
  const segments = times.segments.filter((segment) => segment.best);
  const head = el("div", { class: "seen-head" }, el("strong", {}, person.name),
    el("span", { class: "detail" }, `in ${times.frames} photo${times.frames === 1 ? "" : "s"}, ` +
      `first at ${clock(times.first_ms)}, last at ${clock(times.last_ms)}`));
  const timeline = el("div", { class: "timeline", role: "group", "aria-label": `When ${person.name} is seen` });
  const moments = el("div", { class: "moments" });
  const snaps = el("div", { class: "snaps" });
  // A stretch of one photo still gets a visible mark.
  const least = Math.max(length / 100, 1);
  segments.forEach((segment, i) => {
    const words = `${person.name} at ${stretchText(segment)}`;
    const show = (button) => showEventMoment(row, times, person, segment.best, button);
    const bar = el("button", { title: words, "aria-label": words });
    bar.style.left = `${(segment.start_ms / (length + least)) * 100}%`;
    bar.style.width = `${(Math.max(least, segment.end_ms - segment.start_ms) / (length + least)) * 100}%`;
    bar.addEventListener("click", () => show(bar));
    timeline.append(bar);
    const time = el("button", { class: "quiet", "aria-label": `Show ${words}` }, stretchText(segment));
    time.addEventListener("click", () => show(time));
    moments.append(time);
    if (i >= MAX_SNAPSHOTS) return;
    const holder = el("span", { class: "missing" }, "…");
    const face = el("button", { title: words }, holder, el("span", { class: "when" }, clock(segment.best.offset_ms)));
    face.addEventListener("click", () => show(face));
    snaps.append(face);
    const mine = eventSeenShown;
    const cut = person.thing ? `thing=${encodeURIComponent(person.thing)}` : `track=${encodeURIComponent(times.track_id)}`;
    loadFace(holder, `/dashboard/api/events/${row.event_id}/frames/${segment.best.frame}/photo?${cut}`,
      words, () => eventSeenShown === mine, () => eventUrls);
  });
  const count = segments.length;
  const parts = [head, timeline, el("div", { class: "detail" }, `Seen ${count} time${count === 1 ? "" : "s"}:`), moments, snaps];
  if (count > MAX_SNAPSHOTS) {
    parts.push(el("span", { class: "detail" }, `${person.thing ? "Pictures" : "Faces"} of the first ${MAX_SNAPSHOTS} times are shown; click any time above for the others.`));
  }
  return el("li", { class: `${person.thing ? "thing" : person.known ? "known" : "unknown"} seen` }, ...parts);
}

async function showEventMoment(row, times, person, sighting, button) {
  const click = ++momentClicks;
  for (const chosen of document.querySelectorAll("#event-seen-people .chosen")) chosen.classList.remove("chosen");
  button.classList.add("chosen");
  const figure = $("event-moment");
  const caption = $("event-moment-caption");
  figure.hidden = false;
  const words = `${clock(sighting.offset_ms)} after the first photo · photo ${sighting.frame + 1} of ${times.visit_frames} · ` +
    `${fullTime.format(new Date(sighting.timestamp_ms))} · ${person.name}` +
    (person.known && typeof sighting.similarity === "number" ? `, ${percent(sighting.similarity)} match` : "") +
    (person.thing && typeof sighting.confidence === "number" ? `, ${percent(sighting.confidence)} sure` : "");
  caption.textContent = "Loading the photo…";
  let bitmap;
  try {
    bitmap = await createImageBitmap(await apiBlob(`/dashboard/api/events/${row.event_id}/frames/${sighting.frame}/photo`));
  } catch (error) {
    if (click === momentClicks) caption.textContent = `${words}. ${error instanceof ApiError ? explain(error) : "This photo cannot be shown."}`;
    return;
  }
  if (shown !== row || click !== momentClicks) return;
  const canvas = $("event-moment-canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const g = canvas.getContext("2d");
  g.drawImage(bitmap, 0, 0);
  if (person.thing) {
    drawThings(g, bitmap.width, bitmap.height, [{ bbox: sighting.bbox, name: person.name, confidence: sighting.confidence }]);
  } else {
    drawBoxes(g, bitmap.width, bitmap.height, [{ bbox: sighting.bbox, matched: person.known, clear: sighting.clear,
      display_name: person.name, similarity: person.known ? sighting.similarity : null }], () => person.name);
  }
  caption.textContent = words;
  figure.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

// The visit shown, read again after it changed (a face named in it).
async function refreshShownEvent(eventId) {
  const row = shown;
  if (!row || row.event_id !== eventId) return;
  try {
    const fresh = await api(`/dashboard/api/events/${encodeURIComponent(eventId)}`);
    delete fresh.seen;  // the visit's times are kept as they were loaded
    Object.assign(row, fresh);
  } catch {
    return;  // the message already says what was saved
  }
  if (shown === row) showEventText(row);
}

// After a face was named: the other visits with an unknown visitor who looks like them, to name too.
function showOtherVisits(identityId, who, others, match) {
  const box = $("event-others");
  box.replaceChildren();
  box.hidden = !others.length;
  if (!others.length) return;
  const items = others.map((row) => {
    const tick = el("input", { type: "checkbox" });
    tick.checked = Boolean(row.likely);
    const when = new Date(row.observed_at);
    const where = [row.camera_name, SOURCE_WORDS[row.source]].filter(Boolean).join(" · ");
    const line = el("label", { class: "other-visit" }, tick, thumbFor(row),
      el("span", { class: "event-text" },
        el("strong", {}, `${dayLabel(row.observed_at)}, ${timeOfDay.format(when)}`),
        el("span", { class: "muted" }, where),
        el("span", { class: `chip ${row.likely ? "known" : ""}` },
          `${percent(row.similarity)} match${row.likely ? "" : " · possibly"}`)));
    return { row, tick, line };
  });
  const likely = items.filter((item) => item.row.likely).length;
  const button = el("button", { type: "button", class: "primary" });
  const skip = el("button", { type: "button", class: "quiet", onclick: () => { box.hidden = true; } }, "Not now");
  const count = () => {
    const ticked = items.filter((item) => item.tick.checked).length;
    button.disabled = !ticked;
    button.textContent = ticked ? `Add ${who} to ${ticked} visit${ticked === 1 ? "" : "s"}` : "Tick the visits that are them";
  };
  for (const item of items) item.tick.addEventListener("change", count);
  count();
  button.addEventListener("click", async () => {
    const visits = items.filter((item) => item.tick.checked).map((item) => ({ event_id: item.row.event_id, track_id: item.row.track_id }));
    button.disabled = skip.disabled = true;
    try {
      const done = await api(`/dashboard/api/people/${encodeURIComponent(identityId)}/visits`, {
        method: "POST", body: JSON.stringify({ visits }) });
      listsChanged = true;
      box.replaceChildren(el("p", { class: "success" }, done.named === visits.length
        ? `${who} was added to ${done.named} more visit${done.named === 1 ? "" : "s"}.`
        : `${who} was added to ${done.named} of ${visits.length} visits; the others no longer had an unknown visitor.`));
    } catch (error) {
      button.disabled = skip.disabled = false;
      say("event-message", explain(error), "error");
    }
  });
  const title = likely
    ? `${likely} other visit${likely === 1 ? "" : "s"} with an unknown visitor look${likely === 1 ? "s" : ""} like ${who}`
    : `Other visits with an unknown visitor who may be ${who}`;
  box.append(el("h3", {}, title),
    el("p", { class: "hint" }, `Ticked: a match of ${percent(match)} or more, enough to name somebody. Untick any that are not them, or tick a "possibly".`),
    el("div", { class: "other-list" }, ...items.map((item) => item.line)),
    el("div", { class: "row" }, button, skip));
}

function showEventText(row) {
  $("event-title").textContent = eventTitle(row);
  $("event-when").textContent = `${fullTime.format(new Date(row.observed_at))} · ${row.camera_name}` +
    (row.kind === "visit" ? " · last photo of the visit" : "");
  $("event-people").replaceChildren(...row.people.map((person) => {
    const name = person.display_name || "A removed person";
    const parts = [el("strong", {}, person.rejected ? `Not ${name}` : name)];
    if (!person.rejected) parts.push(...personGroups(person).map(groupChip));
    if (typeof person.similarity === "number") parts.push(el("span", { class: "detail" }, `${percent(person.similarity)} match`));
    if (person.named) parts.push(el("span", { class: "detail" }, "named by you"));
    parts.push(el("button", { class: "quiet", "data-needs": "operator", onclick: () => markWrong(row, person) },
      person.rejected ? "Undo" : `Not ${name}`));
    return el("li", { class: person.rejected ? "unclear" : "known" }, ...parts);
  }));
  const done = $("event-done");
  done.hidden = !row.strangers;
  done.textContent = row.ignored ? "Mark as not reviewed" : "Mark as reviewed";
  const named = row.people.find((p) => !p.rejected && p.display_name);
  const history = $("event-person-history");
  history.hidden = !named;
  if (named) {
    history.textContent = `All activity of ${named.display_name}`;
    history.onclick = () => { $("event-dialog").close(); showPersonHistory(named); };
  }
}

async function showEventFaces(eventId, bitmap, { keepMessage = false } = {}) {
  if (!keepMessage) say("event-message", "Checking the faces…");
  let result;
  for (let attempt = 0; attempt < 5; attempt++) {
    try {
      result = await api(`/dashboard/api/events/${eventId}/faces`);
      break;
    } catch (error) {
      if (error.status === 503 && /busy/.test(error.message) && attempt < 4) { await sleep(1000); continue; }
      const unreadable = error instanceof ApiError && (error.status === 415 || error.status === 422);
      return say("event-message", unreadable ? "This photo cannot be read, so its faces cannot be checked." : explain(error), "error");
    }
  }
  if (!shown || shown.event_id !== eventId) return;
  const canvas = $("event-canvas");
  const g = canvas.getContext("2d");
  g.drawImage(bitmap, 0, 0);
  drawThings(g, bitmap.width, bitmap.height, result.things);
  drawBoxes(g, bitmap.width, bitmap.height, result.faces, liveLabel);
  showComparison(shown, bitmap, result.faces);
  canvas.onclick = (event) => {
    const x = (event.offsetX / canvas.clientWidth) * canvas.width;
    const y = (event.offsetY / canvas.clientHeight) * canvas.height;
    const face = result.faces.find((f) => x >= f.bbox[0] && x <= f.bbox[2] && y >= f.bbox[1] && y <= f.bbox[3]);
    if (face && face.clear !== false && can("operator")) askToRegister(face, { bitmap, eventId });
  };
  if (!keepMessage) {
    const strangers = result.faces.filter((f) => !f.matched && f.clear !== false).length;
    const things = (result.things || []).length ? ` Also seen: ${thingSummary(result.things)}.` : "";
    say("event-message", (result.faces.length
      ? `Boxes show who is in this photo, checked against the people known today.${strangers && can("operator") ? " Click a red box to add that person." : ""}`
      : "No face found in this photo.") + things);
  }
}

async function markWrong(row, person) {
  const method = person.rejected ? "DELETE" : "PUT";
  try {
    const { seen, ...changed } = await api(`/dashboard/api/events/${row.event_id}/wrong/${person.identity_id}`, { method });
    Object.assign(row, changed, { visitSeen: seen || [] });
    showEventText(row);
    showEventSeen(row);
    say("event-message", person.rejected ? `Undone.` : `Corrected. This visit no longer counts for ${person.display_name}.`, "success");
    listsChanged = true;
  } catch (error) {
    say("event-message", explain(error), "error");
  }
}

$("event-done").addEventListener("click", async () => {
  const row = shown;
  try {
    Object.assign(row, await api(`/dashboard/api/events/${row.event_id}/done`, { method: row.ignored ? "DELETE" : "PUT" }));
    showEventText(row);
    say("event-message", row.ignored ? "Marked as reviewed." : "Marked as not reviewed.", "success");
    listsChanged = true;
  } catch (error) {
    say("event-message", explain(error), "error");
  }
});

$("event-close").addEventListener("click", () => $("event-dialog").close());

// Lists are loaded again when a change was made in the window.
let listsChanged = false;
$("event-dialog").addEventListener("close", () => {
  shown = null;
  forgetEventPictures();
  if (!listsChanged) return;
  listsChanged = false;
  openTab(currentTab);
});

// ---- Home ----

let homeTimer = 0;

async function loadHome() {
  clearTimeout(homeTimer);
  const midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  let view;
  try {
    view = await api(`/dashboard/api/overview?since=${encodeURIComponent(midnight.toISOString())}&hours=24`);
  } catch (error) {
    return say("home-message", explain(error), "error");
  }
  say("home-message", "");
  const t = view.totals;
  $("tile-visits").textContent = t.visits;
  $("tile-visits-sub").textContent = `${t.known_visits} with known people only`;
  $("tile-people").textContent = t.people_seen;
  $("tile-people-sub").textContent = "each counted once";
  $("tile-strangers").textContent = t.stranger_visits;
  $("tile-strangers").closest(".tile").classList.toggle("none", !t.stranger_visits);
  $("tile-strangers-sub").textContent = t.strangers === 1 ? "1 unknown person" : `${t.strangers} unknown people`;
  $("tile-registered").textContent = t.people_registered;
  $("tile-registered-sub").textContent = view.photo_days ? `camera photos kept ${view.photo_days} days` : "camera photos kept for good";
  drawChart(view.hours);
  $("latest").replaceChildren(...view.latest.map(eventCard));
  if (!view.latest.length) $("latest").replaceChildren(el("p", { class: "muted" }, "No visits yet today. They appear here as cameras send photos."));
  homeTimer = setTimeout(() => { if (currentTab === "home" && !document.hidden && !$("event-dialog").open) loadHome(); }, 15000);
}

let lastHours = [];

function drawChart(hours) {
  lastHours = hours;
  const box = $("chart");
  const width = Math.max(320, box.clientWidth);
  const height = 220;
  const left = 34, right = 8, top = 10, bottom = 26;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const most = Math.max(1, ...hours.map((h) => h.known + h.strangers));
  const step = Math.max(1, Math.ceil(most / 4));
  const ceiling = step * Math.ceil(most / step);
  const y = (value) => top + plotHeight - (value / ceiling) * plotHeight;
  const band = plotWidth / hours.length;
  const barWidth = Math.min(28, band * 0.62);
  const style = getComputedStyle(document.documentElement);
  const colour = (name) => style.getPropertyValue(name).trim();
  const ns = "http://www.w3.org/2000/svg";
  const svg = (tag, attributes = {}, ...children) => {
    const node = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    node.append(...children);
    return node;
  };
  const roundedTop = (x, top, w, h, r) => {
    r = Math.min(r, h, w / 2);
    return `M${x},${top + h}V${top + r}Q${x},${top} ${x + r},${top}H${x + w - r}Q${x + w},${top} ${x + w},${top + r}V${top + h}Z`;
  };
  const chart = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img",
    "aria-label": `Visits by hour today: ${hours.reduce((n, h) => n + h.known + h.strangers, 0)} in all` });
  chart.append(svg("defs", {}, svg("pattern", { id: "stripes", width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" },
    svg("rect", { width: 6, height: 6, fill: colour("--chart-stranger") }),
    svg("rect", { width: 2, height: 6, fill: "rgb(0 0 0 / 0.35)" }))));
  for (let value = 0; value <= ceiling; value += step) {
    chart.append(svg("line", { x1: left, x2: width - right, y1: y(value), y2: y(value), stroke: colour("--border"), "stroke-width": 1 }));
    chart.append(svg("text", { x: left - 6, y: y(value) + 4, "text-anchor": "end", class: "axis" }, String(value)));
  }
  const hourName = new Intl.DateTimeFormat(undefined, { hour: "numeric" });
  const now = Date.now();
  hours.forEach((h, i) => {
    const x = left + band * i + (band - barWidth) / 2;
    const start = new Date(h.start);
    if (i % 3 === 0) chart.append(svg("text", { x: left + band * i + band / 2, y: height - 8, "text-anchor": "middle", class: "axis" }, hourName.format(start)));
    const hover = svg("rect", { x: left + band * i, y: top, width: band, height: plotHeight, class: "hit", tabindex: "0" });
    const known = h.known, strangers = h.strangers;
    const gap = known && strangers ? 2 : 0;
    if (known) {
      const shape = strangers
        ? svg("rect", { x, y: y(known), width: barWidth, height: top + plotHeight - y(known), fill: colour("--chart-known") })
        : svg("path", { d: roundedTop(x, y(known), barWidth, top + plotHeight - y(known), 4), fill: colour("--chart-known") });
      chart.append(shape);
    }
    if (strangers) {
      const base = y(known) - gap;
      const topY = y(known + strangers) - gap;
      chart.append(svg("path", { d: roundedTop(x, topY, barWidth, base - topY, 4), fill: "url(#stripes)" }));
    }
    const later = start.getTime() > now;
    const text = `${hourName.format(start)}–${hourName.format(new Date(start.getTime() + 3600e3))}: ` +
      (later ? "not yet" : `${known} with known people only, ${strangers} with unknown people`);
    const show = () => {
      const tip = $("chart-tip");
      tip.textContent = text;
      tip.hidden = false;
      const space = box.getBoundingClientRect();
      tip.style.left = `${Math.min(space.width - 200, Math.max(0, left + band * i - 60))}px`;
      tip.style.top = `${Math.max(0, y(known + strangers) - 44)}px`;
    };
    hover.addEventListener("mouseenter", show);
    hover.addEventListener("focus", show);
    hover.addEventListener("mouseleave", () => { $("chart-tip").hidden = true; });
    hover.addEventListener("blur", () => { $("chart-tip").hidden = true; });
    chart.append(hover);
  });
  box.replaceChildren(chart);
  $("chart-table").querySelector("tbody").replaceChildren(...hours.map((h) => el("tr", {},
    el("td", {}, hourName.format(new Date(h.start))), el("td", {}, String(h.known)), el("td", {}, String(h.strangers)))));
}

$("chart-as-table").addEventListener("click", (event) => {
  const asTable = event.target.getAttribute("aria-pressed") !== "true";
  event.target.setAttribute("aria-pressed", String(asTable));
  event.target.textContent = asTable ? "Show as a chart" : "Show as a table";
  $("chart").hidden = asTable;
  $("chart-table").hidden = !asTable;
});

window.addEventListener("resize", () => { if (currentTab === "home" && lastHours.length) drawChart(lastHours); });

// ---- History ----

const PAGE = 50;
let historyShown = 0;


async function fillFilterChoices() {
  const [cameras, things] = await Promise.all([api("/dashboard/api/cameras"), api("/dashboard/api/things")]);
  const select = $("filter-camera");
  const before = select.value;
  select.replaceChildren(select.options[0], ...cameras.map((name) => el("option", { value: name }, name)));
  select.value = [...select.options].some((o) => o.value === before) ? before : "";
  fillThingChoices(things);
}

// Things: any, a whole category, or one kind; only those seen so far, each with how many visits.
function fillThingChoices({ kinds, categories }) {
  const select = $("filter-thing");
  const before = select.value;
  const seenIn = new Set(kinds.map((k) => k.category));
  const options = [select.options[0], el("option", { value: "any" }, "Any animal or thing")];
  if (seenIn.size > 1) {
    options.push(el("optgroup", { label: "A kind of thing" },
      ...categories.filter((c) => seenIn.has(c.category)).map((c) => el("option", { value: c.category }, `All ${c.name.toLowerCase()}`))));
  }
  for (const category of categories.filter((c) => seenIn.has(c.category))) {
    options.push(el("optgroup", { label: category.name }, ...kinds.filter((k) => k.category === category.category)
      .map((k) => el("option", { value: k.kind }, `${thingName(k)} (${k.visits})`))));
  }
  select.replaceChildren(...options);
  select.value = [...select.options].some((o) => o.value === before) ? before : "";
}

function historyQuery() {
  const query = new URLSearchParams();
  const who = $("filter-who").value;
  if (who !== "all") query.set("who", who);
  if ($("filter-person").value) query.set("identity_id", $("filter-person").value);
  if ($("filter-camera").value) query.set("camera", $("filter-camera").value);
  if ($("filter-group").value) query.set("group", $("filter-group").value);
  if ($("filter-hidden").checked) query.set("hidden", "true");
  if ($("filter-source").value) query.set("source", $("filter-source").value);
  if ($("filter-thing").value) query.set("thing", $("filter-thing").value);
  if ($("filter-since").value) query.set("since", new Date(`${$("filter-since").value}T00:00`).toISOString());
  if ($("filter-until").value) {
    const end = new Date(`${$("filter-until").value}T00:00`);
    end.setDate(end.getDate() + 1);
    query.set("until", end.toISOString());
  }
  return query;
}

// Several loads can overlap (clearing the filters and opening the tab both load): only the newest is shown.
let historyAsked = 0;

async function loadHistory({ more = false } = {}) {
  const mine = ++historyAsked;
  if (!more) {
    try {
      await fillFilterChoices();
    } catch (error) {
      if (mine === historyAsked) say("history-message", explain(error), "error");
      return;
    }
  }
  if (mine !== historyAsked) return;
  if (!more) {
    showHistoryChips();
    showPersonCard();
    $("search-result").hidden = true;
    $("history-list").hidden = false;
    say("search-message", "");
  }
  const offset = more ? historyShown : 0;
  const query = historyQuery();
  query.set("limit", String(PAGE));
  query.set("offset", String(offset));
  let rows;
  try {
    rows = await api(`/dashboard/api/events?${query}`);
  } catch (error) {
    if (mine === historyAsked) say("history-message", explain(error), "error");
    return;
  }
  if (mine !== historyAsked) return;
  const cards = byDay(rows, more);
  if (more) $("history").append(...cards);
  else $("history").replaceChildren(...cards);
  historyShown = offset + rows.length;
  say("history-message", historyShown ? "" : filterPerson ? `No visits of ${filterPerson.display_name} with these filters.` : "Nothing found.");
  $("history-more").hidden = rows.length < PAGE;
}

// The visits under a heading for each day: Today, Yesterday, then the date.
const dayName = new Intl.DateTimeFormat(undefined, { weekday: "long", day: "numeric", month: "long" });
const shortDate = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
let historyDay = "";  // the day of the last visit shown, so that the next page goes on under it

function dayLabel(iso) {
  const day = new Date(iso);
  day.setHours(0, 0, 0, 0);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const daysAgo = Math.round((today - day) / 86400000);
  if (daysAgo === 0) return "Today";
  if (daysAgo === 1) return "Yesterday";
  return dayName.format(day) + (day.getFullYear() === today.getFullYear() ? "" : `, ${day.getFullYear()}`);
}

function byDay(rows, more) {
  if (!more) historyDay = "";
  const shown = [];
  for (const row of rows) {
    const label = dayLabel(row.observed_at);
    if (label !== historyDay) shown.push(el("h3", { class: "day-head" }, (historyDay = label)));
    shown.push(eventCard(row, { clock: true }));
  }
  return shown;
}

// The filters in use, each with a button that takes it away.
function showHistoryChips() {
  const chips = [];
  const add = (text, clear) => chips.push(el("button", { type: "button", class: "filter-chip", "aria-label": `Stop filtering by ${text}`,
    onclick: () => { clear(); refreshActivity(); } }, text, el("span", { "aria-hidden": "true" }, "×")));
  const chosen = (id) => $(id).selectedOptions[0]?.textContent || "";
  if ($("filter-who").value !== "all") add(chosen("filter-who"), () => { $("filter-who").value = "all"; });
  if (filterPerson) add(filterPerson.display_name, () => choosePerson(null, { load: false }));
  if ($("filter-group").value) add(chosen("filter-group"), () => { $("filter-group").value = ""; });
  if ($("filter-camera").value) add(chosen("filter-camera"), () => { $("filter-camera").value = ""; });
  if ($("filter-source").value) add(chosen("filter-source"), () => { $("filter-source").value = ""; });
  if ($("filter-thing").value) add(chosen("filter-thing").replace(/ \(\d+\)$/, ""), () => { $("filter-thing").value = ""; });
  const date = (id) => shortDate.format(new Date(`${$(id).value}T00:00`));
  const quick = document.querySelector(".quick-dates [aria-pressed=true]");
  const noDates = () => { $("filter-since").value = $("filter-until").value = ""; showQuickDates(); };
  if (quick && quick.dataset.days !== "all") add(quick.textContent, noDates);
  else {
    if ($("filter-since").value) add(`From ${date("filter-since")}`, () => { $("filter-since").value = ""; showQuickDates(); });
    if ($("filter-until").value) add(`Until ${date("filter-until")}`, () => { $("filter-until").value = ""; showQuickDates(); });
  }
  if (photoSearch) add("Face like your photo", () => { photoSearch = null; });
  if ($("filter-hidden").checked) add("Hidden groups shown", () => { $("filter-hidden").checked = false; });
  if (chips.length) chips.push(el("button", { type: "button", class: "link", onclick: () => $("history-filters").reset() }, "Clear all"));
  $("history-chips").replaceChildren(...chips);
}

// ---- Activity: one box to type a name in or pick a person from ----

let filterPerson = null;  // { identity_id, display_name } whose visits are shown, or null for anybody
let personMatches = [];   // the people in the open list
let personActive = -1;    // the one the arrow keys are on; -1 for "Anybody"
let personAsked = 0;

function choosePerson(person, { load = true } = {}) {
  filterPerson = person ? { identity_id: person.identity_id, display_name: person.display_name } : null;
  $("filter-person").value = filterPerson ? filterPerson.identity_id : "";
  $("filter-person-search").value = filterPerson ? filterPerson.display_name : "";
  closePersonList();
  if (load) {
    photoSearch = null;  // their visits, not a photo's
    loadHistory();
  }
}

function closePersonList() {
  $("person-list").hidden = true;
  $("filter-person-search").setAttribute("aria-expanded", "false");
  $("filter-person-search").removeAttribute("aria-activedescendant");
}

function personOption(person, index) {
  const groups = personGroups(person);
  const seen = person.last_seen ? `${person.visits} visit${person.visits === 1 ? "" : "s"} · ${ago(person.last_seen)}` : "never seen";
  const option = el("li", { role: "option", id: `person-option-${index}`, class: "combo-option", "aria-selected": "false" },
    avatar(person),
    el("span", { class: "combo-name" }, el("strong", {}, person.display_name), ...groups.slice(0, 2).map(groupChip)),
    el("span", { class: "combo-meta" }, seen));
  // The press keeps the focus in the box, so that the list stays open; a tap or click chooses, a swipe scrolls.
  option.addEventListener("mousedown", (event) => event.preventDefault());
  option.addEventListener("click", () => choosePerson(person));
  return option;
}

async function showPersonList() {
  const box = $("filter-person-search");
  const typed = filterPerson && box.value === filterPerson.display_name ? "" : box.value.trim();
  const mine = ++personAsked;
  let found;
  try {
    // Nothing typed: the most recently seen first, the people most often looked for.
    found = await findPeople(typed, { limit: 20, sort: typed ? "name" : "recent" });
  } catch (error) {
    return say("history-message", explain(error), "error");
  }
  if (mine !== personAsked || document.activeElement !== box) return;
  personMatches = found;
  // Typed: the first match. Not typed: whoever is chosen, if in the list; else "Anybody".
  personActive = typed ? (found.length ? 0 : -1) : found.findIndex((p) => p.identity_id === filterPerson?.identity_id);
  const anybody = el("li", { role: "option", id: "person-option-any", class: "combo-option any", "aria-selected": "false" },
    el("span", { class: "combo-name" }, "Anybody"), el("span", { class: "combo-meta" }, "every visit"));
  anybody.addEventListener("mousedown", (event) => event.preventDefault());
  anybody.addEventListener("click", () => choosePerson(null));
  const list = $("person-list");
  list.replaceChildren(anybody, ...found.map(personOption));
  if (!found.length) list.append(el("li", { class: "combo-empty" }, typed ? `Nobody's name has “${typed}” in it.` : "No people added yet."));
  else if (found.length === 20) list.append(el("li", { class: "combo-empty" }, "Type more of the name to find others."));
  list.hidden = false;
  box.setAttribute("aria-expanded", "true");
  markPersonActive();
}

function markPersonActive() {
  const options = [...$("person-list").querySelectorAll("[role=option]")];
  options.forEach((option, i) => option.setAttribute("aria-selected", String(i === personActive + 1)));
  const active = options[personActive + 1];
  if (active) {
    $("filter-person-search").setAttribute("aria-activedescendant", active.id);
    active.scrollIntoView({ block: "nearest" });
  }
}

$("filter-person-search").addEventListener("focus", () => { $("filter-person-search").select(); showPersonList(); });
// Still in the box after choosing: a click opens the list again.
$("filter-person-search").addEventListener("click", () => { if ($("person-list").hidden) showPersonList(); });
$("filter-person-search").addEventListener("input", later(() => showPersonList(), 180));
// The box's own ×: anybody again.
$("filter-person-search").addEventListener("search", () => {
  if (!$("filter-person-search").value && filterPerson) choosePerson(null);
});
$("filter-person-search").addEventListener("keydown", (event) => {
  const open = !$("person-list").hidden;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    if (!open) return void showPersonList();
    const step = event.key === "ArrowDown" ? 1 : -1;
    personActive = Math.max(-1, Math.min(personMatches.length - 1, personActive + step));
    markPersonActive();
  } else if (event.key === "Enter") {
    event.preventDefault();
    if (open) choosePerson(personActive >= 0 ? personMatches[personActive] : null);
  } else if (event.key === "Escape" && open) {
    event.stopPropagation();
    closePersonList();
  }
});
// Left without choosing: the box shows who is chosen again; left empty, anybody.
$("filter-person-search").addEventListener("blur", () => {
  closePersonList();
  if (!$("filter-person-search").value.trim() && filterPerson) return void choosePerson(null);
  $("filter-person-search").value = filterPerson ? filterPerson.display_name : "";
});

// The chosen person at the top of their visits, like the head of a call log.
let personCardFor = null;

async function showPersonCard() {
  const card = $("person-card");
  if (!filterPerson) {
    personCardFor = null;
    card.hidden = true;
    return;
  }
  const id = filterPerson.identity_id;
  if (personCardFor === id && !card.hidden) return;
  personCardFor = id;
  let person;
  try {
    person = await api(`/dashboard/api/people/${encodeURIComponent(id)}`);
  } catch (error) {
    if (personCardFor !== id) return;
    card.replaceChildren(el("p", { class: "muted" }, error.status === 404 ? "This person is no longer registered." : explain(error)));
    card.hidden = false;
    return;
  }
  if (personCardFor !== id) return;
  const stat = (value, label) => el("div", { class: "stat" }, el("strong", {}, value), el("span", {}, label));
  const when = (iso) => iso ? el("span", { title: fullTime.format(new Date(iso)) }, ago(iso)) : "never";
  const cameras = person.cameras || [];
  card.replaceChildren(
    el("div", { class: "person-photo" }, avatar(person)),
    el("div", { class: "person-main" },
      el("div", { class: "person-name" }, el("span", {}, person.display_name), ...personGroups(person).map(groupChip)),
      el("div", { class: "stats" },
        stat(String(person.visits), person.visits === 1 ? "visit in all" : "visits in all"),
        stat(when(person.last_seen), "last seen"),
        stat(when(person.first_seen), "first seen"),
        stat(cameras.length ? cameras[0].camera : "–", cameras.length > 1 ? `mostly; also ${cameras.slice(1).map((c) => c.camera).join(", ")}` : "where seen"))),
    el("div", { class: "person-actions" },
      el("button", { type: "button", class: "quiet small-button", onclick: () => {
        $("people-search").value = person.display_name;
        openTab("people");
      } }, "Open in People"),
      el("button", { type: "button", class: "link", onclick: () => choosePerson(null) }, "Clear")));
  card.hidden = false;
}

// ---- Activity: quick choices of days ----

function isoDay(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function daysBack(days) {
  const day = new Date();
  day.setDate(day.getDate() - days);
  return isoDay(day);
}

const QUICK_DAYS = { all: ["", ""], 0: () => [daysBack(0), daysBack(0)], 1: () => [daysBack(1), daysBack(1)],
  7: () => [daysBack(6), daysBack(0)], 30: () => [daysBack(29), daysBack(0)] };

// Which quick choice the From and Until dates are, if any.
function showQuickDates() {
  const range = [$("filter-since").value, $("filter-until").value];
  for (const button of document.querySelectorAll(".quick-dates [data-days]")) {
    const wanted = button.dataset.days === "all" ? ["", ""] : QUICK_DAYS[button.dataset.days]();
    button.setAttribute("aria-pressed", String(wanted[0] === range[0] && wanted[1] === range[1]));
  }
}

for (const button of document.querySelectorAll(".quick-dates [data-days]")) {
  button.addEventListener("click", () => {
    const [since, until] = button.dataset.days === "all" ? ["", ""] : QUICK_DAYS[button.dataset.days]();
    $("filter-since").value = since;
    $("filter-until").value = until;
    showQuickDates();
    refreshActivity();
  });
}

// What Activity shows now: visits by the filters, or the visits with a face like the chosen photo.
function refreshActivity() {
  if (photoSearch) runPhotoSearch();
  else loadHistory();
}

// Typing a name only narrows the list of people; choosing one of them changes what is shown.
$("history-filters").addEventListener("change", (event) => {
  if (event.target.id === "filter-person-search") return;  // typing a name only narrows the list of people
  if (event.target.type === "date") showQuickDates();
  refreshActivity();
});
// Clear all: the person and the photo too, at once. The form empties its own fields after this event,
// so the days and the list are shown again a moment later.
let quietReset = false;
$("history-filters").addEventListener("reset", () => {
  filterPerson = null;
  photoSearch = null;
  $("filter-person").value = "";  // a hidden field is not emptied by a reset: its value is its default
  const quiet = quietReset;
  quietReset = false;
  setTimeout(() => {
    showQuickDates();
    if (!quiet) refreshActivity();
  });
});
// Empty filters, without loading: whoever calls this chooses and loads next.
function clearFilters() {
  quietReset = true;
  $("history-filters").reset();
}
$("history-refresh").addEventListener("click", () => refreshActivity());
$("history-more").addEventListener("click", () => loadHistory({ more: true }));

$("history-export").addEventListener("click", async () => {
  try {
    const blob = await apiBlob(`/dashboard/api/events.csv?${historyQuery()}`);
    const url = URL.createObjectURL(blob);
    const link = el("a", { href: url, download: `history-${new Date().toISOString().slice(0, 10)}.csv` });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (error) {
    say("history-message", explain(error), "error");
  }
});

// ---- Strangers ----

let strangersShown = 0;

async function loadStrangers({ more = false } = {}) {
  if (!more) strangersShown = 0;
  const query = new URLSearchParams({ who: "strangers", limit: String(PAGE), offset: String(strangersShown) });
  if (!$("strangers-all").checked) query.set("new_only", "true");
  let rows;
  try {
    rows = await api(`/dashboard/api/events?${query}`);
  } catch (error) {
    return say("strangers-message", explain(error), "error");
  }
  const cards = rows.map(eventCard);
  if (more) $("strangers").append(...cards);
  else $("strangers").replaceChildren(...cards);
  strangersShown += rows.length;
  say("strangers-message", strangersShown ? "" : "Nothing to review.");
  $("strangers-more").hidden = rows.length < PAGE;
}

$("strangers-all").addEventListener("change", () => loadStrangers());
$("strangers-more").addEventListener("click", () => loadStrangers({ more: true }));



// ---- Groups and the face photo of each person ----

const personPhotos = new Map();

function personPhoto(person) {
  if (!person.has_photo && person.has_photo !== undefined) return Promise.resolve(null);
  if (!personPhotos.has(person.identity_id)) {
    personPhotos.set(person.identity_id, apiBlob(`/dashboard/api/people/${person.identity_id}/photo`)
      .then((blob) => URL.createObjectURL(blob), () => null));
  }
  return personPhotos.get(person.identity_id);
}

function initials(name) {
  return (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0].toUpperCase()).join("");
}

function avatar(person) {
  const frame = el("span", { class: "avatar", "aria-hidden": "true" }, initials(person.display_name));
  personPhoto(person).then((url) => { if (url) frame.replaceChildren(el("img", { src: url, alt: "" })); });
  return frame;
}

// A person's groups, ticked in a list under them: several can be ticked.
function groupPicker(person) {
  const summary = el("summary", { "aria-label": `Groups of ${person.display_name}` });
  const showChosen = () => {
    const keys = personGroups(person);
    summary.replaceChildren(...(keys.length ? keys.map(groupChip) : [el("span", { class: "muted" }, "No group")]));
  };
  showChosen();
  const choices = el("div", { class: "choices" }, ...groupList.map((group) => {
    const box = el("input", { type: "checkbox", value: group.key });
    box.checked = personGroups(person).includes(group.key);
    box.disabled = !can("operator");
    return el("label", { class: "check" }, box, group.name + (group.hidden ? " (hidden)" : ""));
  }));
  if (!groupList.length) choices.append(el("span", { class: "muted" }, "No groups yet: add them on the Groups page."));
  // One group at a time: groups somebody else gave them meanwhile, even ones this page has not seen, stay.
  choices.addEventListener("change", async (event) => {
    const box = event.target;
    try {
      const answer = await api(`/dashboard/api/people/${person.identity_id}/groups/${encodeURIComponent(box.value)}`,
        { method: box.checked ? "PUT" : "DELETE" });
      person.groups = answer.groups;
      person.group = answer.group;
      if (answer.groups.some((key) => !groupOf(key))) await loadGroups().catch(() => {});
      showChosen();
      for (const each of choices.querySelectorAll("input")) each.checked = answer.groups.includes(each.value);
      say("people-message", answer.groups.length
        ? `${person.display_name} is now in ${answer.groups.map(groupName).join(", ")}.`
        : `${person.display_name} is in no group now.`, "success");
    } catch (error) {
      for (const box of choices.querySelectorAll("input")) box.checked = personGroups(person).includes(box.value);
      say("people-message", explain(error), "error");
    }
  });
  return el("details", { class: "group-picker" }, summary, choices);
}

// An open list of groups closes when somebody clicks elsewhere.
document.addEventListener("click", (event) => {
  for (const open of document.querySelectorAll("details.group-picker[open], details.row-menu[open]")) {
    if (!open.contains(event.target)) open.open = false;
  }
});

// The camera's face next to the registered one, for each person named at the visit.
function faceCrop(bitmap, bbox, side = 128) {
  const canvas = el("canvas", { width: String(side), height: String(side) });
  const [x1, y1, x2, y2] = bbox;
  const size = Math.max(x2 - x1, y2 - y1) * 1.6;
  const cx = (x1 + x2) / 2;
  const cy = (y1 + y2) / 2;
  canvas.getContext("2d").drawImage(bitmap, cx - size / 2, cy - size / 2, size, size, 0, 0, side, side);
  return canvas;
}

function comparePair(label, cameraPart, person) {
  const registered = el("span", { class: "face-box empty" }, "No registered photo kept");
  personPhoto(person).then((url) => {
    if (url) registered.replaceChildren(el("img", { src: url, alt: `Registered photo of ${person.display_name}` }));
    registered.classList.toggle("empty", !url);
  });
  return el("div", { class: "pair" },
    el("strong", {}, label),
    el("div", { class: "faces-side" },
      el("figure", {}, cameraPart, el("figcaption", {}, "Camera")),
      el("figure", {}, registered, el("figcaption", {}, "Registered"))));
}

function showComparison(row, bitmap, faces) {
  const box = $("event-compare");
  const named = (row.people || []).filter((p) => !p.rejected && p.display_name);
  const pairs = named.map((person) => {
    const face = faces.find((f) => f.identity_id === person.identity_id);
    const camera = face ? faceCrop(bitmap, face.bbox) : el("span", { class: "face-box empty" }, "Not in this photo now");
    return comparePair(person.display_name, camera, person);
  });
  box.replaceChildren(...pairs);
  box.hidden = !pairs.length;
}

// ---- Alerts ----

let alerting = null; // { since, seen, timer, unread } while signed in
let audio = null;

function soundOn() {
  return localStorage.getItem(SOUND_KEY) !== "off";
}

function showSoundSetting() {
  const button = $("sound-toggle");
  button.textContent = soundOn() ? "Sound on" : "Sound off";
  button.setAttribute("aria-pressed", String(soundOn()));
}

// Browsers only play sound after somebody clicked on the page; every click unlocks it.
function unlockAudio() {
  try {
    audio = audio || new AudioContext();
    if (audio.state === "suspended") audio.resume();
  } catch { /* no sound in this browser */ }
}
document.addEventListener("click", unlockAudio);

// True when it played; false when the browser does not allow sound yet.
function beep(urgent) {
  if (!soundOn()) return true;
  if (!audio || audio.state !== "running") return false;
  const tones = urgent ? [880, 660, 880, 660] : [740, 990];
  tones.forEach((frequency, i) => {
    const tone = audio.createOscillator();
    const volume = audio.createGain();
    const at = audio.currentTime + i * 0.22;
    tone.frequency.value = frequency;
    volume.gain.setValueAtTime(0.0001, at);
    volume.gain.exponentialRampToValueAtTime(0.25, at + 0.02);
    volume.gain.exponentialRampToValueAtTime(0.0001, at + 0.2);
    tone.connect(volume).connect(audio.destination);
    tone.start(at);
    tone.stop(at + 0.21);
  });
  return true;
}

$("sound-toggle").addEventListener("click", () => {
  localStorage.setItem(SOUND_KEY, soundOn() ? "off" : "on");
  showSoundSetting();
  if (soundOn()) beep(false);
});

function startAlerts() {
  if (alerting) return;
  // Alerts of the last minute are not shown as pop-ups when the page opens; they are in the list.
  alerting = { since: new Date(Date.now() - 60_000).toISOString(), seen: new Set(), timer: 0, unread: 0, first: true };
  showUnread();
  pollAlerts(alerting);
}

function stopAlerts() {
  if (!alerting) return;
  clearTimeout(alerting.timer);
  alerting = null;
  $("toasts").replaceChildren();
}

async function pollAlerts(state) {
  if (alerting !== state) return;
  try {
    // A minute back from the last look: an event is saved with the time its saving began.
    const since = new Date(new Date(state.since).getTime() - 60_000).toISOString();
    const answer = await api(`/dashboard/api/alerts?since=${encodeURIComponent(since)}`);
    if (alerting !== state) return;
    state.since = answer.now;
    const fresh = answer.alerts.filter((alert) => !state.seen.has(alert.event_id)).reverse();
    for (const alert of fresh) {
      state.seen.add(alert.event_id);
      if (state.first) continue;
      state.unread += 1;
      showToast(alert);
    }
    state.first = false;
    showUnread();
  } catch (error) {
    if (error.status === 401 || alerting !== state) return;
  }
  state.timer = setTimeout(() => pollAlerts(state), ALERT_POLL_MS);
}

function showUnread() {
  const badge = $("alerts-count");
  const count = alerting ? alerting.unread : 0;
  badge.hidden = $("nav-alerts-count").hidden = !count;
  badge.textContent = $("nav-alerts-count").textContent = String(count);
  $("alerts-open").setAttribute("aria-label", count ? `Alerts, ${count} new` : "Alerts");
}

// What an alert is headed with: the most urgent of its people, or its first animal or thing that asked for it.
function alertHead(alert) {
  const thing = alert.thing_alerts?.[0];
  if (alert.alert_by === "things" && thing) return { main: "thing", name: thing.category_name || thingName(thing), tone: "thing" };
  const main = alert.categories[0];
  return { main, name: categoryName(main), tone: BUILT_IN_GROUPS.includes(main) || main === "known" || main === "unknown" ? main : "custom" };
}

function showToast(alert) {
  const { main, name: headName, tone } = alertHead(alert);
  if (main !== "thing" && !["known", "unknown"].includes(main) && !groupOf(main)) loadGroups().catch(() => {});  // a group added since
  const named = alert.people.find((p) => !p.rejected && p.display_name);
  const camera = el("span", { class: "face-box" });
  if (alert.has_photo) {
    apiBlob(`/dashboard/api/events/${alert.event_id}/photo?size=small`)
      .then((blob) => camera.replaceChildren(el("img", { src: URL.createObjectURL(blob), alt: "Camera photo" })))
      .catch(() => camera.replaceChildren("Photo deleted"));
  } else {
    camera.append("No photo");
  }
  const sides = [el("figure", {}, camera, el("figcaption", {}, "Camera"))];
  if (named) {
    const registered = el("span", { class: "face-box empty" }, "No registered photo");
    personPhoto(named).then((url) => {
      if (url) registered.replaceChildren(el("img", { src: url, alt: `Registered photo of ${named.display_name}` }));
    });
    sides.push(el("figure", {}, registered, el("figcaption", {}, "Registered")));
  }
  const toast = el("div", { class: `toast ${tone}`, role: "alert" },
    el("div", { class: "toast-head" },
      el("strong", {}, headName),
      el("span", { class: "muted" }, `${alert.camera_name} · ${timeOfDay.format(new Date(alert.observed_at))}`)),
    el("p", {}, eventTitle(alert)),
    el("div", { class: "faces-side" }, ...sides),
    el("div", { class: "row" },
      el("button", { class: "primary", onclick: () => { close(); openEvent(alert); } }, "Open"),
      el("button", { class: "quiet", onclick: () => close() }, "Dismiss")));
  function close() {
    toast.remove();
  }
  $("toasts").prepend(toast);
  while ($("toasts").children.length > 4) $("toasts").lastElementChild.remove();
  // A blocked person stays on screen until somebody dismisses it.
  if (main !== "blocked") setTimeout(close, 60_000);
  if (alert.sound && !beep(main === "blocked")) {
    toast.insertBefore(el("p", { class: "muted small" }, "No sound: the browser plays sound only after a click on this page."), toast.lastElementChild);
  }
}


$("alerts-open").addEventListener("click", async () => {
  if (alerting) alerting.unread = 0;
  showUnread();
  const dialog = $("alerts-dialog");
  $("alerts-list").replaceChildren();
  say("alerts-message", "Loading…");
  dialog.showModal();
  const midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  try {
    const answer = await api(`/dashboard/api/alerts?since=${encodeURIComponent(midnight.toISOString())}&limit=100`);
    say("alerts-message", answer.alerts.length ? "" : "No alerts today.");
    $("alerts-list").replaceChildren(...answer.alerts.map((alert) => {
      const card = eventCard(alert);
      const { name: headName, tone } = alertHead(alert);
      card.querySelector(".chips").prepend(el("span", { class: `chip category ${tone}` }, headName));
      card.addEventListener("click", () => dialog.close(), { capture: true });
      return card;
    }));
  } catch (error) {
    say("alerts-message", explain(error), "error");
  }
});

$("alerts-close").addEventListener("click", () => $("alerts-dialog").close());

// ---- Settings ----

let settingsShown = null;

async function loadSettings() {
  say("settings-message", "Loading…");
  try {
    settingsShown = await api("/dashboard/api/settings");
  } catch (error) {
    return say("settings-message", explain(error), "error");
  }
  fillSettings(settingsShown, settingsShown);
  say("settings-message", "");
}

function fillSettings(values, info) {
  if (info.groups) {
    groupList = info.groups;
    fillGroupChoices();
    fillGroups();
  }
  const rows = [
    ...groupList.map((group) => [group.key, group.name, group]),
    ["known", "Known person, in no group", null],
    ["unknown", "Unknown person", null],
  ];
  // A hidden group's rules are kept, but none applies: shown, not changeable, until it is shown again.
  $("settings-alerts").replaceChildren(...rows.map(([category, label, group]) => el("tr", {},
    el("th", { scope: "row" }, label, group?.hidden ? el("span", { class: "muted small" }, " · hidden: no alerts") : ""),
    ...["popup", "sound", "send"].map((rule) => {
      const box = el("input", { type: "checkbox", "data-category": category, "data-rule": rule,
        "aria-label": `${label}: ${{ popup: "pop-up", sound: "sound", send: "send alert" }[rule]}` });
      box.checked = Boolean(group ? group[rule] : values.alerts[category]?.[rule]);
      box.disabled = !can("admin") || Boolean(group?.hidden);
      return el("td", {}, box);
    }))));
  if (values.thing_alerts && info.thing_catalogue) fillThingRules(values.thing_alerts, info.thing_catalogue);
  $("settings-match").value = Math.round(values.match_min_similarity * 100);
  $("settings-days").value = values.frame_retention_days;
  $("settings-unknown").value = values.unknown_retention_days;
  $("settings-unknown-env").textContent = String(info.environment.unknown_retention_days);
  $("settings-match-env").textContent = percent(info.environment.match_min_similarity);
  $("settings-days-env").textContent = String(info.environment.frame_retention_days);
  const fixed = info.fixed;
  const onlyLogged = fixed.notification_channel === "log";
  $("settings-channel").textContent = onlyLogged
    ? "the server's log (no message goes out yet: there is no SMS, email or app channel)"
    : `${fixed.notification_channel} (${fixed.notification_destination})`;
  $("settings-fixed").replaceChildren(...[
    ["Alerts are sent by", onlyLogged ? "Server log only" : fixed.notification_channel],
    ["Alerts are sent to", onlyLogged ? "Nobody yet" : fixed.notification_destination],
    ["Recognition model", fixed.recognition_model],
    ["Most registration photos per person", String(fixed.max_photos_per_person)],
  ].flatMap(([term, value]) => [el("dt", {}, term), el("dd", {}, value)]));
}

// A pop-up with sound only makes sense with the pop-up: ticking sound ticks it too.
$("settings-alerts").addEventListener("change", (event) => {
  const box = event.target;
  const row = box.closest("tr");
  const get = (rule) => row.querySelector(`[data-rule=${rule}]`);
  if (box.dataset.rule === "sound" && box.checked) get("popup").checked = true;
  if (box.dataset.rule === "popup" && !box.checked) get("sound").checked = false;
});

async function saveSettings(body, done) {
  say("settings-message", "Saving…");
  try {
    settingsShown = await api("/dashboard/api/settings", body === null
      ? { method: "DELETE" }
      : { method: "PUT", body: JSON.stringify(body) });
  } catch (error) {
    return say("settings-message", explain(error), "error");
  }
  fillSettings(settingsShown, settingsShown);
  say("settings-message", done, "success");
}

$("settings-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const alerts = {};
  for (const box of $("settings-alerts").querySelectorAll("input:not(:disabled)")) {
    (alerts[box.dataset.category] ||= {})[box.dataset.rule] = box.checked;
  }
  saveSettings({
    alerts,
    ...(can("admin") && $("settings-things").children.length ? { thing_alerts: thingRulesChosen() } : {}),
    match_min_similarity: Number($("settings-match").value) / 100,
    frame_retention_days: Number($("settings-days").value),
    unknown_retention_days: Number($("settings-unknown").value),
  }, "Saved. It applies to every camera within a few seconds.");
});

// ---- Animals and things (Settings) ----

const THING_FLAGS = ["popup", "sound", "send", "ignore"];
const THING_FLAG_NAMES = { popup: "pop-up", sound: "sound", send: "send alert", ignore: "ignore" };

// A row of the rules: four ticks. A kind's row follows its category's until one of its ticks is changed.
function thingRuleRow(kind, label, rules, extra) {
  const row = el("tr", { class: kind.category ? "kind-row" : "category-row" });
  Object.assign(row.dataset, kind, { name: label });
  row.append(el("th", { scope: "row" }, extra ? el("div", { class: "row" }, label, ...extra) : label),
    ...THING_FLAGS.map((flag) => {
      const box = el("input", { type: "checkbox", "data-flag": flag, "aria-label": `${label}: ${THING_FLAG_NAMES[flag]}` });
      box.checked = Boolean(rules[flag]);
      box.disabled = !can("admin");
      return el("td", {}, box);
    }));
  showIgnored(row);
  return row;
}

function rowRules(row) {
  return Object.fromEntries(THING_FLAGS.map((flag) => [flag, row.querySelector(`[data-flag=${flag}]`).checked]));
}

function setRowRules(row, rules) {
  for (const flag of THING_FLAGS) row.querySelector(`[data-flag=${flag}]`).checked = Boolean(rules[flag]);
  showIgnored(row);
}

// An ignored row raises nothing: its other ticks are cleared and cannot be ticked.
function showIgnored(row) {
  const ignore = row.querySelector("[data-flag=ignore]").checked;
  row.classList.toggle("ignored", ignore);
  for (const flag of ["popup", "sound", "send"]) {
    const box = row.querySelector(`[data-flag=${flag}]`);
    if (ignore) box.checked = false;
    box.disabled = ignore || !can("admin");
  }
}

function fillThingRules(set, catalogue) {
  const rows = [];
  for (const category of catalogue) {
    const own = category.kinds.filter((kind) => set.kinds[kind.key]);
    const toggle = el("button", { type: "button", class: "quiet kinds-toggle", "aria-expanded": "false",
      "aria-label": `Kinds of ${category.name.toLowerCase()}` }, `Kinds (${category.kinds.length})`);
    const note = el("span", { class: "note" }, ownNote(own.length));
    const head = thingRuleRow({ category_key: category.key }, category.name, set.categories[category.key], [toggle, note]);
    rows.push(head);
    const kinds = category.kinds.map((kind) => {
      const row = thingRuleRow({ category: category.key, kind: kind.key }, thingName(kind),
        set.kinds[kind.key] || set.categories[category.key]);
      row.hidden = true;
      markOwn(row, Boolean(set.kinds[kind.key]), category.name);  // its category's name, for the button
      return row;
    });
    toggle.addEventListener("click", () => {
      const open = toggle.getAttribute("aria-expanded") !== "true";
      toggle.setAttribute("aria-expanded", String(open));
      for (const row of kinds) row.hidden = !open;
    });
    rows.push(...kinds);
  }
  $("settings-things").replaceChildren(...rows);
}

function ownNote(count) {
  return count ? `${count} ${count === 1 ? "kind has" : "kinds have"} own rules` : "";
}

// Whether a kind has rules of its own; if so, a button puts it back to its category's.
function markOwn(row, own, categoryName) {
  row.classList.toggle("own", own);
  row.dataset.own = own ? "1" : "";
  const th = row.querySelector("th");
  th.querySelector(".follow")?.remove();
  if (own && can("admin")) {
    th.append(" ", el("button", { type: "button", class: "quiet follow",
      "aria-label": `${row.dataset.name}: follow ${categoryName.toLowerCase()} again` }, `Like ${categoryName.toLowerCase()}`));
  }
}

function categoryRow(key) {
  return $("settings-things").querySelector(`tr.category-row[data-category_key="${key}"]`);
}

function kindRows(key) {
  return [...$("settings-things").querySelectorAll(`tr.kind-row[data-category="${key}"]`)];
}

function refreshOwnNote(key) {
  categoryRow(key).querySelector(".note").textContent = ownNote(kindRows(key).filter((row) => row.dataset.own).length);
}

$("settings-things").addEventListener("change", (event) => {
  const box = event.target;
  const row = box.closest("tr");
  const get = (flag) => row.querySelector(`[data-flag=${flag}]`);
  // As for people: a sound comes with the pop-up.
  if (box.dataset.flag === "sound" && box.checked) get("popup").checked = true;
  if (box.dataset.flag === "popup" && !box.checked) get("sound").checked = false;
  showIgnored(row);
  if (row.classList.contains("category-row")) {
    const rules = rowRules(row);
    for (const kind of kindRows(row.dataset.category_key)) if (!kind.dataset.own) setRowRules(kind, rules);
  } else {
    const head = categoryRow(row.dataset.category);
    markOwn(row, THING_FLAGS.some((flag) => rowRules(row)[flag] !== rowRules(head)[flag]), head.dataset.name);
    refreshOwnNote(row.dataset.category);
  }
});

$("settings-things").addEventListener("click", (event) => {
  const button = event.target.closest(".follow");
  if (!button) return;
  const row = button.closest("tr");
  const head = categoryRow(row.dataset.category);
  setRowRules(row, rowRules(head));
  markOwn(row, false, "");
  refreshOwnNote(row.dataset.category);
});

// The rules as ticked: every category's, and each kind's own (null: it follows its category).
function thingRulesChosen() {
  const categories = {};
  const kinds = {};
  for (const row of $("settings-things").querySelectorAll("tr.category-row")) categories[row.dataset.category_key] = rowRules(row);
  for (const row of $("settings-things").querySelectorAll("tr.kind-row")) kinds[row.dataset.kind] = row.dataset.own ? rowRules(row) : null;
  return { categories, kinds };
}

// ---- Groups (Settings) ----

function fillGroups() {
  const admin = can("admin");
  const last = groupList.length - 1;
  $("groups-list").replaceChildren(...groupList.map((group, index) => {
    const name = el("input", { type: "text", value: group.name, maxlength: "40", "aria-label": `Name of the group ${group.name}` });
    name.disabled = !admin;
    name.addEventListener("change", () => {
      const wanted = name.value.trim();
      if (!wanted || wanted === group.name) { name.value = group.name; return; }
      changeGroups(`/dashboard/api/groups/${group.key}`, "PATCH", { name: wanted }, `Renamed to ${wanted}.`);
    });
    const order = el("span", { class: "order" });
    if (!group.first) {
      const up = el("button", { type: "button", class: "quiet", "aria-label": `Move ${group.name} up` }, "↑");
      const down = el("button", { type: "button", class: "quiet", "aria-label": `Move ${group.name} down` }, "↓");
      up.disabled = !admin || index <= 1;  // Blocked stays first
      down.disabled = !admin || index >= last;
      up.addEventListener("click", () => changeGroups(`/dashboard/api/groups/${group.key}`, "PATCH", { position: index - 1 }, `${group.name} moved up.`));
      down.addEventListener("click", () => changeGroups(`/dashboard/api/groups/${group.key}`, "PATCH", { position: index + 1 }, `${group.name} moved down.`));
      order.append(up, down);
    } else {
      order.append(el("span", { class: "muted small" }, "always first"));
    }
    const hidden = el("input", { type: "checkbox", "aria-label": `Hide ${group.name}` });
    hidden.checked = group.hidden;
    hidden.disabled = !admin || group.first;  // Blocked is never hidden
    hidden.addEventListener("change", () => changeGroups(`/dashboard/api/groups/${group.key}`, "PATCH", { hidden: hidden.checked },
      hidden.checked ? `${group.name} is hidden: no alerts, and left out of Activity, the overview and the live view.` : `${group.name} is shown again.`));
    const actions = el("td", { class: "actions" });
    if (!group.first) {
      const remove = el("button", { type: "button", class: "quiet", "data-needs": "admin" }, "Delete");
      remove.addEventListener("click", () => {
        const who = group.members === 1 ? "Its 1 person stays" : `Its ${group.members} people stay`;
        if (!window.confirm(`Delete the group ${group.name}? ${who} in their other groups, or in none. Their visits are kept.`)) return;
        changeGroups(`/dashboard/api/groups/${group.key}`, "DELETE", null, `${group.name} deleted.`);
      });
      actions.append(remove);
    }
    return el("tr", {}, el("td", {}, name), el("td", {}, String(group.members)), el("td", {}, order), el("td", {}, hidden), actions);
  }));
}

async function changeGroups(path, method, body, done) {
  say("groups-message", "Saving…");
  try {
    groupList = await api(path, body === null ? { method } : { method, body: JSON.stringify(body) });
  } catch (error) {
    fillGroups();  // as they are on the server
    return say("groups-message", explain(error), "error");
  }
  fillGroupChoices();
  say("groups-message", done, "success");
  listsChanged = true;
  await loadSettings();  // the alert rules follow the groups
  say("groups-message", done, "success");
}

$("group-add").addEventListener("submit", (event) => {
  event.preventDefault();
  const name = $("group-add-name").value.trim();
  if (!name) return;
  changeGroups("/dashboard/api/groups", "POST", { name }, `${name} added at the end of the list. Put people in it on the People page.`)
    .then(() => { if (groupList.some((group) => group.name === name)) $("group-add-name").value = ""; });
});

// The menu of Settings' sections: goes to one, and shows which one is on screen.
for (const button of document.querySelectorAll(".settings-nav [data-section]")) {
  button.addEventListener("click", () => $(button.dataset.section).scrollIntoView({
    behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" }));
}
if ("IntersectionObserver" in window) {
  const sectionWatcher = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      for (const button of document.querySelectorAll(".settings-nav [data-section]")) {
        button.classList.toggle("here", button.dataset.section === entry.target.id);
      }
    }
  }, { rootMargin: "-80px 0px -60% 0px" });
  for (const section of document.querySelectorAll("#settings-form > section")) sectionWatcher.observe(section);
}

// Removes the changes, so that a later change of the server's .env file applies again.
$("settings-reset").addEventListener("click", () => saveSettings(null, "The server's values are used again."));

// ---- Search by photo ----

// Activity's Find by photo: the visits with a face like the photo's, among those the filters show.
let photoSearch = null;  // { bitmap, blob } of the photo searched with, while Activity shows its results
let photoAsked = 0;

$("search-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  let prepared;
  try {
    prepared = await toJpeg(file);
  } catch {
    return say("search-message", "This file cannot be opened as a photo.", "error");
  }
  photoSearch = prepared;
  if (currentTab !== "history") openTab("history");  // which searches with it
  else runPhotoSearch();
});

$("search-clear").addEventListener("click", () => { photoSearch = null; loadHistory(); });

// From the sidebar: Activity, then the photo to search with.
$("nav-search").addEventListener("click", () => {
  showNav(false);
  if (currentTab !== "history") openTab("history");
  $("search-file").click();
});

// The filters in use, by the chips that show them (without the photo's own).
function filtersInUse() {
  return [...$("history-chips").querySelectorAll(".filter-chip")].map((chip) => chip.firstChild.textContent)
    .filter((text) => text !== "Face like your photo");
}

async function runPhotoSearch() {
  const prepared = photoSearch;
  if (!prepared) return loadHistory();
  const mine = ++photoAsked;
  historyAsked++;  // a list still loading is no longer wanted
  await fillFilterChoices().catch(() => {});  // the groups and cameras to choose from, on a first visit
  if (mine !== photoAsked) return;
  showHistoryChips();
  showPersonCard();
  $("history-list").hidden = true;
  say("history-message", "");
  say("search-message", "Searching for faces like this one…");
  const form = new FormData();
  form.append("frame", prepared.blob, "photo.jpg");
  // No filter chosen: every visit, the hidden groups' too, as the search has always looked.
  const used = filtersInUse();
  const query = historyQuery();
  if (used.length) query.set("filtered", "true");
  let result;
  try {
    result = await api(`/dashboard/api/search?${query}`, { method: "POST", body: form });
  } catch (error) {
    if (mine === photoAsked) say("search-message", explain(error), "error");
    return;
  }
  if (mine !== photoAsked || photoSearch !== prepared) return;
  const crop = $("search-face");
  const g = crop.getContext("2d");
  g.clearRect(0, 0, crop.width, crop.height);
  if (result.face_box) g.drawImage(faceCrop(prepared.bitmap, result.face_box, crop.width), 0, 0);
  $("search-scope").textContent = used.length
    ? `Searched with your filters: ${used.join(", ")}.` : "Searched in every visit. The filters above narrow it.";
  const likeness = (item) => `${percent(item.similarity)} match · ${item.likely ? "probably the same person" : "possibly"}`;
  $("search-people").replaceChildren(...(result.people.length ? result.people.map((person) => {
    const line = el("li", { class: `${person.likely ? "known" : "unclear"} pick` },
      el("span", { class: "who" }, avatar(person), el("strong", {}, person.display_name)),
      el("span", { class: "detail" }, likeness(person)),
      el("button", { type: "button", class: "quiet small-button", onclick: () => choosePerson(person) }, "Their history"));
    return line;
  }) : [el("li", { class: "muted" }, "Nobody known looks like this.")]));
  const scale = `A match says how alike two faces are. "Probably" is ${percent(result.match_min_similarity)} or more, the match needed to name somebody; "possibly" is down to ${percent(result.lowest_shown)}.`;
  $("search-hint").textContent = result.events.length
    ? `${result.events.length} visit${result.events.length === 1 ? "" : "s"}, the best match first. ${scale}`
    : `No visit with these filters has a face like this. Only visits recorded since search by photo was added can be searched. ${scale}`;
  searchShown = {};
  forgetSearchPictures();
  const moment = $("search-moment");
  moment.hidden = true;
  $("search-result").append(moment);  // out of the visits that are about to be replaced
  $("search-events").replaceChildren(...result.events.map((row) => {
    const card = eventCard(row);
    card.querySelector(".chips").append(el("span", { class: `chip ${row.likely ? "known" : ""}` }, likeness(row)));
    // When on screen: not for a photo, which is one moment.
    return row.seen && row.seen.visit_frames !== 1 ? el("div", { class: "search-hit" }, card, searchSeen(row)) : card;
  }));
  $("search-result").hidden = false;
  const several = result.faces_in_photo > 1 ? ` The photo has ${result.faces_in_photo} faces; the largest was used.` : "";
  say("search-message", (result.events.length || result.people.length ? "" : "No face matched.") + several);
}

// When the person whose face matched was on screen in a visit, with their face at each time.
let searchShown = null;
let searchUrls = [];

function forgetSearchPictures() {
  for (const url of searchUrls) URL.revokeObjectURL(url);
  searchUrls = [];
}

function searchSeen(row) {
  const seen = row.seen;
  const who = seen.display_name || "This face";
  const times = seen.segments.length;
  const frames = seen.visit_frames ? ` of ${seen.visit_frames}` : "";
  const moments = el("div", { class: "moments" });
  const snaps = el("div", { class: "snaps" });
  const box = el("div", { class: "search-seen" },
    el("span", {}, `On screen ${times} time${times === 1 ? "" : "s"}, in ${seen.frames} frame${seen.frames === 1 ? "" : "s"}${frames}, ` +
      `from ${clock(seen.first_ms)} to ${clock(seen.last_ms)} after the visit's first frame:`),
    moments, snaps);
  const hit = () => box.parentElement;
  seen.segments.forEach((segment, i) => {
    if (!segment.best) return;
    const open = (button) => showSearchMoment(row, segment.best, button, hit());
    const time = el("button", { class: "quiet", "aria-label": `Show ${who} at ${stretchText(segment)}` }, stretchText(segment));
    time.addEventListener("click", () => open(time));
    moments.append(time);
    if (i >= MAX_SNAPSHOTS) return;
    const holder = el("span", { class: "missing" }, "…");
    const face = el("button", { title: `${who} at ${clock(segment.best.offset_ms)}` }, holder,
      el("span", { class: "when" }, clock(segment.best.offset_ms)));
    face.addEventListener("click", () => open(face));
    snaps.append(face);
    const mine = searchShown;
    loadFace(holder, `/dashboard/api/events/${row.event_id}/frames/${segment.best.frame}/photo?track=${encodeURIComponent(seen.track_id)}`,
      `${who} at ${clock(segment.best.offset_ms)}`, () => searchShown === mine, () => searchUrls);
  });
  return box;
}

async function showSearchMoment(row, sighting, button, hit) {
  const click = ++momentClicks;
  for (const chosen of document.querySelectorAll("#search-events .chosen")) chosen.classList.remove("chosen");
  button.classList.add("chosen");
  const figure = $("search-moment");
  const caption = $("search-moment-caption");
  hit.append(figure);
  figure.hidden = false;
  const seen = row.seen;
  const frames = seen.visit_frames ? ` of ${seen.visit_frames}` : "";
  const words = `${clock(sighting.offset_ms)} after the visit's first frame · frame ${sighting.frame + 1}${frames} · ` +
    `${fullTime.format(new Date(sighting.timestamp_ms))} by the camera's clock`;
  caption.textContent = "Loading the frame…";
  const mine = searchShown;
  let bitmap;
  try {
    bitmap = await createImageBitmap(await apiBlob(`/dashboard/api/events/${row.event_id}/frames/${sighting.frame}/photo`));
  } catch (error) {
    if (click === momentClicks) caption.textContent = `${words}. ${error instanceof ApiError ? explain(error) : "This frame cannot be shown."}`;
    return;
  }
  if (searchShown !== mine || click !== momentClicks) return;
  const canvas = $("search-moment-canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const g = canvas.getContext("2d");
  g.drawImage(bitmap, 0, 0);
  const name = seen.display_name || "This face";
  drawBoxes(g, bitmap.width, bitmap.height, [{ bbox: sighting.bbox, matched: Boolean(seen.identity_id), clear: sighting.clear,
    display_name: name, similarity: seen.identity_id ? sighting.similarity : null }], () => name);
  caption.textContent = words;
  figure.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

// ---- Accounts ----

function firstPassword() {
  // Easy to read out: no 0/O or 1/l.
  const letters = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const bytes = crypto.getRandomValues(new Uint8Array(14));
  return Array.from(bytes, (b) => letters[b % letters.length]).join("");
}

async function loadUsers() {
  let users;
  try {
    users = await api("/dashboard/api/users");
  } catch (error) {
    return say("user-message", explain(error), "error");
  }
  if (!users.length) {
    return $("users").replaceChildren(el("tr", {}, el("td", { colspan: "6", class: "muted" },
      "No accounts yet. Add one for each person who uses the dashboard; the access key is for setting up only.")));
  }
  $("users").replaceChildren(...users.map((user) => {
    const role = el("select", { "aria-label": `Role of ${user.display_name}` },
      ...Object.entries(ROLE_NAMES).map(([value, label]) => el("option", { value }, label)));
    role.value = user.role;
    role.addEventListener("change", () => changeUser(user, { role: role.value },
      `${user.display_name} is now ${ROLE_NAMES[role.value].toLowerCase()}. They sign in again to use it.`, () => { role.value = user.role; }));
    return el("tr", { class: user.active ? "" : "muted" },
      el("td", {}, el("strong", {}, user.display_name)),
      el("td", {}, user.username),
      el("td", {}, role),
      timeCell(user.last_sign_in_at),
      el("td", {}, !user.active ? "Switched off" : user.must_change_password ? "First password not changed yet" : "Active"),
      el("td", { class: "actions" },
        el("button", { class: "quiet", onclick: () => newPasswordFor(user) }, "New password"),
        el("button", { class: "quiet", onclick: () => changeUser(user, { active: !user.active },
          user.active ? `${user.display_name} cannot sign in any more.` : `${user.display_name} can sign in again.`) },
          user.active ? "Switch off" : "Switch on")));
  }));
}

async function changeUser(user, change, done, undo = () => {}) {
  try {
    await api(`/dashboard/api/users/${user.user_id}`, { method: "PATCH", body: JSON.stringify(change) });
    say("user-message", done, "success");
  } catch (error) {
    undo();
    say("user-message", explain(error), "error");
  }
  loadUsers();
}

async function newPasswordFor(user) {
  if (!window.confirm(`Give ${user.display_name} a new first password? Their current one stops working, and they are signed out.`)) return;
  const password = firstPassword();
  try {
    await api(`/dashboard/api/users/${user.user_id}/password`, { method: "POST", body: JSON.stringify({ password }) });
    say("user-message", `First password for ${user.username}: ${password}  Give it to them yourself; they choose their own at the next sign-in. It is not shown again.`, "success");
  } catch (error) {
    say("user-message", explain(error), "error");
  }
  loadUsers();
}

$("user-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const user = await api("/dashboard/api/users", { method: "POST", body: JSON.stringify({
      username: $("user-username").value.trim(), display_name: $("user-name").value.trim(),
      role: $("user-role").value, password: $("user-password").value,
    }) });
    say("user-message", `Account ${user.username} added, as ${ROLE_NAMES[user.role].toLowerCase()}. Give them the first password yourself; they choose their own when they first sign in.`, "success");
    $("user-form").reset();
  } catch (error) {
    say("user-message", explain(error), "error");
  }
  loadUsers();
});

// ---- Access record ----

const ACTIONS = [
  [/^sign in$/, "Signed in"],
  [/^sign out$/, "Signed out"],
  [/^add administrator$/, "Added an administrator on the server"],
  [/^GET \/dashboard\/api\/events\/\{event_id\}\/photo$/, "Looked at a visit's photo"],
  [/^GET \/dashboard\/api\/events\/\{event_id\}\/frames\/\{frame\}\/photo$/, "Looked at a frame of a visit"],
  [/^GET \/dashboard\/api\/events\.csv$/, "Downloaded activity as a spreadsheet"],
  [/^GET \/dashboard\/api\/events$/, "Looked at the list of visits"],
  [/^GET \/dashboard\/api\/access-log$/, "Looked at the access record"],
  [/^GET \/dashboard\/api\/people\/\{identity_id\}\/consent$/, "Looked at a consent record"],
  [/^POST \/dashboard\/api\/people\/\{identity_id\}\/consent$/, "Recorded consent"],
  [/^POST \/dashboard\/api\/people\/import$/, "Added people from a ZIP"],
  [/^POST \/dashboard\/api\/search$/, "Searched by photo"],
  [/^PUT \/dashboard\/api\/people\/\{identity_id\}\/group$/, "Changed a person's group"],
  [/^PUT \/dashboard\/api\/people\/\{identity_id\}\/groups$/, "Changed a person's groups"],
  [/^PUT \/dashboard\/api\/people\/\{identity_id\}\/groups\/\{key\}$/, "Put a person in a group"],
  [/^DELETE \/dashboard\/api\/people\/\{identity_id\}\/groups\/\{key\}$/, "Took a person out of a group"],
  [/^POST \/dashboard\/api\/groups$/, "Added a group"],
  [/^PATCH \/dashboard\/api\/groups\/\{key\}$/, "Changed a group"],
  [/^DELETE \/dashboard\/api\/groups\/\{key\}$/, "Deleted a group"],
  [/^(PUT|DELETE) \/dashboard\/api\/settings$/, "Changed the settings"],
  [/^POST \/dashboard\/api\/users$/, "Added an account"],
  [/^PATCH \/dashboard\/api\/users\/\{user_id\}$/, "Changed an account"],
  [/^POST \/dashboard\/api\/users\/\{user_id\}\/password$/, "Gave an account a new password"],
  [/^POST \/dashboard\/api\/me\/password$/, "Changed their own password"],
  [/^DELETE \/identities\/\{identity_id\}$/, "Removed a person"],
  [/^POST \/identities\/register$/, "Added a person"],
  [/^POST \/identities\/\{identity_id\}\/enroll$/, "Added a photo of a person"],
  [/^POST \/dashboard\/api\/(live|events\/\{event_id\})\/register$/, "Added a person from a photo"],
  [/^(PUT|DELETE) \/dashboard\/api\/events\/\{event_id\}\/wrong/, "Corrected a name on a visit"],
  [/^(PUT|DELETE) \/dashboard\/api\/events\/\{event_id\}\/done$/, "Marked a visit as reviewed, or not"],
  [/^POST \/dashboard\/api\/photo$/, "Checked a photo"],
  [/^POST \/dashboard\/api\/video$/, "Checked a video"],
  [/^POST \/dashboard\/api\/events\/\{event_id\}\/compare$/, "Compared photos with a video"],
];

function actionWords(row) {
  const found = ACTIONS.find(([pattern]) => pattern.test(row.action));
  return found ? found[1] : row.action;
}

function outcomeWords(outcome) {
  if (outcome === "ok") return "Done";
  if (outcome === "refused: role") return "Refused: not allowed for their role";
  if (outcome === "refused: wrong name or password") return "Refused: wrong name or password";
  const failed = /^failed (\d+)$/.exec(outcome);
  return failed ? `Did not work (${failed[1]})` : outcome;
}

function accessDetail(row) {
  const parts = [];
  if (row.target) parts.push(row.target);
  if (row.detail) parts.push(Object.entries(row.detail).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", "));
  return parts.join(" · ");
}

let accessShown = 0;

async function loadAccess({ more = false } = {}) {
  const query = new URLSearchParams({ limit: String(PAGE), offset: String(more ? accessShown : 0) });
  if ($("access-actor").value.trim()) query.set("actor", $("access-actor").value.trim());
  if ($("access-since").value) query.set("since", new Date($("access-since").value + "T00:00").toISOString());
  if ($("access-until").value) {
    const until = new Date($("access-until").value + "T00:00");
    until.setDate(until.getDate() + 1);
    query.set("until", until.toISOString());
  }
  if ($("access-changes").checked) query.set("changes_only", "true");
  let rows;
  try {
    rows = await api(`/dashboard/api/access-log?${query}`);
  } catch (error) {
    return say("access-message", explain(error), "error");
  }
  const lines = rows.map((row) => el("tr", { class: row.outcome === "ok" ? "" : "refused" },
    timeCell(row.at),
    el("td", {}, el("strong", {}, row.actor), row.role ? el("span", { class: "muted" }, ` ${ROLE_NAMES[row.role] || row.role}`) : null),
    el("td", {}, actionWords(row), el("span", { class: "detail small" }, accessDetail(row))),
    el("td", {}, outcomeWords(row.outcome)),
    el("td", { class: "muted" }, row.address || "")));
  if (more) $("access").append(...lines);
  else $("access").replaceChildren(...lines);
  accessShown = (more ? accessShown : 0) + rows.length;
  $("access-more").hidden = rows.length < PAGE;
  say("access-message", accessShown ? "" : "Nothing recorded for this choice.");
}

$("access-filters").addEventListener("change", () => loadAccess());
$("access-filters").addEventListener("submit", (event) => { event.preventDefault(); loadAccess(); });
$("access-filters").addEventListener("reset", () => setTimeout(() => loadAccess()));
$("access-refresh").addEventListener("click", () => loadAccess());
$("access-more").addEventListener("click", () => loadAccess({ more: true }));

showHealth();
setInterval(showHealth, 10000);
start();
