"""How long the window takes to draw: the real app.js / style.css of one version in Chromium, with a
fake api serving what tools/bench_backend.py wrote (no NekoRadar is started, nothing of the owner's
is read).

usage: python tools/bench_ui.py <repo> <bench.json> [runs] [--only-all]

--only-all  give the page only the 「全部」 list, so two versions get the same data (fair memory
            numbers); switching to 「失敗或錯誤」 then draws the 「全部」 list again

Prints JSON: medians in ms, and the page's heap and DOM nodes after each view. Needs Playwright
(`pip install playwright` and `playwright install chromium`); it is a tool only, the app and the
tests do not use it.
"""
import json
import statistics
import sys
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sys.exit("tools/bench_ui.py needs Playwright: pip install playwright && playwright install chromium")

args = [a for a in sys.argv[1:] if not a.startswith("--")]
if len(args) < 2:
    sys.exit(__doc__)
repo, fake = Path(args[0]).resolve(), Path(args[1])
RUNS = int(args[2]) if len(args) > 2 else 15
raw = json.loads(fake.read_text(encoding="utf-8"))
ONLY_ALL = "--only-all" in sys.argv   # the fake holds the same data for both versions (fair heap numbers)
if ONLY_ALL:
    raw["events"] = {"all": raw["events"]["all"]}
data = json.dumps(raw, ensure_ascii=False)
INIT = """
(() => {
  const D = __DATA__;
  const api = {
    info: async () => D.info, state: async () => ({ ...D.state, scanning: false, now: Date.now() / 1000 }),
    deals: async () => D.deals, get_config: async () => ({ config: D.config.config, ui: { ...D.config.ui, theme: "dark", seen_intro: true } }),
    steam_status: async () => D.steam_status,
    events: async (limit, show) => D.events[show || "all"] || D.events.all,
    event_counts: async () => ({ counts: D.counts }),
    attention: async () => D.attention,
    whats_new: async () => ({ show: false }), update_notice: async () => null, check_update: async () => ({ newer: false }),
    ignored_list: async () => [], itad_status: async () => ({ has_key: false }), save_ui: async () => ({ ok: true }),
    open_url: async () => true, history: async () => [], update_status: async () => ({}), local_steam_account: async () => ({}),
    epic_owned_list: async () => ({ items: [] }),
  };
  window.pywebview = { api: new Proxy(api, { get: (t, k) => t[k] || (async () => ({})) }) };
})();
""".replace("__DATA__", data)

MEASURE = """async ([what, runs]) => {
  const frame = () => new Promise((r) => requestAnimationFrame(() => setTimeout(r, 0)));
  const view = document.querySelector("#view");
  const ready = {
    activity: () => view.querySelector(".log, .tl-day, .ev") && !view.textContent.includes("讀取中"),
    deals: () => view.querySelector("#deal-grid .card"),
  };
  const open = async (name) => {
    const t = performance.now();
    document.querySelector(`.nav[data-view="${name}"]`).click();
    while (!ready[name]()) await frame();
    document.body.getBoundingClientRect();   // layout done too
    return performance.now() - t;
  };
  const times = [];
  if (what === "logfilter") {   // 紀錄: pick 「失敗或錯誤」, then 「全部」 again (versions with the filter)
    for (let i = 0; i < runs; i++) {
      const sel = view.querySelector(".log-filter");
      if (!sel) return [];
      const want = i % 2 ? "all" : "error";
      const t = performance.now();
      sel.value = want; sel.dispatchEvent(new Event("change"));
      await frame(); while (view.textContent.includes("讀取中")) await frame();
      document.body.getBoundingClientRect();
      times.push(performance.now() - t);
    }
    return times;
  }
  for (let i = 0; i < runs; i++) {
    if (what === "activity" || what === "deals") {
      document.querySelector('.nav[data-view="sources"]').click(); await frame(); await frame();
      times.push(await open(what));
    } else if (what === "filter" || what === "sort") {
      // the deals list drawn again: a store picked / the order changed (what the page's controls do)
      const t = performance.now();
      if (what === "filter") { S.f.store = i % 2 ? "all" : "steam"; } else { S.f.sort = i % 2 ? "-discount_pct" : "price_final"; S.deals = sortDeals(S.deals, S.f.sort); }
      fillGrid();
      document.body.getBoundingClientRect();
      times.push(performance.now() - t);
      await frame();
    }
  }
  return times;
}"""


def median(xs):
    return round(statistics.median(xs), 2)


with sync_playwright() as p:
    browser = p.chromium.launch(args=["--enable-precise-memory-info"])
    page = browser.new_page(viewport={"width": 1320, "height": 860})
    page.add_init_script(INIT)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto((repo / "nekoradar" / "gui" / "web" / "index.html").as_uri())
    page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    page.wait_for_selector("#view > div")
    cdp = page.context.new_cdp_session(page)
    cdp.send("Performance.enable")

    def memory():
        cdp.send("HeapProfiler.collectGarbage")
        m = {x["name"]: x["value"] for x in cdp.send("Performance.getMetrics")["metrics"]}
        return {"heap_mb": round(m["JSHeapUsedSize"] / 2**20, 2), "dom_nodes": int(m["Nodes"])}

    out = {}
    page.click('.nav[data-view="sources"]'); page.wait_for_timeout(300)
    base = memory()
    out["baseline_memory"] = base
    out["open_activity_ms"] = median(page.evaluate(MEASURE, ["activity", RUNS]))
    out["activity_memory"] = memory()
    out["open_deals_ms"] = median(page.evaluate(MEASURE, ["deals", RUNS]))
    out["deals_memory"] = memory()
    for k in ("activity_memory", "deals_memory"):
        out[k]["heap_over_baseline_mb"] = round(out[k]["heap_mb"] - base["heap_mb"], 2)
    out["deals_filter_ms"] = median(page.evaluate(MEASURE, ["filter", RUNS * 2]))
    out["deals_sort_ms"] = median(page.evaluate(MEASURE, ["sort", RUNS * 2]))
    page.click('.nav[data-view="activity"]'); page.wait_for_timeout(400)
    lf = page.evaluate(MEASURE, ["logfilter", RUNS * 2])
    out["log_filter_ms"] = median(lf) if lf else None
    out["errors"] = errors
    print(json.dumps(out, ensure_ascii=False))
    browser.close()
