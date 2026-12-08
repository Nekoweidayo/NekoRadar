/* NekoDeals UI. Plain JS; talks to Python through window.pywebview.api. */
"use strict";

// ------------------------------------------------------------------ helpers
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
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
  tag: '<path d="M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8Z"/><circle cx="7.5" cy="7.5" r="1.5"/>',
  filter: '<path d="M3 5h18M6 12h12M10 19h4"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
};
function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "ic"); s.innerHTML = ICONS[name] || "";
  return s;
}

function toast(msg, kind = "ok", ms = 3500) {
  const el = h("div", { class: `toast ${kind}` }, msg);
  $("#toasts").append(el);
  setTimeout(() => el.remove(), ms);
}

async function call(name, ...args) {
  const res = await window.pywebview.api[name](...args);
  if (res && typeof res === "object" && !Array.isArray(res) && res.error) {
    toast(res.error, "error", 8000);
    throw new Error(res.error);
  }
  return res;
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
  const a = Math.abs(sec);
  if (a < 3600) return `${Math.max(1, Math.round(a / 60))} 分鐘`;
  if (a < 86400 * 2) return `${Math.round(a / 3600)} 小時`;
  return `${Math.round(a / 86400)} 天`;
}
const now = () => Date.now() / 1000;
const later = (ts) => `${span(ts - now())}後`;
const ago = (ts) => `${span(now() - ts)}前`;
const left = (ts) => `剩 ${span(ts - now())}`;
const num = (n) => n >= 10000 ? `${(n / 10000).toFixed(n >= 100000 ? 0 : 1)} 萬` : n.toLocaleString();

const STORE = { steam: "Steam", epic: "Epic" };
const KIND = { game: "遊戲", dlc: "DLC", bundle: "組合包", software: "軟體", demo: "試玩版", other: "其他" };

// ------------------------------------------------------------------ state
const S = {
  info: null, config: null, ui: null, deals: [], view: "deals", state: null,
  f: { q: "", store: "all", kind: "game", min: 0, sort: "-discount_pct", matched: false, hideOwned: false },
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
  const accent = !ui.accent || ui.accent === "system" ? (sys ? sys[theme] : "#2f6fdb") : ui.accent;
  root.style.setProperty("--accent", accent);
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(accent.slice(i, i + 2), 16));
  root.style.setProperty("--on-accent", 0.299 * r + 0.587 * g + 0.114 * b > 160 ? "#111" : "#fff");
  root.style.setProperty("--card-min", { compact: "210px", normal: "240px", large: "300px" }[ui.card_size || "normal"]);
}
media.addEventListener("change", applyTheme);
async function saveUi(patch) {
  S.ui = { ...S.ui, ...patch };
  applyTheme();
  await call("save_ui", patch);
}

// ------------------------------------------------------------------ navigation
const TITLES = { deals: "特價", rules: "提醒規則", sources: "資料來源", notifiers: "通知方式", activity: "紀錄", settings: "設定" };
const VIEWS = {};
function setView(name) {
  S.view = name;
  $$(".nav").forEach((n) => n.classList.toggle("active", n.dataset.view === name));
  $("#view-title").textContent = TITLES[name];
  render();
}
function render() {
  const v = $("#view");
  const top = v.scrollTop;
  v.replaceChildren(VIEWS[S.view]());
  v.scrollTop = S.keepScroll ? top : 0;
  S.keepScroll = false;
}
function rerender() { S.keepScroll = true; render(); }

async function saveConfig(raw, okMsg = "已儲存") {
  const res = await call("save_config", raw);
  S.config = res.config;
  if (okMsg) toast(okMsg);
  await refreshState();
  return res;
}

// ------------------------------------------------------------------ deals
async function loadDeals() {
  try { S.deals = (await call("deals", { sort: S.f.sort })).deals; } catch { S.deals = []; }
}

function filteredDeals() {
  const f = S.f, q = f.q.trim().toLowerCase();
  return S.deals.filter((d) => !d.free_to_keep
    && (f.store === "all" || d.store === f.store)
    && (f.kind === "all" || (f.kind === "game" ? d.kind === "game" : d.kind !== "game"))
    && d.discount_pct >= f.min
    && (!f.matched || d.matched_rules.length)
    && (!f.hideOwned || !d.owned)
    && (!q || d.title.toLowerCase().includes(q) || d.tags.some((t) => t.toLowerCase().includes(q))));
}

function reviewText(d) {
  if (d.review_pct == null) return null;
  const cls = d.review_pct >= 80 ? "good" : d.review_pct >= 60 ? "warn" : "bad";
  return h("span", { class: cls, title: `${d.review_count.toLocaleString()} 則評論` }, `${d.review_label || "好評率"} ${d.review_pct}%`);
}

function img(src) {
  if (!src) return null;
  const el = h("img", { src, loading: "lazy", alt: "" });
  el.onerror = () => el.remove();
  return el;
}

function dealCard(d) {
  return h("div", { class: `card ${S.ui.card_size === "compact" ? "compact" : ""}`, onclick: () => openDeal(d) },
    h("div", { class: "thumb" }, img(d.image)),
    h("div", { class: "body" },
      h("div", { class: "title", title: d.title }, d.title),
      h("div", { class: "info" },
        h("span", {}, STORE[d.store] || d.store),
        d.kind !== "game" ? h("span", {}, KIND[d.kind] || d.kind) : null,
        reviewText(d),
        d.ends_at ? h("span", { title: `${d.ends_text} 結束` }, left(d.ends_at)) : null),
      d.matched_rules.length ? h("div", { class: "flag" }, `符合「${d.matched_rules.join("」「")}」`) : null,
      d.at_history_low ? h("div", { class: "flag" }, "目前是記錄中最低價") : null,
      d.owned ? h("div", { class: "flag owned" }, "已在你的收藏庫") : null,
      h("div", { class: "price-row" },
        h("span", { class: `price ${d.price_final === 0 ? "free" : ""}` }, d.price_text),
        d.price_original ? h("span", { class: "orig" }, d.original_text) : null,
        d.discount_pct && d.price_final !== 0 ? h("span", { class: "pct" }, `-${d.discount_pct}%`) : null)));
}

function freeItem(d) {
  const state = d.owned ? h("div", { class: "state owned" }, "已在你的收藏庫")
    : d.upcoming ? h("div", { class: "state soon" }, `${fmtTime(d.starts_at)} 開始免費（${later(d.starts_at)}）`)
    : h("div", { class: "state" }, d.ends_at ? `免費中，到 ${fmtTime(d.ends_at)}（${left(d.ends_at)}）` : "免費中");
  return h("div", { class: "fitem", onclick: () => openDeal(d) },
    h("div", { class: "pic", style: { backgroundImage: d.image ? `url("${d.image}")` : "" } }),
    h("div", { class: "txt" },
      h("div", { class: "t", title: d.title }, d.extra?.mystery ? "神秘遊戲（還沒公布）" : d.title),
      h("div", { class: "s" }, [STORE[d.store] || d.store, d.kind !== "game" ? KIND[d.kind] : null,
        d.price_original ? `原價 ${d.original_text}` : null].filter(Boolean).join(" · ")),
      state));
}

const SORTS = [["-discount_pct", "折扣最多"], ["price_final", "價格最低"], ["-review_pct", "好評率最高"],
  ["-review_count", "評論最多"], ["ends_at", "最快結束"], ["-saving", "省最多"], ["-first_seen", "最新出現"]];

function select(value, options, onchange) {
  return h("select", { onchange: (e) => onchange(e.target.value) },
    options.map(([v, l]) => h("option", { value: v, selected: String(value) === String(v) }, l)));
}

VIEWS.deals = () => {
  const f = S.f;
  if (!S.deals.length) {
    if (S.state?.config_error) return h("div", { class: "empty" }, h("b", {}, "設定檔有錯誤"), "請看上方的說明，修正後才會繼續檢查。");
    return h("div", { class: "empty" }, h("b", {}, "還沒有特價資料"),
      "按「立即檢查」抓取 Steam 和 Epic 目前的特價，大約要半分鐘。",
      h("div", {}, h("button", { class: "btn primary", onclick: () => startScan() }, "立即檢查")));
  }
  const frees = S.deals.filter((d) => d.free_to_keep).sort((a, b) => a.upcoming - b.upcoming || (a.ends_at || 0) - (b.ends_at || 0));
  const search = h("input", { type: "search", placeholder: "搜尋名稱或標籤", value: f.q });
  search.addEventListener("input", debounce(() => { f.q = search.value; fillGrid(); }, 200));
  const grid = h("div", { class: "grid", id: "deal-grid" });
  const out = h("div", {},
    frees.length ? [h("div", { class: "section-title" }, "限時免費", h("small", {}, "領取後永久保留")),
      h("div", { class: "free-list" }, frees.map(freeItem))] : null,
    h("div", { class: "section-title" }, "特價中", h("small", { id: "deal-count" })),
    h("div", { class: "toolbar" },
      h("div", { class: "search" }, icon("search"), search),
      select(f.store, [["all", "全部商店"], ["steam", "Steam"], ["epic", "Epic"]], (v) => { f.store = v; fillGrid(); }),
      select(f.kind, [["game", "只看遊戲"], ["other", "DLC 和其他"], ["all", "全部類型"]], (v) => { f.kind = v; fillGrid(); }),
      select(f.min, [[0, "不限折扣"], [30, "-30% 以上"], [50, "-50% 以上"], [70, "-70% 以上"], [90, "-90% 以上"]], (v) => { f.min = +v; fillGrid(); }),
      select(f.sort, SORTS, (v) => { f.sort = v; S.deals = sortDeals(S.deals, v); fillGrid(); }),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.matched, onchange: (e) => { f.matched = e.target.checked; fillGrid(); } }), "只看符合提醒規則的"),
      S.steam?.logged_in ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.hideOwned, onchange: (e) => { f.hideOwned = e.target.checked; fillGrid(); } }), "隱藏已擁有的") : null),
    grid);
  fillGrid(grid, out);
  return out;
};

function fillGrid(grid, root) {
  grid = grid || $("#deal-grid");
  if (!grid) return;
  const list = filteredDeals();
  grid.replaceChildren(...(list.length ? list.slice(0, 400).map(dealCard)
    : [h("div", { class: "empty", style: { gridColumn: "1/-1" } }, "沒有符合篩選條件的特價。")]));
  const c = $("#deal-count", root || document);
  const total = S.deals.filter((d) => !d.free_to_keep).length;
  if (c) c.textContent = list.length === total ? `${total} 款` : `顯示 ${list.length} 款，共 ${total} 款`;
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
function closeDrawer() { $("#drawer").hidden = true; $("#drawer-backdrop").hidden = true; }
$("#drawer-backdrop").onclick = closeDrawer;

async function openDeal(d) {
  const dr = $("#drawer");
  const chart = h("div", { class: "muted" }, "讀取中…");
  const free = d.free_to_keep;
  dr.replaceChildren(
    h("div", { class: "hero", style: { backgroundImage: d.image ? `url("${d.image}")` : "" } }),
    h("div", { class: "inner" },
      h("div", { class: "head" }, h("h2", {}, d.extra?.mystery ? "神秘遊戲（還沒公布）" : d.title),
        h("button", { class: "x", title: "關閉", onclick: closeDrawer }, "✕")),
      h("div", { class: "price-row" },
        h("span", { class: `price ${d.price_final === 0 ? "free" : ""}` }, d.price_text),
        d.price_original ? h("span", { class: "orig" }, d.original_text) : null,
        d.discount_pct && d.price_final !== 0 ? h("span", { class: "pct", style: { marginLeft: 0 } }, `-${d.discount_pct}%`) : null),
      claimBox(d),
      h("div", { class: "btns" },
        h("button", { class: `btn ${canClaim(d) ? "" : "primary"}`, onclick: () => call("open_url", d.url) }, icon("ext"),
          free && !d.upcoming && d.store === "epic" ? "去 Epic 領取" : "打開商店頁面"),
        h("button", { class: "btn", onclick: async () => { await navigator.clipboard.writeText(d.url); toast("已複製連結"); } }, "複製連結"),
        h("button", { class: "btn plain", onclick: async () => {
          if (!(await confirmBox(`不再顯示「${d.title}」？`, "以後不會再看到或收到這款的通知。可以在「設定 → 忽略」恢復。", "不再顯示"))) return;
          await call("ignore_deal", d.key); closeDrawer(); toast("已忽略"); await reloadAll();
        } }, "不再顯示這款")),
      kvGrid([
        ["商店", `${STORE[d.store] || d.store} · ${KIND[d.kind] || d.kind}`],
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
      d.tags.length ? h("div", { class: "tags" }, d.tags.map((t) => h("span", {}, t))) : null,
      h("h3", { class: "sub" }, "價格變化"),
      chart));
  dr.hidden = false; $("#drawer-backdrop").hidden = false; dr.scrollTop = 0;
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
  const from = [srcs.has("local") ? "這台電腦的紀錄" : null, srcs.has("shared") ? "NekoDeals 共享紀錄" : null,
    srcs.has("itad") ? "IsThereAnyDeal" : null].filter(Boolean).join("、");
  return h("div", { class: "chart-box" }, readout, svg, list,
    h("div", { class: "help" }, `${fmtDay(pts[0].ts)} 起的紀錄，資料來自${from}。`,
      srcs.has("itad") ? h("a", { href: "#", onclick: (e) => { e.preventDefault(); call("open_url", "https://isthereanydeal.com/"); } }, " 前往 IsThereAnyDeal") : null));
}

function esc(v) {
  return String(v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

// ------------------------------------------------------------------ dialogs
function openModal(title, body, buttons) {
  const bd = $("#modal-backdrop"), m = $("#modal");
  m.replaceChildren(h("div", { class: "modal-head" }, title), h("div", { class: "modal-body" }, body), h("div", { class: "modal-foot" }, buttons));
  bd.hidden = false;
  const first = $("input, select, textarea", m);
  if (first) setTimeout(() => first.focus(), 0);
  return () => { bd.hidden = true; m.replaceChildren(); };
}
// close by clicking outside, but not when a text selection drag ends outside
$("#modal-backdrop").addEventListener("mousedown", (e) => { e.currentTarget.dataset.down = e.target.id === "modal-backdrop" ? "1" : ""; });
$("#modal-backdrop").addEventListener("mouseup", (e) => {
  if (e.target.id === "modal-backdrop" && e.currentTarget.dataset.down) e.currentTarget.hidden = true;
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("#modal-backdrop").hidden) $("#modal-backdrop").hidden = true; else closeDrawer();
});

function confirmBox(title, text = "", okLabel = "確定", danger = false) {
  return new Promise((resolve) => {
    const close = openModal(title, h("div", { class: "muted" }, text), [
      h("button", { class: "btn", onclick: () => { close(); resolve(false); } }, "取消"),
      h("button", { class: `btn ${danger ? "danger" : "primary"}`, onclick: () => { close(); resolve(true); } }, okLabel)]);
  });
}

const field = (label, input, help) => h("label", { class: "field" }, h("span", {}, label), input, help ? h("div", { class: "help" }, help) : null);
function switchEl(checked, onchange) {
  const inp = h("input", { type: "checkbox", checked: !!checked, onchange: onchange ? (e) => onchange(e.target.checked) : null });
  const el = h("label", { class: "switch" }, inp, h("span"));
  el.input = inp;
  return el;
}
function chipSelect(options, selected, onchange) {
  const set = new Set(selected || []);
  const wrap = h("div", { class: "chips" });
  for (const [value, label] of options) {
    const b = h("button", { type: "button", class: `chip ${set.has(value) ? "on" : ""}`, onclick: () => {
      set.has(value) ? set.delete(value) : set.add(value);
      b.classList.toggle("on"); onchange && onchange(wrap.value());
    } }, label);
    wrap.append(b);
  }
  if (!options.length) wrap.append(h("span", { class: "muted" }, "（沒有可選的項目）"));
  wrap.value = () => options.map(([v]) => v).filter((v) => set.has(v));
  return wrap;
}

// ------------------------------------------------------------------ rules
// How each field is edited: which comparisons make sense and what the value looks like.
const FIELD_TYPE = {
  discount_pct: ["num", "%"], price_final: ["num", ""], price_original: ["num", ""], review_pct: ["num", "%"],
  review_count: ["num", "則"], hours_left: ["num", "小時"], saving: ["num", ""], history_low: ["num", ""],
  history_points: ["num", "筆"], tags: ["list"], developers: ["list"], publishers: ["list"],
  title: ["text"], review_label: ["text"], source: ["text"], currency: ["text"], key: ["text"],
  free_to_keep: ["bool"], upcoming: ["bool"], at_history_low: ["bool"], is_free: ["bool"],
  store: ["enum", Object.entries(STORE)], kind: ["enum", Object.entries(KIND)],
};
const RARE_FIELDS = new Set(["review_label", "history_low", "history_points", "is_free", "source", "currency", "key"]);
const OPS_FOR = {
  num: [[">=", "至少"], ["<=", "最多"], ["==", "等於"], [">", "大於"], ["<", "小於"], ["!=", "不等於"]],
  list: [["contains_any", "有其中一個"], ["contains_all", "全部都有"], ["contains_none", "都沒有"]],
  text: [["contains", "包含"], ["not_contains", "不包含"], ["==", "等於"], ["regex", "符合正規表示式"]],
  enum: [["==", "是"], ["!=", "不是"]],
};
const ftype = (f) => (FIELD_TYPE[f] || ["text"])[0];
const fieldLabel = (f) => (S.info.fields.find((o) => o.key === f) || {}).label || f;
function opLabel(field, op) {
  const t = ftype(field);
  if (t === "bool") return "";
  return ((OPS_FOR[t] || []).find(([k]) => k === op) || [])[1] || (S.info.ops.find((o) => o.key === op) || {}).label || op;
}
const RENOTIFY = [["better", "變得更便宜，或新一輪特價時再通知"], ["never", "每款只通知一次"], ["always", "每次檢查都通知（依冷卻時間）"]];

function condText(c) {
  const t = ftype(c.field), unit = (FIELD_TYPE[c.field] || [])[1] || "";
  if (t === "bool") return `${(c.op === "!=") !== (c.value === false) ? "不是" : ""}${fieldLabel(c.field)}`;
  let v = c.value;
  if (t === "enum") v = Array.isArray(v) ? v.map((x) => STORE[x] || KIND[x] || x).join("、") : STORE[v] || KIND[v] || v;
  else if (Array.isArray(v)) v = v.join("、");
  if (c.op === "exists") return `${fieldLabel(c.field)}${c.value === false ? "沒有資料" : "有資料"}`;
  return `${fieldLabel(c.field)} ${opLabel(c.field, c.op)} ${v}${unit && unit !== "%" ? " " : ""}${unit}`;
}
// The everyday rule editor: a checklist of plain sentences. Each line is one condition.
const SIMPLE = [
  { id: "free", text: "限時免費的遊戲", cond: { field: "free_to_keep", op: "==", value: true } },
  { id: "disc", text: "折扣至少", field: "discount_pct", op: ">=", unit: "%", def: 70 },
  { id: "price", text: "價格不超過", field: "price_final", op: "<=", unit: "元", def: 300 },
  { id: "rev", text: "好評率至少", field: "review_pct", op: ">=", unit: "%", def: 85 },
  { id: "cnt", text: "評論數至少", field: "review_count", op: ">=", unit: "則", def: 1000 },
  { id: "tags", text: "標籤有其中一個", field: "tags", op: "contains_any", list: true, ph: "例如：角色扮演、Roguelike" },
  { id: "notags", text: "排除這些標籤", field: "tags", op: "contains_none", list: true, ph: "例如：搶先體驗" },
  { id: "title", text: "名稱包含", field: "title", op: "contains", text_value: true, ph: "例如：Resident Evil" },
  { id: "low", text: "現在是這台電腦記錄到的最低價", cond: { field: "at_history_low", op: "==", value: true } },
  { id: "owned", text: "不要通知我已經擁有的（需登入 Steam）", cond: { field: "owned", op: "!=", value: true } },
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
      if (s.id === "owned" ? !(c.op === "!=" && c.value === true) : !isTrue(c)) return null;
      out[s.id] = true;
    } else {
      if (c.op !== s.op) return null;
      out[s.id] = s.list ? [].concat(c.value) : c.value;
    }
  }
  return out;
}

function simpleText(r) {
  const v = parseSimple(r.conditions, r.match, r.expr);
  if (!v) return null;
  const parts = SIMPLE.filter((s) => v[s.id] !== undefined).map((s) =>
    s.cond ? s.text : `${s.text} ${s.list ? v[s.id].join("、") : v[s.id]}${s.unit && s.unit !== "%" ? " " : ""}${s.unit || ""}`);
  return parts.length ? parts.join("、") : "所有特價";
}

function simpleEditor(values, onChange) {
  const rows = SIMPLE.map((s) => {
    const on = h("input", { type: "checkbox", checked: values[s.id] !== undefined });
    let input = null;
    if (!s.cond) {
      const v = values[s.id] ?? (s.list || s.text_value ? "" : s.def);
      input = h("input", s.list || s.text_value
        ? { type: "text", value: s.list ? [].concat(v).join("、") : v, placeholder: s.ph, class: "sc-text" }
        : { type: "number", value: v, min: 0, class: "sc-num" });
      input.addEventListener("input", () => { on.checked = input.value.trim() !== ""; onChange(); });
      input.addEventListener("focus", () => { if (!on.checked && input.value.trim() !== "") { on.checked = true; onChange(); } });
    }
    on.addEventListener("change", onChange);
    const row = h("label", { class: "sc-row" }, on, h("span", {}, s.text), input, s.unit ? h("span", { class: "muted" }, s.unit) : null);
    row.read = () => {
      if (!on.checked) return null;
      if (s.cond) return { ...s.cond };
      const raw = input.value.trim();
      if (raw === "") return null;
      if (s.list) return { field: s.field, op: s.op, value: raw.split(/[、,，]/).map((x) => x.trim()).filter(Boolean) };
      if (s.text_value) return { field: s.field, op: s.op, value: raw };
      return { field: s.field, op: s.op, value: +raw };
    };
    return row;
  });
  const el = h("div", { class: "simple-conds" }, rows);
  return { el, read: () => rows.map((r) => r.read()).filter(Boolean) };
}

function ruleSummary(r) {
  const simple = simpleText(r);
  if (simple) return simple;
  const parts = (r.conditions || []).map(condText);
  if (r.expr) parts.push("自訂運算式");
  if (!parts.length) return "所有特價";
  return parts.join(r.match === "any" ? "，或 " : "，");
}

VIEWS.rules = () => {
  const raw = S.config || {};
  const rules = raw.rules || [];
  const counts = {};
  for (const d of S.deals) for (const r of d.matched_rules) counts[r] = (counts[r] || 0) + 1;
  const defaults = (raw.settings?.default_notify || []).filter((n) => n !== "console");
  return h("div", {},
    h("p", { class: "hint" }, "特價符合規則時會通知你。同一款遊戲同一條規則只會通知一次，除非之後變得更便宜。"),
    h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: () => editRule(-1) }, icon("plus"), "新增規則")),
    rules.length ? h("div", { class: "rows" }, rules.map((r, i) => {
      const via = (r.notify || defaults).filter((n) => n !== "console");
      return h("div", { class: `row ${r.enabled === false ? "off" : ""}` },
        switchEl(r.enabled !== false, async (on) => { const c = clone(raw); c.rules[i].enabled = on; await saveConfig(c, on ? "已開啟" : "已關閉"); await reloadDeals(); }),
        h("div", { class: "main" },
          h("div", { class: "name" }, r.name, h("small", {}, r.enabled === false ? "已關閉" : `目前 ${counts[r.name] || 0} 款符合`)),
          h("div", { class: "desc" }, ruleSummary(r)),
          h("div", { class: "desc" }, via.length ? `通知：${via.join("、")}` : "沒有設定通知方式")),
        h("div", { class: "actions" }, h("button", { class: "btn small", onclick: () => editRule(i) }, "編輯")));
    })) : h("div", { class: "empty" }, h("b", {}, "還沒有規則"), "新增一條規則，例如「折扣至少 -70% 而且好評率至少 85%」。"));
};

function conditionRow(c, onChange) {
  const fields = S.info.fields.filter((f) => !RARE_FIELDS.has(f.key) || f.key === c.field);
  const fsel = h("select", {}, fields.map((f) => h("option", { value: f.key, selected: f.key === c.field }, f.label)));
  const opWrap = h("div"), valWrap = h("div", { class: "val" });
  let opEl, valEl;
  const build = (fresh) => {
    const f = fsel.value, t = ftype(f);
    const cur = fresh ? {} : c;
    if (t === "bool") {
      const negative = (cur.op === "!=") !== (cur.value === false);
      opEl = h("select", {}, h("option", { value: "true" }, "是"), h("option", { value: "false", selected: negative }, "不是"));
      valEl = null;
    } else {
      const ops = [...OPS_FOR[t]];
      if (cur.op && !ops.some(([k]) => k === cur.op)) ops.push([cur.op, (S.info.ops.find((o) => o.key === cur.op) || {}).label || cur.op]);
      opEl = h("select", {}, ops.map(([k, l]) => h("option", { value: k, selected: k === cur.op }, l)));
      const unit = (FIELD_TYPE[f] || [])[1];
      const listy = t === "list" || ["in", "not_in", "contains_any", "contains_all", "contains_none"].includes(cur.op);
      const v = cur.value;
      if (t === "enum" && !listy) {
        valEl = h("select", {}, FIELD_TYPE[f][1].map(([k, l]) => h("option", { value: k, selected: k === v }, l)));
      } else {
        valEl = h("input", {
          type: t === "num" && !listy ? "number" : "text",
          value: v == null || typeof v === "boolean" ? "" : Array.isArray(v) ? v.join(", ") : v,
          placeholder: listy ? "用逗號分隔，例如：角色扮演, 策略" : t === "num" ? "數字" : "文字",
        });
      }
      valWrap.replaceChildren(valEl, unit ? h("span", { class: "unit" }, unit) : "");
    }
    if (!valEl) valWrap.replaceChildren();
    opWrap.replaceChildren(opEl);
    [opEl, valEl].forEach((el) => el && (el.oninput = el.onchange = onChange));
  };
  build(false);
  fsel.onchange = () => { build(true); onChange(); };
  const row = h("div", { class: "cond" }, fsel, opWrap, valWrap,
    h("button", { type: "button", class: "x", title: "移除這個條件", onclick: () => { row.remove(); onChange(); } }, "✕"));
  row.read = () => {
    const f = fsel.value, t = ftype(f);
    if (t === "bool") return opEl.value === "true" ? { field: f, op: "==", value: true } : { field: f, op: "!=", value: true };
    const op = opEl.value;
    let v = valEl.value;
    if (op === "exists") v = v !== "false";
    else if (t === "list" || ["in", "not_in", "contains_any", "contains_all", "contains_none"].includes(op)) {
      v = v.split(/[,，、]/).map((s) => s.trim()).filter(Boolean).map((s) => t === "num" && !isNaN(+s) ? +s : s);
    } else if (t === "num") v = v === "" ? 0 : +v;
    return { field: f, op, value: v };
  };
  return row;
}

function editRule(index) {
  const raw = S.config;
  const isNew = index < 0;
  const orig = isNew ? { name: "", enabled: true, conditions: [{ field: "discount_pct", op: ">=", value: 70 }] } : clone(raw.rules[index]);

  const name = h("input", { type: "text", value: orig.name, placeholder: "例如：好評遊戲 -70% 以上" });
  let match = orig.match || "all";
  const matchSel = select(match, [["all", "全部"], ["any", "任一個"]], (v) => { match = v; preview(); });
  const conds = h("div", { class: "conds" });
  const addCond = (c) => conds.append(conditionRow(c, preview));
  (orig.conditions || []).forEach(addCond);
  const start = parseSimple(orig.conditions, orig.match, orig.expr);
  let mode = start ? "simple" : "custom";
  let simple = simpleEditor(start || {}, () => preview());
  const condArea = h("div", { class: "field" });
  const notify = chipSelect(visibleNotifiers().map((s) => [s, s]), orig.notify, null);
  const prev = h("div", { class: "preview" }, "計算中…");

  // advanced
  const sources = chipSelect(Object.keys(raw.sources || {}).map((s) => [s, s]), orig.sources, preview);
  const stores = chipSelect(Object.entries(STORE), orig.stores, () => preview());
  const renotify = select(orig.renotify || "better", RENOTIFY, () => {});
  const cooldown = h("input", { type: "number", value: orig.cooldown_hours || 0, min: 0 });
  const priority = h("input", { type: "number", value: orig.priority || 0 });
  const stop = h("input", { type: "checkbox", checked: !!orig.stop });
  const sortable = S.info.fields.filter((f) => ftype(f.key) === "num" || f.key === "title");
  const sortField = h("select", {}, h("option", { value: "" }, "不排序"), sortable.map((f) =>
    h("option", { value: f.key, selected: (orig.sort || "").replace(/^-/, "") === f.key }, f.label)));
  const sortDir = select((orig.sort || "-").startsWith("-") ? "-" : "", [["-", "由大到小"], ["", "由小到大"]], () => {});
  const limit = h("input", { type: "number", value: orig.limit || 0, min: 0 });
  const expr = h("textarea", { class: "code", rows: 2, placeholder: "例如：discount_pct >= 70 and has(tags, '角色扮演', 'Roguelike')" }, orig.expr || "");
  expr.addEventListener("input", debounce(preview, 400));
  const template = h("textarea", { class: "code", rows: 2, placeholder: "留空就用通知方式本身的格式" }, orig.template || "");
  const hasAdvanced = orig.sources || orig.renotify || orig.cooldown_hours || orig.priority || orig.stop || orig.sort || orig.limit || orig.template;

  const toCustom = () => {
    conds.replaceChildren(); simple.read().forEach(addCond); match = "all"; matchSel.value = "all";
    mode = "custom"; renderConds(); preview();
  };
  const toSimple = () => {
    const now = parseSimple($$(".cond", conds).map((row) => row.read()), match, expr.value);
    if (!now) { toast("目前的條件比較複雜，沒辦法用簡單模式顯示", "error"); return; }
    simple = simpleEditor(now, () => preview()); mode = "simple"; renderConds(); preview();
  };
  function renderConds() {
    const storeField = h("div", { class: "sc-stores" }, h("span", {}, "商店"), stores, h("span", { class: "muted" }, "都不選＝全部"));
    condArea.replaceChildren(...(mode === "simple" ? [
      h("span", {}, "通知符合這些條件的特價（打勾的都要符合）"),
      simple.el, storeField,
      h("div", { class: "help" }, "需要「或」、排除標籤之類更細的條件？", h("button", { type: "button", class: "linkish", onclick: toCustom }, "改用自訂條件")),
    ] : [
      h("div", { class: "cond-head" }, "符合以下", matchSel, "條件"),
      conds,
      h("div", {}, h("button", { type: "button", class: "btn small", onclick: () => { addCond({ field: "review_pct", op: ">=", value: 80 }); preview(); } }, icon("plus"), "加一個條件")),
      storeField,
      field("自訂運算式（選填）", expr, "和上面的條件同時成立才算符合。可用 and、or、not，has(tags, '標籤')，match('文字', title)。"),
      h("div", { class: "help" }, h("button", { type: "button", class: "linkish", onclick: toSimple }, "改回簡單模式")),
    ]));
  }
  renderConds();

  function read() {
    const r = { ...orig, name: name.value.trim(), enabled: orig.enabled !== false };
    const set = (k, v, empty) => { if (v === empty || v === "" || (Array.isArray(v) && !v.length)) delete r[k]; else r[k] = v; };
    set("match", mode === "simple" ? "all" : match, "all");
    r.conditions = mode === "simple" ? simple.read() : $$(".cond", conds).map((row) => row.read());
    if (!r.conditions.length) delete r.conditions;
    set("notify", notify.value(), null);
    set("sources", sources.value(), null);
    set("stores", stores.value(), null);
    set("renotify", renotify.value, "better");
    set("cooldown_hours", +cooldown.value || 0, 0);
    set("priority", +priority.value || 0, 0);
    set("stop", stop.checked, false);
    set("sort", sortField.value ? sortDir.value + sortField.value : "", "");
    set("limit", +limit.value || 0, 0);
    set("expr", mode === "simple" ? "" : expr.value.trim(), "");
    set("template", template.value.trim(), "");
    return r;
  }
  async function preview() {
    try {
      const res = await window.pywebview.api.preview_rule(read());
      if (res.error) { prev.replaceChildren(h("span", { class: "err" }, res.error)); return; }
      prev.replaceChildren(...[h("b", {}, res.count ? `目前有 ${res.count} 款符合` : "目前沒有符合的特價",
          res.limit && res.count > res.limit ? `，每次最多通知 ${res.limit} 款` : ""),
        res.sample.length ? h("ul", {}, res.sample.map((s) => h("li", {}, `${s.title}　${s.discount_pct ? `-${s.discount_pct}%　` : ""}${s.price_text}`))) : null,
        res.count > res.sample.length ? h("div", { class: "muted" }, `還有 ${res.count - res.sample.length} 款`) : null].filter(Boolean));
    } catch (e) { prev.textContent = String(e); }
  }

  const body = [
    field("名稱", name),
    condArea,
    prev,
    field("通知方式", notify, "都不選就用「通知方式」頁面裡標為預設的。"),
    h("details", { class: "more", open: !!hasAdvanced }, h("summary", {}, "進階選項"),
      h("div", {},
        field("只看這些資料來源", sources, "不選＝全部"),
        h("div", { class: "cols" }, field("什麼時候再通知", renotify), field("冷卻時間（小時）", cooldown, "選「每次檢查都通知」時才用得到")),
        h("div", { class: "cols" }, field("排序", sortField), field("順序", sortDir), field("每次最多通知幾款", limit, "0＝不限")),
        h("div", { class: "cols" }, field("優先順序", priority, "數字大的規則先判斷"),
          h("div", { class: "field" }, h("span", {}, "獨佔"), h("label", { class: "check" }, stop, "符合這條規則的遊戲，不再交給後面的規則"))),
        field("通知內容格式", template, "例如：{title} {off_text} 現在 {price_text} {url}"))),
  ];
  const close = openModal(isNew ? "新增規則" : "編輯規則", body, [
    isNew ? null : h("button", { class: "btn danger left", onclick: async () => {
      if (!(await confirmBox(`刪除規則「${orig.name}」？`, "", "刪除", true))) return;
      const c = clone(raw); c.rules.splice(index, 1); await saveConfig(c, "已刪除"); await reloadDeals();
    } }, "刪除規則"),
    h("button", { class: "btn", onclick: () => close() }, "取消"),
    h("button", { class: "btn primary", onclick: async () => {
      const r = read();
      if (!r.name) { toast("請輸入名稱", "error"); name.focus(); return; }
      const c = clone(raw); c.rules = c.rules || [];
      if (c.rules.some((x, i) => x.name === r.name && i !== index)) { toast("已經有同名的規則", "error"); return; }
      isNew ? c.rules.push(r) : (c.rules[index] = r);
      try {
        await saveConfig(c);
        if (!isNew && r.name !== orig.name) await call("rename_rule", orig.name, r.name);
        close(); await reloadDeals();
      } catch {}
    } }, "儲存")]);
  preview();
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
  if (!isNew) buttons.push(h("button", { class: "btn danger left", onclick: async () => {
    if (!(await confirmBox(`刪除「${name}」？`, kind === "sources" ? "用到它的規則會改成看全部來源。" : "用到它的規則會改用預設通知方式。", "刪除", true))) return;
    const c = clone(raw); delete c[kind][name]; renameRefs(c, kind, name, null);
    await saveConfig(c, "已刪除"); rerender();
  } }, "刪除"));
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
  const close = openModal(isNew ? `新增${noun}` : `編輯${noun}`, [
    h("div", { class: "cols" }, field("名稱", nameI), field("類型", typeSel)), desc, formWrap,
    kind === "notifiers" ? h("label", { class: "check" }, isDefault, "設為預設（規則沒有指定通知方式時使用）") : null,
  ], buttons);
}

function intervalText(min) {
  return min % 60 === 0 ? `每 ${min / 60} 小時檢查` : `每 ${min} 分鐘檢查`;
}

VIEWS.sources = () => {
  const raw = S.config || {};
  const st = Object.fromEntries((S.state?.sources || []).map((s) => [s.name, s]));
  const entries = Object.entries(raw.sources || {});
  return h("div", {},
    h("p", { class: "hint" }, "NekoDeals 從這些地方抓特價。同一種來源可以加很多個，例如不同的 Steam 搜尋條件、朋友的願望清單。"),
    h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: () => entityEditor("sources", null) }, icon("plus"), "新增資料來源")),
    entries.length ? h("div", { class: "rows" }, entries.map(([name, cfg]) => {
      const s = st[name] || {};
      const on = cfg.enabled !== false;
      const bits = [intervalText(cfg.interval_minutes || raw.settings?.interval_minutes || 360),
        s.last_run ? `上次 ${fmtTime(s.last_run)}` : "還沒檢查過",
        on && s.next_run ? `下次 ${s.next_run > now() ? later(s.next_run) : "很快"}` : null];
      return h("div", { class: `row ${on ? "" : "off"}` },
        switchEl(on, async (v) => { const c = clone(raw); c.sources[name].enabled = v; await saveConfig(c, v ? "已開啟" : "已關閉"); await reloadDeals(); }),
        h("div", { class: "main" },
          h("div", { class: "name" }, name, h("small", {}, typeLabel("sources", cfg.type))),
          h("div", { class: "desc" }, bits.filter(Boolean).join(" · "))),
        h("div", { class: "actions" },
          on ? h("button", { class: "btn small plain", onclick: () => startScan([name]) }, "立即檢查") : null,
          h("button", { class: "btn small", onclick: () => entityEditor("sources", name) }, "編輯")));
    })) : h("div", { class: "empty" }, h("b", {}, "沒有資料來源"), "新增一個，例如 Epic 免費遊戲或 Steam 特價。"));
};

VIEWS.notifiers = () => {
  const raw = S.config || {};
  const defaults = raw.settings?.default_notify || [];
  const entries = Object.entries(raw.notifiers || {}).filter(([n]) => n !== "console");
  return h("div", {},
    h("p", { class: "hint" }, "有符合規則的特價時，用這些方式通知你。標「預設」的會用在沒有指定通知方式的規則。"),
    h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: () => entityEditor("notifiers", null) }, icon("plus"), "新增通知方式")),
    entries.length ? h("div", { class: "rows" }, entries.map(([name, cfg]) => {
      const on = cfg.enabled !== false;
      return h("div", { class: `row ${on ? "" : "off"}` },
        switchEl(on, async (v) => { const c = clone(raw); c.notifiers[name].enabled = v; await saveConfig(c, v ? "已開啟" : "已關閉"); }),
        h("div", { class: "main" },
          h("div", { class: "name" }, name, h("small", {}, typeLabel("notifiers", cfg.type)),
            defaults.includes(name) ? h("span", { class: "tagline accent" }, "預設") : null),
          cfg.path ? h("div", { class: "desc" }, cfg.path) : null),
        h("div", { class: "actions" },
          h("button", { class: "btn small plain", onclick: async () => { try { await call("test_notifier", name, cfg); toast("已送出測試通知"); } catch {} } }, "傳送測試"),
          h("button", { class: "btn small", onclick: () => entityEditor("notifiers", name) }, "編輯")));
    })) : h("div", { class: "empty" }, h("b", {}, "沒有通知方式"), "新增一個，例如 Windows 通知或 Discord。"));
};

// ------------------------------------------------------------------ activity
VIEWS.activity = () => {
  const box = h("div", { class: "log" }, h("div", { class: "muted" }, "讀取中…"));
  (async () => {
    const evs = await call("events", 300);
    box.replaceChildren(...(evs.length ? evs.map((e) => h("div", { class: `ev ${e.level === "error" ? "error" : ""}` },
      h("div", { class: "when" }, fmtTime(e.ts)),
      h("div", {}, h("div", { class: "msg" }, e.message),
        Array.isArray(e.data) && e.data.length ? h("div", { class: "items" }, e.data.map((d) => h("a", { onclick: () => call("open_url", d.url) },
          `${d.title}${d.discount_pct ? ` -${d.discount_pct}%` : ""}`))) : null)))
      : [h("div", { class: "empty" }, "還沒有紀錄。")]));
  })();
  return h("div", {},
    h("p", { class: "hint" }, "每次檢查、送出的通知和錯誤都記在這裡，保留 60 天。"),
    h("div", { class: "toolbar" },
      h("button", { class: "btn", onclick: () => rerender() }, "重新整理"),
      h("button", { class: "btn plain", onclick: async () => {
        if (!(await confirmBox("忘記已經通知過哪些特價？", "下次檢查時，目前符合規則的特價會重新通知一次。", "確定", true))) return;
        const r = await call("forget_notified"); toast(`已清除 ${r.removed} 筆通知記錄`);
      } }, "重新通知全部…")),
    box);
};

// ------------------------------------------------------------------ settings
const ACCENTS = ["#2f6fdb", "#0f8b8d", "#2f8f46", "#c77700", "#d13c3c", "#8a5cd6"];
const HOURS = [1, 2, 3, 6, 12, 24];

VIEWS.settings = () => {
  const raw = S.config || {};
  const st = raw.settings || {};
  const ui = S.ui;
  const row = (title, sub, control) => h("div", { class: "setting" }, h("div", { class: "txt" }, h("b", {}, title), sub ? h("small", {}, sub) : null), control);
  const group = (title, ...rows) => h("div", { class: "group" }, title ? h("h3", {}, title) : null, h("div", { class: "box" }, rows));
  const saveSetting = async (k, v, msg) => {
    const c = clone(raw); c.settings = c.settings || {};
    if (v === undefined) delete c.settings[k]; else c.settings[k] = v;
    await saveConfig(c, msg);
  };

  const sysAccent = S.info.system_accent;
  const accentCtl = h("div", { class: "swatches" },
    sysAccent ? h("span", { class: `swatch ${!ui.accent || ui.accent === "system" ? "on" : ""}`, title: "跟隨 Windows", style: { background: sysAccent[document.documentElement.dataset.theme] },
      onclick: () => { saveUi({ accent: "system" }); rerender(); } }) : null,
    ACCENTS.map((c) => h("span", { class: `swatch ${ui.accent === c ? "on" : ""}`, style: { background: c }, onclick: () => { saveUi({ accent: c }); rerender(); } })));

  const minutes = st.interval_minutes ?? 360;
  const hourOpts = HOURS.map((x) => [x * 60, `每 ${x} 小時`]);
  if (!hourOpts.some(([m]) => m === minutes)) hourOpts.unshift([minutes, `每 ${minutes} 分鐘`]);

  const [qa, qb] = (st.quiet_hours || "").split("-");
  const qStart = h("input", { type: "time", value: qa || "23:00" }), qEnd = h("input", { type: "time", value: qb || "08:00" });
  const quietSw = switchEl(!!st.quiet_hours, (on) => saveSetting("quiet_hours", on ? `${qStart.value}-${qEnd.value}` : ""));
  qStart.onchange = qEnd.onchange = () => { if (quietSw.input.checked) saveSetting("quiet_hours", `${qStart.value}-${qEnd.value}`); };

  const regex = h("input", { type: "text", value: st.ignore_title_regex || "", placeholder: "soundtrack|artbook|原聲帶", style: { width: "260px" },
    onchange: (e) => saveSetting("ignore_title_regex", e.target.value.trim()) });
  const ignoreBox = h("div", { class: "ignore-list" }, h("span", { class: "muted" }, "讀取中…"));
  (async () => {
    const list = await call("ignored_list");
    ignoreBox.replaceChildren(...(list.length ? list.map((x) => h("div", {}, h("span", { title: x.key }, x.title),
      h("button", { class: "btn small plain", onclick: async () => {
        await saveSetting("ignore", (st.ignore || []).filter((k) => k !== x.key), "已恢復"); await reloadDeals(); rerender();
      } }, "恢復"))) : [h("span", { class: "muted" }, "沒有")]));
  })();

  return h("div", { class: "settings" },
    steamGroup(group, row, raw, saveSetting),
    group("外觀",
      row("主題", null, select(ui.theme || "system", [["system", "跟隨 Windows"], ["light", "淺色"], ["dark", "深色"]], (v) => saveUi({ theme: v }))),
      row("主色", null, accentCtl),
      row("特價卡片", null, select(ui.card_size || "normal", [["compact", "小（不顯示圖片）"], ["normal", "中"], ["large", "大"]], (v) => saveUi({ card_size: v })))),
    group("背景執行",
      row("關閉視窗時留在系統匣", "繼續在背景檢查和通知。要完全結束請在系統匣圖示按右鍵 → 結束。", switchEl(ui.close_to_tray, (on) => saveUi({ close_to_tray: on }))),
      S.info.autostart_supported ? row("開機時自動執行", "登入 Windows 後在系統匣執行，不會跳出視窗", switchEl(S.info.autostart, async (on) => {
        try { const r = await call("set_autostart", on); S.info.autostart = r.autostart; toast(r.autostart ? "已設定開機自動執行" : "已取消開機自動執行"); } catch { rerender(); }
      })) : null,
      row("打開程式時不顯示視窗", "直接放在系統匣", switchEl(ui.start_minimized, (on) => saveUi({ start_minimized: on })))),
    group("檢查與通知",
      row("多久檢查一次", "個別資料來源可以另外設定", select(minutes, hourOpts, (v) => saveSetting("interval_minutes", +v))),
      row("勿擾時段", "這段時間不跳通知，結束後再一起通知", h("div", { style: { display: "flex", gap: "8px", alignItems: "center" } }, qStart, "到", qEnd, quietSw))),
    group("忽略",
      row("名稱含有這些字就不顯示", "多個字用 | 隔開，例如：原聲帶|soundtrack", regex),
      h("div", { class: "setting", style: { alignItems: "flex-start" } }, h("div", { class: "txt" }, h("b", {}, "不再顯示的遊戲"), h("small", {}, "在特價詳細資料按「不再顯示這款」加入")), ignoreBox)),
    group("其他",
      row("資料夾", "設定和紀錄都存在這裡", h("button", { class: "btn", onclick: () => call("open_folder") }, "打開")),
      row("使用教學", "第一次用可以先看這個", h("button", { class: "btn", onclick: () => showGuide("start") }, "快速上手")),
      row("版本", `NekoDeals ${S.info.version}`, h("span"))),
    h("details", { class: "more settings-more" }, h("summary", {}, "進階設定（一般不需要調整）"),
      group("",
        row("對同一個網站的請求間隔", "秒。太短可能被商店暫時封鎖", h("input", { type: "number", min: 0.5, step: 0.5, value: st.request_interval_seconds ?? 1.5, style: { width: "90px" },
          onchange: (e) => saveSetting("request_interval_seconds", +e.target.value) })),
        row("下載共享價格紀錄", "從 NekoDeals 專案下載每天自動記錄的 Steam 價格，看得到更早的特價。只下載，不會上傳任何東西。",
          switchEl(st.shared_history !== false, (on) => saveSetting("shared_history", on, on ? "已開啟" : "已關閉"))),
        itadRow(row),
        row("設定檔", "所有選項都在這個檔案裡，包含畫面上沒有的", h("button", { class: "btn", onclick: editRawConfig }, "編輯設定檔")))));
};

async function editRawConfig() {
  const text = await call("get_config_text");
  const ta = h("textarea", { class: "code", rows: 24, spellcheck: false, style: { whiteSpace: "pre", minHeight: "400px" } }, text);
  ta.addEventListener("keydown", (e) => { if (e.key === "Tab") { e.preventDefault(); ta.setRangeText("  ", ta.selectionStart, ta.selectionEnd, "end"); } });
  const close = openModal("編輯設定檔", [h("div", { class: "help" }, "儲存前會先檢查，有錯誤就不會存。原本的檔案會備份成 config.toml.bak。注意：在其他頁面修改設定時，檔案裡的註解會被移除。"), ta], [
    h("button", { class: "btn", onclick: () => close() }, "取消"),
    h("button", { class: "btn primary", onclick: async () => {
      try { const r = await call("save_config_text", ta.value); S.config = r.config; toast("已儲存"); close(); await reloadAll(); } catch {}
    } }, "儲存")]);
}

const GUIDES = {
  start: {
    title: "快速上手",
    steps: [
      "「特價」頁會列出目前的限時免費和 Steam 特價。點任何一款可以看詳細資料和價格變化。",
      "想收到通知：到「通知方式」確認「Windows 通知」是開著的，按「傳送測試」看看會不會跳出來。也可以加一個 Discord。",
      "想調整哪些特價要通知你：到「提醒規則」，例如把「折扣至少 70%」改成 80%。編輯時會直接顯示目前有幾款符合。",
      "想自動領 Steam 免費遊戲：到「設定」登入 Steam，再打開「自動領取」。只會領免費的，不會購買。",
      "關掉視窗後程式會留在右下角系統匣，繼續定時檢查。要完全結束，在系統匣的貓咪圖示按右鍵 → 結束。",
    ],
  },
  discord: {
    title: "怎麼取得 Discord Webhook 網址",
    steps: [
      "在 Discord 打開你要收通知的伺服器（需要有「管理 Webhook」權限，自己的伺服器就有）。",
      "伺服器名稱 → 「伺服器設定」 → 「整合」 → 「Webhook」。",
      "按「新 Webhook」，選擇要發訊息的頻道，名稱可以隨便取。",
      "按「複製 Webhook 網址」，回到 NekoDeals 貼到「Webhook 網址」，按「傳送測試」確認。",
      "這個網址等於發文的鑰匙，不要分享給別人。",
    ],
  },
  itad: {
    title: "怎麼申請 IsThereAnyDeal 金鑰",
    steps: [
      "到 IsThereAnyDeal 網站註冊並登入帳號（免費）。建議驗證 email，使用上限會比較高。",
      "打開「My Apps」頁面（按下面的按鈕），註冊一個新的應用程式，名稱可以填 NekoDeals。",
      "註冊完成後頁面會顯示 API Key，把它複製起來。",
      "回到 NekoDeals 的「設定 → 進階設定 → IsThereAnyDeal 金鑰」，貼上後按「儲存」。",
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
    "填了就能看到以前好幾年的完整價格紀錄，免費申請。金鑰只存在這台電腦並加密；留空按儲存就是移除。",
    h("div", { style: { display: "flex", gap: "8px", alignItems: "center" } }, status, input, save));
}

// ------------------------------------------------------------------ Steam account
async function refreshSteam() {
  try { S.steam = await call("steam_status"); } catch { S.steam = null; }
}

function canClaim(d) {
  return d.store === "steam" && d.free_to_keep && !d.upcoming && d.price_final === 0 && !d.owned && d.extra?.steam_packageid;
}

function claimBox(d) {
  if (!canClaim(d)) return null;
  if (!S.steam?.logged_in) {
    return h("div", { class: "preview" }, "登入 Steam 後可以一鍵領取，或開啟自動領取。",
      h("button", { class: "btn small", style: { marginLeft: "10px" }, onclick: () => { closeDrawer(); steamLogin(); } }, "登入 Steam"));
  }
  const btn = h("button", { class: "btn primary", onclick: async () => {
    btn.disabled = true; btn.textContent = "領取中…";
    try {
      const r = await call("steam_claim", d.key);
      toast(r.ok ? `已加入你的 Steam 收藏庫：${d.title}` : "Steam 接受了，但收藏庫裡還看不到，過幾分鐘再看看", r.ok ? "ok" : "error", 6000);
      closeDrawer(); await refreshSteam(); await reloadDeals();
    } catch { btn.disabled = false; btn.textContent = "領取到 Steam 收藏庫"; }
  } }, "領取到 Steam 收藏庫");
  return h("div", { class: "btns" }, btn);
}

function steamGroup(group, row, raw, saveSetting) {
  const st = S.steam || {};
  const auto = !!raw.settings?.auto_claim_steam;
  const account = st.logged_in
    ? row(`已登入：${st.account_name || st.steamid}`, `收藏庫 ${st.owned_apps} 款${st.owned_checked ? `，${fmtTime(st.owned_checked)} 更新` : ""}`,
      h("div", { class: "btns" },
        h("button", { class: "btn", onclick: async () => {
          try { await call("steam_refresh_owned"); await refreshSteam(); await reloadDeals(); rerender(); toast("已更新收藏庫"); } catch {}
        } }, "重新整理收藏庫"),
        h("button", { class: "btn plain", onclick: async () => {
          if (!(await confirmBox("登出 Steam？", "登出後不會再自動領取，也不會標出已擁有的遊戲。", "登出"))) return;
          await call("steam_logout"); await refreshSteam(); await reloadDeals(); rerender(); toast("已登出");
        } }, "登出")))
    : row("Steam 帳號", "登入後可以自動領取限時免費遊戲，也會標出你已經擁有的遊戲。", h("button", { class: "btn primary", onclick: steamLogin }, "登入 Steam"));
  return group("Steam 帳號與自動領取",
    account,
    row("自動領取 Steam 限時免費遊戲", "每次檢查時，把免費的遊戲直接加入收藏庫，完成後通知你。只領免費的，不會購買任何東西。",
      st.logged_in ? switchEl(auto, async (on) => { await saveSetting("auto_claim_steam", on, on ? "已開啟自動領取" : "已關閉自動領取"); rerender(); })
        : h("span", { class: "muted", style: { fontSize: "13px" } }, "需要先登入")),
    row("Epic 免費遊戲", "Epic 領取時會要求人機驗證，沒辦法自動完成。有新的免費遊戲時會通知你，在特價頁按「去 Epic 領取」即可。", h("span")));
}

function steamLogin() {
  let alive = true, mode = "qr", gen = 0;
  const tabs = h("div", { class: "seg" });
  const pane = h("div", { class: "login-pane" });
  const status = h("div", { class: "muted", style: { fontSize: "13px", minHeight: "20px" } });
  const done = async (r) => {
    alive = false; close();
    toast(`已登入 Steam：${r.account_name || ""}`);
    await refreshSteam(); await reloadDeals(); if (S.view === "settings") rerender();
  };
  const fail = (e) => {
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
    mode = "password"; setTabs(); gen++;
    window.pywebview.api.steam_login_cancel();
    const user = h("input", { type: "text", placeholder: "Steam 帳號名稱（不是暱稱）", autocomplete: "username" });
    const pass = h("input", { type: "password", placeholder: "密碼", autocomplete: "current-password" });
    const go = h("button", { class: "btn primary", onclick: async () => {
      go.disabled = true; say("登入中…");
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
      h("div", { class: "help" }, "密碼只用來向 Steam 登入，NekoDeals 不會保存。")));
    say("");
    setTimeout(() => user.focus(), 0);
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
      h("button", { class: mode === "password" ? "on" : "", onclick: () => mode !== "password" && showPassword() }, "用帳號密碼"));
  }
  const close = openModal("登入 Steam", [tabs, pane, status,
    h("div", { class: "help" }, "登入資料只存在這台電腦，並用 Windows 加密。NekoDeals 只會領免費遊戲，不會購買。")], [
    h("button", { class: "btn", onclick: () => { alive = false; window.pywebview.api.steam_login_cancel(); close(); } }, "取消")]);
  // stop polling if the dialog is closed some other way (Esc / click outside)
  const watch = setInterval(() => { if ($("#modal-backdrop").hidden) { alive = false; clearInterval(watch); } }, 500);
  showQr();
}

// ------------------------------------------------------------------ scanning & state
async function startScan(sources) {
  try {
    const r = await call("scan_now", sources || null);
    if (!r.started) toast("正在檢查中，請稍候");
    else setBusy(true, "準備中…");
  } catch {}
}
function setBusy(on, text) {
  const b = $("#scan-btn");
  b.classList.toggle("busy", on); b.disabled = on;
  $(".label", b).textContent = on ? "檢查中" : "立即檢查";
  if (text !== undefined) $("#scan-status").textContent = text;
}
function statusText() {
  const st = S.state;
  if (!st) return "";
  if (st.scanning) return (st.progress || "檢查中…").replace("正在掃描", "正在檢查");
  const last = Math.max(0, ...st.sources.map((s) => s.last_run || 0));
  const parts = [];
  if (last) parts.push(`上次檢查 ${fmtTime(last, now() - last > 86400)}`);
  if (st.next_scan) parts.push(st.next_scan > now() + 60 ? `下次約 ${later(st.next_scan)}` : "下次：很快");
  return parts.join("，");
}
async function refreshState() {
  try {
    S.state = await call("state");
    setBusy(S.state.scanning, statusText());
    const ban = $("#banner");
    ban.hidden = !S.state.config_error;
    if (S.state.config_error) {
      ban.replaceChildren(h("div", { class: "msg" }, `設定檔有錯誤，暫停檢查。\n${S.state.config_error}`),
        h("button", { class: "btn small", onclick: editRawConfig }, "編輯設定檔"));
    }
  } catch {}
}
async function reloadDeals() { await loadDeals(); if (S.view === "deals" || S.view === "rules") rerender(); updateBadge(); }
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
    if (kind === "scan_start") setBusy(true, "檢查中…");
    else if (kind === "scan_progress") setBusy(true, (data.text || "檢查中…").replace("正在掃描", "正在檢查"));
    else if (kind === "scan_done") {
      setBusy(false);
      const sent = Object.values(data.sent || {}).reduce((a, b) => a + b, 0);
      const fetched = Object.values(data.fetched || {}).reduce((a, b) => a + b, 0);
      const errs = Object.entries(data.errors || {});
      if (data.claimed?.length) toast(`已自動領取到 Steam 收藏庫：\n${data.claimed.join("\n")}`, "ok", 9000);
      if (errs.length) toast(`有些項目失敗：\n${errs.map(([k, v]) => `${k.replace(/^claim:/, "領取 ")}：${v}`).join("\n")}`, "error", 9000);
      else if (Object.keys(data.fetched || {}).length) {
        toast(`檢查完成，找到 ${fetched} 款${sent ? `，送出 ${sent} 則通知` : ""}${data.held ? "。現在是勿擾時段，結束後再通知" : ""}`);
      }
      refreshState(); reloadDeals();
    }
  },
};

// ------------------------------------------------------------------ start
async function boot() {
  $$("[data-icon]").forEach((i) => i.append(icon(i.dataset.icon)));
  $$(".nav").forEach((n) => n.addEventListener("click", () => setView(n.dataset.view)));
  $("#scan-btn").addEventListener("click", () => startScan());
  S.info = await call("info");
  const c = await call("get_config");
  S.config = c.config; S.ui = c.ui;
  applyTheme();
  await refreshSteam();
  await refreshState();
  await loadDeals();
  updateBadge();
  setView("deals");
  setInterval(refreshState, 30000);
}
window.addEventListener("pywebviewready", boot);
