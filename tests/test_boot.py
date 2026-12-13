"""app.js boot: the six calls of the first screen go out together, and one that fails leaves only
its own part empty with a notice that says so (optimization report item 4). Runs in Node."""
import json
import unittest

import jsrun

PIECES = ["call", "loadDeals", "reloadDeals", "refreshSteam", "refreshEpic", "refreshState",
          "bootParts", "bootLoad", "cantRead", "bootTrouble", "showBootTrouble", "bootRecovered",
          "retryBootParts", "refreshTick", "setView", "render", "saveConfig"]

# Just enough of the page: S, a toast that records, and a small DOM whose elements remember what
# was put in them (text(el) reads it back).
STUBS = """
const S = { f: { sort: "-discount_pct" }, deals: [], state: null, view: "deals" };
const toasts = [];
const toast = (msg) => toasts.push(msg);
const el = (tag = "div", attrs = {}, kids = []) => ({ tag, attrs, kids, hidden: true, disabled: false, tabIndex: 0, dataset: {},
  scrollTop: 0, classList: { set: new Set(), toggle() {}, add(c) { this.set.add(c); } },
  setAttribute(k, v) { this.attrs[k] = v; }, replaceChildren(...k) { this.kids = k; }, textContent: "" });
const els = {};
const $ = (sel) => (sel.startsWith(".search") ? null : (els[sel] = els[sel] || el()));
const navs = [el("a"), el("a")];
const $$ = (sel) => (sel === ".nav" ? navs : []);
const document = { body: el("body"), hidden: false };
const h = (tag, attrs, ...kids) => el(tag, attrs || {}, kids.flat(Infinity));
const text = (x) => (x == null || x === false ? "" : typeof x === "object" ? (x.kids || []).map(text).join("") : String(x));
const TITLES = { deals: "特價", rules: "提醒規則" };
const VIEWS = { rules: () => h("div", {}, "rules page") };
const showProgress = () => {}, hideProgress = () => {}, statusText = () => "", editRawConfig = () => {};
const updateBadge = () => {};
const location = { reload() {} };
"""
# Stubbed unless a test asks for the real one from app.js (page(real=...)).
SOFT = ["setBusy", "rerenderDeals", "rerender"]

ANSWERS = {
    "info": {"version": "9.9.9"},
    "get_config": {"config": {"rules": []}, "ui": {"theme": "dark"}},
    "steam_status": {"logged_in": False},
    "epic_status": {"automatic": False},
    "state": {"scanning": False, "sources": [], "config_error": None},
    "deals": {"deals": [{"key": "steam:1", "title": "A"}]},
}


def page(script, failures=None, together=True, real=()):
    """Run script (may await; ends with done(...)) with the app.js pieces and a fake pywebview api.
    failures: {name: "throw" | "error"}; "throw" is a Python exception (the promise rejects),
    "error" is the {"error": ...} answer of @safe. together: hold every answer until six calls
    have started, so a boot that waits for one before the next hangs. real: names in SOFT to take
    from app.js instead of an empty stub."""
    src = jsrun.source()
    soft = [jsrun.function(n, src) if n in real else f"const {n} = () => {{}};" for n in SOFT]
    return jsrun.run("\n".join([
        STUBS, *soft, *[jsrun.function(n, src) for n in PIECES], jsrun.block("VIEWS.deals = () => {", src),
        f"const answers = {json.dumps(ANSWERS, ensure_ascii=False)};",
        f"let failures = {json.dumps(failures or {})};",
        f"let together = {json.dumps(together)};",
        "const started = [], pending = [];",
        "globalThis.window = { pywebview: { api: new Proxy({}, { get: (_, name) => (...args) => {",
        "  started.push(name);",
        "  const answer = () => {",
        "    if (failures[name] === 'throw') throw new Error('database is locked');",
        "    if (failures[name] === 'error') return { error: '設定尚未載入' };",
        "    return JSON.parse(JSON.stringify(answers[name] ?? { ok: true }));",
        "  };",
        "  if (!together) return Promise.resolve().then(answer);",
        "  return new Promise((resolve, reject) => { pending.push(() => { try { resolve(answer()); } catch (e) { reject(e); } });",
        "    if (started.length === 6) pending.forEach((go) => go()); });",
        "} }) } };",
        "const timer = setTimeout(() => { done({ hung: started }); process.exit(0); }, 3000);",
        script,
        "clearTimeout(timer);",
    ]))


LOAD = """
const r = await bootLoad();
done({ started, info: r.info, config: r.config, failed: r.failed.map((f) => f.key), deals: S.deals,
  steam: S.steam, state: S.state, toasts, trouble: bootTrouble(r.failed, S.state?.config_error) });
"""


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class BootLoadTest(unittest.TestCase):
    def test_all_six_calls_go_out_together(self):
        r = page(LOAD)
        self.assertNotIn("hung", r, "boot waited for one call before starting the next")
        self.assertEqual(sorted(r["started"]), sorted(ANSWERS))
        self.assertEqual(r["failed"], [])
        self.assertIsNone(r["trouble"])
        self.assertEqual(r["info"], ANSWERS["info"])
        self.assertEqual(r["config"], ANSWERS["get_config"])
        self.assertEqual(r["deals"], ANSWERS["deals"]["deals"])

    def test_a_failed_part_is_named_and_the_rest_loads(self):
        r = page(LOAD, {"deals": "throw"})
        self.assertEqual(r["failed"], ["deals"])
        self.assertEqual(r["deals"], [])
        self.assertEqual(r["steam"], ANSWERS["steam_status"])        # the other parts are there
        self.assertEqual(r["state"], ANSWERS["state"])
        self.assertFalse(r["trouble"]["fatal"])
        self.assertEqual(r["trouble"]["text"], "讀不到特價清單，這部分先空著，其他功能照常可以用。按「重新載入」可以再試一次。")

    def test_no_error_toast_per_part_while_booting(self):
        r = page(LOAD, {"steam_status": "error", "epic_status": "throw", "state": "throw"})
        self.assertEqual(r["failed"], ["steam", "epic", "state"])
        self.assertEqual(r["toasts"], [])                             # the notice says it once
        self.assertIsNone(r["steam"])
        self.assertTrue(r["trouble"]["text"].startswith("讀不到 Steam 登入狀態、Epic 狀態、檢查狀態，"))
        self.assertEqual(r["deals"], ANSWERS["deals"]["deals"])

    def test_without_settings_or_info_the_page_says_what_to_do(self):
        for name, key in (("get_config", "config"), ("info", "info")):
            with self.subTest(name=name):
                r = page(LOAD, {name: "throw"})
                self.assertEqual(r["failed"], [key])
                self.assertTrue(r["trouble"]["fatal"])
                self.assertIn("重新載入", r["trouble"]["text"])
                self.assertIn("NekoRadar 貓咪圖示按右鍵，選「結束」，再重新開啟", r["trouble"]["text"])
                self.assertNotIn("畫面沒辦法顯示", r["trouble"]["text"])   # the heading already says it

    def test_after_booting_errors_show_as_toasts_again(self):
        """S.quiet is only for the boot: once bootLoad is done (also when a part failed in it), a
        call that answers {"error": ...} toasts as always."""
        for failures in ({}, {"steam_status": "error", "state": "throw"}):
            with self.subTest(failures=failures):
                r = page("""
await bootLoad();
const before = [S.quiet, toasts.length];
failures = { deals: "error" }; together = false;
let threw = false;
try { await call("deals", {}); } catch { threw = true; }
done({ before, threw, toasts });
""", failures)
                self.assertEqual(r["before"], [False, 0])
                self.assertTrue(r["threw"])
                self.assertEqual(r["toasts"], ["設定尚未載入"])

    def test_info_and_config_are_found_by_key_not_by_position(self):
        r = page("""
const parts = bootParts;
bootParts = () => parts().reverse();                   // the same parts, in another order
const r = await bootLoad();
done({ info: r.info, config: r.config, failed: r.failed.map((f) => f.key) });
""", {"deals": "throw"})
        self.assertEqual(r["info"], ANSWERS["info"])
        self.assertEqual(r["config"], ANSWERS["get_config"])
        self.assertEqual(r["failed"], ["deals"])

    def test_fatal_is_decided_by_key_not_words(self):
        r = jsrun.call([jsrun.function("cantRead"), jsrun.function("bootTrouble")], "bootTrouble",
                       [[[{"key": "config", "label": "某個東西"}], None],
                        [[{"key": "deals", "label": "設定"}], None]])
        self.assertTrue(r[0]["fatal"])
        self.assertFalse(r[1]["fatal"])

    def test_a_broken_config_is_left_to_the_red_banner(self):
        """With a config error the store calls fail too; the banner already says why."""
        steam, deals, config = ({"key": "steam", "label": "Steam 登入狀態"}, {"key": "deals", "label": "特價清單"},
                                {"key": "config", "label": "設定"})
        r = jsrun.call([jsrun.function("cantRead"), jsrun.function("bootTrouble")], "bootTrouble",
                       [[[steam, deals], "TOML 語法錯誤"], [[config], "TOML 語法錯誤"], [[], None]])
        self.assertIsNone(r[0])
        self.assertTrue(r[1]["fatal"])                               # still says it when nothing can draw
        self.assertIsNone(r[2])


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class BootScreenTest(unittest.TestCase):
    def test_fatal_shows_only_the_message_and_nothing_works(self):
        r = page("""
const loaded = await bootLoad();
S.info = loaded.info;
showBootTrouble(bootTrouble([{ key: "deals", label: "特價清單" }], null));   // a notice was up before
const shown = $("#boot-notice").hidden === false;
const t = bootTrouble(loaded.failed, null);
showBootTrouble(t);
setView("rules");                                      // a click on the side bar
done({ view: text($("#view")), title: $("#view-title").textContent, scan: $("#scan-btn").disabled,
  navs: navs.map((n) => [n.attrs["aria-disabled"], n.tabIndex]), shown, notice: $("#boot-notice").hidden,
  body: [...document.body.classList.set], toasts });
""", {"get_config": "throw"})
        self.assertIn("NekoRadar 現在沒辦法顯示", r["view"])
        self.assertIn("讀不到設定", r["view"])
        self.assertNotIn("rules page", r["view"])                    # setView drew nothing
        self.assertEqual(r["title"], "")
        self.assertTrue(r["scan"])
        self.assertEqual(r["navs"], [["true", -1], ["true", -1]])
        self.assertTrue(r["shown"])                                  # the notice was showing...
        self.assertTrue(r["notice"])                                 # ...and the fatal message hid it
        self.assertEqual(r["body"], ["boot-failed"])

    def test_a_scan_ending_does_not_draw_over_the_fatal_message(self):
        """A check running in the background ends (scan_done): setBusy(false), refreshState and
        reloadDeals run. The message stays on the page and 立即檢查 stays off."""
        for name in ("get_config", "info"):
            with self.subTest(failed=name):
                r = page("""
answers.deals = { deals: [] };                         // an empty list: the deals page is its empty state
const loaded = await bootLoad();
S.info = loaded.info;
if (loaded.config) { S.config = loaded.config.config; S.ui = loaded.config.ui; }
showBootTrouble(bootTrouble(loaded.failed, null));
together = false;
setBusy(false);                                        // what scan_done does
await refreshState(); await reloadDeals();
rerender(); render();
done({ view: text($("#view")), scan: $("#scan-btn").disabled, label: $(".label").textContent });
""", {name: "throw"}, real=SOFT)
                self.assertIn("NekoRadar 現在沒辦法顯示", r["view"])
                self.assertNotIn("還沒有特價資料", r["view"])
                self.assertTrue(r["scan"])
                self.assertEqual(r["label"], "立即檢查")

    def test_set_busy_turns_the_button_back_on_unless_fatal(self):
        r = page("""
const seen = [];
for (const trouble of [null, { fatal: false, keys: ["deals"] }, { fatal: true, keys: ["config"] }]) {
  S.bootTrouble = trouble;
  setBusy(true); const busy = $("#scan-btn").disabled;
  setBusy(false); seen.push([busy, $("#scan-btn").disabled]);
}
done({ seen });
""", together=False, real=["setBusy"])
        self.assertEqual(r["seen"], [[True, False], [True, False], [True, True]])

    def test_the_page_is_drawn_when_nothing_is_wrong(self):
        """The guard in render() only holds back a page that cannot be drawn."""
        r = page("""
const loaded = await bootLoad();
S.info = loaded.info; S.config = loaded.config.config;
setView("rules");
done({ view: text($("#view")), title: $("#view-title").textContent });
""")
        self.assertEqual((r["view"], r["title"]), ("rules page", "提醒規則"))

    def test_saving_settings_that_were_never_read_is_refused(self):
        r = page("""
const results = [];
for (const [config, raw] of [[undefined, { rules: [] }], [{ rules: [] }, {}], [{ rules: [] }, null]]) {
  S.config = config;
  try { await saveConfig(raw); results.push("saved"); } catch { results.push("refused"); }
}
done({ results, calls: started.filter((n) => n === "save_config").length, toasts });
""", together=False)
        self.assertEqual(r["results"], ["refused", "refused", "refused"])
        self.assertEqual(r["calls"], 0)                              # config.toml was never asked to change
        self.assertIn("設定還沒讀進來，這次沒有儲存", r["toasts"][0])

    def test_the_deals_page_says_the_list_could_not_be_read(self):
        r = page("""
const loaded = await bootLoad();
S.config = loaded.config.config; S.info = loaded.info;
done({ failed: S.dealsFailed, page: text(VIEWS.deals()) });
""", {"deals": "throw"})
        self.assertTrue(r["failed"])
        self.assertIn("特價清單暫時讀不到", r["page"])
        self.assertIn("按「再讀一次特價」再試一次", r["page"])
        self.assertNotIn("重新載入", r["page"])                       # that is the notice's own button
        self.assertIn("在右下角系統匣的 NekoRadar 貓咪圖示按右鍵，選「結束」", r["page"])
        self.assertNotIn("還沒有特價資料", r["page"])
        self.assertNotIn("立即檢查", r["page"])

    def test_the_notice_shrinks_as_parts_load_later_and_then_goes(self):
        r = page("""
const loaded = await bootLoad();
S.config = loaded.config.config; S.info = loaded.info;
showBootTrouble(bootTrouble(loaded.failed, null));
const seen = [[text($("#boot-notice")), $("#boot-notice").hidden]];
failures = {}; together = false;
await reloadDeals();                                   // the deals page's 重新載入
seen.push([text($("#boot-notice")), $("#boot-notice").hidden, S.dealsFailed]);
await refreshSteam();                                  // e.g. the next refresh
seen.push([$("#boot-notice").hidden]);
done({ seen });
""", {"deals": "throw", "steam_status": "throw"})
        first, second, third = r["seen"]
        self.assertTrue(first[0].startswith("讀不到 Steam 登入狀態、特價清單，"))
        self.assertFalse(first[1])
        self.assertTrue(second[0].startswith("讀不到 Steam 登入狀態，"))
        self.assertEqual(second[1:], [False, False])
        self.assertEqual(third, [True])

    def test_epic_and_the_check_state_come_off_the_notice_too(self):
        r = page("""
const loaded = await bootLoad();
S.config = loaded.config.config; S.info = loaded.info;
showBootTrouble(bootTrouble(loaded.failed, null));
const seen = [[text($("#boot-notice")), $("#boot-notice").hidden]];
failures = {}; together = false;
await refreshEpic();
seen.push([text($("#boot-notice")), $("#boot-notice").hidden, S.bootTrouble.keys]);
await refreshState();
seen.push([$("#boot-notice").hidden, S.bootTrouble]);
done({ seen });
""", {"epic_status": "throw", "state": "error"})
        first, second, third = r["seen"]
        self.assertTrue(first[0].startswith("讀不到 Epic 狀態、檢查狀態，"))
        self.assertFalse(first[1])
        self.assertTrue(second[0].startswith("讀不到檢查狀態，"))
        self.assertEqual(second[1:], [False, ["state"]])
        self.assertEqual(third, [True, None])

    def test_the_30_second_refresh_tries_the_missing_parts_again(self):
        """Still failing: asked again, quietly, and the notice stays. Then they answer: the parts
        load, the notice goes, and errors toast again afterwards."""
        r = page("""
const loaded = await bootLoad();
S.config = loaded.config.config; S.info = loaded.info;
showBootTrouble(bootTrouble(loaded.failed, null));
together = false;
const asked = () => started.splice(0).sort();
asked();
failures = { deals: "error", steam_status: "throw" };
await retryBootParts();
const still = [asked(), $("#boot-notice").hidden, toasts.length, S.quiet];
failures = {};
await retryBootParts();
const back = [asked(), $("#boot-notice").hidden, S.deals.length, S.steam, S.dealsFailed, S.bootTrouble];
await retryBootParts();                                // nothing is missing any more
const idle = asked();
document.hidden = true; refreshTick();                 // a hidden window asks for nothing
const hidden = asked();
document.hidden = false; refreshTick(); await new Promise((r) => setTimeout(r, 20));
done({ still, back, idle, hidden, tick: asked(), toasts });
""", {"deals": "throw", "steam_status": "throw"})
        self.assertEqual(r["still"], [["deals", "steam_status"], False, 0, False])
        self.assertEqual(r["back"], [["deals", "steam_status"], True, 1, ANSWERS["steam_status"], False, None])
        self.assertEqual(r["idle"], [])
        self.assertEqual(r["hidden"], [])
        self.assertEqual(r["tick"], ["state"])
        self.assertEqual(r["toasts"], [])

    def test_a_fatal_start_is_not_retried_in_the_background(self):
        r = page("""
const loaded = await bootLoad();
showBootTrouble(bootTrouble(loaded.failed, null));
together = false; started.length = 0;
await retryBootParts();
done({ started });
""", {"get_config": "throw", "deals": "throw"})
        self.assertEqual(r["started"], [])


class BootUsesBootLoadTest(unittest.TestCase):
    def test_boot_shows_the_notice_and_stops_only_when_fatal(self):
        boot = jsrun.function("boot")
        self.assertIn("await bootLoad()", boot)
        for sequential in ('await call("info")', "await refreshSteam()", "await loadDeals()"):
            self.assertNotIn(sequential, boot)
        self.assertLess(boot.index("showBootTrouble(trouble)"), boot.index("if (trouble?.fatal) return"))
        self.assertLess(boot.index("if (trouble?.fatal) return"), boot.index('setView("deals")'))
        self.assertIn("setInterval(refreshTick, 30000)", boot)      # the refresh that retries missing parts
        self.assertIn('id="boot-notice"', (jsrun.APP_JS.parent / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
