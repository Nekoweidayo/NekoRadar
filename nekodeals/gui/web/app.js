/* NekoDeals UI — plain JS, talks to Python through window.pywebview.api */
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
    else if (k === "html") el.innerHTML = v;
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
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  radar: '<path d="M4.9 19.1A10 10 0 1 1 19.1 19.1"/><path d="M7.8 16.2a6 6 0 1 1 8.4 0"/><circle cx="12" cy="12" r="2"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  gear: '<path d="M12.2 2h-.4a2 2 0 0 0-2 2v.2a2 2 0 0 1-1 1.7l-.4.3a2 2 0 0 1-2 0l-.2-.1a2 2 0 0 0-2.7.7l-.2.4a2 2 0 0 0 .7 2.7l.2.1a2 2 0 0 1 1 1.7v.6a2 2 0 0 1-1 1.7l-.2.1a2 2 0 0 0-.7 2.7l.2.4a2 2 0 0 0 2.7.7l.2-.1a2 2 0 0 1 2 0l.4.3a2 2 0 0 1 1 1.7v.2a2 2 0 0 0 2 2h.4a2 2 0 0 0 2-2v-.2a2 2 0 0 1 1-1.7l.4-.3a2 2 0 0 1 2 0l.2.1a2 2 0 0 0 2.7-.7l.2-.4a2 2 0 0 0-.7-2.7l-.2-.1a2 2 0 0 1-1-1.7v-.6a2 2 0 0 1 1-1.7l.2-.1a2 2 0 0 0 .7-2.7l-.2-.4a2 2 0 0 0-2.7-.7l-.2.1a2 2 0 0 1-2 0l-.4-.3a2 2 0 0 1-1-1.7V4a2 2 0 0 0-2-2Z"/><circle cx="12" cy="12" r="3"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  trash: '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/>',
  play: '<path d="m6 4 14 8-14 8Z"/>',
  ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  eyeoff: '<path d="M9.9 4.2A9.1 9.1 0 0 1 12 4c7 0 10 8 10 8a13 13 0 0 1-1.7 2.7M6.6 6.6C3.9 8.4 2 12 2 12s3 8 10 8a9.7 9.7 0 0 0 5.4-1.6"/><path d="m2 2 20 20"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
  send: '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
  code: '<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
};
const icon = (name) => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "ic"); s.innerHTML = ICONS[name] || ""; return s; };

function toast(msg, kind = "ok", ms = 3200) {
  const el = h("div", { class: `toast ${kind}` }, msg);
  $("#toasts").append(el);
  setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 300); }, ms);
}

async function call(name, ...args) {
  const res = await window.pywebview.api[name](...args);
  if (res && typeof res === "object" && !Array.isArray(res) && res.error) {
    toast(res.error, "error", 7000);
    throw new Error(res.error);
  }
  return res;
}

const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const clone = (o) => JSON.parse(JSON.stringify(o ?? null));
const pad = (n) => String(n).padStart(2, "0");
function fmtTime(ts, withDate = true) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const t = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return withDate ? `${d.getMonth() + 1}/${d.getDate()} ${t}` : t;
}
function relTime(ts) {
  if (!ts) return "";
  const s = ts - Date.now() / 1000, a = Math.abs(s);
  const txt = a < 3600 ? `${Math.max(1, Math.round(a / 60))} 分鐘` : a < 86400 * 2 ? `${Math.round(a / 3600)} 小時` : `${Math.round(a / 86400)} 天`;
  return s >= 0 ? `${txt}後` : `${txt}前`;
}
const STORE_NAME = { steam: "STEAM", epic: "EPIC" };
const KIND_NAME = { game: "遊戲", dlc: "DLC", bundle: "組合包", software: "軟體", demo: "試玩", other: "其他" };

// ------------------------------------------------------------------ state
const S = {
  info: null, config: null, ui: null, deals: [], view: "deals", state: null,
  f: { q: "", store: "all", kind: "game", min: 0, sort: "-discount_pct", matched: false },
};

// ------------------------------------------------------------------ theme
const media = matchMedia("(prefers-color-scheme: dark)");
function applyTheme() {
  const ui = S.ui || {};
  const theme = ui.theme === "system" || !ui.theme ? (media.matches ? "dark" : "light") : ui.theme;
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.setProperty("--accent", ui.accent || "#7c5cff");
  const size = { compact: "210px", normal: "250px", large: "310px" }[ui.card_size || "normal"];
  document.documentElement.style.setProperty("--card-min", size);
}
media.addEventListener("change", applyTheme);
async function saveUi(patch) {
  S.ui = { ...S.ui, ...patch };
  applyTheme();
  await call("save_ui", S.ui);
}

// ------------------------------------------------------------------ navigation
const TITLES = { deals: "特價總覽", rules: "規則", sources: "來源", notifiers: "通知", activity: "活動紀錄", settings: "設定" };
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
  if (S.keepScroll) { v.scrollTop = top; S.keepScroll = false; } else v.scrollTop = 0;
}
function rerender() { S.keepScroll = true; render(); }

// ------------------------------------------------------------------ config save
async function saveConfig(raw, okMsg = "已儲存") {
  const res = await call("save_config", raw);
  S.config = res.config;
  toast(okMsg);
  await refreshState();
  return res;
}

// ------------------------------------------------------------------ deals view
async function loadDeals() {
  try {
    const res = await call("deals", { sort: S.f.sort });
    S.deals = res.deals;
  } catch { S.deals = []; }
}

function filteredDeals() {
  const f = S.f, q = f.q.trim().toLowerCase();
  return S.deals.filter((d) => !d.free_to_keep
    && (f.store === "all" || d.store === f.store)
    && (f.kind === "all" || (f.kind === "game" ? d.kind === "game" : d.kind !== "game"))
    && d.discount_pct >= f.min
    && (!f.matched || d.matched_rules.length)
    && (!q || d.title.toLowerCase().includes(q) || d.tags.some((t) => t.toLowerCase().includes(q))));
}

function reviewPill(d) {
  if (d.review_pct == null) return null;
  const cls = d.review_pct >= 80 ? "good" : d.review_pct >= 60 ? "warn" : "bad";
  const n = d.review_count >= 1000 ? `${(d.review_count / 1000).toFixed(d.review_count >= 10000 ? 0 : 1)}k` : d.review_count;
  return h("span", { class: `pill ${cls}`, title: d.review_label }, `👍 ${d.review_pct}%`, h("span", { class: "faint" }, ` · ${n}`));
}

function img(src, cls) {
  if (!src) return null;
  const el = h("img", { src, loading: "lazy", class: cls || "", alt: "" });
  el.onload = () => el.classList.add("ok");
  el.onerror = () => el.remove();
  return el;
}

function dealCard(d, i) {
  const free = d.price_final === 0;
  return h("div", { class: `card ${S.ui.card_size === "compact" ? "compact" : ""}`, style: { animationDelay: `${Math.min(i, 24) * 18}ms` }, onclick: () => openDeal(d) },
    h("div", { class: "thumb" },
      img(d.image),
      h("span", { class: "badge-store" }, STORE_NAME[d.store] || d.store.toUpperCase()),
      d.upcoming ? h("span", { class: "badge-up" }, `${relTime(d.starts_at)}開始`) : null,
      h("span", { class: `badge-off ${free ? "free" : ""}` }, free ? "免費" : `-${d.discount_pct}%`)),
    h("div", { class: "body" },
      h("div", { class: "title", title: d.title }, d.title),
      h("div", { class: "price-row" },
        h("span", { class: `price ${free ? "free" : ""}` }, d.price_text),
        d.price_original ? h("span", { class: "orig" }, d.original_text) : null,
        d.at_history_low ? h("span", { class: "pill accent" }, "史低") : null),
      h("div", { class: "meta" },
        reviewPill(d),
        d.kind !== "game" ? h("span", { class: "pill" }, KIND_NAME[d.kind] || d.kind) : null,
        d.ends_at && !d.upcoming ? h("span", { class: "pill", title: d.ends_text }, `⏳ ${relTime(d.ends_at)}截止`) : null),
      h("div", { class: "foot" },
        d.matched_rules.map((r) => h("span", { class: "pill accent" }, `🎯 ${r}`)),
        d.tags.slice(0, d.matched_rules.length ? 2 : 3).map((t) => h("span", { class: "pill" }, t)))));
}

function freeCard(d, i) {
  return h("div", { class: "free-card", style: { animationDelay: `${i * 50}ms` }, onclick: () => openDeal(d) },
    h("div", { class: "bgimg", style: { backgroundImage: d.image ? `url("${d.image}")` : "linear-gradient(135deg,#10b981,#6366f1)" } }),
    h("div", { class: "shade" }),
    h("span", { class: `tag ${d.upcoming ? "up" : ""}` }, d.upcoming ? `即將免費 · ${relTime(d.starts_at)}` : "限時免費"),
    h("div", { class: "content" },
      h("div", { class: "t" }, d.extra?.mystery ? "🎁 神秘遊戲" : d.title),
      h("div", { class: "s" },
        h("span", {}, STORE_NAME[d.store] || d.store),
        d.price_original ? h("span", { style: { textDecoration: "line-through", opacity: .7 } }, d.original_text) : null,
        d.ends_at ? h("span", {}, `${d.upcoming ? "至" : "截止"} ${fmtTime(d.ends_at)}`) : null,
        d.kind !== "game" ? h("span", {}, KIND_NAME[d.kind] || d.kind) : null)));
}

VIEWS.deals = () => {
  const f = S.f;
  const frees = S.deals.filter((d) => d.free_to_keep).sort((a, b) => a.upcoming - b.upcoming || (a.ends_at || 0) - (b.ends_at || 0));
  const list = filteredDeals();
  const seg = (key, opts) => h("div", { class: "seg" }, opts.map(([v, label]) =>
    h("button", { class: f[key] === v ? "on" : "", onclick: () => { f[key] = v; rerender(); } }, label)));
  const search = h("input", { type: "search", placeholder: "搜尋名稱或標籤…", value: f.q });
  search.addEventListener("input", debounce(() => { f.q = search.value; const g = $("#deal-grid"); if (g) fillGrid(g); }, 200));
  const range = h("input", { type: "range", min: 0, max: 95, step: 5, value: f.min });
  const rangeVal = h("b", {}, `${f.min}%`);
  range.addEventListener("input", () => { rangeVal.textContent = `${range.value}%`; });
  range.addEventListener("change", () => { f.min = +range.value; rerender(); });

  const grid = h("div", { class: "grid", id: "deal-grid" });
  fillGrid(grid, list);

  if (!S.deals.length) {
    return h("div", { class: "empty" }, h("div", { class: "big" }, "🐾"),
      h("div", {}, S.state?.config_error ? "設定檔有錯誤，請到「設定」修正。" : "還沒有資料，按右上角「立即掃描」開始。"));
  }
  return h("div", {},
    frees.length ? [h("div", { class: "section-title" }, "🎁 限時免費", h("small", {}, `${frees.length} 款，可直接領取入庫`)),
      h("div", { class: "free-strip" }, frees.map(freeCard))] : null,
    h("div", { class: "section-title" }, "🔥 特價中", h("small", { id: "deal-count" }, `${list.length} / ${S.deals.length - frees.length} 款`)),
    h("div", { class: "toolbar" },
      h("div", { class: "search" }, icon("search"), search),
      seg("store", [["all", "全部"], ["steam", "Steam"], ["epic", "Epic"]]),
      seg("kind", [["game", "遊戲"], ["all", "全部類型"], ["other", "DLC/其他"]]),
      h("div", { class: "range" }, "折扣至少", range, rangeVal),
      h("select", { onchange: (e) => { f.sort = e.target.value; S.deals = sortDeals(S.deals, f.sort); rerender(); } },
        [["-discount_pct", "折扣最多"], ["price_final", "價格最低"], ["-review_pct", "好評率最高"], ["-review_count", "評論最多"],
         ["ends_at", "最快截止"], ["-saving", "省最多"], ["-first_seen", "最新發現"]].map(([v, l]) => h("option", { value: v, selected: f.sort === v }, l))),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.matched, onchange: (e) => { f.matched = e.target.checked; rerender(); } }), "只看符合規則")),
    grid);
};

function fillGrid(grid, list) {
  list = list || filteredDeals();
  grid.replaceChildren(...(list.length ? list.slice(0, 400).map(dealCard)
    : [h("div", { class: "empty", style: { gridColumn: "1/-1" } }, h("div", { class: "big" }, "🔍"), "沒有符合篩選的特價")]));
  const c = $("#deal-count");
  if (c) c.textContent = `${list.length} / ${S.deals.filter((d) => !d.free_to_keep).length} 款`;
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

// ------------------------------------------------------------------ deal drawer
function closeDrawer() { $("#drawer").hidden = true; $("#drawer-backdrop").hidden = true; }
$("#drawer-backdrop").onclick = closeDrawer;

async function openDeal(d) {
  const dr = $("#drawer");
  const chart = h("div", { class: "faint" }, "載入價格紀錄…");
  dr.replaceChildren(
    h("div", { class: "hero", style: { backgroundImage: d.image ? `url("${d.image}")` : "" } },
      h("button", { class: "close", onclick: closeDrawer }, "✕")),
    h("div", { class: "inner" },
      h("div", { class: "meta" }, h("span", { class: "pill" }, STORE_NAME[d.store] || d.store), h("span", { class: "pill" }, KIND_NAME[d.kind] || d.kind),
        d.upcoming ? h("span", { class: "pill warn" }, "即將開始") : null, d.free_to_keep ? h("span", { class: "pill good" }, "限時免費") : null),
      h("h2", {}, d.title),
      h("div", { class: "price-row" },
        h("span", { class: `price ${d.price_final === 0 ? "free" : ""}`, style: { fontSize: "24px" } }, d.price_text),
        d.price_original ? h("span", { class: "orig" }, d.original_text) : null,
        d.discount_pct ? h("span", { class: "pill accent" }, `-${d.discount_pct}%`) : null),
      kvGrid([
        d.upcoming ? ["開始", `${d.starts_text}（${relTime(d.starts_at)}）`] : null,
        d.ends_at ? ["截止", `${d.ends_text}（${relTime(d.ends_at)}）`] : null,
        d.review_pct != null ? ["評價", `${d.review_label || ""} ${d.review_pct}%（${(d.review_count || 0).toLocaleString()} 則）`] : null,
        d.saving ? ["省下", `${d.currency} ${d.saving.toLocaleString()}`] : null,
        d.history_low != null ? ["本機記錄最低", `${d.currency} ${d.history_low}`] : null,
        d.developers.length ? ["開發商", d.developers.join("、")] : null,
        d.publishers.length ? ["發行商", d.publishers.join("、")] : null,
        ["來源", d.source],
        ["識別碼", h("span", { style: { userSelect: "text", fontFamily: "var(--mono)", fontSize: "12px" } }, d.key)],
        d.first_seen ? ["首次發現", fmtTime(d.first_seen)] : null,
        d.notified_rules.length ? ["已通知", d.notified_rules.join("、")] : null,
      ]),
      d.matched_rules.length ? h("div", { class: "chips" }, d.matched_rules.map((r) => h("span", { class: "pill accent" }, `🎯 ${r}`))) : null,
      d.tags.length ? h("div", { class: "chips" }, d.tags.map((t) => h("span", { class: "pill" }, t))) : null,
      h("div", { class: "section-title", style: { margin: "6px 0 0" } }, "價格紀錄"),
      chart,
      h("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap" } },
        h("button", { class: "btn accent", onclick: () => call("open_url", d.url) }, icon("ext"), d.free_to_keep ? "前往領取" : "前往商店"),
        h("button", { class: "btn", onclick: async () => { await navigator.clipboard.writeText(d.url); toast("已複製連結"); } }, "複製連結"),
        h("button", { class: "btn danger", onclick: async () => {
          if (!(await confirmBox(`以後都忽略「${d.title}」？`, "可以在 設定 → 忽略清單 取消。"))) return;
          await call("ignore_deal", d.key); closeDrawer(); toast("已忽略"); await reloadAll();
        } }, icon("eyeoff"), "忽略此遊戲"))));
  dr.hidden = false; $("#drawer-backdrop").hidden = false;
  try {
    const hist = await call("history", d.key);
    chart.replaceWith(priceChart(hist, d.currency));
  } catch { chart.textContent = "無法載入"; }
}

function kvGrid(rows) {
  return h("div", { class: "kv" }, rows.filter(Boolean).map(([k, v]) => [h("div", {}, k), h("div", {}, v)]));
}

function priceChart(hist, currency) {
  const pts = hist.filter((p) => p.price_final != null);
  if (pts.length < 2) {
    return h("div", { class: "preview" }, pts.length ? `目前只有一筆紀錄：${currency} ${pts[0].price_final}（${fmtTime(pts[0].ts)}）。價格有變動時才會新增紀錄。` : "還沒有價格紀錄。");
  }
  const W = 470, H = 160, P = { l: 44, r: 12, t: 14, b: 24 };
  const now = Date.now() / 1000;
  const xs = [pts[0].ts, Math.max(now, pts[pts.length - 1].ts)];
  const prices = pts.flatMap((p) => [p.price_final, p.price_original]).filter((v) => v != null);
  let lo = Math.min(...prices), hi = Math.max(...prices);
  if (hi === lo) { hi += 1; lo = Math.max(0, lo - 1); }
  const X = (t) => P.l + (t - xs[0]) / Math.max(1, xs[1] - xs[0]) * (W - P.l - P.r);
  const Y = (v) => P.t + (1 - (v - lo) / (hi - lo)) * (H - P.t - P.b);
  let d = "";
  pts.forEach((p, i) => {
    const x = X(p.ts), y = Y(p.price_final);
    d += i === 0 ? `M${x},${y}` : `H${x}V${y}`;
  });
  d += `H${X(xs[1])}`;
  const area = `${d}V${H - P.b}H${P.l}Z`;
  const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();
  const svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    <defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${accent}" stop-opacity=".35"/><stop offset="1" stop-color="${accent}" stop-opacity="0"/></linearGradient></defs>
    <line x1="${P.l}" x2="${W - P.r}" y1="${Y(hi)}" y2="${Y(hi)}" stroke="currentColor" stroke-opacity=".12"/>
    <line x1="${P.l}" x2="${W - P.r}" y1="${Y(lo)}" y2="${Y(lo)}" stroke="currentColor" stroke-opacity=".12"/>
    <text x="4" y="${Y(hi) + 3}">${hi}</text><text x="4" y="${Y(lo) + 3}">${lo}</text>
    <text x="${P.l}" y="${H - 6}">${fmtTime(xs[0])}</text><text x="${W - P.r}" y="${H - 6}" text-anchor="end">現在</text>
    <path d="${area}" fill="url(#g)"/><path d="${d}" fill="none" stroke="${accent}" stroke-width="2.2"/>
    ${pts.map((p) => `<circle cx="${X(p.ts)}" cy="${Y(p.price_final)}" r="3" fill="${accent}"><title>${fmtTime(p.ts)}  ${currency} ${p.price_final}（-${p.discount_pct}%）</title></circle>`).join("")}
  </svg>`;
  return h("div", { html: svg, style: { color: "var(--text)" } });
}

// ------------------------------------------------------------------ modal helpers
function openModal(title, body, buttons) {
  const bd = $("#modal-backdrop"), m = $("#modal");
  m.replaceChildren(h("div", { class: "modal-head" }, title), h("div", { class: "modal-body" }, body), h("div", { class: "modal-foot" }, buttons));
  bd.hidden = false;
  return () => { bd.hidden = true; m.replaceChildren(); };
}
$("#modal-backdrop").addEventListener("mousedown", (e) => { if (e.target.id === "modal-backdrop") e.target.dataset.down = "1"; });
$("#modal-backdrop").addEventListener("mouseup", (e) => {
  if (e.target.id === "modal-backdrop" && e.target.dataset.down) { e.target.hidden = true; }
  delete $("#modal-backdrop").dataset.down;
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { if (!$("#modal-backdrop").hidden) $("#modal-backdrop").hidden = true; else closeDrawer(); }
});

function confirmBox(title, text = "", okLabel = "確定", danger = false) {
  return new Promise((resolve) => {
    const close = openModal(title, h("div", { class: "muted" }, text), [
      h("button", { class: "btn", onclick: () => { close(); resolve(false); } }, "取消"),
      h("button", { class: `btn ${danger ? "danger" : "accent"}`, onclick: () => { close(); resolve(true); } }, okLabel)]);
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
    const b = h("button", { type: "button", class: `chip-toggle ${set.has(value) ? "on" : ""}`, onclick: () => {
      set.has(value) ? set.delete(value) : set.add(value);
      b.classList.toggle("on"); onchange && onchange([...set]);
    } }, label);
    wrap.append(b);
  }
  wrap.value = () => options.map(([v]) => v).filter((v) => set.has(v));
  return wrap;
}

// ------------------------------------------------------------------ rules view
const BOOL_FIELDS = new Set(["free_to_keep", "upcoming", "is_free", "at_history_low"]);
const NUM_FIELDS = new Set(["discount_pct", "price_final", "price_original", "review_pct", "review_count", "hours_left", "saving", "history_low", "history_points"]);
const LIST_OPS = new Set(["in", "not_in", "contains_any", "contains_all", "contains_none"]);
const RENOTIFY = [["better", "更便宜或新一輪特價才再通知"], ["never", "只通知一次"], ["always", "每次都通知（看冷卻時間）"]];

function opLabel(op) { return (S.info.ops.find((o) => o.key === op) || {}).label || op; }
function fieldLabel(f) { return (S.info.fields.find((o) => o.key === f) || {}).label || f; }
function fmtVal(v) { return Array.isArray(v) ? v.join("、") : v === true ? "是" : v === false ? "否" : String(v); }

function ruleSummary(r) {
  const parts = (r.conditions || []).map((c) => h("code", {}, `${fieldLabel(c.field)} ${opLabel(c.op)} ${c.value === undefined ? "" : fmtVal(c.value)}`));
  const joined = [];
  parts.forEach((p, i) => { if (i) joined.push(r.match === "any" ? " 或 " : " 且 "); joined.push(p); });
  if (r.expr) { if (joined.length) joined.push(" 且 "); joined.push(h("code", {}, r.expr)); }
  return joined.length ? joined : ["（沒有條件：所有特價都符合）"];
}

VIEWS.rules = () => {
  const raw = S.config || {};
  const rules = raw.rules || [];
  const counts = {};
  for (const d of S.deals) for (const r of d.matched_rules) counts[r] = (counts[r] || 0) + 1;
  return h("div", {},
    h("div", { class: "toolbar" },
      h("button", { class: "btn accent", onclick: () => editRule(-1) }, icon("plus"), "新增規則"),
      h("span", { class: "muted" }, "規則決定哪些特價要通知你。優先度高的先判斷；勾「獨佔」的規則抓走的遊戲不會再給後面的規則。")),
    rules.length ? h("div", { class: "list" }, rules.map((r, i) => h("div", { class: `row-card ${r.enabled === false ? "off" : ""}`, style: { animationDelay: `${i * 30}ms` } },
      h("div", { class: "icon-tile" }, icon("target")),
      h("div", { class: "main" },
        h("div", { class: "name" }, r.name,
          r.priority ? h("span", { class: "pill" }, `優先 ${r.priority}`) : null,
          r.stop ? h("span", { class: "pill" }, "獨佔") : null,
          h("span", { class: "pill accent" }, `目前符合 ${counts[r.name] || 0}`),
          (r.notify || []).map((n) => h("span", { class: "pill" }, `🔔 ${n}`))),
        h("div", { class: "desc cond-summary" }, ruleSummary(r))),
      h("div", { class: "actions" },
        switchEl(r.enabled !== false, async (on) => { const c = clone(raw); c.rules[i].enabled = on; await saveConfig(c, on ? "已啟用" : "已停用"); await reloadDeals(); }),
        h("button", { class: "btn ghost", title: "編輯", onclick: () => editRule(i) }, icon("edit")),
        h("button", { class: "btn ghost danger", title: "刪除", onclick: async () => {
          if (!(await confirmBox(`刪除規則「${r.name}」？`, "", "刪除", true))) return;
          const c = clone(raw); c.rules.splice(i, 1); await saveConfig(c, "已刪除"); rerender();
        } }, icon("trash"))))))
      : h("div", { class: "empty" }, h("div", { class: "big" }, "🎯"), "還沒有規則"));
};

function conditionRow(c, onChange, onRemove) {
  const fsel = h("select", {}, S.info.fields.map((f) => h("option", { value: f.key, selected: f.key === c.field }, f.label)));
  const osel = h("select", {}, S.info.ops.map((o) => h("option", { value: o.key, selected: o.key === c.op }, o.label)));
  const valWrap = h("div");
  let valEl;
  const buildVal = () => {
    const f = fsel.value, op = osel.value;
    if (op === "exists") valEl = h("select", {}, h("option", { value: "true" }, "有"), h("option", { value: "false", selected: c.value === false }, "沒有"));
    else if (BOOL_FIELDS.has(f) && !LIST_OPS.has(op)) valEl = h("select", {}, h("option", { value: "true", selected: c.value !== false }, "是"), h("option", { value: "false", selected: c.value === false }, "否"));
    else valEl = h("input", { type: NUM_FIELDS.has(f) && !LIST_OPS.has(op) ? "number" : "text",
      value: c.value === undefined || c.value === null || typeof c.value === "boolean" ? "" : Array.isArray(c.value) ? c.value.join(", ") : c.value,
      placeholder: LIST_OPS.has(op) ? "用逗號分隔多個值" : op.includes("regex") ? "正規表示式" : "值" });
    valEl.addEventListener("input", onChange); valEl.addEventListener("change", onChange);
    valWrap.replaceChildren(valEl);
  };
  buildVal();
  fsel.onchange = () => { buildVal(); onChange(); };
  osel.onchange = () => { buildVal(); onChange(); };
  const row = h("div", { class: "cond" }, fsel, osel, valWrap, h("button", { type: "button", class: "btn ghost danger", onclick: onRemove }, "✕"));
  row.read = () => {
    const f = fsel.value, op = osel.value;
    let v = valEl.value;
    if (op === "exists" || (BOOL_FIELDS.has(f) && !LIST_OPS.has(op))) v = v === "true";
    else if (LIST_OPS.has(op)) v = v.split(/[,，、]/).map((s) => s.trim()).filter(Boolean).map((s) => NUM_FIELDS.has(f) && !isNaN(+s) ? +s : s);
    else if (NUM_FIELDS.has(f)) v = v === "" ? 0 : +v;
    return { field: f, op, value: v };
  };
  return row;
}

function editRule(index) {
  const raw = S.config;
  const orig = index >= 0 ? clone(raw.rules[index]) : { name: "", enabled: true, conditions: [{ field: "discount_pct", op: ">=", value: 50 }] };
  const sourceNames = Object.keys(raw.sources || {});
  const notifierNames = Object.keys(raw.notifiers || {}).concat(raw.notifiers?.console ? [] : ["console"]);

  const name = h("input", { type: "text", value: orig.name, placeholder: "例如：願望清單五折以上" });
  const priority = h("input", { type: "number", value: orig.priority || 0 });
  const stop = h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!orig.stop }), "獨佔（符合後不再給低優先度規則）");
  let match = orig.match || "all";
  const matchSeg = h("div", { class: "seg" }, [["all", "全部條件成立"], ["any", "任一條件成立"]].map(([v, l]) =>
    h("button", { type: "button", class: match === v ? "on" : "", onclick: (e) => { match = v; $$("button", matchSeg).forEach((b) => b.classList.remove("on")); e.target.classList.add("on"); preview(); } }, l)));
  const conds = h("div", { class: "list" });
  const addCond = (c) => { const row = conditionRow(c, preview, () => { row.remove(); preview(); }); conds.append(row); };
  (orig.conditions || []).forEach(addCond);
  const expr = h("textarea", { class: "code", rows: 2, placeholder: "選填，例如：discount_pct >= 70 and has(tags, '角色扮演', 'Roguelike')" }, orig.expr || "");
  expr.addEventListener("input", debounce(preview, 400));
  const sources = chipSelect(sourceNames.map((s) => [s, s]), orig.sources, preview);
  const stores = chipSelect([["steam", "Steam"], ["epic", "Epic"]], orig.stores, preview);
  const notify = chipSelect(notifierNames.map((s) => [s, s]), orig.notify, null);
  const renotify = h("select", {}, RENOTIFY.map(([v, l]) => h("option", { value: v, selected: (orig.renotify || "better") === v }, l)));
  const cooldown = h("input", { type: "number", value: orig.cooldown_hours || 0, min: 0 });
  const sortField = h("select", {}, h("option", { value: "" }, "不排序"), S.info.fields.filter((f) => NUM_FIELDS.has(f.key) || f.key === "title").map((f) =>
    h("option", { value: f.key, selected: (orig.sort || "").replace(/^-/, "") === f.key }, f.label)));
  const sortDir = h("select", {}, h("option", { value: "-", selected: (orig.sort || "-").startsWith("-") }, "由大到小"), h("option", { value: "", selected: orig.sort && !orig.sort.startsWith("-") }, "由小到大"));
  const limit = h("input", { type: "number", value: orig.limit || 0, min: 0 });
  const template = h("textarea", { class: "code", rows: 2, placeholder: "留空＝使用通知管道自己的模板" }, orig.template || "");
  const prev = h("div", { class: "preview" }, "計算中…");

  function read() {
    const r = { ...orig, name: name.value.trim(), enabled: orig.enabled !== false };
    const set = (k, v, empty) => { if (v === empty || v === "" || (Array.isArray(v) && !v.length)) delete r[k]; else r[k] = v; };
    set("priority", +priority.value || 0, 0);
    set("stop", $("input", stop).checked, false);
    set("match", match, "all");
    r.conditions = $$(".cond", conds).map((row) => row.read());
    if (!r.conditions.length) delete r.conditions;
    set("expr", expr.value.trim(), "");
    set("sources", sources.value(), null);
    set("stores", stores.value(), null);
    set("notify", notify.value(), null);
    set("renotify", renotify.value, "better");
    set("cooldown_hours", +cooldown.value || 0, 0);
    set("sort", sortField.value ? sortDir.value + sortField.value : "", "");
    set("limit", +limit.value || 0, 0);
    set("template", template.value.trim(), "");
    return r;
  }
  async function preview() {
    try {
      const res = await window.pywebview.api.preview_rule(read());
      if (res.error) { prev.replaceChildren(h("span", { style: { color: "var(--bad)" } }, res.error)); return; }
      prev.replaceChildren(h("b", {}, `目前資料中符合 ${res.count} 筆`),
        res.sample.length ? h("ul", {}, res.sample.map((s) => h("li", {}, `${s.title}  -${s.discount_pct}%  ${s.price_text}`))) : null);
    } catch (e) { prev.textContent = String(e); }
  }
  const body = [
    h("div", { class: "cols" }, field("名稱", name), field("優先度", priority, "數字越大越先判斷")),
    stop,
    h("div", { class: "field" }, h("span", {}, "條件"), matchSeg, conds,
      h("div", {}, h("button", { type: "button", class: "btn small", onclick: () => { addCond({ field: "discount_pct", op: ">=", value: 50 }); preview(); } }, icon("plus"), "新增條件"))),
    field("進階運算式", expr, "可用欄位與函式：has(tags, 'A', 'B')、match('正規式', title)、and / or / not。與上面的條件同時成立。"),
    h("div", { class: "cols" }, field("只看這些來源（不選＝全部）", sources), field("只看這些商店（不選＝全部）", stores)),
    prev,
    field("用這些通知（不選＝預設通知）", notify),
    h("div", { class: "cols" }, field("重複通知", renotify), field("冷卻時間（小時）", cooldown, "「每次都通知」時使用")),
    h("details", { class: "adv" }, h("summary", {}, "排序、數量、自訂模板"),
      h("div", { class: "cols" }, field("排序欄位", sortField), field("方向", sortDir), field("每次最多幾筆（0＝不限）", limit)),
      field("通知內容模板", template, "例如：{title} 只要 {price_text}（-{discount_pct}%）{url}")),
  ];
  const close = openModal(index >= 0 ? `編輯規則：${orig.name}` : "新增規則", body, [
    h("button", { class: "btn", onclick: () => close() }, "取消"),
    h("button", { class: "btn accent", onclick: async () => {
      const r = read();
      if (!r.name) { toast("請填名稱", "error"); return; }
      const c = clone(raw); c.rules = c.rules || [];
      if (c.rules.some((x, i) => x.name === r.name && i !== index)) { toast("規則名稱重複", "error"); return; }
      index >= 0 ? (c.rules[index] = r) : c.rules.push(r);
      try { await saveConfig(c); close(); await reloadDeals(); } catch {}
    } }, "儲存")]);
  preview();
}

// ------------------------------------------------------------------ schema forms (sources / notifiers)
function schemaForm(schema, values, defaults) {
  const rows = [], readers = [];
  for (const s of schema) {
    const v = values[s.key] ?? defaults?.[s.key];
    let input, read;
    if (s.type === "bool") {
      const sw = switchEl(v); input = h("div", {}, sw); read = () => sw.input.checked;
    } else if (s.type === "number") {
      input = h("input", { type: "number", value: v ?? "", placeholder: defaults?.[s.key] ?? "" });
      read = () => input.value === "" ? undefined : +input.value;
    } else if (s.type === "select") {
      input = h("select", {}, s.options.map((o) => h("option", { value: o, selected: o === v }, o))); read = () => input.value;
    } else if (s.type === "textarea") {
      input = h("textarea", { class: "code", rows: 3 }, v ?? ""); read = () => input.value || undefined;
    } else if (s.type === "numlist") {
      input = h("input", { type: "text", value: (v || []).join(", ") });
      read = () => input.value.split(/[,\s，]+/).filter(Boolean).map(Number).filter((n) => !isNaN(n));
    } else if (s.type === "list") {
      input = h("textarea", { class: "code", rows: 3, placeholder: "一行一個" }, (v || []).join("\n"));
      read = () => input.value.split("\n").map((x) => x.trim()).filter(Boolean);
    } else if (s.type === "kv") {
      const box = h("div", { class: "list" });
      const addRow = (k = "", val = "") => {
        const kI = h("input", { type: "text", value: k, placeholder: "名稱" }), vI = h("input", { type: "text", value: val, placeholder: "值" });
        const row = h("div", { class: "kv-row" }, kI, vI, h("button", { type: "button", class: "btn ghost danger", onclick: () => row.remove() }, "✕"));
        row.read = () => [kI.value.trim(), vI.value.trim()]; box.append(row);
      };
      Object.entries(v || {}).forEach(([k, val]) => addRow(k, String(val)));
      input = h("div", {}, box, h("button", { type: "button", class: "btn small", style: { marginTop: "6px" }, onclick: () => addRow() }, icon("plus"), "新增"));
      read = () => Object.fromEntries($$(".kv-row", box).map((r) => r.read()).filter(([k]) => k)
        .map(([k, val]) => [k, val !== "" && !isNaN(+val) ? +val : val === "true" ? true : val === "false" ? false : val]));
    } else {
      input = h("input", { type: s.type === "secret" ? "password" : "text", value: v ?? "" });
      if (s.type === "secret") input.addEventListener("focus", () => (input.type = "text"));
      read = () => input.value.trim() || undefined;
    }
    rows.push(field(s.label, input, s.help));
    readers.push([s.key, read]);
  }
  return { el: h("div", { class: "modal-body", style: { padding: 0 } }, rows), read: () => Object.fromEntries(readers.map(([k, r]) => [k, r()])) };
}

function entityEditor(kind, name) {
  // kind: "sources" | "notifiers"
  const raw = S.config;
  const types = kind === "sources" ? S.info.source_types : S.info.notifier_types;
  const isNew = name === null;
  const orig = isNew ? { type: Object.keys(types)[0] } : clone(raw[kind][name]);
  const nameI = h("input", { type: "text", value: isNew ? "" : name, placeholder: "英數字與底線，例如 my_wishlist" });
  const typeSel = h("select", { disabled: !isNew }, Object.entries(types).map(([k, t]) => h("option", { value: k, selected: k === orig.type }, `${t.label}（${k}）`)));
  const desc = h("div", { class: "help" });
  const formWrap = h("div");
  let form;
  const build = () => {
    const t = types[typeSel.value];
    desc.textContent = t.description || "";
    const vals = typeSel.value === orig.type ? orig : {};
    form = t.schema.length ? schemaForm(t.schema, vals, t.defaults) : null;
    formWrap.replaceChildren(form ? form.el : h("div", { class: "muted" }, "這個類型沒有表單，請用「設定 → 進階：直接編輯設定檔」。"));
  };
  typeSel.onchange = build; build();
  const read = () => {
    const cfg = { ...orig, type: typeSel.value };
    if (form) for (const [k, v] of Object.entries(form.read())) { if (v === undefined || (Array.isArray(v) && !v.length && k !== "appids")) delete cfg[k]; else cfg[k] = v; }
    return cfg;
  };
  const buttons = [h("button", { class: "btn", onclick: () => close() }, "取消")];
  if (kind === "notifiers") buttons.unshift(h("button", { class: "btn", style: { marginRight: "auto" }, onclick: async () => {
    try { await call("test_notifier", nameI.value || "test", read()); toast("測試通知已送出"); } catch {}
  } }, icon("send"), "送出測試"));
  buttons.push(h("button", { class: "btn accent", onclick: async () => {
    const newName = nameI.value.trim();
    if (!/^[A-Za-z0-9_-]+$/.test(newName)) { toast("名稱只能用英數字、底線、減號", "error"); return; }
    const c = clone(raw); c[kind] = c[kind] || {};
    if (newName !== name && c[kind][newName]) { toast("名稱已存在", "error"); return; }
    const entries = Object.entries(c[kind]).map(([k, v]) => (k === name ? [newName, read()] : [k, v]));
    if (isNew) entries.push([newName, read()]);
    c[kind] = Object.fromEntries(entries);
    if (!isNew && newName !== name) renameRefs(c, kind, name, newName);
    try { await saveConfig(c); close(); rerender(); } catch {}
  } }, "儲存"));
  const close = openModal(isNew ? (kind === "sources" ? "新增來源" : "新增通知") : `編輯：${name}`,
    [h("div", { class: "cols" }, field("名稱", nameI), field("類型", typeSel)), desc, formWrap], buttons);
}

function renameRefs(c, kind, from, to) {
  const key = kind === "sources" ? "sources" : "notify";
  for (const r of c.rules || []) if (r[key]) r[key] = r[key].map((x) => (x === from ? to : x)).filter((x) => to !== null || x !== from).filter(Boolean);
  if (kind === "notifiers" && c.settings?.default_notify) c.settings.default_notify = c.settings.default_notify.map((x) => (x === from ? to : x)).filter(Boolean);
}

async function removeEntity(kind, name) {
  if (!(await confirmBox(`刪除「${name}」？`, "引用它的規則會一併移除這個引用。", "刪除", true))) return;
  const c = clone(S.config);
  delete c[kind][name];
  renameRefs(c, kind, name, null);
  await saveConfig(c, "已刪除"); rerender();
}

VIEWS.sources = () => {
  const raw = S.config || {};
  const st = Object.fromEntries((S.state?.sources || []).map((s) => [s.name, s]));
  const entries = Object.entries(raw.sources || {});
  return h("div", {},
    h("div", { class: "toolbar" },
      h("button", { class: "btn accent", onclick: () => entityEditor("sources", null) }, icon("plus"), "新增來源"),
      h("span", { class: "muted" }, "同一種來源可以新增很多個，例如不同的 Steam 搜尋條件、不同人的願望清單。")),
    h("div", { class: "list" }, entries.map(([name, cfg], i) => {
      const t = S.info.source_types[cfg.type] || {};
      const s = st[name] || {};
      return h("div", { class: `row-card ${cfg.enabled === false ? "off" : ""}`, style: { animationDelay: `${i * 30}ms` } },
        h("div", { class: "icon-tile" }, icon("radar")),
        h("div", { class: "main" },
          h("div", { class: "name" }, name, h("span", { class: "pill" }, t.label || cfg.type),
            h("span", { class: "pill" }, `每 ${cfg.interval_minutes || raw.settings?.interval_minutes || 360} 分鐘`)),
          h("div", { class: "desc" }, s.last_run ? `上次掃描 ${fmtTime(s.last_run)}（${relTime(s.last_run)}）` : "尚未掃描",
            s.next_run && cfg.enabled !== false ? ` · 下次 ${relTime(s.next_run)}` : "",
            cfg.params ? ` · 參數 ${Object.entries(cfg.params).map(([k, v]) => `${k}=${v}`).join(" ")}` : "")),
        h("div", { class: "actions" },
          h("button", { class: "btn ghost", title: "只掃描這個來源", onclick: () => startScan([name]) }, icon("play")),
          switchEl(cfg.enabled !== false, async (on) => { const c = clone(raw); c.sources[name].enabled = on; await saveConfig(c, on ? "已啟用" : "已停用"); }),
          h("button", { class: "btn ghost", onclick: () => entityEditor("sources", name) }, icon("edit")),
          h("button", { class: "btn ghost danger", onclick: () => removeEntity("sources", name) }, icon("trash"))));
    })));
};

VIEWS.notifiers = () => {
  const raw = S.config || {};
  const defaults = raw.settings?.default_notify || ["console"];
  const entries = Object.entries(raw.notifiers || {});
  return h("div", {},
    h("div", { class: "toolbar" },
      h("button", { class: "btn accent", onclick: () => entityEditor("notifiers", null) }, icon("plus"), "新增通知"),
      h("span", { class: "muted" }, "Windows 通知、Discord、Webhook、寫檔、執行自己的程式。規則沒指定時用「預設」的那些。")),
    h("div", { class: "list" }, entries.map(([name, cfg], i) => {
      const t = S.info.notifier_types[cfg.type] || {};
      return h("div", { class: `row-card ${cfg.enabled === false ? "off" : ""}`, style: { animationDelay: `${i * 30}ms` } },
        h("div", { class: "icon-tile" }, icon("bell")),
        h("div", { class: "main" },
          h("div", { class: "name" }, name, h("span", { class: "pill" }, t.label || cfg.type), defaults.includes(name) ? h("span", { class: "pill accent" }, "預設") : null),
          h("div", { class: "desc" }, cfg.url ? "已設定網址" : cfg.path || "")),
        h("div", { class: "actions" },
          h("button", { class: "btn ghost", title: "送出測試", onclick: async () => { try { await call("test_notifier", name, cfg); toast("測試通知已送出"); } catch {} } }, icon("send")),
          switchEl(cfg.enabled !== false, async (on) => { const c = clone(raw); c.notifiers[name].enabled = on; await saveConfig(c, on ? "已啟用" : "已停用"); }),
          h("button", { class: "btn ghost", onclick: () => entityEditor("notifiers", name) }, icon("edit")),
          h("button", { class: "btn ghost danger", onclick: () => removeEntity("notifiers", name) }, icon("trash"))));
    })));
};

// ------------------------------------------------------------------ activity
VIEWS.activity = () => {
  const box = h("div", { class: "timeline" }, h("div", { class: "muted" }, "載入中…"));
  (async () => {
    const evs = await call("events", 300);
    box.replaceChildren(...(evs.length ? evs.map((e) => h("div", { class: `ev ${e.level === "error" ? "error" : e.kind === "notify" ? "notify" : ""}` },
      h("div", { class: "when" }, fmtTime(e.ts)), h("div", { class: "dot" }),
      h("div", {}, e.message,
        Array.isArray(e.data) ? h("div", { class: "items" }, e.data.map((d) => h("a", { class: "pill", onclick: () => call("open_url", d.url) }, `${d.title} -${d.discount_pct}%`))) : null)))
      : [h("div", { class: "empty" }, h("div", { class: "big" }, "🕘"), "還沒有紀錄")]));
  })();
  return h("div", {},
    h("div", { class: "toolbar" },
      h("button", { class: "btn", onclick: () => rerender() }, icon("refresh"), "重新整理"),
      h("button", { class: "btn danger", onclick: async () => {
        if (!(await confirmBox("清除所有通知紀錄？", "下次掃描時，目前符合規則的特價會全部再通知一次。", "清除", true))) return;
        const r = await call("forget_notified"); toast(`已清除 ${r.removed} 筆`);
      } }, "清除通知紀錄")),
    box);
};

// ------------------------------------------------------------------ settings
const ACCENTS = ["#7c5cff", "#3b82f6", "#06b6d4", "#10b981", "#f59e0b", "#ef4444", "#ec4899"];

VIEWS.settings = () => {
  const raw = S.config || {};
  const st = raw.settings || {};
  const ui = S.ui;
  const setting = (title, sub, control) => h("div", { class: "setting" }, h("div", { class: "txt" }, h("b", {}, title), sub ? h("small", {}, sub) : null), control);
  const saveSetting = async (k, v) => { const c = clone(raw); c.settings = c.settings || {}; if (v === undefined) delete c.settings[k]; else c.settings[k] = v; await saveConfig(c); };
  const seg = (value, opts, onpick) => h("div", { class: "seg" }, opts.map(([v, l]) => h("button", { class: value === v ? "on" : "", onclick: () => { onpick(v); rerender(); } }, l)));

  const accentCtl = h("div", { class: "swatches" },
    ACCENTS.map((c) => h("span", { class: `swatch ${ui.accent === c ? "on" : ""}`, style: { background: c }, onclick: () => { saveUi({ accent: c }); rerender(); } })),
    h("input", { type: "color", value: ui.accent, onchange: (e) => { saveUi({ accent: e.target.value }); rerender(); } }));

  const interval = h("input", { type: "number", min: 10, value: st.interval_minutes ?? 360, style: { width: "110px" }, onchange: (e) => saveSetting("interval_minutes", +e.target.value) });
  const reqGap = h("input", { type: "number", min: 0.5, step: 0.5, value: st.request_interval_seconds ?? 1.5, style: { width: "110px" }, onchange: (e) => saveSetting("request_interval_seconds", +e.target.value) });
  const [qa, qb] = (st.quiet_hours || "").split("-");
  const qStart = h("input", { type: "time", value: qa || "23:30" }), qEnd = h("input", { type: "time", value: qb || "08:00" });
  const quietSw = switchEl(!!st.quiet_hours, (on) => saveSetting("quiet_hours", on ? `${qStart.value}-${qEnd.value}` : ""));
  const qChange = () => { if (quietSw.input.checked) saveSetting("quiet_hours", `${qStart.value}-${qEnd.value}`); };
  qStart.onchange = qChange; qEnd.onchange = qChange;
  const notifierNames = Object.keys(raw.notifiers || {});
  const defNotify = chipSelect(notifierNames.map((n) => [n, n]), st.default_notify || ["console"], debounce((v) => saveSetting("default_notify", v), 500));
  const regex = h("input", { type: "text", value: st.ignore_title_regex || "", placeholder: "(?i)soundtrack|artbook", style: { width: "280px" }, onchange: (e) => saveSetting("ignore_title_regex", e.target.value) });
  const ignore = st.ignore || [];

  return h("div", { class: "settings" },
    h("div", { class: "group" }, h("h3", {}, "外觀"),
      setting("主題", "跟隨 Windows 或固定深色／淺色", seg(ui.theme, [["system", "跟隨系統"], ["dark", "深色"], ["light", "淺色"]], (v) => saveUi({ theme: v }))),
      setting("強調色", null, accentCtl),
      setting("卡片大小", null, seg(ui.card_size, [["compact", "精簡"], ["normal", "一般"], ["large", "大"]], (v) => saveUi({ card_size: v })))),
    h("div", { class: "group" }, h("h3", {}, "程式行為"),
      setting("關閉視窗時縮到系統匣", "背景繼續掃描與通知", switchEl(ui.close_to_tray, (on) => saveUi({ close_to_tray: on }))),
      setting("啟動時不顯示視窗", "直接在系統匣執行", switchEl(ui.start_minimized, (on) => saveUi({ start_minimized: on }))),
      S.info.autostart_supported ? setting("開機時自動啟動", "登入 Windows 後在背景執行", switchEl(S.info.autostart, async (on) => {
        const r = await call("set_autostart", on); S.info.autostart = r.autostart; toast(on ? "已設定開機啟動" : "已取消開機啟動");
      })) : null),
    h("div", { class: "group" }, h("h3", {}, "掃描與通知"),
      setting("預設掃描間隔（分鐘）", "各來源可以個別覆寫", interval),
      setting("請求間隔（秒）", "對同一網站的最小間隔，太小可能被限流", reqGap),
      setting("勿擾時段", "這段時間內不通知，結束後補送", h("div", { style: { display: "flex", gap: "8px", alignItems: "center" } }, qStart, "～", qEnd, quietSw)),
      setting("預設通知管道", "規則沒有指定時使用", defNotify)),
    h("div", { class: "group" }, h("h3", {}, "忽略"),
      setting("標題符合就忽略（正規表示式）", "例如排除原聲帶、畫冊", regex),
      setting("忽略清單", ignore.length ? `${ignore.length} 款` : "在特價詳情按「忽略此遊戲」加入",
        h("div", { class: "chips", style: { maxWidth: "420px", justifyContent: "flex-end" } }, ignore.map((k) => h("span", { class: "pill" }, k,
          h("a", { style: { cursor: "pointer", marginLeft: "4px" }, onclick: () => saveSetting("ignore", ignore.filter((x) => x !== k)).then(rerender) }, "✕")))))),
    h("div", { class: "group" }, h("h3", {}, "進階"),
      setting("直接編輯設定檔", "所有選項都在這裡，包含介面沒有的", h("button", { class: "btn", onclick: editRawConfig }, icon("code"), "開啟編輯器")),
      setting("資料夾", S.info.config_path, h("button", { class: "btn", onclick: () => call("open_folder") }, icon("folder"), "開啟")),
      setting("版本", `NekoDeals ${S.info.version}`, h("span"))));
};

async function editRawConfig() {
  const text = await call("get_config_text");
  const ta = h("textarea", { class: "code", rows: 26, spellcheck: false, style: { whiteSpace: "pre", minHeight: "420px" } }, text);
  ta.addEventListener("keydown", (e) => { if (e.key === "Tab") { e.preventDefault(); ta.setRangeText("  ", ta.selectionStart, ta.selectionEnd, "end"); } });
  const close = openModal("設定檔（TOML）", [h("div", { class: "help" }, "儲存前會先檢查；有錯誤時不會覆蓋。舊檔會備份成 config.toml.bak。用介面修改設定時，註解會被移除。"), ta], [
    h("button", { class: "btn", onclick: () => close() }, "取消"),
    h("button", { class: "btn accent", onclick: async () => {
      try { const r = await call("save_config_text", ta.value); S.config = r.config; toast("已儲存"); close(); await reloadAll(); } catch {}
    } }, "檢查並儲存")]);
}

// ------------------------------------------------------------------ scanning & state
async function startScan(sources) {
  try {
    const r = await call("scan_now", sources || null);
    if (!r.started) toast("已經在掃描中", "ok");
    else setBusy(true, "準備掃描…");
  } catch {}
}
function setBusy(on, text) {
  const b = $("#scan-btn");
  b.classList.toggle("busy", on); b.disabled = on;
  $(".label", b).textContent = on ? "掃描中" : "立即掃描";
  if (text !== undefined) $("#scan-status").textContent = text;
}
function statusText() {
  const st = S.state;
  if (!st) return "";
  if (st.scanning) return st.progress || "掃描中…";
  const parts = [];
  const last = Math.max(0, ...st.sources.map((s) => s.last_run || 0));
  if (last) parts.push(`上次 ${fmtTime(last, false)}`);
  if (st.next_scan) parts.push(`下次 ${relTime(st.next_scan)}`);
  return parts.join(" · ");
}
async function refreshState() {
  try {
    S.state = await call("state");
    setBusy(S.state.scanning, statusText());
    const ban = $("#banner");
    ban.hidden = !S.state.config_error;
    ban.textContent = S.state.config_error || "";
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
  if (n) nav.append(h("span", { class: "count", title: "限時免費" }, n));
}

window.nd = {
  onEvent(kind, data) {
    if (kind === "scan_start") setBusy(true, "掃描中…");
    else if (kind === "scan_progress") setBusy(true, data.text || "掃描中…");
    else if (kind === "scan_done") {
      setBusy(false);
      const sent = Object.values(data.sent || {}).reduce((a, b) => a + b, 0);
      const fetched = Object.values(data.fetched || {}).reduce((a, b) => a + b, 0);
      const errs = Object.entries(data.errors || {});
      if (errs.length) toast(`掃描有錯誤：\n${errs.map(([k, v]) => `${k}：${v}`).join("\n")}`, "error", 8000);
      else toast(`掃描完成：${fetched} 筆特價${sent ? `，新通知 ${sent} 筆` : ""}${data.held ? "（勿擾時段，稍後通知）" : ""}`);
      refreshState(); reloadDeals();
    }
  },
};

// ------------------------------------------------------------------ boot
async function boot() {
  $$("[data-icon]").forEach((i) => i.append(icon(i.dataset.icon)));
  $$(".nav").forEach((n) => n.addEventListener("click", () => setView(n.dataset.view)));
  $("#scan-btn").addEventListener("click", () => startScan());
  S.info = await call("info");
  const c = await call("get_config");
  S.config = c.config; S.ui = c.ui;
  applyTheme();
  await refreshState();
  await loadDeals();
  updateBadge();
  setView("deals");
  setInterval(refreshState, 30000);
}
window.addEventListener("pywebviewready", boot);
