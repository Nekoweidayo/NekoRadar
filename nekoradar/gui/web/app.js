/* NekoRadar UI. Plain JS; talks to Python through window.pywebview.api. */
"use strict";

// ------------------------------------------------------------------ helpers
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") for (const [sk, sv] of Object.entries(v)) {
      if (sk.startsWith("--")) el.style.setProperty(sk, sv); else el.style[sk] = sv;
    }
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const ICONS = {
  download: '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
  tag: '<path d="M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8Z"/><circle cx="7.5" cy="7.5" r="1.5"/>',
  filter: '<path d="M3 5h18M6 12h12M10 19h4"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  gift: '<rect x="3" y="8" width="18" height="4" rx="1"/><path d="M12 8v13M5 12v9h14v-9M7.5 8a2.5 2.5 0 1 1 0-5C10 3 12 8 12 8s2-5 4.5-5a2.5 2.5 0 1 1 0 5"/>',
  star: '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3l-5.6 2.9 1.1-6.2L3 9.6l6.2-.9Z"/>',
  heart: '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.6a5.5 5.5 0 0 0 0-7.8Z"/>',
  coin: '<circle cx="12" cy="12" r="9"/><path d="M15 9.5c-.5-1-1.6-1.5-3-1.5-1.7 0-3 .9-3 2s1.3 1.7 3 2 3 .9 3 2-1.3 2-3 2c-1.4 0-2.5-.5-3-1.5M12 6v2M12 16v2"/>',
  down: '<path d="m3 7 6 6 4-4 8 8M21 11v6h-6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  refresh: '<path d="M21 12a9 9 0 0 1-15.5 6.3L3 16M3 12a9 9 0 0 1 15.5-6.3L21 8M21 3v5h-5M3 21v-5h5"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  chev: '<path d="m9 6 6 6-6 6"/>',
  alert: '<path d="M12 4 2.8 19.5h18.4L12 4Z"/><path d="M12 10v4.5M12 17.2v.3"/>',
  sliders: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  discord: '<path d="M8 17c-2 0-4-1-5-2 0-4 1-8 3-10 1-.5 2.5-1 3.5-1l.5 1h4l.5-1c1 0 2.5.5 3.5 1 2 2 3 6 3 10-1 1-3 2-5 2l-1-2M9 13h.01M15 13h.01"/>',
  monitor: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6"/>',
};
function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "ic"); s.innerHTML = ICONS[name] || "";
  return s;
}

function toast(msg, kind = "ok", ms = 3500, tip = "") {  // tip: technical details, as a tooltip
  const box = $("#toasts");
  const el = h("div", { class: `toast ${kind}`, role: kind === "error" ? "alert" : "status",
    title: tip ? `${tip}\n點一下關閉` : "點一下關閉" }, msg);
  const bye = () => { el.classList.add("out"); setTimeout(() => el.remove(), 180); };
  el.onclick = bye;
  box.append(el);
  while (box.children.length > 3) box.firstChild.remove();
  setTimeout(bye, ms);
}

// One call of the Python api. An {"error": ...} answer is thrown, after an error toast unless this
// one call is quiet (callQuiet: the caller says it another way, e.g. the boot notice). Quiet is per
// call, never a state of the page: a failure of anything else at the same moment still shows.
async function callApi(name, args, quiet) {
  const res = await window.pywebview.api[name](...args);
  if (res && typeof res === "object" && !Array.isArray(res) && res.error) {
    if (!quiet) toast(res.error, "error", 8000);
    throw new Error(res.error);
  }
  return res;
}
function call(name, ...args) { return callApi(name, args, false); }
function callQuiet(name, ...args) { return callApi(name, args, true); }
// For the loaders below: load(true) asks quietly. Only `true` counts (not an event or a value passed along).
function caller(quiet) { return quiet === true ? callQuiet : call; }

// Big answers (the deals list, the state, the log) come from the app's own read-only server on
// 127.0.0.1 (gui/dataserver.py) over fetch(): a js_api answer is run as a script in WebView2,
// which keeps every script's source while the window is open, so a several-MB list left that much
// behind on each reload. Without the server (or when it does not answer) `fallback` asks the bridge.
// quiet === true: an {error} answer is thrown without the toast (as callQuiet).
let dataEndpoint = null;  // {url, token, header} once known; false: no server, use the bridge
let dataFellBack = false; // told Python (its log) that this window asked through the bridge
// The data server's address, asked for once: {url, token, header}, or false when there is none.
async function dataServer() {
  if (dataEndpoint === null) {
    try {
      const ep = await window.pywebview.api.data_endpoint();
      dataEndpoint = ep && ep.url && ep.token ? ep : false;
    } catch { dataEndpoint = false; }
  }
  return dataEndpoint;
}
// GET /name?params from the data server (dataServer() must have found one): the fetch Response.
function dataFetch(name, params) {
  const url = new URL(`/${name}`, dataEndpoint.url);
  for (const [k, v] of Object.entries(params || {})) if (v != null) url.searchParams.set(k, String(v));
  return fetch(url, { headers: { [dataEndpoint.header]: dataEndpoint.token }, cache: "no-store", credentials: "omit" });
}
async function getData(name, params, fallback, quiet) {
  const viaBridge = (why) => {
    if (!dataFellBack) {  // once per window: each bridge answer stays in WebView2's memory
      dataFellBack = true;
      try { window.pywebview.api.data_fallback(`${name}: ${why}`).catch(() => {}); } catch {}
    }
    return fallback();
  };
  if (dataEndpoint === null) await dataServer();   // known already: no wait, the bridge call starts at once
  if (dataEndpoint) {
    let res;
    try {
      const r = await dataFetch(name, params);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      res = await r.json();
    } catch (e) {
      console.warn(`data server (${name}): ${e?.message || e}; asking through the bridge`);
      return viaBridge(String(e?.message || e));
    }
    if (res && typeof res === "object" && !Array.isArray(res) && res.error) {
      if (quiet !== true) toast(res.error, "error", 8000);
      throw new Error(res.error);
    }
    return res;
  }
  return viaBridge("沒有本機資料服務");
}

const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const clone = (o) => JSON.parse(JSON.stringify(o ?? null));
const pad = (n) => String(n).padStart(2, "0");
function fmtTime(ts, withDate = true) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const t = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return withDate ? `${d.getMonth() + 1}/${d.getDate()} ${t}` : t;
}
function span(sec) {
  const a = Math.max(0, sec);
  if (a < 3600) return `${Math.max(1, Math.round(a / 60))} 分鐘`;
  if (a < 86400 * 2) return `${Math.round(a / 3600)} 小時`;
  return `${Math.round(a / 86400)} 天`;
}
const now = () => Date.now() / 1000;
// past times never read like future ones
const later = (ts) => ts > now() ? `${span(ts - now())}後` : "已開始";
const left = (ts) => ts > now() ? `剩 ${span(ts - now())}` : "已結束";
const ended = (d) => !!d.ends_at && d.ends_at <= now();

const STORE = { steam: "Steam", epic: "Epic" };
const KIND = { game: "遊戲", dlc: "DLC", bundle: "組合包", software: "軟體", demo: "試玩版", other: "其他" };

// ------------------------------------------------------------------ state
const S = {
  info: null, config: null, ui: null, deals: [], view: "deals", state: null,
  f: { q: "", store: "all", kind: "game", min: 0, sort: "-discount_pct", matched: false, hideOwned: false, tags: [] },
  steam: null,
};
const visibleNotifiers = () => Object.keys(S.config?.notifiers || {}).filter((n) => n !== "console");
const typeLabel = (kind, type) => ((kind === "sources" ? S.info.source_types : S.info.notifier_types)[type] || {}).label || type;

// ------------------------------------------------------------------ theme
const media = matchMedia("(prefers-color-scheme: dark)");
function applyTheme() {
  const ui = S.ui || {};
  const theme = !ui.theme || ui.theme === "system" ? (media.matches ? "dark" : "light") : ui.theme;
  const root = document.documentElement;
  root.dataset.theme = theme;
  const sys = S.info?.system_accent;
  const accent = ui.accent === "windows" && sys ? sys[theme] : /^#/.test(ui.accent || "") ? ui.accent : ACCENTS[0];
  root.style.setProperty("--accent", accent);
  for (const [k, v] of Object.entries(accentColors(accent, theme))) root.style.setProperty(k, v);
  root.style.setProperty("--card-min", { compact: "200px", normal: "220px", large: "280px" }[ui.card_size || "normal"]);
  applyBackground();
}

// ---- colours that go with the accent, any accent (the six, Windows' own, or one typed in), checked
// for contrast (WCAG): the text on it (4.5:1 at least, tinted with the accent when a dark one reads),
// the main button under the mouse (moves away from its text, so it never reads worse), and the accent
// as text on the panels (links, 有新版), made darker on the light theme / lighter on the dark one until it reads.
const hexRgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const rgbHex = (c) => "#" + c.map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, "0")).join("");
const mixRgb = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));   // t of b, whole numbers as in the hex
function luminance(c) {
  const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a, b) {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}
const PANELS = { dark: ["#0f0e17", "#17161f", "#1d1b27", "#272435"], light: ["#f5f4f9", "#ffffff", "#f7f8fa", "#eef0f4"] };
function accentColors(accent, theme) {
  const a = /^#[0-9a-f]{6}$/i.test(accent || "") ? hexRgb(accent) : hexRgb(ACCENTS[0]);
  const white = [255, 255, 255], black = [0, 0, 0], ink = mixRgb(a, black, 0.86);   // a near-black of the accent's own hue
  const best = contrast(ink, a) >= contrast(white, a) ? ink : white;
  const pick = contrast(best, a) >= 4.5 ? best : contrast(white, a) >= contrast(black, a) ? white : black;
  const away = pick === white ? black : white;   // the hover moves the fill away from its text
  const panels = (PANELS[theme] || PANELS.dark).map(hexRgb), toward = theme === "light" ? black : white;
  let text = a;
  for (let t = 0.05; t <= 1 && panels.some((p) => contrast(text, p) < 4.5); t += 0.05) text = mixRgb(a, toward, t);
  return { "--on-accent": rgbHex(pick), "--accent-hover": rgbHex(mixRgb(a, away, 0.12)), "--accent-text": rgbHex(text) };
}

// ---- the background: 星空 (the default) or another drawn one (style.css), 純色, or the user's own picture, which
// gui/background.py has checked and shrunk and the data server hands out. A picture that cannot be
// read shows the stars instead, and says so once.
// The drawn ones (星空 to 雪夜) are CSS gradients on one fixed layer (style.css), made for both themes.
const BACKGROUNDS = [["stars", "星空"], ["aurora", "極光"], ["nebula", "星雲"], ["waves", "漸層波紋"], ["grid", "幾何網格"], ["snow", "雪夜"], ["plain", "純色"], ["custom", "自訂圖片"]];
const bgKind = (ui) => (["aurora", "nebula", "waves", "grid", "snow", "plain", "custom"].includes(ui?.background) ? ui.background : "stars");
let bgShown = { rev: null, url: null, warned: false };
async function applyBackground() {
  const root = document.documentElement, ui = S.ui || {}, kind = bgKind(ui);
  if (kind !== "custom") { root.dataset.bg = kind; return; }
  const rev = ui.background_rev || 0;
  if (bgShown.url && bgShown.rev === rev) { root.dataset.bg = "custom"; return; }
  if (root.dataset.bg !== "custom") root.dataset.bg = "plain";   // no stars flashing by while it loads
  const url = await backgroundUrl();
  if (bgKind(S.ui) !== "custom" || (S.ui.background_rev || 0) !== rev) { if (url) URL.revokeObjectURL(url); return; }  // changed meanwhile
  if (!url) {   // null: missing or damaged (said once); false: no data server to ask (just the stars)
    root.dataset.bg = "stars";
    if (url === null && !bgShown.warned) { bgShown.warned = true; toast("自訂背景圖讀不到或已損壞，先用預設的星空。可以在「設定 → 外觀」重新選一張。", "error", 8000); }
    return;
  }
  if (bgShown.url) URL.revokeObjectURL(bgShown.url);
  bgShown = { ...bgShown, rev, url };
  root.style.setProperty("--bg-image", `url("${url}")`);
  root.dataset.bg = "custom";
}
// Let go of the picture shown (it was removed): its memory and the CSS that points at it.
function dropBackground() {
  if (bgShown.url) URL.revokeObjectURL(bgShown.url);
  bgShown = { ...bgShown, rev: null, url: null };
  document.documentElement.style.removeProperty("--bg-image");
}
// The saved picture as an object URL (decoded once to be sure it is a picture); null when it is
// missing or cannot be shown, false when there is no data server to ask.
async function backgroundUrl() {
  if (!(await dataServer())) return false;
  try {
    const r = await dataFetch("background");
    if (!r.ok) return null;
    const blob = await r.blob();
    if (blob.type !== "image/jpeg") return null;
    const url = URL.createObjectURL(blob);
    try { const im = new Image(); im.src = url; await im.decode(); } catch { URL.revokeObjectURL(url); return null; }
    return url;
  } catch { return null; }
}
media.addEventListener("change", applyTheme);
async function saveUi(patch) {
  const old = S.ui;
  S.ui = { ...S.ui, ...patch };
  applyTheme();
  try { await call("save_ui", patch); } catch (e) { S.ui = old; applyTheme(); throw e; }
}

// ------------------------------------------------------------------ navigation
const TITLES = { deals: "特價", rules: "提醒規則", sources: "資料來源", notifiers: "通知方式", activity: "紀錄", settings: "設定" };
const VIEWS = {};
function setView(name) {
  if (!S.config || !S.info) return;  // the settings or program info could not be read: no page to draw
  S.view = name;
  if (name !== "deals") S.tagsChanged = null;   // the deals page's redraw: not kept for a page that is gone
  $$(".nav").forEach((n) => n.classList.toggle("active", n.dataset.view === name));
  $("#view-title").textContent = TITLES[name];
  render();
}
function render() {
  // No page to draw: the settings or program info could not be read. The fatal message stays
  // (a scan that ends in the background calls reloadDeals, which would draw the deals page over it).
  if (S.bootTrouble?.fatal || !S.config || !S.info) return;
  const v = $("#view");
  const top = v.scrollTop;
  v.replaceChildren(VIEWS[S.view]());
  v.scrollTop = S.keepScroll ? top : 0;
  S.keepScroll = false;
}
function rerender() { S.keepScroll = true; render(); }

async function saveConfig(raw, okMsg = "已儲存") {
  // Never write config.toml from settings that were not read in: it would replace the real ones.
  if (!S.config || !raw || typeof raw !== "object" || !Object.keys(raw).length) {
    toast("設定還沒讀進來，這次沒有儲存。請按「重新載入」再試一次。", "error", 8000);
    throw new Error("settings not loaded");
  }
  const res = await call("save_config", raw);
  S.config = res.config;
  if (okMsg) toast(okMsg);
  await refreshState();
  return res;
}

// ------------------------------------------------------------------ deals
async function loadDeals(quiet) {  // false when the list could not be read (it is left empty, S.dealsFailed)
  try {
    const opts = { sort: S.f.sort };
    S.deals = (await getData("deals", opts, () => caller(quiet)("deals", opts), quiet)).deals;
    tagCount = { deals: null, list: [] };   // a new list: its tags are counted again
    S.dealsFailed = false; bootRecovered("deals");
    return true;
  } catch { S.deals = []; tagCount = { deals: null, list: [] }; S.dealsFailed = true; return false; }
}

function filteredDeals() {
  const f = S.f, q = f.q.trim().toLowerCase();
  return S.deals.filter((d) => !d.free_to_keep
    && (f.store === "all" || d.store === f.store)
    && (f.kind === "all" || (f.kind === "other" ? !["game", "dlc", "bundle"].includes(d.kind) : d.kind === f.kind))
    && d.discount_pct >= f.min
    && (!f.matched || d.matched_rules.length)
    && (!f.hideOwned || !d.owned)
    && (!f.tags?.length || f.tags.every((t) => d.tags.includes(t)))
    && (!q || d.title.toLowerCase().includes(q) || d.tags.some((t) => t.toLowerCase().includes(q))));
}

function img(src) {
  if (!src) return null;
  const el = h("img", { src, loading: "lazy", decoding: "async", alt: "" });
  el.onerror = () => el.remove();
  return el;
}

// The line under the price: 「Steam・剩 5 天」 (and what it is when it is not a game).
function dealMeta(d) {
  return [STORE[d.store] || d.store, d.kind !== "game" ? KIND[d.kind] || d.kind : null, d.ends_at ? left(d.ends_at) : null]
    .filter(Boolean).join("・");
}
// A card says four things: the name, the price with its discount, the store and how long is left.
// Reviews and the rules it matches are in the details (openDeal).
function dealCard(d, compact) {
  const free = d.price_final === 0;
  const off = d.discount_pct && !free ? `-${d.discount_pct}%` : null;
  return h("div", { class: `card ${compact ? "compact" : ""}`, tabindex: 0, "data-click": "", onclick: () => openDeal(d) },
    h("div", { class: "thumb" }, img(d.image),
      off ? h("span", { class: "off" }, off) : null,
      h("div", { class: "mark" }, d.at_history_low ? h("span", {}, "史低") : null,
        d.owned ? h("span", {}, "已擁有") : d.owned_maybe ? h("span", {}, "可能已擁有") : null)),
    h("div", { class: "body" },
      h("div", { class: "title", title: d.title }, d.title),
      h("div", { class: "price-row" },
        h("span", { class: `price ${free ? "free" : ""}` }, d.price_text),
        d.price_original ? h("span", { class: "orig" }, d.original_text) : null,
        compact && off ? h("span", { class: "pct" }, off) : null),   // no picture to carry the discount
      h("div", { class: "info", title: d.ends_at ? `${d.ends_text} 結束` : null }, dealMeta(d)),
      d.tags.length ? h("div", { class: "card-tags" }, d.tags.slice(0, 3).map((t) => {
        const on = !!S.f.tags?.includes(t);
        return h("button", { type: "button", class: `ctag ${on ? "on" : ""}`, "aria-pressed": String(on),
          title: on ? `取消「${t}」標籤篩選` : `只看有「${t}」標籤的`, onclick: (e) => { e.stopPropagation(); toggleTag(t, true); } }, t);
      })) : null));
}

// ---- Steam tags: the ones the Steam deals carry, most common first, picked by clicking (several at
// once: a deal has to have every picked tag, as on the Steam store). Also from a tag on a card.
let tagCount = { deals: null, list: [] };
function steamTags() {   // [[tag, how many deals]], the order of the column; counted once per deals list
  if (tagCount.deals === S.deals) return tagCount.list;
  const count = new Map();
  for (const d of S.deals) if (d.store === "steam" && !d.free_to_keep) for (const t of d.tags) count.set(t, (count.get(t) || 0) + 1);
  tagCount = { deals: S.deals, list: [...count.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])) };
  return tagCount.list;
}
const TAGS_SHOWN = 14;   // the tag bar shows this many until 「全部 N 個標籤」 is pressed
// From a card, `reveal` also brings the tag into view in the column (and flashes it there).
function toggleTag(t, reveal) {
  const f = S.f;
  f.tags = f.tags?.includes(t) ? f.tags.filter((x) => x !== t) : [...(f.tags || []), t];
  S.tagsChanged?.(reveal ? t : null);
}
// The tag search: any part of the name, either case, full-width letters as half-width ("ＲＯＧＵＥ").
const tagKey = (s) => String(s || "").normalize("NFKC").toLowerCase().trim();
// The tags the column lists, in order: the picked ones first (always), then the ones the search
// matches (all of them), or with no search the most common ones (TAGS_SHOWN, or all after 「全部」).
// While searching, the picked ones that do not match come first (`apart` of them, a thin line under
// them), then every match, picked or not, in the usual order.
function tagsShown(all, picked, q, allTags) {
  const k = tagKey(q);
  if (!k) {
    const top = all.slice(0, allTags ? all.length : TAGS_SHOWN).map(([t]) => t).filter((t) => !picked.includes(t));
    return { tags: [...picked, ...top], apart: 0, matches: top.length + picked.length };
  }
  const hits = all.map(([t]) => t).filter((t) => tagKey(t).includes(k));
  const other = picked.filter((t) => !hits.includes(t));
  return { tags: [...other, ...hits], apart: other.length, matches: hits.length };
}
// What the search box holds after tag t was pressed on a card: emptied when the search hides it
// (only a tag taken off can be hidden: a picked one is always listed), else left as it is.
function tagQueryFor(t, all, picked, q, allTags) {
  if (!q || tagsShown(all, picked, q, allTags).tags.includes(t)) return q;
  return tagsShown(all, picked, "", allTags).tags.includes(t) ? "" : q;
}
// The tag bar's content; null when no Steam deal has tags. Picked tags stay in view, at the top, even
// when they are not among the most common ones or the search does not match them. The number beside a
// tag is how many deals the list would show with that tag picked too (as on the Steam store): counted
// in `list`, the deals shown now. Typing in its search box redraws the tags only, not the list.
function tagBar(list) {
  const f = S.f, all = steamTags(), picked = f.tags || [];
  if (!all.length) return null;
  const n = new Map();
  for (const d of list) for (const t of d.tags) n.set(t, (n.get(t) || 0) + 1);
  const chips = h("div", { class: "tb-chips" }), end = h("div", { class: "tb-end" });
  const none = h("div", { class: "tb-none", role: "status", hidden: true });   // one live region: only its text changes
  const q = h("input", { type: "search", class: "tb-q", placeholder: "搜尋標籤", value: f.tagQ || "", autocomplete: "off",
    spellcheck: "false", "aria-label": "搜尋 Steam 標籤" });
  const clear = h("button", { type: "button", class: "tb-clear", title: "清除標籤搜尋", "aria-label": "清除標籤搜尋", hidden: !f.tagQ }, icon("x"));
  const fill = () => {
    const { tags: shown, apart, matches } = tagsShown(all, picked, f.tagQ, f.allTags), searching = !!tagKey(f.tagQ);
    clear.hidden = !f.tagQ;
    const chip = (t) => {
      const on = picked.includes(t), count = n.get(t) || 0;
      return h("button", { type: "button", class: `tchip ${on ? "on" : ""}${count ? "" : " zero"}`, "aria-pressed": String(on), "data-tag": t,
        disabled: !on && !count, "aria-label": `${t}，${count} 款`, onclick: () => toggleTag(t) },
        t, h("small", { "aria-hidden": "true" }, String(count)));
    };
    const sep = apart && matches ? [h("div", { class: "tb-sep", role: "separator" })] : [];
    chips.replaceChildren(...shown.slice(0, apart).map(chip), ...sep, ...shown.slice(apart).map(chip));
    const nothing = searching && !matches;   // no tag at all has it (picked ones that match count as matches)
    none.textContent = nothing ? `沒有符合「${f.tagQ.trim()}」的標籤` : "";
    none.hidden = !nothing;
    end.replaceChildren(...[
      !searching && all.length > TAGS_SHOWN ? h("button", { type: "button", class: "linkish muted", "aria-expanded": String(!!f.allTags),
        onclick: () => { f.allTags = !f.allTags; S.tagsChanged?.(); } }, f.allTags ? "收起" : `全部 ${all.length} 個標籤`) : null,
      picked.length ? h("button", { type: "button", class: "linkish", onclick: () => { f.tags = []; S.tagsChanged?.(); } }, "清除標籤") : null,
    ].filter(Boolean));
  };
  const search = (v) => { if (q.value !== v) q.value = v; if ((f.tagQ || "") !== v) { f.tagQ = v; fill(); } };
  // a pause after typing; a box the column has been drawn again without by then (a tag pressed) is done
  q.addEventListener("input", debounce(() => { if (q.isConnected !== false) search(q.value); }, 120));
  q.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !q.value) return;   // an empty box leaves Esc to the page (it closes the details)
    e.preventDefault(); e.stopPropagation(); search("");
  });
  clear.addEventListener("click", () => { search(""); q.focus(); });
  fill();
  return h("div", { class: "tagbar", role: "group", "aria-label": "Steam 標籤篩選" },
    h("span", { class: "tb-label" }, icon("tag"), "Steam 標籤"),
    h("div", { class: "tb-search" }, icon("search"), q, clear),
    chips, none, end);
}

// One giveaway in the list at the top of the deals page, a row: picture, name, 「Steam・剩 2 天」,
// the price it had and 免費, and its state on a tag at the end. Claiming is in its details (openDeal).
function freeRow(d) {
  const title = d.extra?.mystery ? "神秘遊戲（還沒公布）" : d.title;
  const over = ended(d);
  const badge = d.owned ? h("span", { class: "badge owned" }, ownedText(d))
    : over ? h("span", { class: "badge soon" }, "已結束")
    : d.upcoming ? h("span", { class: "badge soon" }, d.starts_at > now() ? `${later(d.starts_at)}免費` : "已開始")
    : h("span", { class: "badge free" }, "限時免費");
  const when = over ? `${fmtTime(d.ends_at)} 已結束`
    : d.upcoming ? null
    : d.ends_at ? left(d.ends_at) : null;
  return h("div", { class: `free-row ${over || d.owned ? "done" : ""}`, role: "listitem", tabindex: 0, "data-click": "", onclick: () => openDeal(d),
    title: d.ends_at && !d.upcoming ? `免費到 ${fmtTime(d.ends_at)}` : null },
    h("div", { class: "free-thumb" }, img(d.image)),
    h("div", { class: "free-main" },
      h("div", { class: "free-title", title }, title),
      h("div", { class: "free-sub" }, [STORE[d.store] || d.store, d.kind !== "game" ? KIND[d.kind] : null, when,
        d.owned_maybe && !d.owned ? "可能已擁有" : null].filter(Boolean).join("・"))),
    h("div", { class: "free-price" }, d.price_original ? h("s", {}, d.original_text) : null, h("b", {}, "免費")),
    badge);
}

// What the 「已擁有」 badge says: Steam's comes from the signed-in library; Epic's from the user's own
// 「我已經有了」 mark, or from a library a sign-in filled in (owned_source says which).
function ownedText(d) {
  if (d.store !== "epic") return "✓ 已在收藏庫";
  return d.owned_source === "library" ? "✓ 已在 Epic 收藏庫" : "✓ 你標記了已擁有";
}

// 《title》, unless the title brings its own 《》 (many Chinese Epic titles do). epic_owned.book_title in Python.
function quoted(title) {
  const t = String(title ?? "");
  return t.includes("《") ? t : `《${t}》`;
}

// Epic has no library to ask: the user says so themselves. Shown for every Epic offer that can be
// marked (not the placeholder of an unannounced game, whose ids change when it is published).
function epicOwnedBox(d) {
  if (d.store !== "epic" || !d.epic_markable) return null;
  const set = async (owned, btn) => {
    btn.disabled = true;
    try {
      const r = await call("epic_set_owned", d.key, owned);
      keepEpicRev(r.rev);
      toast(owned ? `已標記${quoted(d.title)}為已擁有，之後不再通知` : `已取消${quoted(d.title)}的已擁有標記`, "ok", 6000);
      closeDrawer(); await reloadDeals();
    } catch { btn.disabled = false; }
  };
  if (d.owned && d.owned_source === "library") return h("div", { class: "preview" }, "這款已經在你的 Epic 收藏庫裡。");
  if (d.owned) {
    return h("div", { class: "preview" }, "你標記了已經擁有這款，不會再通知。",
      h("button", { class: "btn small", style: { marginLeft: "10px" }, onclick: (e) => set(false, e.currentTarget) }, "取消標記"));
  }
  return h("div", { class: "preview" },
    d.owned_maybe ? (d.owned_source === "library"
      ? "可能已擁有：你的 Epic 收藏庫裡有這款的一部分內容（可能是不同版本或組合包）。還是會通知你；確定有的話可以標記。"
      : "可能已擁有：你標記過同一款遊戲的另一個項目（可能是不同版本、DLC，或之前送過一次）。還是會通知你；確定有的話可以標記。")
      : "已經有這款了？標記後不會再通知。",
    h("button", { class: "btn small", style: { marginLeft: "10px" }, onclick: (e) => set(true, e.currentTarget) }, "我已經有了"));
}

// The giveaways: one panel above the deals, a row each. Every one is shown (they are not in the list below).
function freeSection(frees) {
  if (!frees.length) return null;
  return h("section", { class: "free-list", "aria-label": "限時免費" },
    h("div", { class: "free-head" }, icon("gift"), "限時免費", h("small", {}, `${frees.length} 款`)),
    h("div", { class: "free-rows", role: "list" }, frees.map(freeRow)));
}

const SORTS = [["-discount_pct", "折扣最多"], ["price_final", "價格最低"], ["-review_pct", "好評率最高"],
  ["-review_count", "評論最多"], ["ends_at", "最快結束"], ["-saving", "省最多"], ["-first_seen", "最新出現"]];

function select(value, options, onchange) {
  return h("select", { onchange: (e) => onchange(e.target.value) },
    options.map(([v, l]) => h("option", { value: v, selected: String(value) === String(v) }, l)));
}

function pills(value, options, onchange) {
  const box = h("div", { class: "pills" });
  const draw = (v) => box.replaceChildren(...options.map(([k, l]) =>
    h("button", { type: "button", class: `pill ${String(v) === String(k) ? "on" : ""}`, "aria-pressed": String(String(v) === String(k)),
      onclick: () => { draw(k); onchange(k); box.children[options.findIndex(([o]) => String(o) === String(k))]?.focus(); } }, l)));
  draw(value);
  return box;
}

// ---- the deals page's filters: everything but the search box lives in one panel behind 「篩選」.
const FILTER_DEFAULTS = { store: "all", kind: "game", min: 0, matched: false, hideOwned: false };
const KIND_FILTERS = [["game", "只看遊戲"], ["dlc", "只看 DLC"], ["bundle", "只看組合包"], ["other", "只看其他類型"], ["all", "全部類型"]];
// How many filters are on: the number on the button. Sorting and the search box are not filters;
// 「隱藏已擁有」 only counts while it can be seen (signed in to Steam, or an Epic game marked as owned).
function filterCount(f, canHide) {
  return (f.store !== "all") + (f.kind !== "game") + (f.min > 0) + !!f.matched + !!(f.hideOwned && canHide);
}
// { btn, panel }. changed(): something was picked (the order is not in here: it is beside the button).
// f.panel remembers whether the panel is open while the page is redrawn.
function filterPanel(f, canHide, changed) {
  const badge = h("span", { class: "n" });
  const btn = h("button", { type: "button", class: "btn", id: "filter-btn", "aria-expanded": "false", "aria-controls": "filter-panel",
    onclick: () => { f.panel = !f.panel; show(); } }, icon("sliders"), "篩選", badge);
  const clear = h("button", { type: "button", class: "linkish muted", onclick: () => {
    Object.assign(f, FILTER_DEFAULTS); build(); count(); changed(); btn.focus(); } }, "清除篩選");
  const body = h("div", { class: "fp-grid" });
  const foot = h("div", { class: "fp-foot" }, clear);
  const panel = h("div", { class: "filter-panel", id: "filter-panel", role: "group", "aria-label": "篩選特價", hidden: true }, body);
  const count = () => {
    const n = filterCount(f, canHide);
    badge.textContent = n ? String(n) : ""; badge.hidden = !n;
    btn.setAttribute("aria-label", n ? `篩選，已套用 ${n} 項` : "篩選");
    foot.hidden = !n;
  };
  const set = (k) => (v) => { f[k] = v; count(); changed(); };
  const row = (label, control) => h("div", { class: "fp-row" }, h("span", { class: "fp-label" }, label), control);
  const labelled = (label, el) => { el.setAttribute("aria-label", label); if (el.tagName === "DIV") el.setAttribute("role", "group"); return el; };
  function build() {
    const rules = h("button", { type: "button", class: `pill ${f.matched ? "on" : ""}`, "aria-pressed": String(!!f.matched), onclick: () => {
      f.matched = !f.matched;
      rules.classList.toggle("on", f.matched); rules.setAttribute("aria-pressed", String(f.matched));
      count(); changed();
    } }, "符合我的規則");
    body.replaceChildren(
      row("商店", labelled("商店", pills(f.store, [["all", "全部"], ["steam", "Steam"], ["epic", "Epic"]], set("store")))),
      row("折扣", labelled("折扣", pills(f.min, [[0, "所有折扣"], [50, "-50% 以上"], [75, "-75% 以上"], [90, "-90% 以上"]], (v) => set("min")(+v)))),
      row("類型", labelled("類型", select(f.kind, KIND_FILTERS, set("kind")))),
      row("只看", h("div", { class: "pills" }, rules,
        canHide ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!f.hideOwned,
          onchange: (e) => set("hideOwned")(e.target.checked) }), "隱藏已擁有") : null)),
      foot);
  }
  const show = () => { panel.hidden = !f.panel; btn.setAttribute("aria-expanded", String(!!f.panel)); };
  build(); count(); show();
  return { btn, panel };
}

VIEWS.deals = () => {
  const f = S.f;
  if (!S.deals.length) {
    if (S.state?.config_error) return h("div", { class: "empty" }, h("b", {}, "設定檔有錯誤"), "請看上方的說明，修正後才會繼續檢查。");
    if (S.dealsFailed) {
      // When the notice above already lists this list, its 重新載入 is the one button for it
      // (it reloads everything). Otherwise (no notice, or one about other parts) the button is here.
      const above = !!S.bootTrouble?.keys.includes("deals");
      return h("div", { class: "empty" }, h("b", {}, "特價清單暫時讀不到"),
        `按${above ? "上方的「重新載入」" : "「再讀一次特價」"}再試一次；一直這樣的話，請在右下角系統匣的 NekoRadar 貓咪圖示按右鍵，選「結束」，再重新開啟。`,
        above ? null : h("div", {}, h("button", { class: "btn primary", onclick: () => reloadDeals() }, "再讀一次特價")));
    }
    return h("div", { class: "empty" }, h("b", {}, "還沒有特價資料"),
      "按「立即檢查」抓取 Steam 和 Epic 目前的特價，大約要半分鐘。",
      h("div", {}, h("button", { class: "btn primary", onclick: () => startScan() }, "立即檢查")));
  }
  const frees = S.deals.filter((d) => d.free_to_keep)
    .sort((a, b) => a.upcoming - b.upcoming || a.owned - b.owned || (a.ends_at || 0) - (b.ends_at || 0));
  const search = h("input", { type: "search", placeholder: "搜尋遊戲或標籤", value: f.q, "aria-label": "搜尋遊戲或標籤" });
  // every change redraws this page's own list (not whatever #deal-grid the document has)
  // every change of the list also counts the tags again (their numbers follow the other filters)
  const redraw = () => { fillGrid(grid, out); drawTags(); };
  search.addEventListener("input", debounce(() => { f.q = search.value; redraw(); }, 200));
  const grid = h("div", { class: "grid", id: "deal-grid" });
  // 「隱藏已擁有」 when something can be owned: a Steam sign-in, or an Epic game marked as owned
  const filters = filterPanel(f, !!S.steam?.logged_in || S.deals.some((d) => d.owned), redraw);
  // Steam tags, in a column left of the list: a pick redraws the column and the list (not the whole
  // page), keeping the focus on the tag that was pressed when it is still there.
  const tags = h("div", { class: "tagbar-box" });
  const body = h("div", { class: "deal-body" }, tags, grid);
  const drawTags = () => {
    const bar = tagBar(gridNow?.grid === grid ? gridNow.list : filteredDeals());
    tags.replaceChildren(...(bar ? [bar] : [])); body.classList.toggle("no-tags", !bar);
  };
  // `reveal`: a tag picked on a card. The column shows it (the search box is emptied, or set to its
  // name, when the search hid it), scrolls to it and flashes it.
  let flashing = null;
  S.tagsChanged = (reveal) => {
    const was = document.activeElement?.dataset?.tag;
    const box = tags.querySelector("input");   // typed within the pause: what the box shows is the search
    if (box) f.tagQ = box.value || "";
    if (reveal) f.tagQ = tagQueryFor(reveal, steamTags(), f.tags || [], f.tagQ || "", f.allTags);
    redraw();
    const chip = (t) => [...tags.querySelectorAll("[data-tag]")].find((b) => b.dataset.tag === t);
    if (reveal) {
      const b = chip(reveal);
      if (b) {
        b.scrollIntoView?.({ block: "nearest" });
        b.classList.toggle("flash", true); clearTimeout(flashing); flashing = setTimeout(() => b.classList.toggle("flash", false), 1400);
      }
    } else if (was) chip(was)?.focus();
    else if (!tags.contains(document.activeElement)) tags.scrollIntoView?.({ block: "nearest" });
  };
  // the order is not a filter: it stays in the title bar, right of 「篩選」
  const sort = select(f.sort, SORTS, (v) => {
    const counted = tagCount.deals === S.deals;
    f.sort = v; S.deals = sortDeals(S.deals, v);
    if (counted) tagCount.deals = S.deals;   // the same deals in another order: the tags need no counting again
    redraw();
  });
  sort.setAttribute("aria-label", "排序");
  sort.id = "deal-sort";
  const out = h("div", {},
    freeSection(frees),
    h("div", { class: "section-title" }, "特價中", h("small", { id: "deal-count" }), h("span", { class: "grow" }),
      h("span", { class: "title-tools" }, h("div", { class: "search" }, icon("search"), search), filters.btn, sort)),
    filters.panel,
    body);
  fillGrid(grid, out);
  drawTags();
  return out;
};

// Re-draw the deals page after new data arrives without losing what the user is
// typing in the search box or how many cards they have scrolled to.
function rerenderDeals() {
  const q = $(".search input"), tq = $(".tb-q");
  const typing = [q, tq].find((el) => el && document.activeElement === el);
  const keep = typing ? [typing === q ? ".search input" : ".tb-q", typing.selectionStart, typing.selectionEnd] : null;
  if (q) S.f.q = q.value;
  if (tq) S.f.tagQ = tq.value;   // typed but not yet searched (the pause): kept too
  S.keepShown = S.shown;
  rerender();
  S.keepShown = 0;
  const nq = keep && $(keep[0]);
  if (nq) { nq.focus({ preventScroll: true }); try { nq.setSelectionRange(keep[1], keep[2]); } catch {} }
}

const PAGE = 120;
let moreObserver = null;
let gridNow = null;  // {grid, list, row}: what the grid shows, so 顯示更多 only adds the next cards
function fillGrid(grid, root, more = false) {
  grid = grid || $("#deal-grid");
  if (!grid) return;
  moreObserver?.disconnect();
  if (more && gridNow?.grid === grid && gridNow.row?.parentNode === grid) {
    // Add the next PAGE cards below the ones already there (rebuilding all of them made each
    // 顯示更多 slower than the last: 2,400 cards were drawn about 20 times on the way down).
    const from = S.shown;
    S.shown += PAGE;
    gridNow.row.remove();
    const compact = S.ui?.card_size === "compact";
    grid.append(...gridNow.list.slice(from, S.shown).map((d) => dealCard(d, compact)));
    gridNow.row = moreRow(grid, root, gridNow.list);
    if (gridNow.row) grid.append(gridNow.row);
    return;
  }
  const list = filteredDeals();
  S.shown = more ? S.shown + PAGE : Math.max(PAGE, S.keepShown || 0);
  const compact = S.ui?.card_size === "compact";
  const cards = list.slice(0, S.shown).map((d) => dealCard(d, compact));
  const row = moreRow(grid, root, list);
  if (row) cards.push(row);
  gridNow = { grid, list, row };
  grid.replaceChildren(...(list.length ? cards
    : [h("div", { class: "empty", style: { gridColumn: "1/-1" } }, h("b", {}, "沒有符合篩選條件的特價"),
        h("button", { class: "btn", onclick: () => { Object.assign(S.f, FILTER_DEFAULTS, { q: "", tags: [], tagQ: "" }); rerender(); } }, "清除篩選"))]));
  const c = $("#deal-count", root || document);
  const total = S.deals.filter((d) => !d.free_to_keep).length;
  if (c) c.textContent = list.length === total ? `${total} 款` : `顯示 ${list.length} 款，共 ${total} 款`;
}

// The 顯示更多 row under the grid, also shown when scrolled near; null when every card is there.
function moreRow(grid, root, list) {
  if (list.length <= S.shown) return null;
  const row = h("div", { class: "more-row" }, h("button", { class: "btn", onclick: () => fillGrid(grid, root, true) }, `顯示更多（還有 ${list.length - S.shown} 款）`));
  moreObserver = new IntersectionObserver((e) => { if (e[0].isIntersecting) fillGrid(grid, root, true); }, { root: $("#view"), rootMargin: "400px" });
  moreObserver.observe(row);
  return row;
}

function sortDeals(rows, spec) {
  const desc = spec.startsWith("-"), k = spec.replace(/^[-+]/, "");
  return [...rows].sort((a, b) => {
    const x = a[k], y = b[k];
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (x < y ? -1 : x > y ? 1 : 0) * (desc ? -1 : 1);
  });
}

// ------------------------------------------------------------------ deal details
function closeDrawer() {
  const dr = $("#drawer");
  if (dr.hidden) return;
  dr.classList.remove("open");
  $("#drawer-backdrop").hidden = true;
  setTimeout(() => { if (!dr.classList.contains("open")) dr.hidden = true; }, 160);
  S.drawerFrom?.focus?.();
}
$("#drawer-backdrop").onclick = closeDrawer;

async function openDeal(d) {
  const dr = $("#drawer");
  const chart = h("div", { class: "muted" }, "讀取中…");
  const free = d.free_to_keep;
  dr.replaceChildren(
    h("div", { class: "hero", style: { backgroundImage: d.image ? `url("${d.image}")` : "" } }),
    h("div", { class: "inner" },
      h("div", { class: "head" }, h("h2", {}, d.extra?.mystery ? "神秘遊戲（還沒公布）" : d.title),
        h("button", { class: "x", title: "關閉（Esc）", "aria-label": "關閉", onclick: closeDrawer }, icon("x"))),
      h("div", { class: "price-row" },
        h("span", { class: `price ${d.price_final === 0 ? "free" : ""}` }, d.price_text),
        d.price_original ? h("span", { class: "orig" }, d.original_text) : null,
        d.discount_pct && d.price_final !== 0 ? h("span", { class: "pct", style: { marginLeft: 0 } }, `-${d.discount_pct}%`) : null,
        ended(d) ? h("span", { class: "muted" }, "已結束") : null),
      claimBox(d),
      epicOwnedBox(d),
      h("div", { class: "btns" },
        h("button", { class: `btn ${canClaim(d) || ended(d) ? "" : "primary"}`, onclick: () => call("open_url", d.url) }, icon("ext"),
          free && !d.upcoming && !ended(d) && d.store === "epic" && !d.owned ? "去 Epic 領取" : "打開商店頁面")),
      h("div", { class: "quiet-links" },
        h("button", { class: "linkish muted", onclick: async () => { await navigator.clipboard.writeText(d.url); toast("已複製連結"); } }, "複製連結"),
        h("span", { class: "faint" }, "·"),
        h("button", { class: "linkish muted", onclick: async () => {
          if (!(await confirmBox(`不再顯示「${d.title}」？`, "以後不會再看到或收到這款的通知。可以在「設定 → 不想看到的」恢復。", "不再顯示"))) return;
          await call("ignore_deal", d.key); closeDrawer(); toast("已隱藏這款"); await reloadAll();
        } }, "不再顯示這款")),
      kvGrid([
        ["商店", `${STORE[d.store] || d.store} · ${KIND[d.kind] || d.kind}`],
        d.included_count ? ["內容", `${d.included_count} 款` + (d.owned_count != null ? `，你已經有 ${d.owned_count} 款` : "")] : null,
        d.extra?.bundle_discount_pct ? ["組合包折扣", `另外再折 ${d.extra.bundle_discount_pct}%（已算進價格）`] : null,
        d.upcoming ? ["開始", `${d.starts_text}（${later(d.starts_at)}）`] : null,
        d.ends_at ? ["結束", `${d.ends_text}（${left(d.ends_at)}）`] : null,
        d.review_pct != null ? ["評價", `${d.review_label || ""} ${d.review_pct}%，${d.review_count.toLocaleString()} 則評論`] : null,
        d.saving ? ["省下", `${d.currency} ${d.saving.toLocaleString()}`] : null,
        d.history_low != null ? ["記錄中最低", `${d.currency} ${d.history_low}`] : null,
        d.developers.length ? ["開發商", d.developers.join("、")] : null,
        d.publishers.length ? ["發行商", d.publishers.join("、")] : null,
        d.matched_rules.length ? ["符合規則", d.matched_rules.join("、")] : null,
        d.notified_rules.length ? ["已通知過", d.notified_rules.join("、")] : null,
        d.first_seen ? ["第一次看到", fmtTime(d.first_seen)] : null,
      ]),
      // Only a real bundle (not a package) is priced down by what the account already owns.
      d.owned_count && d.extra?.steam_bundleid ? h("div", { class: "help", style: { marginTop: "8px" } },
        "Steam 結帳時會扣掉你已經有的，實際價格可能更低。") : null,
      d.tags.length ? h("div", { class: "tags" }, d.tags.map((t) => h("span", {}, t))) : null,
      h("h3", { class: "sub" }, "價格變化"),
      chart));
  S.drawerFrom = document.activeElement;
  dr.hidden = false; $("#drawer-backdrop").hidden = false; dr.scrollTop = 0;
  requestAnimationFrame(() => dr.classList.add("open"));
  $(".x", dr)?.focus({ preventScroll: true });
  try { chart.replaceWith(priceChart(await call("history", d.key), d.currency)); }
  catch { chart.textContent = "讀取失敗"; }
}

function kvGrid(rows) {
  return h("div", { class: "kv" }, rows.filter(Boolean).map(([k, v]) => [h("div", {}, k), h("div", {}, v)]));
}

function fmtDay(ts) {
  const d = new Date(ts * 1000), y = new Date().getFullYear();
  return `${d.getFullYear() !== y ? d.getFullYear() + "/" : ""}${d.getMonth() + 1}/${d.getDate()}`;
}

function svgNode(tag, attrs = {}, ...kids) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  for (const k of kids.flat()) if (k != null) el.append(k);
  return el;
}

// Price over time as a "wave": flat at the original price, dipping during each sale.
function priceChart(hist, currency) {
  const pts = hist.filter((p) => p.price_final != null);
  if (!pts.length) return h("div", { class: "muted", style: { fontSize: "13px" } }, "還沒有記錄。");
  const money = (v) => `${currency} ${Math.round(v * 100) / 100}`;
  const end = Math.max(now(), pts[pts.length - 1].ts);
  const start = Math.min(pts[0].ts, end - 86400);
  const original = Math.max(...pts.map((p) => p.price_original || p.price_final));
  const W = 460, H = 180, P = { l: 8, r: 8, t: 22, b: 24 };
  const hi = original * 1.12 || 1;
  const X = (t) => P.l + (t - start) / (end - start) * (W - P.l - P.r);
  const Y = (v) => P.t + (1 - v / hi) * (H - P.t - P.b);
  const base = Y(0);

  // step line: each price holds until the next change
  let line = `M${X(pts[0].ts)},${Y(pts[0].price_final)}`;
  pts.slice(1).forEach((p) => { line += `H${X(p.ts)}V${Y(p.price_final)}`; });
  line += `H${X(end)}`;
  const area = `${line}V${base}H${X(pts[0].ts)}Z`;

  // sale periods: from a discounted point to the next point at a different discount
  const sales = [];
  pts.forEach((p, i) => {
    if (!p.discount_pct) return;
    const next = pts[i + 1];
    const prev = sales[sales.length - 1];
    if (prev && prev.open && prev.pct === p.discount_pct && prev.price === p.price_final) return;
    if (prev?.open) prev.to = p.ts, prev.open = false;
    sales.push({ from: p.ts, to: next ? next.ts : null, open: !next, pct: p.discount_pct, price: p.price_final });
  });
  sales.forEach((s, i) => { if (s.to == null && sales[i + 1]) s.to = sales[i + 1].from; });

  let lastX = -99;   // skip a label only when it would sit on top of the previous one
  const labels = sales.map((s) => {
    const x = Math.min(W - P.r - 16, Math.max(P.l + 16, (X(s.from) + X(s.to ?? end)) / 2));
    if (x - lastX < 34) return null;
    lastX = x;
    return svgNode("text", { x, y: Math.min(base - 4, Y(s.price) + 14), "text-anchor": "middle", class: "pct-label" }, `-${s.pct}%`);
  });

  const cursor = svgNode("line", { y1: P.t - 8, y2: base, class: "cursor", visibility: "hidden" });
  const dot = svgNode("circle", { r: 4, class: "dot", visibility: "hidden" });
  const lowest = pts.reduce((a, b) => (b.price_final < a.price_final ? b : a));
  const defaultText = sales.length
    ? `記錄中最低：${money(lowest.price_final)}（${fmtDay(lowest.ts)}${lowest.discount_pct ? `，-${lowest.discount_pct}%` : ""}）`
    : `目前 ${money(pts[pts.length - 1].price_final)}，記錄期間沒有特價`;
  const readout = h("div", { class: "chart-readout" }, defaultText);

  const svg = svgNode("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none" },
    svgNode("line", { x1: P.l, x2: W - P.r, y1: Y(original), y2: Y(original), class: "orig" }),
    svgNode("text", { x: W - P.r, y: Y(original) - 5, "text-anchor": "end" }, `原價 ${money(original)}`),
    svgNode("line", { x1: P.l, x2: W - P.r, y1: base, y2: base, class: "axis" }),
    svgNode("path", { d: area, class: "area" }),
    svgNode("path", { d: line, class: "wave" }),
    labels, cursor, dot,
    svgNode("text", { x: P.l, y: H - 6 }, fmtDay(start)),
    svgNode("text", { x: W - P.r, y: H - 6, "text-anchor": "end" }, "現在"));

  const at = (t) => { let cur = pts[0]; for (const p of pts) if (p.ts <= t) cur = p; return cur; };
  svg.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect();
    const t = start + Math.min(1, Math.max(0, (e.clientX - r.left) / r.width * W - P.l) / (W - P.l - P.r)) * (end - start);
    const p = at(t), x = X(t);
    cursor.setAttribute("x1", x); cursor.setAttribute("x2", x); cursor.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x); dot.setAttribute("cy", Y(p.price_final)); dot.setAttribute("visibility", "visible");
    readout.textContent = `${fmtDay(t)}：${money(p.price_final)}${p.discount_pct ? `（-${p.discount_pct}%）` : "（原價）"}`;
  });
  svg.addEventListener("mouseleave", () => {
    cursor.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden");
    readout.textContent = defaultText;
  });

  const list = sales.length ? h("div", { class: "sale-list" },
    h("div", { class: "sale-head" }, `特價紀錄（${sales.length} 次）`),
    sales.slice().reverse().slice(0, 8).map((s) => h("div", { class: "sale-row" },
      h("span", {}, `${fmtDay(s.from)} – ${s.to ? fmtDay(s.to) : "現在"}`),
      h("span", { class: "pct" }, `-${s.pct}%`),
      h("b", {}, s.price === 0 ? "免費" : money(s.price))))) : null;

  const srcs = new Set(pts.map((p) => p.src || "local"));
  const from = [srcs.has("local") ? "這台電腦的紀錄" : null, srcs.has("shared") ? "NekoRadar 共享紀錄" : null,
    srcs.has("itad") ? "IsThereAnyDeal" : null].filter(Boolean).join("、");
  return h("div", { class: "chart-box" }, readout, svg, list,
    h("div", { class: "help" }, `${fmtDay(pts[0].ts)} 起的紀錄，資料來自${from}。`,
      srcs.has("itad") ? h("a", { href: "#", onclick: (e) => { e.preventDefault(); call("open_url", "https://isthereanydeal.com/"); } }, " 前往 IsThereAnyDeal") : null));
}

// ------------------------------------------------------------------ dialogs
// One dialog at a time. Closing by ✕, Esc or clicking outside goes through tryClose():
// editors pass opts.dirty so unsaved changes are never thrown away silently.
let dialog = null;
function openModal(title, body, buttons, opts = {}) {
  if (dialog) { const old = dialog; dialog = null; old.opts.onClose?.(); }
  const bd = $("#modal-backdrop"), m = $("#modal");
  const back = document.activeElement;
  const foot = h("div", { class: "modal-foot" }, buttons);
  const state = { opts, foot, buttons };
  const close = () => {
    if (dialog !== state) return;
    dialog = null; bd.hidden = true; m.replaceChildren();
    opts.onClose?.();
    if (back && back.isConnected) back.focus?.();
  };
  state.close = close;
  dialog = state;
  m.className = [opts.wide ? "wide" : "", opts.cls || ""].join(" ").trim();  // cls: "notes" = the update windows
  m.replaceChildren(
    h("div", { class: "modal-head" }, h("span", { id: "modal-title" }, title),
      h("button", { class: "x", title: "關閉（Esc）", "aria-label": "關閉", onclick: tryClose }, icon("x"))),
    h("div", { class: "modal-body" }, body), foot);
  bd.hidden = false;
  const first = $(".modal-body input:not([type=checkbox]), .modal-body select, .modal-body textarea", m);
  setTimeout(() => (first || $(".modal-foot .primary", m) || m).focus?.(), 0);
  return close;
}
function tryClose() {
  const d = dialog;
  if (!d) return;
  if (!d.opts.dirty?.()) { d.close(); return; }
  // ask in place instead of opening a second dialog
  d.foot.replaceChildren(h("span", { class: "ask" }, "有還沒儲存的變更，要放棄嗎？"),
    h("button", { class: "btn", onclick: () => d.foot.replaceChildren(...d.buttons.filter(Boolean)) }, "繼續編輯"),
    h("button", { class: "btn danger", onclick: () => d.close() }, "放棄變更"));
  $(".btn", d.foot)?.focus();
}
// Ask "are you sure?" in the open dialog's footer, so 取消 keeps the dialog as it was.
function askInDialog(question, okLabel, onYes) {
  const d = dialog;
  if (!d) return;
  const back = () => { d.foot.replaceChildren(...d.buttons.filter(Boolean)); };
  const yes = h("button", { class: "btn danger-solid", onclick: async () => {
    yes.disabled = true;
    try { await onYes(); } catch { if (dialog === d) back(); }
  } }, okLabel);
  d.foot.replaceChildren(h("span", { class: "ask" }, question),
    h("button", { class: "btn", onclick: () => { back(); $(".btn", d.foot)?.focus(); } }, "取消"), yes);
  $(".btn", d.foot)?.focus();
}
// close by clicking outside, but not when a text selection drag ends outside
$("#modal-backdrop").addEventListener("mousedown", (e) => { e.currentTarget.dataset.down = e.target.id === "modal-backdrop" ? "1" : ""; });
$("#modal-backdrop").addEventListener("mouseup", (e) => {
  if (e.target.id === "modal-backdrop" && e.currentTarget.dataset.down) tryClose();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (dialog) tryClose(); else if (!$("#drawer").hidden) closeDrawer();
    return;
  }
  // keep Tab inside an open dialog
  if (e.key === "Tab" && dialog) {
    const m = $("#modal");
    const list = $$("button, a[href], input, select, textarea, summary, [tabindex]:not([tabindex='-1'])", m)
      .filter((el) => !el.disabled && el.offsetParent !== null);
    if (!list.length) return;
    const first = list[0], last = list[list.length - 1], cur = document.activeElement;
    if (!m.contains(cur)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && cur === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && cur === last) { e.preventDefault(); first.focus(); }
    return;
  }
  // Enter / Space on a clickable card behaves like a click
  if ((e.key === "Enter" || e.key === " ") && e.target.matches?.("[data-click]")) { e.preventDefault(); e.target.click(); return; }
  // Ctrl+F or / jumps to the search box on the deals and 紀錄 pages
  if (["deals", "activity"].includes(S.view) && !dialog && ((e.ctrlKey && e.key.toLowerCase() === "f") || (e.key === "/" && !e.target.matches("input, textarea")))) {
    const q = $(".search input"); if (q) { e.preventDefault(); q.focus(); q.select(); }
  }
});

function confirmBox(title, text = "", okLabel = "確定", danger = false) {
  return new Promise((resolve) => {
    let answer = false;
    const close = openModal(title, text ? h("div", { class: "muted" }, text) : [], [
      h("button", { class: "btn", onclick: () => close() }, "取消"),
      h("button", { class: `btn ${danger ? "danger-solid" : "primary"}`, onclick: () => { answer = true; close(); } }, okLabel)],
    { onClose: () => resolve(answer), small: true });
  });
}

const field = (label, input, help) => h("label", { class: "field" }, h("span", {}, label), input, help ? h("div", { class: "help" }, help) : null);
function switchEl(checked, onchange, label = "開啟／關閉") {
  // if saving fails, flip the switch back (call() has already shown the error)
  const changed = (e) => {
    const was = !e.target.checked;
    Promise.resolve().then(() => onchange(e.target.checked)).catch(() => { inp.checked = was; });
  };
  const inp = h("input", { type: "checkbox", role: "switch", "aria-label": label, checked: !!checked, onchange: onchange ? changed : null });
  const el = h("label", { class: "switch", title: label }, inp, h("span"));
  el.input = inp;
  return el;
}
function chipSelect(options, selected, onchange) {
  const set = new Set(selected || []);
  const wrap = h("div", { class: "chips" });
  for (const [value, label] of options) {
    const b = h("button", { type: "button", class: `chip ${set.has(value) ? "on" : ""}`, "aria-pressed": String(set.has(value)), onclick: () => {
      set.has(value) ? set.delete(value) : set.add(value);
      b.classList.toggle("on"); b.setAttribute("aria-pressed", String(set.has(value))); onchange && onchange(wrap.value());
    } }, label);
    wrap.append(b);
  }
  if (!options.length) wrap.append(h("span", { class: "muted" }, "（沒有可選的項目）"));
  wrap.value = () => options.map(([v]) => v).filter((v) => set.has(v));
  return wrap;
}

// ------------------------------------------------------------------ rules
// How each field reads in a sentence (used to describe rules written by hand in config.toml).
const FIELD_TYPE = {
  discount_pct: ["num", "%"], price_final: ["num", ""], price_original: ["num", ""], review_pct: ["num", "%"],
  review_count: ["num", "則"], hours_left: ["num", "小時"], saving: ["num", ""], history_low: ["num", ""],
  history_points: ["num", "筆"], tags: ["list"], developers: ["list"], publishers: ["list"],
  title: ["text"], review_label: ["text"], source: ["text"], currency: ["text"], key: ["text"],
  free_to_keep: ["bool"], upcoming: ["bool"], at_history_low: ["bool"], is_free: ["bool"], owned: ["bool"],
  store: ["enum", Object.entries(STORE)], kind: ["enum", Object.entries(KIND)],
};
const OPS_FOR = {
  num: [[">=", "至少"], ["<=", "最多"], ["==", "等於"], [">", "大於"], ["<", "小於"], ["!=", "不等於"]],
  list: [["contains_any", "有其中一個"], ["contains_all", "全部都有"], ["contains_none", "都沒有"]],
  text: [["contains", "包含"], ["not_contains", "不包含"], ["==", "等於"], ["regex", "符合"]],
  enum: [["==", "是"], ["!=", "不是"]],
};
const ftype = (f) => (FIELD_TYPE[f] || ["text"])[0];
const fieldLabel = (f) => (S.info.fields.find((o) => o.key === f) || {}).label || f;
function opLabel(field, op) {
  return ((OPS_FOR[ftype(field)] || []).find(([k]) => k === op) || [])[1] || (S.info.ops.find((o) => o.key === op) || {}).label || op;
}
function condText(c) {
  const t = ftype(c.field), unit = (FIELD_TYPE[c.field] || [])[1] || "";
  if (t === "bool") return `${(c.op === "!=") !== (c.value === false) ? "不是" : ""}${fieldLabel(c.field)}`;
  let v = c.value;
  if (t === "enum") v = [].concat(v).map((x) => STORE[x] || KIND[x] || x).join("、");
  else if (Array.isArray(v)) v = v.join("、");
  return `${fieldLabel(c.field)} ${opLabel(c.field, c.op)} ${v}${unit && unit !== "%" ? " " : ""}${unit}`;
}

// The rule editor: a checklist of plain sentences. Each line is one condition.
const SIMPLE = [
  { id: "free", text: "限時免費的遊戲", cond: { field: "free_to_keep", op: "==", value: true } },
  { id: "disc", text: "折扣至少", field: "discount_pct", op: ">=", unit: "%", def: 70 },
  { id: "price", text: "價格不超過", field: "price_final", op: "<=", unit: "元", def: 300 },
  { id: "rev", text: "好評率至少", field: "review_pct", op: ">=", unit: "%", def: 85 },
  { id: "cnt", text: "評論數至少", field: "review_count", op: ">=", unit: "則", def: 1000 },
  { id: "tags", text: "有這些標籤", field: "tags", op: "contains_any", tags: true, hint: "有其中一個就算" },
  { id: "notags", text: "排除這些標籤", field: "tags", op: "contains_none", tags: true, hint: "有其中一個就不通知" },
  { id: "title", text: "名稱包含", field: "title", op: "contains", text_value: true, ph: "例如：Hollow Knight", hint: "會直接到 Steam 搜尋這個名稱" },
  { id: "low", text: "現在是這台電腦記錄到的最低價", cond: { field: "at_history_low", op: "==", value: true } },
  { id: "owned", text: "不要通知我已經擁有的（需登入 Steam）", cond: { field: "owned", op: "!=", value: true },
    hint: "Epic 遊戲標了「我已經有了」就一律不通知，不用這個條件" },
  { id: "bundle", text: "只看組合包", cond: { field: "kind", op: "==", value: "bundle" },
    hint: "沒勾的規則不會通知 Steam 組合包" },
];
const isTrue = (c) => (c.op === "==" && c.value === true) || (c.op === "!=" && c.value === false);

/** {id: value} when every condition fits the checklist, else null. */
function parseSimple(conds, match, expr) {
  if ((match && match !== "all") || (expr && expr.trim())) return null;
  const out = {};
  for (const c0 of conds || []) {
    let c = c0;
    if (c.op === ">" && Number.isInteger(c.value)) c = { ...c, op: ">=", value: c.value + 1 };  // 折扣 > 0 → 至少 1
    const s = SIMPLE.find((x) => x.cond ? x.cond.field === c.field : x.field === c.field && x.op === c.op);
    if (!s || out[s.id] !== undefined) return null;
    if (s.cond) {
      const same = s.cond.value === true ? isTrue(c) : c.op === s.cond.op && c.value === s.cond.value;
      if (s.id === "owned" ? !(c.op === "!=" && c.value === true) : !same) return null;
      out[s.id] = true;
    } else {
      out[s.id] = s.tags ? [].concat(c.value) : c.value;
    }
  }
  return out;
}

function simpleText(r) {
  const v = parseSimple(r.conditions, r.match, r.expr);
  if (!v) return null;
  const parts = SIMPLE.filter((s) => v[s.id] !== undefined).map((s) =>
    s.cond ? s.text : `${s.text} ${s.tags ? v[s.id].join("、") : v[s.id]}${s.unit && s.unit !== "%" ? " " : ""}${s.unit || ""}`);
  if (r.stores?.length) parts.push(`只看 ${r.stores.map((x) => STORE[x] || x).join("、")}`);
  return parts.length ? parts.join("、") : "所有特價";
}

function ruleSummary(r) {
  const simple = simpleText(r);
  if (simple) return simple;
  const parts = (r.conditions || []).map(condText);
  if (r.expr) parts.push("自訂運算式");
  return parts.length ? parts.join(r.match === "any" ? "，或 " : "，") : "所有特價";
}

function popularTags() {
  const count = new Map();
  for (const d of S.deals) for (const t of d.tags || []) count.set(t, (count.get(t) || 0) + 1);
  return [...count.entries()].sort((a, b) => b[1] - a[1]).map(([t]) => t);
}

// Tags: click suggestions taken from the deals on screen, or type one and press Enter.
function tagPicker(values, onChange) {
  let picked = [...values];
  const popular = popularTags();
  const box = h("div", { class: "picked" });
  const input = h("input", { type: "text", placeholder: picked.length ? "再加一個…" : "點下面的標籤，或輸入後按 Enter" });
  const suggest = h("div", { class: "suggest" });
  const add = (t) => { if (t && !picked.includes(t)) picked.push(t); draw(); onChange(); };
  function draw() {
    box.replaceChildren(...picked.map((t) => h("button", { type: "button", class: "chip on x", title: "移除",
      onclick: () => { picked = picked.filter((x) => x !== t); draw(); onChange(); } }, t)), input);
    const q = input.value.trim().toLowerCase();
    const list = popular.filter((t) => !picked.includes(t) && (!q || t.toLowerCase().includes(q))).slice(0, 16);
    suggest.replaceChildren(...(list.length ? [h("span", { class: "help" }, q ? "符合：" : "常見：")] : []),
      ...list.map((t) => h("button", { type: "button", class: "chip", onclick: () => { input.value = ""; add(t); } }, t)));
  }
  input.addEventListener("input", draw);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); const v = input.value.trim(); input.value = ""; add(v); input.focus(); }
    else if (e.key === "Backspace" && !input.value && picked.length) { picked.pop(); draw(); onChange(); }
  });
  draw();
  const el = h("div", { class: "tagpick" }, box, suggest);
  el.value = () => picked;
  return el;
}

function simpleEditor(values, onChange) {
  const list = h("div", { class: "simple-conds" });
  const addBar = h("div", { class: "cond-add" });
  const cur = S.deals.find((d) => d.currency)?.currency;
  const rows = SIMPLE.map((s) => {
    let active = values[s.id] !== undefined;
    let input = null;
    if (s.tags) {
      input = tagPicker(values[s.id] || [], () => onChange());
    } else if (!s.cond) {
      const v = values[s.id] ?? (s.text_value ? "" : s.def);
      input = h("input", s.text_value ? { type: "text", value: v, placeholder: s.ph, class: "sc-text" }
        : { type: "number", value: v, min: 0, class: "sc-num" });
      input.addEventListener("input", () => onChange());
    }
    const unit = s.id === "price" && cur ? cur : s.unit;
    const row = h("div", { class: `sc-row ${s.tags ? "wrap" : ""}` },
      h("span", { class: "sc-label" }, s.text, s.hint ? h("small", { class: "help" }, s.hint) : null),
      input, unit ? h("span", { class: "muted" }, unit) : null, h("span", { class: "grow" }),
      h("button", { type: "button", class: "x", title: "移除這個條件", "aria-label": `移除「${s.text}」`,
        onclick: () => { active = false; sync(); onChange(); } }, icon("x")));
    row.s = s;
    row.on = () => active;
    row.add = () => {
      active = true; sync(); onChange();
      const f = input && (input.tagName === "INPUT" ? input : $("input", input));
      f?.focus(); f?.select?.();
    };
    row.read = () => {
      if (!active) return null;
      if (s.cond) return { ...s.cond };
      if (s.tags) { const v = input.value(); return v.length ? { field: s.field, op: s.op, value: v } : null; }
      const raw = input.value.trim();
      if (raw === "") return null;
      return { field: s.field, op: s.op, value: s.text_value ? raw : +raw };
    };
    // turned on but nothing filled in: saving it would quietly drop the condition
    row.empty = () => active && !s.cond && !row.read();
    row.focusInput = () => { const f = input && (input.tagName === "INPUT" ? input : $("input", input)); f?.focus(); };
    return row;
  });
  function sync() {
    const on = rows.filter((r) => r.on());
    list.replaceChildren(...(on.length ? on
      : [h("div", { class: "sc-empty" }, "還沒有條件，從下面加一個吧。")]));
    const off = rows.filter((r) => !r.on());
    addBar.replaceChildren(...(off.length ? [h("span", { class: "help" }, "加條件")] : []),
      ...off.map((r) => h("button", { type: "button", class: "chip add", onclick: () => r.add() }, "＋ ", r.s.text.replace(/（.*）/, ""))));
  }
  sync();
  return { el: h("div", { class: "conds-box" }, list, addBar), read: () => rows.map((r) => r.read()).filter(Boolean),
    firstEmpty: () => rows.find((r) => r.empty()) || null };
}

// Starting points for a new rule.
const C = {
  free: { field: "free_to_keep", op: "==", value: true }, notOwned: { field: "owned", op: "!=", value: true },
  disc: (v) => ({ field: "discount_pct", op: ">=", value: v }), rev: (v) => ({ field: "review_pct", op: ">=", value: v }),
  cnt: (v) => ({ field: "review_count", op: ">=", value: v }), price: (v) => ({ field: "price_final", op: "<=", value: v }),
};
const TEMPLATES = [
  { icon: "gift", name: "限時免費遊戲", about: "可以免費領取、永久保留的遊戲",
    rule: { conditions: [C.free, C.notOwned], stop: true, priority: 100 } },
  { icon: "star", name: "好評遊戲大折扣", about: "評價好、折扣大的熱門遊戲",
    rule: { conditions: [C.disc(70), C.rev(85), C.cnt(1000)], limit: 10, sort: "-review_count" } },
  { icon: "heart", name: "我喜歡的類型", about: "挑幾個喜歡的標籤，有打折就通知",
    rule: { conditions: [C.disc(50), { field: "tags", op: "contains_any", value: [] }] } },
  { icon: "coin", name: "便宜好遊戲", about: "不超過 100 元、評價好的遊戲",
    rule: { conditions: [C.price(100), C.rev(80)] } },
  { icon: "down", name: "史低提醒", about: "價格是這台電腦記錄到的最低時通知",
    rule: { conditions: [{ field: "at_history_low", op: "==", value: true }, C.disc(1)] } },
  { icon: "gift", name: "組合包特價", about: "正在特價、你還沒全部擁有的 Steam 組合包",
    rule: { conditions: [{ field: "kind", op: "==", value: "bundle" }, C.disc(50), C.notOwned] } },
  { icon: "search", name: "指定遊戲", about: "等某款遊戲打折：直接到 Steam 搜尋它",
    rule: { conditions: [{ field: "title", op: "contains", value: "" }] } },
  { icon: "plus", name: "從空白開始", about: "自己勾選要哪些條件", rule: { conditions: [] } },
];

function ruleIcon(r) {
  const v = parseSimple(r.conditions, r.match, r.expr) || {};
  return v.free ? "gift" : v.tags ? "heart" : v.low ? "down" : v.title !== undefined ? "search" : v.price !== undefined ? "coin" : "star";
}

function intro(text, guide, ...actions) {
  return h("div", { class: "intro" }, h("span", {}, text), h("span", { class: "grow" }), actions,
    guide ? h("button", { class: "help-btn", title: "說明", onclick: () => showGuide(guide) }, "?") : null);
}

function stopClick(el) { el.addEventListener("click", (e) => e.stopPropagation()); return el; }

// One colour for every tile's icon (rules, sources, templates): the shape tells them apart.
function tileIcon(name) { return h("span", { class: "ico" }, icon(name)); }

VIEWS.rules = () => {
  const raw = S.config || {};
  const rules = raw.rules || [];
  const counts = {};
  for (const d of S.deals) for (const r of d.matched_rules) counts[r] = (counts[r] || 0) + 1;
  const defaults = (raw.settings?.default_notify || []).filter((n) => n !== "console");
  return h("div", {},
    intro("每條規則是一句「什麼樣的特價要通知我」。同一款遊戲只通知一次，變得更便宜才會再提醒。", "rules",
      h("button", { class: "btn primary", onclick: newRule }, icon("plus"), "新增規則")),
    h("div", { class: "tiles" }, rules.map((r, i) => {
      const on = r.enabled !== false;
      const via = (r.notify || defaults).filter((n) => n !== "console");
      const n = counts[r.name] || 0;
      return h("div", { class: `tile click ${on ? "" : "off"}`, tabindex: 0, "data-click": "", title: "點一下編輯", onclick: () => editRule(i) },
        h("div", { class: "top" }, tileIcon(ruleIcon(r)), h("div", { class: "name" }, r.name),
          stopClick(switchEl(on, async (v) => { const c = clone(raw); c.rules[i].enabled = v; await saveConfig(c, v ? `已開啟「${r.name}」` : `已關閉「${r.name}」`); await reloadDeals(); }, `開啟／關閉「${r.name}」`))),
        h("div", { class: "desc" }, ruleSummary(r)),
        h("div", { class: "foot" },
          on ? h("span", { class: `chipline ${n ? "on" : ""}` }, `${n} 款符合`) : h("span", { class: "chipline" }, "已關閉"),
          h("span", { class: "grow" }),
          h("span", {}, via.length ? `→ ${via.join("、")}` : "沒有通知方式")));
    })),
    rules.length ? null : h("div", { class: "empty" }, h("b", {}, "還沒有規則"), "按「新增規則」，從範本開始最簡單。"));
};

function newRule() {
  const close = openModal("新增規則", [
    h("div", { class: "help" }, "先選一個最接近的，下一步可以再調整。"),
    h("div", { class: "tpl-grid" }, TEMPLATES.map((t) => h("button", { class: "tpl", onclick: () => { close(); editRule(-1, t); } },
      tileIcon(t.icon), h("b", {}, t.name), h("small", {}, t.about)))),
  ], [h("button", { class: "btn", onclick: () => close() }, "取消")], { wide: true });
}

function uniqueName(base) {
  const names = new Set((S.config.rules || []).map((r) => r.name));
  if (!names.has(base)) return base;
  for (let i = 2; ; i++) if (!names.has(`${base} ${i}`)) return `${base} ${i}`;
}

function editRule(index, tpl) {
  const raw = S.config;
  const isNew = index < 0;
  const orig = isNew ? { enabled: true, ...clone(tpl.rule), name: uniqueName(tpl.name) } : clone(raw.rules[index]);
  const name = h("input", { type: "text", value: orig.name });
  const start = parseSimple(orig.conditions, orig.match, orig.expr);
  const later_ = debounce(() => preview(), 250);
  const simple = start ? simpleEditor(start, later_) : null;
  const stores = chipSelect(Object.entries(STORE), orig.stores, later_);
  const notify = chipSelect(visibleNotifiers().map((s) => [s, s]), orig.notify, null);
  let renotify = orig.renotify || "better";
  const againOpts = [["better", "更便宜時再通知"], ["never", "只通知一次"]];
  if (renotify === "always") againOpts.push(["always", "每次檢查都通知"]);
  const again = segmented(againOpts, renotify, (v) => { renotify = v; });
  let limit = orig.limit || 0;
  const limitOpts = [[0, "不限"], [3, "3 款"], [5, "5 款"], [10, "10 款"], [20, "20 款"]];
  if (!limitOpts.some(([v]) => v === limit)) limitOpts.push([limit, `${limit} 款`]);
  const limitSel = select(limit, limitOpts, (v) => { limit = +v; preview(); });
  const prev = h("div", { class: "preview" }, "計算中…");
  const err = h("div", { class: "form-err", role: "alert", hidden: true });
  const showErr = (text) => { err.textContent = text; err.hidden = false; err.scrollIntoView({ block: "nearest" }); };

  function read() {
    const r = { ...orig, name: name.value.trim(), enabled: orig.enabled !== false };
    const set = (k, v, empty) => { if (v === empty || v === "" || (Array.isArray(v) && !v.length)) delete r[k]; else r[k] = v; };
    if (simple) {
      r.conditions = simple.read();
      if (!r.conditions.length) delete r.conditions;
      delete r.match; delete r.expr;
      set("stores", stores.value(), null);
    }
    set("notify", notify.value(), null);
    set("renotify", renotify, "better");
    set("limit", limit, 0);
    if (r.limit && !r.sort) r.sort = "-discount_pct";
    return r;
  }
  async function preview() {
    err.hidden = true;
    try {
      const res = await window.pywebview.api.preview_rule(read());
      if (res.error) { prev.replaceChildren(h("span", { class: "err" }, res.error)); return; }
      prev.replaceChildren(...[h("b", {}, res.count ? `目前有 ${res.count} 款符合` : "目前沒有符合的特價",
          res.limit && res.count > res.limit ? `，每次最多通知 ${res.limit} 款` : ""),
        res.sample.length ? h("ul", {}, res.sample.slice(0, 5).map((s) => h("li", {}, `${s.title}　${s.discount_pct ? `-${s.discount_pct}%　` : ""}${s.price_text}`))) : null,
        res.count > Math.min(5, res.sample.length) ? h("div", { class: "muted" }, `還有 ${res.count - Math.min(5, res.sample.length)} 款`) : null].filter(Boolean));
    } catch (e) { prev.textContent = String(e); }
  }

  const body = [
    field("名稱", name),
    simple ? h("div", { class: "field" },
      h("span", {}, "什麼樣的特價要通知你？", h("small", { class: "help", style: { marginLeft: "8px" } }, "全部條件都符合才通知")),
      simple.el, err,
      h("div", { class: "sc-stores" }, h("span", { class: "help" }, "只看這些商店"), stores, h("span", { class: "help" }, "都不選＝全部")))
    : h("div", { class: "note" }, h("b", {}, "這條規則是在設定檔裡寫的進階條件"), h("div", { class: "help", style: { margin: "4px 0 8px" } }, ruleSummary(orig)),
      h("button", { class: "btn small", onclick: () => { close(); editRawConfig(); } }, "在設定檔中修改")),
    prev,
    h("details", { class: "more", open: orig.renotify === "never" || !!orig.limit || !!orig.notify?.length },
      h("summary", {}, "更多選項"),
      h("div", {},
        h("div", { class: "cols" },
          field("同一款遊戲", again),
          field("每次最多通知", limitSel, "超過時先通知折扣最多的")),
        field("用哪些方式通知", notify, "都不選就用「通知方式」頁面裡標為預設的。"))),
  ];
  const close = openModal(isNew ? "新增規則" : "編輯規則", body, [
    isNew ? null : h("button", { class: "btn danger left", onclick: () => askInDialog(`確定要刪除「${orig.name}」嗎？`, "刪除", async () => {
      const c = clone(raw); c.rules.splice(index, 1); await saveConfig(c, "已刪除"); close(); await reloadDeals();
    }) }, "刪除"),
    h("button", { class: "btn", onclick: () => close() }, "取消"),
    h("button", { class: "btn primary", onclick: async () => {
      const r = read();
      if (!r.name) { toast("請輸入名稱", "error"); name.focus(); return; }
      if (simple) {
        const empty = simple.firstEmpty();
        if (empty) { showErr(`「${empty.s.text.replace(/（.*）/, "")}」還沒填`); empty.focusInput(); return; }
        if (!r.conditions?.length) { showErr("至少要有一個條件"); return; }
      }
      const c = clone(raw); c.rules = c.rules || [];
      if (c.rules.some((x, i) => x.name === r.name && i !== index)) { toast("已經有同名的規則", "error"); return; }
      isNew ? c.rules.push(r) : (c.rules[index] = r);
      try {
        await saveConfig(c);
        if (!isNew && r.name !== orig.name) await call("rename_rule", orig.name, r.name);
        close(); await reloadDeals();
      } catch {}
    } }, "儲存")], { wide: true, dirty: () => JSON.stringify(read()) !== initial });
  const initial = JSON.stringify(read());
  preview();
}

function segmented(options, value, onchange) {
  const wrap = h("div", { class: "seg" });
  const draw = () => wrap.replaceChildren(...options.map(([v, l]) => h("button", { type: "button", class: v === value ? "on" : "",
    onclick: () => { value = v; draw(); onchange(v); } }, l)));
  draw();
  return wrap;
}

// ------------------------------------------------------------------ sources & notifiers
const STEAM_PRESETS = [["specials", "1", "特價中"], ["category1", "998", "只要遊戲"], ["maxprice", "free", "免費"],
  ["sort_by", "Reviews_DESC", "依評價排序"], ["supportedlang", "tchinese", "支援繁中"]];

function schemaForm(schema, values, defaults) {
  const rows = [], readers = [], adv = [];
  let advUsed = false;
  for (const s of schema) {
    const v = values[s.key] ?? defaults?.[s.key];
    let input, read;
    if (s.type === "bool") {
      const sw = switchEl(v); input = h("div", {}, sw); read = () => sw.input.checked;
    } else if (s.type === "number") {
      input = h("input", { type: "number", value: values[s.key] ?? "", placeholder: defaults?.[s.key] ?? "" });
      read = () => input.value === "" ? undefined : +input.value;
    } else if (s.type === "select") {
      input = h("select", {}, s.options.map((o) => Array.isArray(o) ? o : [o, o]).map(([k, l]) => h("option", { value: k, selected: k === v }, l)));
      read = () => input.value;
    } else if (s.type === "textarea") {
      input = h("textarea", { class: "code", rows: 3, placeholder: defaults?.[s.key] || "" }, values[s.key] ?? "");
      read = () => input.value || undefined;
    } else if (s.type === "numlist") {
      input = h("input", { type: "text", value: (v || []).join(", ") });
      read = () => input.value.split(/[,\s，]+/).filter(Boolean).map(Number).filter((n) => !isNaN(n));
    } else if (s.type === "list") {
      input = h("textarea", { class: "code", rows: 3, placeholder: "一行一個" }, (v || []).join("\n"));
      read = () => input.value.split("\n").map((x) => x.trim()).filter(Boolean);
    } else if (s.type === "kv") {
      const box = h("div", { class: "conds" });
      const addRow = (k = "", val = "") => {
        const kI = h("input", { type: "text", value: k, placeholder: "名稱" }), vI = h("input", { type: "text", value: val, placeholder: "值" });
        const row = h("div", { class: "kv-row" }, kI, vI, h("button", { type: "button", class: "x", onclick: () => row.remove() }, "✕"));
        row.read = () => [kI.value.trim(), vI.value.trim()]; box.append(row);
      };
      Object.entries(v || {}).forEach(([k, val]) => addRow(k, String(val)));
      const presets = s.key === "params" ? h("div", { class: "chips" }, h("span", { class: "muted", style: { fontSize: "13px" } }, "常用："),
        STEAM_PRESETS.map(([k, val, label]) => h("button", { type: "button", class: "chip", onclick: () => {
          const hit = $$(".kv-row", box).find((r) => r.read()[0] === k);
          if (hit) $$("input", hit)[1].value = val; else addRow(k, val);
        } }, label))) : null;
      input = h("div", { class: "conds" }, box, presets, h("div", {}, h("button", { type: "button", class: "btn small", onclick: () => addRow() }, icon("plus"), "加一個")));
      read = () => Object.fromEntries($$(".kv-row", box).map((r) => r.read()).filter(([k]) => k)
        .map(([k, val]) => [k, val !== "" && !isNaN(+val) ? +val : val === "true" ? true : val === "false" ? false : val]));
    } else {
      input = h("input", { type: s.type === "secret" ? "password" : "text", value: values[s.key] ?? "", placeholder: defaults?.[s.key] ?? "" });
      if (s.type === "secret") input.addEventListener("focus", () => (input.type = "text"));
      read = () => input.value.trim() || undefined;
    }
    const help = s.guide ? h("span", {}, s.help ? s.help + "　" : "", guideLink(s.guide)) : s.help;
    const el = s.type === "kv" || s.type === "bool" ? h("div", { class: "field" }, h("span", {}, s.label), input, help ? h("div", { class: "help" }, help) : null)
      : field(s.label, input, help);
    (s.advanced ? adv : rows).push(el);
    if (s.advanced && values[s.key] !== undefined && values[s.key] !== "") advUsed = true;
    readers.push([s.key, read]);
  }
  if (adv.length) rows.push(h("details", { class: "more", open: advUsed }, h("summary", {}, "進階選項"),
    h("div", { class: "conds", style: { gap: "14px" } }, adv)));
  return { el: h("div", { class: "conds", style: { gap: "14px" } }, rows), read: () => Object.fromEntries(readers.map(([k, r]) => [k, r()])) };
}

function renameRefs(c, kind, from, to) {
  const key = kind === "sources" ? "sources" : "notify";
  const fix = (list) => list.map((x) => (x === from ? to : x)).filter(Boolean);
  for (const r of c.rules || []) if (r[key]) { r[key] = fix(r[key]); if (!r[key].length) delete r[key]; }
  if (kind === "notifiers" && c.settings?.default_notify) c.settings.default_notify = fix(c.settings.default_notify);
}

function entityEditor(kind, name) {
  const raw = S.config;
  const isNew = name === null;
  const current = isNew ? null : S.config[kind][name]?.type;
  const types = Object.fromEntries(Object.entries(kind === "sources" ? S.info.source_types : S.info.notifier_types)
    .filter(([k, t]) => k === current || (k !== "console" && !t.advanced)));
  const orig = isNew ? { type: Object.keys(types)[0] } : clone(raw[kind][name]);
  const noun = kind === "sources" ? "資料來源" : "通知方式";
  const nameI = h("input", { type: "text", value: isNew ? "" : name, placeholder: kind === "sources" ? "例如：我的願望清單" : "例如：Discord 頻道" });
  const typeSel = h("select", { disabled: !isNew }, Object.entries(types).map(([k, t]) => h("option", { value: k, selected: k === orig.type }, t.label || k)));
  const desc = h("div", { class: "help" });
  const formWrap = h("div");
  const defaults = raw.settings?.default_notify || [];
  const isDefault = h("input", { type: "checkbox", checked: isNew ? !visibleNotifiers().length : defaults.includes(name) });
  let form;
  const build = () => {
    const t = types[typeSel.value];
    desc.textContent = t.description || "";
    desc.hidden = !t.description;
    form = t.schema.length ? schemaForm(t.schema, typeSel.value === orig.type ? orig : {}, t.defaults) : null;
    formWrap.replaceChildren(form ? form.el : h("div", { class: "muted" }, "這個類型沒有其他設定。"));
  };
  typeSel.onchange = build; build();
  const read = () => {
    const cfg = { ...orig, type: typeSel.value };
    if (form) for (const [k, v] of Object.entries(form.read())) {
      if (v === undefined || (Array.isArray(v) && !v.length && k !== "appids")) delete cfg[k]; else cfg[k] = v;
    }
    return cfg;
  };
  const buttons = [];
  if (!isNew) buttons.push(h("button", { class: "btn danger left", onclick: () => askInDialog(`確定要刪除「${name}」嗎？`, "刪除", async () => {
    const c = clone(raw); delete c[kind][name]; renameRefs(c, kind, name, null);
    await saveConfig(c, "已刪除"); close(); rerender();
  }) }, "刪除"));
  if (kind === "notifiers") buttons.push(h("button", { class: `btn ${isNew ? "left" : ""}`, onclick: async () => {
    try { await call("test_notifier", nameI.value.trim() || "test", read()); toast("已送出測試通知"); } catch {}
  } }, "傳送測試"));
  buttons.push(h("button", { class: "btn", onclick: () => close() }, "取消"));
  buttons.push(h("button", { class: "btn primary", onclick: async () => {
    const newName = nameI.value.trim();
    if (!newName) { toast("請輸入名稱", "error"); nameI.focus(); return; }
    const c = clone(raw); c[kind] = c[kind] || {};
    if (newName !== name && c[kind][newName]) { toast("已經有同名的項目", "error"); return; }
    const entries = Object.entries(c[kind]).map(([k, v]) => (k === name ? [newName, read()] : [k, v]));
    if (isNew) entries.push([newName, read()]);
    c[kind] = Object.fromEntries(entries);
    if (!isNew && newName !== name) renameRefs(c, kind, name, newName);
    if (kind === "notifiers") {
      c.settings = c.settings || {};
      const d = (c.settings.default_notify || []).filter((n) => n !== newName);
      if (isDefault.checked) d.push(newName);
      c.settings.default_notify = d;
    }
    try { await saveConfig(c); close(); rerender(); } catch {}
  } }, "儲存"));
  const snapshot = () => JSON.stringify([nameI.value, typeSel.value, read(), isDefault.checked]);
  const close = openModal(isNew ? `新增${noun}` : `編輯${noun}`, [
    h("div", { class: "cols" }, field("名稱", nameI), field("類型", typeSel)), desc, formWrap,
    kind === "notifiers" ? h("label", { class: "check" }, isDefault, "設為預設（規則沒有指定通知方式時使用）") : null,
  ], buttons, { dirty: () => snapshot() !== initial });
  const initial = snapshot();
}

const SRC_ICON = { epic_promotions: "gift", steam_search: "tag", steam_wishlist: "heart", steam_apps: "list", steam_terms: "search" };
const REGIONS = [["tw", "台灣"], ["hk", "香港"], ["jp", "日本"], ["kr", "韓國"], ["us", "美國"], ["gb", "英國"], ["cn", "中國"]];
const HOURS = [1, 2, 3, 6, 12, 24];

async function saveSetting(k, v, msg) {
  const c = clone(S.config); c.settings = c.settings || {};
  if (v === undefined) delete c.settings[k]; else c.settings[k] = v;
  await saveConfig(c, msg);
}

function settingCard(title, sub, control, ico) {
  return h("div", { class: "scard" }, ico ? h("span", { class: "ico" }, icon(ico)) : null,
    h("div", { class: "main" }, h("div", { class: "name" }, title), sub ? h("div", { class: "desc" }, sub) : null),
    h("div", { class: "side" }, control));
}

VIEWS.sources = () => {
  const raw = S.config || {};
  const st = raw.settings || {};
  const list = S.state?.sources || [];
  const toggle = async (s, on) => {
    if (s.builtin) {
      const off = new Set(st.sources_off || []);
      on ? off.delete(s.name) : off.add(s.name);
      await saveSetting("sources_off", [...off], on ? "已開啟" : "已關閉");
    } else {
      const c = clone(raw); c.sources[s.name].enabled = on; await saveConfig(c, on ? "已開啟" : "已關閉");
    }
    await reloadDeals(); rerender();
  };
  const count = st.steam_specials_count || 1000;
  const countOpts = [200, 500, 1000, 2000].map((n) => [n, `抓 ${n.toLocaleString()} 款`]);
  if (!countOpts.some(([n]) => n === count)) countOpts.push([count, `抓 ${count.toLocaleString()} 款`]);
  const extraCtl = (s) => s.name === "Steam 特價" && s.enabled !== false
    ? stopClick(select(count, countOpts, (v) => saveSetting("steam_specials_count", +v, "已儲存，下次檢查會用新的數量").finally(rerender).catch(() => {})))
    : null;
  const card = (s) => {
    const on = s.enabled !== false;
    // The wishlist reads whichever account the scan will use (see wishlist_account): only when
    // there is none at all does it need a Steam sign-in.
    const wish = s.type === "steam_wishlist" ? s.account : null;
    const needLogin = s.type === "steam_wishlist" && !wish;
    const badId = wish?.via === "invalid";  // a SteamID in the config file that isn't one
    const noTerms = s.type === "steam_terms" && !(s.terms || []).length;
    const dot = !on || needLogin || noTerms ? "off" : badId || s.failing ? "bad" : "";
    const status = !on ? "已關閉"
      : needLogin ? "登入 Steam 後才會使用"
      : badId ? "需要設定：設定檔裡的 SteamID 要填 17 位數字，或填 auto"
      : noTerms ? "還沒有「名稱包含」的規則，目前不會搜尋"
      : s.failing ? "上次失敗，稍後自動再試"
      : s.last_run ? `${fmtTime(s.last_run)} 檢查過` + (s.next_run && s.next_run > now() + 60 ? `，${later(s.next_run)}再查` : "")
      : "還沒檢查過";
    return h("div", { class: `tile ${on ? "" : "off"}` },
      h("div", { class: "top" },
        tileIcon(SRC_ICON[s.type] || "globe"),
        h("div", { class: "name" }, s.name, s.builtin ? null : h("span", { class: "tagline", style: { marginLeft: "8px" } }, "設定檔")),
        extraCtl(s),   // beside the switch: in the bottom line it pushed the status onto two lines
        switchEl(on, (v) => toggle(s, v), `開啟／關閉「${s.name}」`)),
      h("div", { class: "desc" }, s.about || typeLabel("sources", s.type),
        on && !noTerms && s.terms?.length ? h("div", { class: "terms" }, `搜尋：${s.terms.join("、")}`) : null),
      // Outside the 2-line description, so the account is never cut off.
      on && wish ? h("div", { class: "who" }, wish.via === "local"
        ? `讀這台電腦 Steam 用戶端帳號${wish.name ? `「${wish.name}」` : ""}的公開願望清單`
        : wish.via === "signed_in" ? `讀登入的 Steam 帳號${wish.name ? `「${wish.name}」` : ""}的公開願望清單`
        : wish.via === "config" ? "讀設定檔裡指定的 SteamID 的公開願望清單" : null) : null,
      h("div", { class: "foot" },
        h("span", { class: `dot ${dot}` }), h("span", {}, status),
        on && !needLogin && s.last_run ? h("span", { class: "chipline" }, `${s.count} 款`) : null,
        h("span", { class: "grow" }),
        on && needLogin ? h("button", { class: "btn small", onclick: steamLogin }, "登入 Steam") : null));
  };
  const minutes = st.interval_minutes ?? 360;
  const hourOpts = HOURS.map((x) => [x * 60, `每 ${x} 小時`]);
  if (!hourOpts.some(([m]) => m === minutes)) hourOpts.unshift([minutes, `每 ${minutes} 分鐘`]);
  const region = st.region || "tw";
  const regionOpts = REGIONS.some(([r]) => r === region) ? REGIONS : [[region, region.toUpperCase()], ...REGIONS];
  const builtin = list.filter((s) => s.builtin), extra = list.filter((s) => !s.builtin);
  return h("div", {},
    intro("NekoRadar 會定時到這些地方找特價。查詢方式都已經設定好，只要決定要不要開。", "sources"),
    h("div", { class: "tiles" }, builtin.map(card)),
    extra.length ? [h("div", { class: "stack-title", style: { margin: "32px 0 12px" } }, "其他來源（寫在設定檔裡）"), h("div", { class: "tiles" }, extra.map(card))] : null,
    h("div", { class: "stack" }, h("div", { class: "stack-title" }, "檢查方式"),
      settingCard("多久檢查一次", "限時免費會自動檢查得比較勤，不用另外設定",
        select(minutes, hourOpts, (v) => saveSetting("interval_minutes", +v).catch(() => rerender())), "clock"),
      settingCard("商店地區", "價格、幣別和遊戲名稱的語言會跟著地區",
        select(region, regionOpts, async (v) => {
          const c = clone(raw); c.settings = { ...(c.settings || {}), region: v, history_cc: v };
          try { await saveConfig(c, "已儲存，下次檢查會用新的地區"); } catch {}
          rerender();
        }), "globe")));
};

const NOTI_ICON = { windows_toast: "monitor", discord_webhook: "discord", file: "file", webhook: "globe", command: "list" };
VIEWS.notifiers = () => {
  const raw = S.config || {};
  const defaults = raw.settings?.default_notify || [];
  const entries = Object.entries(raw.notifiers || {}).filter(([n]) => n !== "console");
  return h("div", {},
    intro("有符合規則的特價時，用這些方式通知你。標「預設」的會用在沒有指定通知方式的規則。", "notify",
      h("button", { class: "btn primary", onclick: () => entityEditor("notifiers", null) }, icon("plus"), "新增通知方式")),
    entries.length ? h("div", { class: "rows" }, entries.map(([name, cfg]) => {
      const on = cfg.enabled !== false;
      return h("div", { class: `scard click ${on ? "" : "off"}`, tabindex: 0, "data-click": "", title: "點一下編輯或傳送測試",
        onclick: () => entityEditor("notifiers", name) },
        h("span", { class: "ico" }, icon(NOTI_ICON[cfg.type] || "bell")),
        h("div", { class: "main" },
          h("div", { class: "name" }, name, defaults.includes(name) ? h("span", { class: "tagline" }, "預設") : null),
          typeLabel("notifiers", cfg.type) !== name || cfg.path
            ? h("div", { class: "desc" }, typeLabel("notifiers", cfg.type) + (cfg.path ? `：${cfg.path}` : "")) : null),
        h("div", { class: "side" },
          stopClick(switchEl(on, async (v) => { const c = clone(raw); c.notifiers[name].enabled = v; await saveConfig(c, v ? `已開啟「${name}」` : `已關閉「${name}」`); rerender(); }, `開啟／關閉「${name}」`)),
          h("span", { class: "chev" }, icon("chev"))));
    })) : h("div", { class: "empty" }, h("b", {}, "沒有通知方式"), "新增一個，例如 Windows 通知或 Discord。"));
};

// ------------------------------------------------------------------ activity
// One claim, one line (App.log_claim, 0.1.1): the line names the game, every data item has a result.
// 0.1.0's 「已自動領取 N 款」 lists its games in data without one: those still show their names.
// A discount as a game in a 紀錄 line shows it: 「-90%」, and 「免費」 for 100%.
function offText(pct) { return pct >= 100 ? "免費" : `-${pct}%`; }
function isClaimLine(e) {
  return e?.kind === "claim" && Array.isArray(e.data) && e.data.length > 0 && e.data.every((d) => d && d.result);
}
// What goes under a 紀錄 line: a claim line already names the game, so just the way to its store page;
// any other line (and 0.1.0's 「已自動領取 N 款」) lists its games by name.
function eventItems(e) {
  const open = (d) => () => call("open_url", d.url).catch(() => {});
  if (isClaimLine(e)) return e.data.filter((d) => d.url).map((d) => h("button", { type: "button", class: "linkish",
    "aria-label": `打開《${d.title}》的商店頁面`, title: `打開《${d.title}》的商店頁面`, onclick: open(d) }, "打開商店頁面"));
  return e.data.map((d) => {
    const text = `${d.title}${d.discount_pct ? ` ${offText(d.discount_pct)}` : ""}`;
    return d.url ? h("button", { type: "button", class: "game", onclick: open(d) }, text) : h("span", {}, text);
  });
}

// 紀錄 filters, the same names as store.EVENT_FILTERS. The last one picked is kept in ui.json.
// On the page they are one dropdown (the first reads 「全部類型」 there: logOptionLabel).
const LOG_FILTERS = [["all", "全部"], ["claimed", "已領取"], ["manual", "需要手動"], ["error", "失敗或錯誤"],
  ["notify", "通知"], ["login", "登入相關"], ["scan", "檢查"]];
const LOG_HINTS = {
  claimed: "自動或手動領到的限時免費遊戲（包括本來就擁有的）會記在這裡。",
  manual: "需要你自己動手領取的遊戲會記在這裡，例如要先擁有主程式的 DLC。",
  error: "最近 60 天沒有失敗或錯誤。",
  notify: "依提醒規則送出通知後會記在這裡。",
  login: "登入、登出 Steam，以及登入失效時會記在這裡。",
  scan: "每次檢查各個資料來源的結果會記在這裡。",
};
function logFilter(saved) { return LOG_FILTERS.some(([k]) => k === saved) ? saved : "all"; }
const LOG_LIMIT = 300;  // lines asked for at a time
const logName = (show) => LOG_FILTERS.find(([k]) => k === logFilter(show))[1];
// A search word in a title: long ones cut short.
function logWords(q) { const w = String(q || "").trim(); return w.length > 30 ? `${w.slice(0, 30)}…` : w; }
// The empty 紀錄 page: [title, hint, offer 「顯示全部紀錄」]. all: how many lines 「全部」 has
// (for this search); the button only shows when switching to 全部 would find something.
function logEmpty(show, q, all) {
  show = logFilter(show);
  const words = logWords(q), more = show !== "all" && all > 0;
  if (words) return [`找不到符合「${words}」的紀錄`, more ? `目前只看「${logName(show)}」，全部紀錄裡有 ${all} 筆符合。`
    : "試試別的關鍵字，例如遊戲名稱的一部分。", more];
  if (show === "all") return ["還沒有紀錄", "按右上角的「立即檢查」試試看。", false];
  return [`沒有「${logName(show)}」的紀錄`, LOG_HINTS[show] || "", more];
}
// One choice of the filter dropdown: 「已領取（3）」; 「全部類型」 has no number (it is everything).
function logOptionLabel(k, label, n) {
  if (k === "all") return "全部類型";
  return n == null ? label : `${label}（${n > 999 ? "999+" : n}）`;
}
// What an answer from fetchLog puts on the page; null: nothing, a newer ask is on its way.
// status: the line read out when the list changes (「已領取：3 筆」). The dropdown already shows the
// number, so it is only on screen (quiet: false) when the list is cut short; cut: the note under it.
function logPaint(got, show) {
  if (!got) return null;
  if (got.failed) return { failed: true, status: "讀不到紀錄", quiet: true, cut: "" };
  // lines sent only so a check's summary is whole (hit: false) are not what was asked for;
  // 「檢查」 counts checks (one line per source each), the rest count lines
  const hits = got.evs.filter((e) => e.hit !== false);
  const checks = logFilter(show) === "scan", unit = checks ? "次" : "筆";
  const shown = checks ? new Set(hits.map((e, i) => e.group ?? `line${i}`)).size : hits.length;
  const n = got.counts[logFilter(show)], more = n > shown;
  return { evs: got.evs, counts: got.counts, quiet: !more,
    status: n == null ? "" : `${logName(show)}：${n} ${unit}${more ? `（列出最近 ${shown} ${unit}）` : ""}`,
    cut: more ? `只顯示最近 ${shown} ${unit}，可以用搜尋或篩選縮小範圍。` : "" };
}
// call() for the 紀錄 page, without the toast: when a read fails the page itself says 讀不到紀錄
// (two asks go out at once, so call() would put up the same toast twice).
async function logAsk(name, ...args) {
  // the lines and counts come from the data server (see getData); the rest through the bridge
  if (name === "events") {
    const [limit, show, q] = args;
    return getData("events", { limit, show, q }, () => callQuiet("events", ...args), true);
  }
  if (name === "event_counts") return getData("event_counts", { q: args[0] }, () => callQuiet("event_counts", ...args), true);
  const res = await window.pywebview.api[name](...args);
  if (res && typeof res === "object" && !Array.isArray(res) && res.error) throw new Error(res.error);
  return res;
}
// Ask for one 紀錄 page's lines and chip counts with the filter and search as they are now.
// ticket.n counts the asks: an answer to an older one (the user picked again meanwhile) is null.
async function fetchLog(ask, f, ticket) {
  const mine = ++ticket.n;
  try {
    const [evs, n] = await Promise.all([ask("events", LOG_LIMIT, f.show, f.q), ask("event_counts", f.q)]);
    return mine === ticket.n ? { evs, counts: n?.counts || {} } : null;
  } catch { return mine === ticket.n ? { failed: true } : null; }
}
// Ask, then draw(what logPaint says, whether this answers a press of 「重新載入」: see retryLog);
// an answer that came too late draws nothing.
async function loadLog(ask, f, ticket, draw) {
  const paint = logPaint(await fetchLog(ask, f, ticket), f.show);
  if (paint) draw(paint, ticket.retried === ticket.n);
}
// 「重新載入」 after a failed read: the button waits and status says 讀取中…, so whatever comes back
// changes the text and is read out, even 讀不到紀錄 again. aria-disabled, not disabled: the keyboard
// focus stays on the button while it waits, and pressing it again does nothing.
// ticket.retried: which ask this press made, so its answer (and only its) may move the focus.
function retryLog(btn, status, load, ticket) {
  if (btn.getAttribute("aria-disabled") === "true") return;
  btn.setAttribute("aria-disabled", "true");
  btn.textContent = status.textContent = "讀取中…";
  load();
  ticket.retried = ticket.n;
}
// put() what was read on the page, then give the keyboard focus to find() when 「重新載入」 took it
// away: mine (this answers that press), and the focus is still on the pressed button (old), fell to
// the body, or is on something put() took off the page. Wherever else the user went (the search
// box), it stays there.
function logRefocus(mine, doc, old, put, find) {
  const at = doc.activeElement;  // before put(): afterwards a removed element no longer has the focus
  put();
  if (mine && (!at || at === old || at === doc.body || !at.isConnected)) find()?.focus();
}
// Switch the 紀錄 filter: remembered in ui.json, and the page loads again. false when it already was this one.
function pickLog(f, k, save, load) {
  if (f.show === k) return false;
  f.show = k;
  save({ log_filter: k }).catch(() => {});
  load();
  return true;
}
// After a scan: the 紀錄 page reloads its lines in place (keeps what is typed in its search box).
function refreshViewAfterScan() {
  if (S.view === "activity" && reloadLog) reloadLog(); else if (S.view === "sources") rerender();
}

// ---- 紀錄 as a timeline: one check is one card (a line of summary, the details inside), anything
// else is one line; days are headings. Which check a line belongs to comes from the database
// (e.group, see store._group_events); these functions only arrange what was read.
const nf = (n) => Number(n).toLocaleString("en-US");
// How many deals a source found: what the line saved (data.found); lines from before that was
// saved only say it in the text 「檢查「Steam 特價」：找到 1000 款」. null for any other line.
function logFound(e) {
  if (e.kind !== "source" || e.level !== "info") return null;
  if (Number.isFinite(e.data?.found)) return e.data.found;
  const m = /找到 ([\d,]+) 款/.exec(e.message || "");
  return m ? +m[1].replace(/,/g, "") : null;
}
// The same line inside a card: 「Steam 特價 1,000 款」.
function logSource(e) {
  const found = logFound(e);
  const name = typeof e.data?.source === "string" ? e.data.source : /^檢查「(.+)」：/.exec(e.message || "")?.[1];
  return name && found != null ? `${name} ${nf(found)} 款` : e.message;
}
// A claim line that only says the game was already in the library: nothing was done.
function isOwnedLine(e) {
  return isClaimLine(e) && e.data.every((d) => d.result === "owned");
}
// The dot in front of a line: bad (failed), warn (needs the user, or unsure), good (claimed), "" (nothing to act on).
function logDot(e) {
  if (e.level === "error" || e.tag === "failed") return "bad";
  if (e.level === "warn" || e.tag === "manual") return "warn";
  return e.tag === "claimed" && !isOwnedLine(e) ? "good" : "";
}
const DOT_SAYS = { bad: "失敗", warn: "需要注意", good: "完成" };
// One check in one line. parts: [text, strong]; dot as logDot.
// 「通知 10 款・找到 1,324 款」, 「領取 1 款・1 款要手動」, 「找到 1,298 款，沒有新的」.
// evs: every line of the check, whatever the page is filtered by, so a check reads the same under
// every filter (store.events sends them, marking the ones the filter is about).
function runSummary(evs) {
  let notified = 0, found = 0, sources = 0, claimed = 0, owned = 0, manual = 0, bad = 0, warn = 0;
  for (const e of evs) {
    const dot = logDot(e);
    if (dot === "bad") bad++;
    else if (isOwnedLine(e)) owned += e.data.length;
    else if (e.tag === "manual") manual++;
    else if (dot === "warn") warn++;
    else if (e.tag === "notify" && Array.isArray(e.data)) notified += e.data.length;
    else if (e.tag === "claimed") claimed += isClaimLine(e) || !Array.isArray(e.data) ? 1 : e.data.length;
    else if (logFound(e) != null) { found += logFound(e); sources++; }
  }
  const parts = [];
  if (notified) parts.push([`通知 ${nf(notified)} 款`, true]);
  if (claimed) parts.push([`領取 ${nf(claimed)} 款`, true]);
  if (owned) parts.push([`${nf(owned)} 款已擁有`, false]);
  if (manual) parts.push([`${nf(manual)} 款要手動`, false]);
  if (bad) parts.push([`${nf(bad)} 項失敗`, false]);
  if (warn) parts.push([`${nf(warn)} 項要注意`, false]);
  if (sources) parts.push([parts.length ? `找到 ${nf(found)} 款` : `找到 ${nf(found)} 款，沒有新的`, false]);
  if (!parts.length) parts.push([String(evs[0]?.message || ""), false]);
  return { parts, dot: bad ? "bad" : manual || warn ? "warn" : notified || claimed ? "good" : "" };
}
// The lines read (newest first) as days of entries: [{ label: "今天" | "12/12", entries }], an entry
// being a check { id, ts, evs, shown, sum } or a single line { id: null, ts, ev }. A check sits where its
// newest line is; nowTs: the current time in seconds. evs is all of the check (for its summary),
// shown the lines a filter or search is about, and the failures and warnings it is not about (they
// colour the card's dot, so they are there to see, drawn faint; other e.hit false lines are only for
// the summary).
function logTimeline(evs, nowTs) {
  const dayOf = (ts) => { const d = new Date(ts * 1000); return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`; };
  const days = [], runs = new Map();
  for (const e of evs) {
    if (e.group && runs.has(e.group)) { runs.get(e.group).evs.push(e); continue; }
    const entry = e.group ? { id: String(e.group), ts: e.ts, evs: [e] } : { id: null, ts: e.ts, ev: e };
    if (e.group) runs.set(e.group, entry);
    const key = dayOf(e.ts);
    let day = days[days.length - 1];
    if (!day || day.key !== key) days.push(day = { key, label: key === dayOf(nowTs) ? "今天" : fmtDay(e.ts), entries: [] });
    day.entries.push(entry);
  }
  for (const r of runs.values()) { r.shown = r.evs.filter((e) => e.hit !== false || ["bad", "warn"].includes(logDot(e))); r.sum = runSummary(r.evs); }
  return days;
}
// A check's lines, in the three parts its card shows: what needs a look or was done (claims,
// failures, anything unusual), the notifications with their games, and the sources that were read.
function runParts(evs) {
  const lines = [], notices = [], sources = [];
  for (const e of [...evs].reverse()) {   // in the order they happened
    if (logFound(e) != null) sources.push(e);
    else if (e.tag === "notify" && e.level === "info" && Array.isArray(e.data) && e.data.length) notices.push(e);
    else lines.push(e);
  }
  return { lines, notices, sources };
}

function statusDot(kind) {
  return h("span", { class: `st ${kind}`, role: kind ? "img" : null, "aria-label": DOT_SAYS[kind] || null, "aria-hidden": kind ? null : "true" });
}
// One line: its text, and under it the way to the store page
// (or, for 0.1.0's 「已自動領取 N 款」, the games).
function logLine(e) {
  return h("div", { class: "msg-box" },
    h("div", { class: "msg", title: e.data?.detail ? `技術資訊：${e.data.detail}` : null }, e.message),
    Array.isArray(e.data) && e.data.length ? h("div", { class: "items" }, eventItems(e)) : null);
}
// The games of one notification: name (opens the store page) and discount, two columns.
function gameRows(e) {
  return h("div", { class: "games" }, e.data.map((d) => h("div", {},
    d.url ? h("button", { type: "button", class: "game", title: `打開《${d.title}》的商店頁面`,
      onclick: () => call("open_url", d.url).catch(() => {}) }, d.title) : h("span", { class: "game" }, d.title),
    d.discount_pct ? h("em", {}, offText(d.discount_pct)) : null)));
}
function runBody(evs) {
  const { lines, notices, sources } = runParts(evs);
  return [
    lines.map((e) => h("div", { class: e.hit === false ? "rl aside" : "rl" }, statusDot(logDot(e)), logLine(e))),
    notices.map((e) => [h("div", { class: "grp" }, e.message), gameRows(e)]),
    sources.length ? h("div", { class: "srcs" }, sources.map(logSource).join("・")) : null,
  ].flat(Infinity).filter(Boolean);
}
// One check: a button that opens and closes its details (built when first opened).
// open: as drawn; onToggle(id, open) when the user changes it.
function runCard(r, open, onToggle) {
  const id = `run-${r.id}`;
  const body = h("div", { class: "run-body", id, hidden: true });
  const head = h("button", { type: "button", class: "run-head", "aria-expanded": "false", "aria-controls": id,
    onclick: () => { set(body.hidden); onToggle(r.id, !body.hidden); } },
    h("span", { class: "when", title: new Date(r.ts * 1000).toLocaleString() }, fmtTime(r.ts, false)),
    h("span", { class: "sum" }, r.sum.parts.map(([text, strong], i) => [i ? "・" : null, strong ? h("b", {}, text) : text])),
    h("span", { class: "chev" }, icon("chev")));
  const set = (on) => {
    if (on && !body.firstChild) body.append(...runBody(r.shown));
    body.hidden = !on; head.setAttribute("aria-expanded", String(on));
  };
  set(open);
  return h("div", { class: "tl-row run" }, statusDot(r.sum.dot), head, body);
}
function lineRow(e) {
  return h("div", { class: "tl-row one" }, statusDot(logDot(e)),
    h("span", { class: "when", title: new Date(e.ts * 1000).toLocaleString() }, fmtTime(e.ts, false)), logLine(e));
}
// The whole list. narrowed: a filter or a search is on, so every card starts open (what was
// looked for is inside); otherwise the ones in `open` (a Set of ids the user opened) do.
function timelineView(evs, nowTs, open, narrowed) {
  const toggle = (id, on) => { on ? open.add(id) : open.delete(id); };
  return logTimeline(evs, nowTs).map((day) => [h("h2", { class: "day" }, day.label),
    h("div", { class: "tl" }, day.entries.map((x) => x.id ? runCard(x, narrowed || open.has(x.id), toggle) : lineRow(x.ev)))]).flat();
}

// ---- 「需要你處理」: the few things only the user can do, above the timeline (see nekoradar/attention.py).
// Each has its main action and 「知道了」, which the database remembers.
function attentionDetail(item) {
  return `${item.detail || ""}${item.ends_at ? `${item.detail ? "・" : ""}限免到 ${fmtDay(item.ends_at)}` : ""}`;
}
// ask: logAsk (no toast: when the list can't be read the box just stays away). The box is hidden
// while there is nothing to do. box.load() reads it again.
function attentionBox(ask) {
  const list = h("div", { class: "attn-list" });
  const said = h("span", { class: "sr-only", role: "status", "aria-live": "polite" });
  const box = h("section", { class: "attn", "aria-label": "需要你處理", hidden: true }, h("h2", {}, "需要你處理"), list, said);
  const act = (it) => it.action === "steam_login" ? steamLogin() : call("open_url", it.url).catch(() => {});
  const row = (it, i) => h("div", { class: "attn-item" }, icon("alert"),
    h("div", { class: "t" }, h("b", {}, it.title), h("small", {}, attentionDetail(it))),
    it.action && it.action_label ? h("button", { type: "button", class: "btn small", "aria-label": `${it.action_label}：${it.title}`,
      onclick: () => act(it) }, it.action_label) : null,
    h("button", { type: "button", class: "btn small plain", "aria-label": `知道了，不再顯示：${it.title}`, onclick: () => dismiss(it, i) }, "知道了"));
  // focusAt: after 「知道了」 the keyboard focus goes to the next thing to do, or the search box when none is left
  const draw = (items, focusAt) => {
    box.hidden = !items.length;
    list.replaceChildren(...items.map(row));
    if (focusAt != null) (list.children[Math.min(focusAt, items.length - 1)]?.querySelector("button") || $(".search input"))?.focus();
  };
  const load = async (focusAt) => {
    let items;
    try { items = (await ask("attention")).items || []; } catch { return; }
    draw(items, focusAt);
    return items;
  };
  const dismiss = async (it, i) => {
    try { await ask("attention_dismiss", it.id); }
    catch { toast("這次沒有記下來，請再按一次「知道了」。", "error", 6000); return; }
    if (it.action === "steam_login") await refreshSteam(true);
    const left = await load(i);
    said.textContent = left ? (left.length ? `已收起，還有 ${left.length} 件要處理` : "已收起，沒有要處理的事了") : "";
  };
  box.load = () => load();
  return box;
}

let reloadLog = null;  // the open 紀錄 page's refresh, so a finished scan keeps its search box
VIEWS.activity = () => {
  const f = S.log || (S.log = { show: logFilter(S.ui?.log_filter), q: "", open: new Set() });
  const box = h("div", { class: "log" }, h("div", { class: "empty" }, "讀取中…"));
  const status = h("div", { class: "log-status muted sr-only", role: "status", "aria-live": "polite" });
  const cut = h("div", { class: "log-cut muted" });
  const attn = attentionBox(logAsk);
  let counts = {};
  const ticket = { n: 0 };
  // one dropdown; its choices are relabelled in place, so it keeps the keyboard focus
  const filter = h("select", { class: "log-filter", "aria-label": "篩選紀錄類型", onchange: (e) => pick(e.target.value) },
    LOG_FILTERS.map(([k, label]) => h("option", { value: k }, logOptionLabel(k, label))));
  const drawFilter = () => {
    filter.value = f.show;
    LOG_FILTERS.forEach(([k, label], i) => { filter.options[i].textContent = logOptionLabel(k, label, counts[k]); });
  };
  const pick = (k) => pickLog(f, k, saveUi, load);
  const empty = () => {
    const [title, hint, all] = logEmpty(f.show, f.q, counts.all);
    return h("div", { class: "empty" }, h("b", {}, title), hint,
      all ? h("div", {}, h("button", { class: "btn", onclick: () => pick("all") }, "顯示全部紀錄")) : null);
  };
  let again = null;  // the 「重新載入」 button on the page
  const failed = () => {
    const btn = h("button", { class: "btn", onclick: () => retryLog(btn, status, load, ticket) }, "重新載入");
    return [h("div", { class: "empty" }, h("b", {}, "讀不到紀錄"), "這次沒有讀到，等一下再試一次。", h("div", {}, btn)), btn];
  };
  const draw = (p, mine) => {
    status.textContent = p.status; status.classList.toggle("sr-only", p.quiet); cut.textContent = p.cut;
    const old = again;
    if (p.failed) {  // 重新載入 failed too: onto the new button
      const [el, btn] = failed();
      logRefocus(mine, document, old, () => box.replaceChildren(el), () => btn);
      again = btn;
      return;
    }
    counts = p.counts;
    again = null;  // 重新載入 worked: onto the filter that is showing
    const narrowed = f.show !== "all" || !!f.q.trim();
    logRefocus(mine, document, old, () => { drawFilter(); box.replaceChildren(...(p.evs.length
      ? timelineView(p.evs, now(), f.open, narrowed) : [empty()])); }, () => filter);
  };
  const load = () => { drawFilter(); return loadLog(logAsk, f, ticket, draw); };  // the dropdown first: the picked one shows at once
  const search = h("input", { type: "search", placeholder: "搜尋紀錄或遊戲名稱", maxlength: 100, value: f.q, "aria-label": "搜尋紀錄" });
  search.addEventListener("input", debounce(() => { f.q = search.value; load(); }, 250));
  reloadLog = () => { attn.load(); return load(); };
  reloadLog();
  return h("div", {},
    attn,
    h("div", { class: "filters" }, h("div", { class: "search" }, icon("search"), search), filter),
    status, box, cut,
    h("div", { class: "log-foot muted" }, "紀錄保留 60 天。"));
};

// ------------------------------------------------------------------ settings
// 設定 → 外觀 → 背景: the kind, and 選擇圖片… / 移除圖片 for the user's own picture.
function backgroundCtl(ui) {
  const kind = bgKind(ui);
  const pick = async (btn) => {
    if (btn) btn.disabled = true;
    try {
      const r = await call("choose_background");
      if (r?.ok) { S.hasBackground = true; S.ui = { ...S.ui, background: "custom", background_rev: r.rev }; applyTheme(); toast("已換上新的背景圖"); }
    } catch {} finally { rerender(); }
  };
  const remove = async (btn) => {
    btn.disabled = true;
    try {
      await call("remove_background");
      S.hasBackground = false; S.ui = { ...S.ui, background: "stars", background_rev: 0 };
      dropBackground(); applyTheme(); toast("已移除背景圖");
    }
    catch {} finally { rerender(); }
  };
  const choose = select(kind, BACKGROUNDS, (v) => {
    if (v === "custom" && !S.hasBackground) { pick(null); return; }   // no picture saved: ask for one (cancel: back as it was)
    saveUi({ background: v }).catch(() => rerender());
  });
  choose.setAttribute("aria-label", "背景");
  return h("div", { class: "inline" }, choose,
    kind === "custom" ? h("button", { class: "btn small", onclick: (e) => pick(e.currentTarget) }, "換一張…") : null,
    kind === "custom" ? h("button", { class: "btn small plain", onclick: (e) => remove(e.currentTarget) }, "移除圖片") : null);
}
const ACCENTS = ["#a98bff", "#ff8a3d", "#ff5c8a", "#4c9dff", "#22c3b0", "#5cc96b"];

VIEWS.settings = () => {
  const raw = S.config || {};
  const st = raw.settings || {};
  const ui = S.ui;
  const row = (title, sub, control) => h("div", { class: "setting" }, h("div", { class: "txt" }, h("b", {}, title), sub ? h("small", {}, sub) : null), control);
  const group = (title, ...rows) => h("div", { class: "group" }, title ? h("h3", {}, title) : null, h("div", { class: "box" }, rows));

  const sysAccent = S.info.system_accent;
  const accentCtl = h("div", { class: "swatches" },
    sysAccent ? h("span", { class: `swatch ${ui.accent === "windows" ? "on" : ""}`, title: "跟隨 Windows", style: { background: sysAccent[document.documentElement.dataset.theme] },
      onclick: () => { saveUi({ accent: "windows" }).catch(() => rerender()); rerender(); } }) : null,
    ACCENTS.map((c, i) => h("span", { class: `swatch ${ui.accent === c || (!i && !/^#/.test(ui.accent || "") && !(ui.accent === "windows" && sysAccent)) ? "on" : ""}`, style: { background: c }, onclick: () => { saveUi({ accent: c }).catch(() => rerender()); rerender(); } })));

  const [qa, qb] = (st.quiet_hours || "").split("-");
  const qStart = h("input", { type: "time", value: qa || "23:00" }), qEnd = h("input", { type: "time", value: qb || "08:00" });
  const quietSw = switchEl(!!st.quiet_hours, (on) => saveSetting("quiet_hours", on ? `${qStart.value}-${qEnd.value}` : ""));
  qStart.onchange = qEnd.onchange = () => { if (quietSw.input.checked) saveSetting("quiet_hours", `${qStart.value}-${qEnd.value}`).catch(() => {}); };

  // shown as plain words; saved as the regex the engine expects (a hand-written regex is shown as is)
  const rx = st.ignore_title_regex || "";
  const plain = /^[^\\^$.*+?()[\]{}]*$/.test(rx);
  const words = h("input", { type: "text", value: plain ? rx.split("|").filter(Boolean).join("、") : rx,
    placeholder: "例如：原聲帶、soundtrack、artbook", style: { width: "280px" },
    onchange: (e) => {
      const v = e.target.value.trim();
      const out = !plain && v === rx ? rx
        : v.split(/[、,，|]+/).map((w) => w.trim()).filter(Boolean).map((w) => w.replace(/[\\^$.*+?()[\]{}]/g, "\\$&")).join("|");
      saveSetting("ignore_title_regex", out, "已儲存").catch(() => {});
    } });
  const ignoreBox = h("div", { class: "ignore-list" }, h("span", { class: "muted" }, "讀取中…"));
  (async () => {
    let list;
    try { list = await call("ignored_list"); } catch { ignoreBox.replaceChildren(h("span", { class: "muted" }, "讀不到清單")); return; }
    ignoreBox.replaceChildren(...(list.length ? list.map((x) => h("div", {}, h("span", { title: x.key }, x.title),
      h("button", { class: "btn small plain", onclick: async (e) => {
        e.currentTarget.disabled = true;
        // read the list now, not when the page was drawn, so quick clicks don't undo each other
        const current = S.config.settings?.ignore || [];
        try { await saveSetting("ignore", current.filter((k) => k !== x.key), "已恢復"); } catch { rerender(); return; }
        await reloadDeals(); rerender();
      } }, "恢復"))) : [h("span", { class: "muted" }, "沒有")]));
  })();

  return h("div", { class: "settings" },
    steamGroup(group, row, raw, saveSetting),
    group("通知",
      row("勿擾時段", "這段時間不跳通知，結束後一起送出", h("div", { class: "inline" }, qStart, "到", qEnd, quietSw))),
    group("外觀",
      row("主題", null, select(ui.theme || "system", [["system", "跟隨 Windows"], ["light", "淺色"], ["dark", "深色"]], (v) => saveUi({ theme: v }).catch(() => rerender()))),
      row("背景", "自訂圖片：JPG、PNG、WebP 或 BMP，20 MB 以內", backgroundCtl(ui)),
      row("主色", null, accentCtl),
      row("特價卡片", null, select(ui.card_size || "normal", [["compact", "小（不顯示圖片）"], ["normal", "中"], ["large", "大"]], (v) => saveUi({ card_size: v }).catch(() => rerender())))),
    group("程式",
      S.info.autostart_supported ? row("開機時自動執行", "登入 Windows 後在系統匣執行，不跳出視窗", switchEl(S.info.autostart, async (on) => {
        try { const r = await call("set_autostart", on); S.info.autostart = r.autostart; toast(r.autostart ? "已設定開機自動執行" : "已取消開機自動執行"); } catch { rerender(); }
      })) : null,
      row("關閉視窗時留在系統匣", "繼續在背景檢查和通知；要結束請在系統匣圖示按右鍵 → 結束", switchEl(ui.close_to_tray, (on) => saveUi({ close_to_tray: on }))),
      row("打開程式時不顯示視窗", "直接放在系統匣", switchEl(ui.start_minimized, (on) => saveUi({ start_minimized: on }))),
      row("自動檢查新版本", S.update?.newer ? `有新版本 ${S.update.latest}（你現在用的是 ${S.info.version}）`
        : `目前版本 ${S.info.version}・每天看一次，不會自動下載或安裝`,
        h("div", { class: "inline" },
          h("button", { class: S.update?.newer ? "btn primary" : "btn", onclick: (e) => S.update?.newer ? showUpdate() : checkUpdate(true, e.currentTarget) },
            S.update?.newer ? "下載新版本" : "檢查更新"),
          switchEl(ui.check_updates !== false, (on) => saveUi({ check_updates: on }), "自動檢查新版本")))),
    epicOwnedGroup(group, row),
    group("不想看到的",
      row("名稱有這些字就不顯示", "用頓號或逗號隔開，不分大小寫", words),
      h("div", { class: "setting", style: { alignItems: "flex-start" } }, h("div", { class: "txt" }, h("b", {}, "不再顯示的遊戲"), h("small", {}, "在特價詳細資料按「不再顯示這款」加入")), ignoreBox)),
    h("details", { class: "settings-more" }, h("summary", {}, "進階設定（一般不需要調整）"),
      group("",
        row("重新通知全部", "下次檢查時，目前符合規則的特價會再通知一次", h("button", { class: "btn", onclick: async () => {
          if (!(await confirmBox("忘記已經通知過哪些特價？", "下次檢查時，目前符合規則的特價會重新通知一次。", "確定"))) return;
          const r = await call("forget_notified"); toast(`已清除 ${r.removed} 筆通知記錄`);
        } }, "重新通知…")),
        row("下載共享價格紀錄", "下載專案每天記錄的 Steam 價格，看得到更早的特價；只下載，不上傳",
          switchEl(st.shared_history !== false, (on) => saveSetting("shared_history", on, on ? "已開啟" : "已關閉"))),
        itadRow(row),
        row("對同一個網站的請求間隔", "秒；太短可能被商店暫時封鎖", h("input", { type: "number", min: 0.5, step: 0.5, value: st.request_interval_seconds ?? 1.5, style: { width: "90px" },
          onchange: (e) => saveSetting("request_interval_seconds", +e.target.value).catch(() => rerender()) })),
        row("設定檔", "所有選項都在這個檔案裡，包含畫面上沒有的", h("button", { class: "btn", onclick: editRawConfig }, "編輯設定檔")))),
    h("div", { class: "about" }, `NekoRadar ${S.info.version}`,
      h("span", { class: "faint" }, "·"), h("span", {}, `由 ${S.info.author} 製作`),
      h("span", { class: "faint" }, "·"), h("button", { class: "linkish", onclick: () => call("open_url", S.info.homepage) }, "專案網頁"),
      h("span", { class: "faint" }, "·"), h("button", { class: "linkish", onclick: () => showGuide("start") }, "快速上手"),
      h("span", { class: "faint" }, "·"), h("button", { class: "linkish", onclick: () => showWhatsNew() }, "查看更新內容"),
      h("span", { class: "faint" }, "·"), h("button", { class: "linkish", onclick: () => call("open_folder") }, "打開資料夾")));
};

// Epic 已擁有紀錄: every offer marked 「我已經有了」, each with its own 取消標記, and 清除 for all of
// them. Kept on this PC only; clearing asks first. Taking one mark off removes its line in place,
// so the page doesn't jump.
function epicOwnedGroup(group, row) {
  const sub = h("small", {}, "讀取中…");
  const list = h("div", { class: "ignore-list" });
  let n = 0;
  const say = () => {
    sub.textContent = n ? `你標記了 ${n} 款，之後不再通知。只存在這台電腦。`
      : "還沒有標記。在通知或「特價」頁的 Epic 遊戲按「我已經有了」，之後就不再通知那一款。";
    clear.disabled = !n;
  };
  const clear = h("button", { class: "btn", disabled: true, onclick: async () => {
    if (!(await confirmBox("清除 Epic 已擁有紀錄？", "你標記過「我已經有了」的 Epic 遊戲會全部取消標記，之後又符合規則時會再通知。", "清除", true))) return;
    try {
      const r = await call("epic_owned_clear");
      keepEpicRev(r.rev);
      toast(`已清除 ${r.removed} 款 Epic 遊戲的已擁有標記`);
      n = 0; list.replaceChildren(); say();
      await reloadDeals();
    } catch {}
  } }, "清除紀錄…");
  const line = (m) => {
    const el = h("div", {}, h("span", { title: m.title }, m.title),
      h("button", { class: "btn small plain", "aria-label": `取消${quoted(m.title)}的已擁有標記`, onclick: async (e) => {
        const btn = e.currentTarget;
        btn.disabled = true;
        try {
          const r = await call("epic_owned_remove", m.key);
          keepEpicRev(r.rev);
          toast(`已取消${quoted(m.title)}的已擁有標記`);
          el.remove(); n -= 1; say();
          await reloadDeals();
        } catch { btn.disabled = false; }
      } }, "取消標記"));
    return el;
  };
  call("epic_owned_status").then((st) => {
    n = st.manual.length;
    list.replaceChildren(...st.manual.map(line));
    say();
  }).catch(() => { sub.textContent = "讀不到紀錄"; });
  return group("Epic 已擁有紀錄",
    h("div", { class: "setting", style: { alignItems: "flex-start" } }, h("div", { class: "txt" }, h("b", {}, "標記過「我已經有了」的 Epic 遊戲"), sub, list), clear));
}

// The window changed the Epic owned list itself and already redraws: remember the new revision so
// refreshState doesn't take it for a change made elsewhere (a notification's button) and reload again.
function keepEpicRev(rev) {
  if (S.state && rev !== undefined) S.state.epic_owned_rev = rev;
}

async function editRawConfig() {
  const text = await call("get_config_text");
  const ta = h("textarea", { class: "code", rows: 24, spellcheck: false, style: { whiteSpace: "pre", minHeight: "400px" } }, text);
  ta.addEventListener("keydown", (e) => { if (e.key === "Tab") { e.preventDefault(); ta.setRangeText("  ", ta.selectionStart, ta.selectionEnd, "end"); } });
  const close = openModal("編輯設定檔", [h("div", { class: "help" }, "儲存前會先檢查，有錯誤就不會存。原本的檔案會備份成 config.toml.bak。注意：在其他頁面修改設定時，檔案裡的註解會被移除。"), ta], [
    h("button", { class: "btn", onclick: () => close() }, "取消"),
    h("button", { class: "btn primary", onclick: async () => {
      try { const r = await call("save_config_text", ta.value); S.config = r.config; toast("已儲存"); close(); await reloadAll(); } catch {}
    } }, "儲存")], { wide: true, dirty: () => ta.value !== text });
}

const GUIDES = {
  rules: {
    title: "提醒規則怎麼用",
    steps: [
      "每條規則就是一句「什麼樣的特價要通知我」，例如「折扣至少 70%、好評率至少 85%」。",
      "按「新增規則」選一個範本，再加減條件或修改數字。編輯時下方會即時顯示目前有幾款符合，數量太多就把條件調嚴一點。",
      "「我喜歡的類型」可以直接點選標籤，例如角色扮演、Roguelike；也可以排除不想要的標籤，例如搶先體驗。",
      "同一款遊戲只會通知一次，之後變得更便宜或有新一輪特價時才會再提醒。",
      "不想要某條規則時，把右邊的開關關掉就好，不用刪除。",
    ],
  },
  sources: {
    title: "資料來源是什麼",
    steps: [
      "NekoRadar 會定時到 Steam 和 Epic 查詢特價，這些查詢方式都已經內建好了。",
      "Epic 免費遊戲：每週的免費遊戲和下週預告。Steam 限時免費：原本要錢、現在可以免費領的遊戲。",
      "Steam 特價：評價最高的特價遊戲，預設 1,000 款，可以在卡片上改成 200～2,000 款。越多越完整，但每次檢查越久（1,000 款約 1 分鐘，在背景進行）。",
      "Steam 願望清單：你願望清單裡的特價（願望清單要設成公開）。登入 NekoRadar 的 Steam 帳號優先，沒登入就用這台電腦 Steam 用戶端登入的帳號。Steam 指定遊戲：提醒規則裡用「名稱包含」指定的遊戲，會直接到 Steam 搜尋，不受上面的數量限制。",
      "不需要的關掉即可。「商店地區」決定價格和遊戲名稱用哪個地區的。",
    ],
  },
  notify: {
    title: "通知方式",
    steps: [
      "Windows 通知：電腦右下角跳出的通知，每次檢查最多一則，點了會打開商店頁面。",
      "Discord：發到你指定的頻道，適合想在手機上看或和朋友分享。新增時選「Discord」，照著「怎麼做？」取得 Webhook 網址。",
      "點一下通知方式可以編輯，裡面的「傳送測試」可以馬上確認有沒有收到。",
      "標「預設」的通知方式會用在所有沒有特別指定的規則。",
    ],
  },
  start: {
    title: "快速上手",
    steps: [
      "「特價」頁會列出目前的限時免費和 Steam 特價。點任何一款可以看詳細資料和價格變化。",
      "想收到通知：到「通知方式」確認「Windows 通知」是開著的，按「傳送測試」看看會不會跳出來。也可以加一個 Discord。",
      "想調整哪些特價要通知你：到「提醒規則」，例如把「折扣至少 70%」改成 80%。編輯時會直接顯示目前有幾款符合。",
      "想自動領 Steam 免費遊戲：到「設定」登入 Steam，再打開「自動領取」。只會領免費的，不會購買。Epic 結帳會跳人機驗證，沒辦法自動領，所以 Epic 只會通知你，請自己去領；已經有的可以在通知或「特價」頁按「我已經有了」，之後不再通知。",
      "關掉視窗後程式會留在右下角系統匣，繼續定時檢查。要完全結束，在系統匣的貓咪圖示按右鍵 → 結束。",
    ],
  },
  discord: {
    title: "怎麼取得 Discord Webhook 網址",
    steps: [
      "在 Discord 打開你要收通知的伺服器（需要有「管理 Webhook」權限，自己的伺服器就有）。",
      "伺服器名稱 → 「伺服器設定」 → 「整合」 → 「Webhook」。",
      "按「新 Webhook」，選擇要發訊息的頻道，名稱可以隨便取。",
      "按「複製 Webhook 網址」，回到 NekoRadar 貼到「Webhook 網址」，按「傳送測試」確認。",
      "這個網址等於發文的鑰匙，不要分享給別人。",
    ],
  },
  itad: {
    title: "怎麼申請 IsThereAnyDeal 金鑰",
    steps: [
      "到 IsThereAnyDeal 網站註冊並登入帳號（免費）。建議驗證 email，使用上限會比較高。",
      "打開「My Apps」頁面（按下面的按鈕），註冊一個新的應用程式，名稱可以填 NekoRadar。",
      "註冊完成後頁面會顯示 API Key，把它複製起來。",
      "回到 NekoRadar 的「設定 → 進階設定 → IsThereAnyDeal 金鑰」，貼上後按「儲存」。",
      "之後打開 Steam 遊戲的詳細資料，價格圖就會包含以前的特價紀錄。",
    ],
    url: ["打開 My Apps 頁面", "https://isthereanydeal.com/apps/my/"],
  },
};

function showGuide(name) {
  const g = GUIDES[name];
  const close = openModal(g.title, [
    h("ol", { class: "steps guide" }, g.steps.map((t) => h("li", {}, t))),
    g.url ? h("div", {}, h("button", { class: "btn", onclick: () => call("open_url", g.url[1]) }, icon("ext"), g.url[0])) : null,
  ], [h("button", { class: "btn primary", onclick: () => close() }, "知道了")]);
}

const guideLink = (name, text = "怎麼做？") =>
  h("button", { type: "button", class: "linkish", onclick: (e) => { e.preventDefault(); showGuide(name); } }, text);

function itadRow(row) {
  const status = h("span", { class: "muted", style: { fontSize: "13px" } }, "");
  const input = h("input", { type: "password", placeholder: "貼上 API 金鑰", autocomplete: "off", style: { width: "220px" } });
  const save = h("button", { class: "btn", onclick: async () => {
    save.disabled = true;
    try {
      const r = await call("set_itad_key", input.value);
      input.value = "";
      status.textContent = r.has_key ? "已設定" : "未設定";
      toast(r.has_key ? "已儲存，打開遊戲詳細資料就會看到完整歷史" : "已移除金鑰");
    } catch {} finally { save.disabled = false; }
  } }, "儲存");
  call("itad_status").then((r) => { status.textContent = r.has_key ? "已設定" : "未設定"; }).catch(() => {});
  return row(h("span", {}, "IsThereAnyDeal 金鑰（選填）　", guideLink("itad", "怎麼申請？")),
    "看得到好幾年的價格紀錄；金鑰加密存在這台電腦，留空按儲存就是移除",
    h("div", { style: { display: "flex", gap: "8px", alignItems: "center" } }, status, input, save));
}

// ------------------------------------------------------------------ Steam account
async function refreshSteam(quiet) {
  try { S.steam = await caller(quiet)("steam_status"); bootRecovered("steam"); return true; } catch { S.steam = null; return false; }
}

function canClaim(d) {
  return d.store === "steam" && d.free_to_keep && !d.upcoming && !ended(d) && d.price_final === 0 && !d.owned && d.extra?.steam_packageid;
}

async function claimNow(d, btn) {
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = "領取中…";
  try {
    const r = await call("steam_claim", d.key);
    toast(r.owned ? `你已經擁有《${d.title}》，不用領取` : `已加入你的 Steam 收藏庫：${d.title}`, "ok", 6000);
    closeDrawer(); await refreshSteam(); await reloadDeals();
  } catch { btn.disabled = false; btn.textContent = label; }
}

function claimBox(d) {
  if (!canClaim(d)) return null;
  if (!S.steam?.logged_in) {
    return h("div", { class: "preview" }, "登入 Steam 後可以一鍵領取，或開啟自動領取。",
      h("button", { class: "btn small", style: { marginLeft: "10px" }, onclick: () => { closeDrawer(); steamLogin(); } }, "登入 Steam"));
  }
  if (d.needs_base) return baseGameBox(d);
  return h("div", { class: "btns" }, h("button", { class: "btn primary", onclick: (e) => claimNow(d, e.currentTarget) }, "領取到 Steam 收藏庫"));
}

// A DLC whose base game isn't in the library. Steam won't let the web add even a free
// base game, so the user adds it in the Steam client and comes back (or auto-claim does).
// The explanation always comes from the backend (steam_dlc.message, the same words the
// notifications use); this only picks the buttons. Lookup failures end with an explanation
// and a retry, never a spinner, and show an error toast once per DLC, not on every retry.
const baseGameErrorShown = new Set();
function baseGameBox(d) {
  const box = h("div", { class: "preview", "aria-live": "polite" }, "這是 DLC，你的收藏庫裡還沒有主程式。正在查主程式…");
  const claim = () => h("button", { class: "btn", onclick: (e) => claimNow(d, e.currentTarget) }, "領取到 Steam 收藏庫");
  const row = (...btns) => h("div", { class: "btns", style: { marginTop: "10px" } }, ...btns);
  const addBtn = (b, primary) => h("button", { class: `btn ${primary ? "primary" : ""}`, onclick: () => call("steam_open_base_game", d.key)
    .then(() => toast(`已請 Steam 打開《${b.name}》`, "ok", 6000)).catch(() => {}) }, "先加入主程式");
  const viewBtn = (b) => h("button", { class: "btn", onclick: () => call("open_url", b.url) }, icon("ext"), "查看主程式");
  const failed = (why) => {
    if (why && !baseGameErrorShown.has(d.key)) { baseGameErrorShown.add(d.key); toast(why, "error", 8000); }
    box.replaceChildren(
      h("div", {}, "這是 DLC，要先有主程式才能領，但現在查不到主程式的資料（Steam 可能暫時連不上）。"
        + "可以用下面的「打開商店頁面」從這款 DLC 的頁面找到主程式，或稍後再查一次。"),
      row(h("button", { class: "btn plain", onclick: () => box.replaceWith(baseGameBox(d)) }, icon("refresh"), "再查一次"),
        claim()));
  };
  Promise.resolve().then(() => window.pywebview.api.steam_base_game(d.key)).then((b) => {
    if (b && b.error) return failed(b.error);
    if (!b || !b.appid || !b.message) return failed();
    box.replaceChildren(h("div", {}, b.message),
      b.free === true ? row(addBtn(b, true), claim())
      : b.free === false ? row(viewBtn(b), claim())
      : row(viewBtn(b), addBtn(b, false), claim()));   // unknown: no button is "the" answer
  }).catch(() => failed());   // the app itself failed to answer: the box explains, no technical toast
  return box;
}

// The account (its state in one line, sign in / out on the right), then the switch for claiming
// automatically. Every explanation is one line.
function steamGroup(group, row, raw, saveSetting) {
  const st = S.steam || {};
  const auto = !!raw.settings?.auto_claim_steam;
  const account = st.logged_in
    ? row("Steam 帳號", `已登入：${st.account_name || st.steamid}・收藏庫 ${st.owned_apps} 款${st.owned_checked ? `，${fmtTime(st.owned_checked)} 更新` : ""}`,
      h("div", { class: "btns" },
        h("button", { class: "btn", title: "重新讀取你擁有的遊戲", onclick: async () => {
          try { await call("steam_refresh_owned"); await refreshSteam(); await reloadDeals(); rerender(); toast("已更新收藏庫"); } catch {}
        } }, icon("refresh"), "更新收藏庫"),
        h("button", { class: "btn plain", onclick: async () => {
          if (!(await confirmBox("登出 Steam？", "登出後不會再自動領取，也不會標出已擁有的遊戲。", "登出"))) return;
          await call("steam_logout"); await refreshSteam(); await reloadDeals(); rerender(); toast("已登出");
        } }, "登出")))
    : st.lost ? row("Steam 帳號", `登入已失效${st.lost.account_name ? `（${st.lost.account_name}）` : ""}：${st.lost.reason}。重新登入前不會自動領取`,
      h("div", { class: "btns" },
        h("button", { class: "btn primary", onclick: steamLogin }, "重新登入"),
        h("button", { class: "btn plain", title: "不再顯示這個提醒（不會登入）", onclick: async () => {
          try { await call("steam_dismiss_lost"); await refreshSteam(); rerender(); } catch {}
        } }, "知道了")))
    : row("Steam 帳號", "還沒登入。登入後可以自動領取，也會標出已經擁有的遊戲", h("button", { class: "btn primary", onclick: steamLogin }, "登入 Steam"));
  return group("Steam 自動領取",
    account,
    row("自動領取 Steam 限時免費遊戲", "只領免費的，不會購買；Epic 不能自動領，只會通知你",
      st.logged_in ? switchEl(auto, async (on) => { await saveSetting("auto_claim_steam", on, on ? "已開啟自動領取" : "已關閉自動領取"); rerender(); })
        : h("span", { class: "muted", style: { fontSize: "13px" } }, "需要先登入")));
}

function steamLogin() {
  let alive = true, mode = "qr", gen = 0, pwFresh = false;
  const tabs = h("div", { class: "seg" });
  const pane = h("div", { class: "login-pane" });
  const status = h("div", { class: "muted", style: { fontSize: "13px", minHeight: "20px" } });
  const done = async (r) => {
    alive = false; close();
    toast(`已登入 Steam：${r.account_name || ""}`);
    await refreshSteam(); await reloadDeals();
    if (S.view === "settings") rerender(); else if (S.view === "activity" && reloadLog) reloadLog();
  };
  const fail = (e) => {
    // let the user try again: buttons back on, and the 用帳號密碼 tab can restart the form
    $$("button", pane).forEach((b) => { b.disabled = false; });
    pwFresh = false;
    status.replaceChildren(String(e.message || e), mode === "qr"
      ? h("button", { class: "btn small", style: { marginLeft: "10px" }, onclick: () => showQr() }, "重新產生 QR Code") : "");
    status.style.color = "var(--bad)";
  };
  const say = (t) => { status.textContent = t; status.style.color = ""; };
  async function pollLoop(interval) {
    const my = ++gen;  // only the newest loop keeps polling
    while (alive && my === gen) {
      await new Promise((res) => setTimeout(res, Math.max(1, interval || 5) * 1000));
      if (!alive || my !== gen) return;
      let r;
      try { r = await window.pywebview.api.steam_login_poll(); } catch (e) { fail(e); return; }
      if (!alive) return;
      if (r.error) { fail(r.error); return; }
      if (r.done) { await done(r); return; }
      if (r.qr) $(".qr", pane)?.replaceChildren(svgEl(r.qr));
      if (r.scanned) say("已掃描，請在手機上按「確認登入」。");
    }
  }
  const svgEl = (markup) => { const w = h("div"); w.innerHTML = markup; return w.firstChild; };
  async function showQr() {
    mode = "qr"; setTabs();
    const box = h("div", { class: "qr" }, h("span", { class: "muted" }, "產生中…"));
    pane.replaceChildren(h("div", { class: "qr-wrap" }, box, h("ol", { class: "steps" },
      h("li", {}, "打開手機上的 Steam App"), h("li", {}, "點下方的盾牌圖示（Steam Guard）"),
      h("li", {}, "選「掃描 QR 碼」，對準左邊的圖"), h("li", {}, "在手機上按「確認登入」"))));
    say("");
    try {
      const r = await call("steam_login_qr");
      if (!alive || mode !== "qr") return;
      box.replaceChildren(svgEl(r.qr));
      pollLoop(r.interval);
    } catch (e) { fail(e); }
  }
  function showPassword() {
    mode = "password"; pwFresh = true; setTabs(); gen++;
    window.pywebview.api.steam_login_cancel();
    const user = h("input", { type: "text", placeholder: "Steam 帳號名稱（不是暱稱）", autocomplete: "username" });
    if (S.steam?.lost?.account_name) user.value = S.steam.lost.account_name;  // signing in again after it stopped working
    const pass = h("input", { type: "password", placeholder: "密碼", autocomplete: "current-password" });
    const go = h("button", { class: "btn primary", onclick: async () => {
      go.disabled = true; pwFresh = false; say("登入中…");
      try {
        const r = await call("steam_login_password", user.value, pass.value);
        pass.value = "";
        if (r.need === "none" || r.need === "confirm") { say("請在手機 Steam App 或信箱確認這次登入。"); pollLoop(3); return; }
        askCode(r);
      } catch (e) { fail(e); go.disabled = false; }
    } }, "登入");
    pass.addEventListener("keydown", (e) => { if (e.key === "Enter") go.click(); });
    pane.replaceChildren(h("div", { class: "conds", style: { maxWidth: "360px" } },
      field("帳號", user), field("密碼", pass), h("div", {}, go),
      h("div", { class: "help" }, "密碼只用來向 Steam 登入，NekoRadar 不會保存。")));
    say("");
    setTimeout(() => user.focus(), 0);
    // prefill the account name the Steam client on this computer uses
    window.pywebview.api.local_steam_account().then((r) => {
      if (r?.account_name && !user.value && mode === "password") { user.value = r.account_name; pass.focus(); }
    }).catch(() => {});
  }
  function askCode(r) {
    const code = h("input", { type: "text", placeholder: "例如 ABC12", style: { textTransform: "uppercase", width: "160px" } });
    const send = h("button", { class: "btn primary", onclick: async () => {
      send.disabled = true;
      try { await call("steam_login_code", code.value); say("驗證中…"); pollLoop(1); }
      catch (e) { fail(e); send.disabled = false; }
    } }, "送出");
    code.addEventListener("keydown", (e) => { if (e.key === "Enter") send.click(); });
    pane.replaceChildren(h("div", { class: "conds", style: { maxWidth: "420px" } },
      field(r.need === "email_code" ? "輸入寄到你信箱的 Steam Guard 驗證碼" : "輸入手機 Steam App 上的 Steam Guard 驗證碼", code),
      h("div", {}, send),
      r.can_confirm ? h("div", { class: "help" }, "也可以直接在手機 Steam App 上按「確認登入」。") : null));
    say("");
    if (r.can_confirm) pollLoop(3);
    setTimeout(() => code.focus(), 0);
  }
  function setTabs() {
    tabs.replaceChildren(
      h("button", { class: mode === "qr" ? "on" : "", onclick: () => showQr() }, "用 Steam App 掃描"),
      h("button", { class: mode === "password" ? "on" : "", onclick: () => (mode !== "password" || !pwFresh) && showPassword() }, "用帳號密碼"));
  }
  const close = openModal("登入 Steam", [tabs, pane, status,
    h("div", { class: "help" }, "登入資料只存在這台電腦，並用 Windows 加密。NekoRadar 只會領免費遊戲，不會購買。")], [
    h("button", { class: "btn", onclick: () => close() }, "取消")],
  { onClose: () => { if (alive) { alive = false; window.pywebview.api.steam_login_cancel(); } } });
  showQr();
}

// ------------------------------------------------------------------ scanning & state
async function startScan(sources) {
  try {
    const r = await call("scan_now", sources || null);
    if (!r.started) toast("已經在檢查了，進度在上方");
    else showProgress({ started: now(), updated: now(), text: "" });
  } catch {}
}
function setBusy(on, text) {
  const b = $("#scan-btn");
  b.classList.toggle("busy", on); b.disabled = on || !!S.bootTrouble?.fatal;  // fatal: nothing works, it stays off
  $(".label", b).textContent = on ? "檢查中…" : "立即檢查";
  if (!on) hideProgress();
  if (text !== undefined) $("#scan-status").textContent = text;
}

// Scan progress: which source, what step, how far, how long, and why it waits (Steam not answering).
let progTimer = null;
const dur = (s) => { s = Math.max(0, Math.round(s)); const m = Math.floor(s / 60); return m ? `${m} 分 ${pad(s % 60)} 秒` : `${s} 秒`; };
function showProgress(p) {
  S.progress = p;
  setBusy(true);
  $("#scan-progress").hidden = false;
  drawProgress();
  if (!progTimer) progTimer = setInterval(drawProgress, 1000);  // keeps the clock moving between events
}
function hideProgress() {
  clearInterval(progTimer); progTimer = null; S.progress = null;
  $("#scan-progress").hidden = true;
}
// The progress line in words: who is slow or refusing, why, what NekoRadar does about it, and whether
// the user needs to do anything. Reasons (p.note) and advice come from engine.http_reason/http_advice;
// status codes only in the tooltip.
function progressMessage(p, t) {
  const store = p.store ? `${p.store} ` : "商店";  // 「Steam 回應」, 「商店回應」
  // A retry wait counts down to p.until and then goes away; the retried request starts then,
  // so "no news for a while" counts from there too.
  const wait = p.note && p.until ? p.until - t : 0;
  const quiet = t - Math.max(p.updated || t, p.until || 0);
  const slow = !p.finishing && wait <= 0 && quiet > 20;
  const nth = p.tries ? `（第 ${p.attempt}/${p.tries} 次）` : "";
  const advice = p.advice || "不用做任何事";
  const source = p.name ? `正在檢查「${p.name}」${p.count > 1 ? `（第 ${p.index + 1}/${p.count} 個來源）` : ""}` : "";
  if (wait > 0) {
    return { wait, slow, waiting: true, detail: p.detail,
      what: `${p.note}。NekoRadar 會在 ${Math.max(1, Math.ceil(wait))} 秒後自動重試${nth}，${advice}`,
      say: `${p.note}。NekoRadar 稍後會自動重試${nth}` };
  }
  if (slow) {
    const tried = p.attempt ? `，已自動重試 ${p.attempt} 次` : "";
    return { wait, slow, waiting: true, detail: p.attempt ? p.detail : "",
      what: `${store}回應很慢（已等 ${dur(quiet)}）${tried}。NekoRadar 會繼續檢查，${advice}`,
      say: `${store}回應很慢${tried}。NekoRadar 會繼續檢查` };
  }
  const what = p.finishing ? (p.text || "正在比對提醒規則、送出通知")
    : source ? source + (p.text ? `：${p.text}` : "") : "正在準備檢查";
  return { wait, slow, waiting: false, detail: "", what, say: "" };
}
function drawProgress() {
  const p = S.progress;
  if (!p) return;
  const t = now(), elapsed = t - (p.started || t);
  const pct = p.percent ?? null;  // computed once, in Python (progress.ScanProgress)
  const box = $("#scan-progress");
  const bar = $(".bar", box);
  $(".bar i", box).style.width = `${pct ?? 2}%`;
  if (pct == null) bar.removeAttribute("aria-valuenow");  // indeterminate until the sources are counted
  else bar.setAttribute("aria-valuenow", String(pct));
  const m = progressMessage(p, t);
  const w = $(".what", box);
  w.textContent = m.what; w.title = m.detail ? `${m.what}\n（技術資訊：${m.detail}）` : m.what;
  w.classList.toggle("waiting", m.waiting);
  // Screen readers hear why it waits once per wait (not every countdown tick), and when it stalls.
  const live = $(".live", box);
  if (live.textContent !== m.say) live.textContent = m.say;
  const wait = m.wait, slow = m.slow;
  // Time left: from how far along it is, or early on from how long the same sources took last time.
  // Not while stuck waiting: the guess would only keep growing.
  let left = null;
  if (wait > 0 || slow) left = null;
  else if (pct != null && pct >= 15 && pct < 100) left = elapsed * (100 - pct) / pct;
  else if (p.estimate && elapsed < p.estimate) left = p.estimate - elapsed;
  const time = [pct != null ? `${pct}%` : null, `已花 ${dur(elapsed)}`,
    left != null && left >= 5 ? `大約還要 ${dur(left)}` : null].filter(Boolean).join(" · ");
  const tbox = $(".time", box);
  if (tbox.textContent !== time)  // numbers in fixed-width boxes, so the line doesn't jitter every second
    tbox.replaceChildren(...time.split(/(\d+)/).map((x, i) => i % 2 ? h("span", { class: "n" }, x) : x));
  $("#scan-status").textContent = "";  // the percentage is on the progress line; the button says 檢查中…
}

function statusText() {
  const st = S.state;
  if (!st) return "";
  if (st.scanning) return "檢查中…";
  const last = Math.max(0, ...st.sources.map((s) => s.last_run || 0));
  const parts = [];
  if (last) parts.push(`上次檢查 ${fmtTime(last, now() - last > 86400)}`);
  if (st.next_scan) parts.push(st.next_scan > now() + 60 ? `下次約 ${later(st.next_scan)}` : "下次：很快");
  return parts.join("，");
}
async function refreshState(quiet) {
  try {
    const rev = S.state?.epic_owned_rev;
    S.state = await getData("state", {}, () => caller(quiet)("state"), quiet);
    // a notification's 「我已經有了」 button marked something while the window was open
    if (rev !== undefined && S.state.epic_owned_rev !== rev) reloadDeals().catch(() => {});
    if (S.state.scanning && S.state.progress?.started) showProgress(S.state.progress);  // window reopened mid-scan
    else if (!(S.state.scanning && S.progress)) setBusy(S.state.scanning, statusText());
    const ban = $("#banner");
    ban.hidden = !S.state.config_error;
    if (S.state.config_error) {
      ban.replaceChildren(h("div", { class: "msg" }, `設定檔有錯誤，暫停檢查。\n${S.state.config_error}`),
        h("button", { class: "btn small", onclick: editRawConfig }, "編輯設定檔"));
    }
    bootRecovered("state");
    return true;
  } catch { return false; }
}
async function reloadDeals() {
  await loadDeals();
  if (S.view === "deals") rerenderDeals(); else if (S.view === "rules") rerender();
  updateBadge();
}
async function reloadAll() {
  const c = await call("get_config"); S.config = c.config; S.ui = c.ui; applyTheme();
  await refreshState(); await loadDeals(); updateBadge(); rerender();
}
function updateBadge() {
  const n = S.deals.filter((d) => d.free_to_keep && !d.upcoming).length;
  const nav = $('.nav[data-view="deals"]');
  $(".count", nav)?.remove();
  if (n) nav.append(h("span", { class: "count", title: `${n} 款限時免費` }, n));
}

window.nd = {
  onEvent(kind, data) {
    if (kind === "scan_start" || kind === "scan_progress") showProgress(data);
    else if (kind === "scan_done") {
      setBusy(false);
      const sent = Object.values(data.sent || {}).reduce((a, b) => a + b, 0);
      const fetched = Object.values(data.fetched || {}).reduce((a, b) => a + b, 0);
      const errs = Object.entries(data.errors || {}).filter(([k]) => !(data.steam_lost && k === "steam"));
      const summary = Object.keys(data.fetched || {}).length
        ? `檢查完成：找到 ${fetched} 款${sent ? `，送出 ${sent} 則通知` : ""}${data.held ? "。現在是勿擾時段，通知會在結束後送出" : ""}` : "";
      const what = (k) => k.startsWith("claim:") ? `領取《${k.slice(6)}》` : k.startsWith("notify:") ? `通知管道「${k.slice(7)}」`
        : k.startsWith("rule:") ? `規則「${k.slice(5)}」` : k === "steam" ? "Steam 帳號" : k === "scan" ? "檢查" : `「${k}」`;
      // Status codes stay out of the words: hovering the toast shows them.
      const tip = errs.filter(([k]) => data.details?.[k]).map(([k]) => `技術資訊（${what(k)}）：${data.details[k]}`).join("\n");
      if (data.claimed?.length) toast(`已自動領取到 Steam 收藏庫：\n${data.claimed.join("\n")}`, "ok", 9000);
      if (data.steam_lost) {
        // One toast: the sign-in problem, with the scan summary under it instead of a second toast.
        toast(`Steam 登入已失效：${data.steam_lost}。\n到「設定」→「Steam 帳號與自動領取」按「重新登入」，重新掃 QR Code。`
          + (summary ? `\n${summary}` : "")
          + (errs.length ? `\n其他沒有完成的：${errs.map(([k, v]) => `${what(k)}：${v}`).join("；")}` : ""),
          "error", 15000, tip);
        refreshSteam().then(() => { if (S.view === "settings") rerender(); }).catch(() => {});
      } else if (errs.length) toast(`${summary ? `${summary}。\n` : ""}有些項目沒有完成：\n${errs.map(([k, v]) => `${what(k)}：${v}`).join("\n")}`, "error", 12000, tip);
      else if (summary) toast(summary);
      (async () => {
        await refreshState(); await reloadDeals();
        refreshViewAfterScan();
      })();
    }
  },
};

// ------------------------------------------------------------------ updates
async function checkUpdate(manual = false, btn = null) {
  if (!manual && S.ui.check_updates === false) return;
  const label = btn?.textContent;
  if (btn) { btn.disabled = true; btn.textContent = "檢查中…"; }
  try {
    const r = manual ? await call("check_update", true) : await window.pywebview.api.check_update(false);
    if (!r || r.error) return;
    S.update = r;
    showUpdatePill();
    if (S.view === "settings") rerender();
    if (manual) {
      if (r.newer) showUpdate();
      else toast(r.latest ? `已經是最新版本（${r.current}）` : `目前是 ${r.current}，GitHub 上還沒有發布新的版本`, "ok", 5000);
    }
  } catch {} finally { if (btn) { btn.disabled = false; btn.textContent = label; } }
}

function showUpdatePill() {
  $("#update-pill")?.remove();
  if (!S.update?.newer) return;
  const pill = h("button", { id: "update-pill", class: "update-pill", title: "有新版本", onclick: showUpdate },
    icon("download"), h("span", {}, `新版本 ${S.update.latest}`));
  $("#side .spacer").after(pill);
}

// Release notes and README's 更新紀錄 arrive as plain blocks (nekoradar/changelog.py), drawn as text.
function notesEl(blocks, plain = false) {  // plain: the notes are all the window shows, no frame of their own
  return h("div", { class: plain ? "release-notes plain" : "release-notes", tabindex: plain ? null : "0" }, (blocks || []).map((b) =>
    b.type === "heading" ? h("h4", {}, b.text)
      : b.type === "list" ? h("ul", {}, b.items.map((t) => h("li", {}, t)))
        : h("p", {}, b.text)));
}

// auto: opened by itself after an update (not from 設定), so say it won't again and where to find it.
function whatsNewIntro(version) {
  return `NekoRadar 已更新到 ${version}。這個說明只會自動顯示一次，之後可以在「設定」最下面的「查看更新內容」再打開。`;
}
async function showWhatsNew(wn = null, auto = false) {
  try { wn = wn || await call("whats_new"); } catch { return; }
  const close = openModal(`NekoRadar ${wn.version} 更新內容`, [
    auto ? h("div", { class: "help" }, whatsNewIntro(wn.version)) : null,
    wn.blocks?.length ? notesEl(wn.blocks, true) : h("div", { class: "help" }, "這個版本沒有更新說明。")],
    [h("button", { class: "btn primary", onclick: () => close() }, "知道了")], { cls: "notes" });
}

// What the 有新版 window says while 下載並安裝 runs (state from api.update_status, nekoradar/selfupdate.py).
function updateStatusText(st) {
  const mb = (n) => (n / 1048576).toFixed(1);
  if (st.stage === "preparing") return "準備中：正在向 GitHub 確認新版。關閉這個視窗會取消下載。";
  if (st.stage === "downloading") return `${st.total ? `正在下載 ${mb(st.done || 0)} / ${mb(st.total)} MB` : `正在下載 ${mb(st.done || 0)} MB`}。關閉這個視窗會取消下載。`;
  if (st.stage === "installing") return "安裝檔核對無誤。NekoRadar 會先關閉，再開始安裝；裝好後會自動重新開啟。";
  if (st.stage === "cancelled") return "已取消，下載到一半的檔案已刪除。";
  if (st.stage === "error") return `沒有安裝：${st.error || "發生錯誤"}。可以改按「前往下載」自己下載安裝檔。`;
  return "";
}
function updatePercent(st) {
  return st.stage === "installing" ? 100 : st.total ? Math.min(100, Math.round(100 * (st.done || 0) / st.total)) : 0;
}

const UPDATE_BUSY = ["preparing", "downloading", "installing"];
function showUpdate() {
  const u = S.update;
  const api = window.pywebview.api;
  let closing = false;   // installing: the bridge may go away as NekoRadar quits, that is no error
  let alive = true;   // the window is open: once closed, nothing goes on (the Steam sign-in window does the same)
  const bar = h("i", {}), line = h("div", { class: "what", role: "status" }, "");
  const progress = h("div", { class: "update-progress", hidden: true }, h("div", { class: "bar" }, bar), line);
  const later = h("button", { class: "btn", onclick: () => close() }, "之後再說");
  const page = h("button", { class: u.can_install ? "btn" : "btn primary", onclick: () => { call("open_url", u.url); close(); } }, "前往下載");
  const cancel = h("button", { class: "btn", hidden: true, onclick: () => api.cancel_update() }, "取消下載");
  const go = h("button", { class: "btn primary", onclick: () => install() }, "下載並安裝");
  const draw = (st) => {
    progress.hidden = false;
    bar.style.width = `${updatePercent(st)}%`;
    bar.parentElement.hidden = st.stage === "error" || st.stage === "cancelled";  // a full bar would look like it worked
    line.textContent = updateStatusText(st);
    line.className = st.stage === "error" ? "what bad" : "what";
    const busy = UPDATE_BUSY.includes(st.stage);
    cancel.hidden = st.stage !== "preparing" && st.stage !== "downloading";
    go.hidden = busy;
    go.textContent = st.stage === "error" || st.stage === "cancelled" ? "再試一次" : "下載並安裝";
    later.hidden = page.hidden = busy;  // while it runs, the only way out is 取消下載 (closing the window cancels too)
  };
  async function install() {
    go.disabled = true;
    draw({ stage: "preparing" });   // start_update first asks GitHub again: say so, and allow only 取消下載
    try {
      const r = await api.start_update();
      if (!alive) { api.cancel_update(); return; }   // closed while it was preparing
      if (r?.error) { draw({ stage: "error", error: r.error }); return; }
      draw(r);
      let st = r;
      // installing too: the installer must still run 3 seconds later before NekoRadar closes, and if it
      // ended at once (an antivirus, say) the job turns to error, which the window has to show
      while (alive && UPDATE_BUSY.includes(st.stage)) {
        closing = st.stage === "installing";
        await new Promise((res) => setTimeout(res, 400));
        if (!alive) break;
        st = await api.update_status();
        if (!st?.stage) break;
        closing = false;
        draw(st);
      }
    } catch {  // plain words only, never the exception text; while installing, NekoRadar is closing itself
      if (alive && !closing) draw({ stage: "error", error: "NekoRadar 沒有回應" });
    }
    finally { go.disabled = false; }
  }
  const close = openModal(`NekoRadar ${u.latest} 可以下載了`, [
    h("div", { class: "help" }, u.can_install
      ? `你現在用的是 ${u.current}。按「下載並安裝」會下載並核對檔案，接著自動安裝並重新開啟，設定和資料都會保留。安裝檔沒有數位簽章，會直接安裝、不會再詢問。`
      : `你現在用的是 ${u.current}。下載新版的安裝檔執行就好，設定和資料都會保留；用 zip 版的話，解壓縮後覆蓋原本的程式資料夾。`),
    u.notes_blocks?.length ? notesEl(u.notes_blocks) : null,
    u.can_install ? progress : null,
  ], u.can_install ? [later, page, cancel, go] : [later, page],
  { cls: "notes", onClose: () => { alive = false; api.cancel_update(); } });  // always: it may be preparing
}

// What the first window after starting shows: the 快速上手 guide on a fresh install (and this version
// counts as seen, so its notes never pop up later), this version's notes once after an update
// (api.whats_new decides with changelog.should_show), or nothing. save: the ui.json patch to store.
function whatsNewAction(ui, wn, version) {
  if (!ui?.seen_intro) return { show: "guide", save: { seen_intro: true, seen_changelog: version } };
  if (wn && !wn.error && wn.auto && wn.version) return { show: "notes", save: { seen_changelog: wn.version } };
  return { show: "none", save: null };
}

// Carries out whatsNewAction: opens what it says and stores the patch. The window functions come in
// as arguments only so tests can count the calls.
function openFirstWindow(first, wn, ui = { showGuide, showWhatsNew, saveUi }) {
  if (first.show === "guide") ui.showGuide("start");
  else if (first.show === "notes") ui.showWhatsNew(wn, true);
  if (first.save) Promise.resolve(ui.saveUi(first.save)).catch(() => {});
}

// ------------------------------------------------------------------ start
// What the first screen needs, all at once (none waits for another). A part that fails is left
// empty and listed in `failed` ({key, label}), so the rest of the window still shows. No error
// toast per part while booting: the boot notice says it once, so bootLoad asks quietly (load(true)).
function bootParts() {
  return [{ key: "info", label: "程式資訊", load: (quiet) => caller(quiet)("info") },
    { key: "config", label: "設定", load: (quiet) => caller(quiet)("get_config") },
    { key: "steam", label: "Steam 登入狀態", load: refreshSteam },
    { key: "state", label: "檢查狀態", load: refreshState },
    { key: "deals", label: "特價清單", load: loadDeals }];
}
async function bootLoad() {
  const parts = bootParts();
  const done = await Promise.allSettled(parts.map((p) => p.load(true)));
  const failed = parts.filter((_, i) => done[i].status === "rejected" || done[i].value === false)
    .map(({ key, label }) => ({ key, label }));
  const value = (key) => { const r = done[parts.findIndex((p) => p.key === key)]; return r.status === "fulfilled" ? r.value : null; };
  return { info: value("info"), config: value("config"), failed };
}

// "讀不到" + labels, with a space where Chinese meets a Latin word (讀不到 Steam 登入狀態).
function cantRead(labels) {
  const what = labels.join("、");
  return `讀不到${/^[A-Za-z0-9]/.test(what) ? " " : ""}${what}`;
}
// What to tell the user when bootLoad left something out: null when all is well. fatal: without
// the program info or the settings no page can be drawn. A broken config.toml is already
// explained by the red banner (refreshState), so its follow-on failures are not repeated.
function bootTrouble(failed, configError) {
  const fatal = failed.some((f) => f.key === "info" || f.key === "config");
  if (!failed.length || (!fatal && configError)) return null;
  const what = cantRead(failed.map((f) => f.label));
  return { fatal, keys: failed.map((f) => f.key), text: fatal
    ? `${what}。請按「重新載入」再試一次；一直這樣的話，請在右下角系統匣的 NekoRadar 貓咪圖示按右鍵，選「結束」，再重新開啟。`
    : `${what}，這部分先空著，其他功能照常可以用。按「重新載入」可以再試一次。` };
}
function showBootTrouble(t) {
  S.bootTrouble = t;
  // fatal: the one thing to do on the page, so the main button; in the notice a small one beside the text
  const reload = h("button", { class: t.fatal ? "btn primary" : "btn small", onclick: () => location.reload() }, "重新載入");
  if (t.fatal) {  // no page can be drawn: the page is just this message, and nothing else works
    $("#boot-notice").hidden = true;
    $("#view").replaceChildren(h("div", { class: "boot-fatal", role: "alert" },
      h("b", {}, "NekoRadar 現在沒辦法顯示"), h("p", {}, t.text), h("div", {}, reload)));
    $("#scan-btn").disabled = true;
    $$(".nav").forEach((n) => { n.setAttribute("aria-disabled", "true"); n.tabIndex = -1; });
    document.body.classList.add("boot-failed");
    return;
  }
  const box = $("#boot-notice");
  box.replaceChildren(h("div", { class: "msg" }, t.text), reload);
  box.hidden = false;
}
// A part that failed at start has loaded after all (the 30-second refresh, 重新載入 on the deals
// page...): take it off the notice, and hide the notice once nothing is left.
function bootRecovered(key) {
  const t = S.bootTrouble;
  if (!t || t.fatal || !t.keys.includes(key)) return;
  const rest = bootParts().filter((p) => p.key !== key && t.keys.includes(p.key));
  if (!rest.length) { S.bootTrouble = null; $("#boot-notice").hidden = true; return; }
  showBootTrouble(bootTrouble(rest, null));
}
// The 30-second refresh also tries the parts the notice still lists again (the check state is
// refreshState's own), quietly: the notice already says they are missing. A part that loads now
// takes itself off the notice (bootRecovered) and its page is drawn again.
async function retryBootParts() {
  const t = S.bootTrouble;
  const again = !t || t.fatal ? [] : bootParts().filter((p) => p.key !== "state" && t.keys.includes(p.key));
  if (!again.length) return;
  const ok = await Promise.all(again.map((p) => p.load(true).catch(() => false)));
  const back = again.filter((_, i) => ok[i]).map((p) => p.key);
  if (!back.length) return;
  if (back.includes("deals")) updateBadge();
  if (S.view === "deals") rerenderDeals();
  else if (S.view === "settings" || (S.view === "rules" && back.includes("deals"))) rerender();
}
function refreshTick() {
  if (document.hidden) return;
  refreshState();
  retryBootParts();
}

async function boot() {
  $$("[data-icon]").forEach((i) => i.append(icon(i.dataset.icon)));
  $("#scan-btn").prepend(icon("refresh"));
  $$(".nav").forEach((n) => { n.tabIndex = 0; n.setAttribute("data-click", ""); n.title = n.textContent.trim(); });
  $$(".nav").forEach((n) => n.addEventListener("click", () => setView(n.dataset.view)));
  $("#scan-btn").addEventListener("click", () => startScan());
  const loaded = await bootLoad();
  S.info = loaded.info;
  if (loaded.config) { S.config = loaded.config.config; S.ui = loaded.config.ui; S.hasBackground = !!loaded.config.has_background; }
  applyTheme();
  const trouble = bootTrouble(loaded.failed, S.state?.config_error);
  if (trouble) showBootTrouble(trouble);
  if (trouble?.fatal) return;  // the pages need both; the notice says what to do
  updateBadge();
  setView("deals");
  setInterval(refreshTick, 30000);
  document.addEventListener("visibilitychange", refreshTick);
  // First run: the guide. After an update: this version's notes, once (changelog.should_show).
  let wn = null;
  try { wn = await window.pywebview.api.whats_new(); } catch {}
  openFirstWindow(whatsNewAction(S.ui, wn, S.info.version), wn);
  // 下載並安裝 did not finish last time (selfupdate.startup): say so once
  window.pywebview.api.update_notice().then((n) => { if (typeof n === "string" && n) toast(n, "error", 20000); }).catch(() => {});
  setTimeout(() => checkUpdate(), 4000);
}
window.addEventListener("pywebviewready", boot);
