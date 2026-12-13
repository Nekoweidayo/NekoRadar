"""app.js boot: the six calls of the first screen go out together, and one that fails leaves only
its own part empty with a notice that says so (optimization report item 4). Runs in Node."""
import json
import unittest

import jsrun

PIECES = ["callApi", "call", "callQuiet", "caller", "loadDeals", "reloadDeals", "refreshSteam", "refreshEpic", "refreshState",
          "bootParts", "bootLoad", "cantRead", "bootTrouble", "showBootTrouble", "bootRecovered",
          "retryBootParts", "refreshTick", "setView", "render", "saveConfig"]

# Just enough of the page: S, a toast that records, and a small DOM whose elements remember what
# was put in them (text(el) reads it back).
STUBS = """
const S = { f: { sort: "-discount_pct" }, deals: [], state: null, view: "deals" };
const toasts = [];
const toast = (msg) => toasts.push(msg);
const el = (tag = "div", attrs = {}, kids = []) => ({ tag, attrs, kids, hidden: true, disabled: false, tabIndex: 0, dataset: {},
  scrollTop: 0, classList: { set: new Set(), toggle() {}, add(c) { this.set.add(c); } }, on: {},
  setAttribute(k, v) { this.attrs[k] = v; }, replaceChildren(...k) { this.kids = k; }, textContent: "",
  prepend() {}, append() {}, addEventListener(k, f) { this.on[k] = f; } });
const els = {};
const $ = (sel) => (sel.startsWith(".search") ? null : (els[sel] = els[sel] || el()));
const navs = [el("a"), el("a")];
const $$ = (sel) => (sel === ".nav" ? navs : []);
const document = { body: el("body"), hidden: false, on: {}, addEventListener(k, f) { this.on[k] = f; } };
const h = (tag, attrs, ...kids) => el(tag, attrs || {}, kids.flat(Infinity));
const text = (x) => (x == null || x === false ? "" : typeof x === "object" ? (x.kids || []).map(text).join("") : String(x));
const TITLES = { deals: "特價", rules: "提醒規則" };
const VIEWS = { rules: () => h("div", {}, "rules page") };
const showProgress = () => {}, hideProgress = () => {}, statusText = () => "", editRawConfig = () => {};
let badges = 0;
const updateBadge = () => { badges++; };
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

    def test_no_part_toasts_its_own_error_while_booting(self):
        """Each of the six, one at a time, answering {"error": ...}: that part is listed (fatal
        for the program info and the settings) and no toast shows."""
        parts = {"info": "info", "get_config": "config", "steam_status": "steam", "epic_status": "epic",
                 "state": "state", "deals": "deals"}
        self.assertEqual(sorted(parts), sorted(ANSWERS))
        for name, key in parts.items():
            with self.subTest(call=name):
                r = page(LOAD, {name: "error"})
                self.assertEqual(r["failed"], [key])
                self.assertEqual(r["toasts"], [])
                self.assertEqual(r["trouble"]["fatal"], key in ("info", "config"))
                self.assertEqual(sorted(r["started"]), sorted(ANSWERS))   # the other five were still asked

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
        """Only the boot's own calls are quiet: once bootLoad is done (also when a part failed in
        it), a call that answers {"error": ...} toasts as always."""
        for failures in ({}, {"steam_status": "error", "state": "throw"}):
            with self.subTest(failures=failures):
                r = page("""
await bootLoad();
const before = ["quiet" in S, toasts.length];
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

    def test_only_one_button_to_try_again_is_on_the_screen(self):
        """While the notice (with its 重新載入) is showing, the deals page's empty state has no
        button of its own and points at that one. Without the notice it has 再讀一次特價."""
        r = page("""
const buttons = (x) => (x && typeof x === "object" ? (x.tag === "button" ? [text(x)] : (x.kids || []).flatMap(buttons)) : []);
const loaded = await bootLoad();
S.config = loaded.config.config; S.info = loaded.info;
showBootTrouble(bootTrouble(loaded.failed, null));
const withNotice = VIEWS.deals();
const seen = { notice: buttons($("#boot-notice")), page: buttons(withNotice), words: text(withNotice) };
together = false; failures = { deals: "throw" };
await refreshSteam();                                  // the notice's other part loads: only 特價清單 is left
const stillNotice = [buttons($("#boot-notice")), buttons(VIEWS.deals())];
S.bootTrouble = null;                                  // e.g. the list failed later, with no notice
const alone = VIEWS.deals();
done({ seen, stillNotice, alone: [buttons(alone), text(alone)] });
""", {"deals": "throw", "steam_status": "throw"})
        self.assertEqual(r["seen"]["notice"], ["重新載入"])
        self.assertEqual(r["seen"]["page"], [])
        self.assertIn("按上方的「重新載入」再試一次", r["seen"]["words"])
        self.assertNotIn("再讀一次特價", r["seen"]["words"])
        self.assertEqual(r["stillNotice"], [["重新載入"], []])
        self.assertEqual(r["alone"][0], ["再讀一次特價"])
        self.assertIn("按「再讀一次特價」再試一次", r["alone"][1])
        self.assertNotIn("重新載入", r["alone"][1])

    def test_a_notice_about_other_parts_leaves_the_deals_page_its_own_button(self):
        """The notice only points at its 重新載入 for the list when it lists the list. A notice
        about Steam's state says nothing of the deals, so the page keeps 再讀一次特價."""
        r = page("""
const buttons = (x) => (x && typeof x === "object" ? (x.tag === "button" ? [text(x)] : (x.kids || []).flatMap(buttons)) : []);
const loaded = await bootLoad();
S.config = loaded.config.config; S.info = loaded.info;
showBootTrouble(bootTrouble(loaded.failed, null));
together = false; failures = { deals: "throw", steam_status: "throw" };
await reloadDeals();                                   // the list fails later
const p = VIEWS.deals();
done({ keys: S.bootTrouble.keys, notice: text($("#boot-notice")), page: buttons(p), words: text(p) });
""", {"steam_status": "throw"})
        self.assertEqual(r["keys"], ["steam"])
        self.assertTrue(r["notice"].startswith("讀不到 Steam 登入狀態，"))
        self.assertEqual(r["page"], ["再讀一次特價"])
        self.assertIn("按「再讀一次特價」再試一次", r["words"])
        self.assertNotIn("上方", r["words"])

    def test_the_fatal_message_has_the_main_button_and_the_notice_a_small_one(self):
        r = page("""
const button = (x) => (x.tag === "button" ? x : (x.kids || []).filter((k) => k && typeof k === "object").map(button).find(Boolean));
showBootTrouble(bootTrouble([{ key: "deals", label: "特價清單" }], null));
const small = button($("#boot-notice")).attrs.class;
showBootTrouble(bootTrouble([{ key: "config", label: "設定" }], null));
done({ small, fatal: button($("#view")).attrs.class, label: text(button($("#view"))) });
""", together=False)
        self.assertEqual(r, {"small": "btn small", "fatal": "btn primary", "label": "重新載入"})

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

    # boot() itself, so the tests below go through what it really wires up: the 30-second timer and
    # the visibilitychange listener. Timers are recorded, not started.
    BOOTED = """
const icon = () => el("i"), applyTheme = () => {}, startScan = () => {}, checkUpdate = () => {};
const openFirstWindow = () => {}, whatsNewAction = () => ({});
let drawn = 0;
VIEWS.rules = () => h("div", {}, `rules page ${++drawn}`);
VIEWS.settings = () => h("div", {}, `settings page ${++drawn}`);
const intervals = [], realTimeout = globalThis.setTimeout;
globalThis.setInterval = (f, ms) => { intervals.push([f, ms]); return 0; };
globalThis.setTimeout = () => 0;                        // boot's own (the update check, 4 seconds later)
together = false;
answers.deals = { deals: [] };                          // an empty list: the deals page is its empty state
await boot();
globalThis.setTimeout = realTimeout;
const settle = () => new Promise((r) => realTimeout(r, 5));
const asked = () => started.splice(0).sort();
const view = () => text($("#view"));
asked();
"""

    def booted(self, script, failures):
        return page(jsrun.function("boot") + self.BOOTED + script, failures, together=False, real=SOFT)

    def test_the_30_second_refresh_tries_the_missing_parts_again(self):
        """boot() starts one 30-second timer and listens for visibilitychange; both end in
        refreshTick. While the list still cannot be read each asks again, quietly, and the page
        stays; a hidden window asks for nothing; when the list answers, the deals page is drawn
        again (no longer 特價清單暫時讀不到), the badge is updated and the notice goes."""
        r = self.booted("""
const out = { timers: intervals.map(([, ms]) => ms), listens: Object.keys(document.on), first: view(),
  notice: [$("#boot-notice").hidden] };
failures = { deals: "error", steam_status: "throw" };
document.on.visibilitychange(); await settle();        // back to the window, still failing
out.back = [asked(), view().includes("特價清單暫時讀不到"), toasts.length];
document.hidden = true;
document.on.visibilitychange(); intervals[0][0](); await settle();
out.hidden = asked();                                  // a hidden window asks for nothing
document.hidden = false;
intervals[0][0](); await settle();                     // the timer, still failing
out.timer = [asked(), view().includes("特價清單暫時讀不到"), toasts.length];
failures = {};
const before = badges;
intervals[0][0](); await settle();                     // the timer again: everything answers
out.loaded = [asked(), view(), badges - before, S.dealsFailed, S.steam];
out.notice.push($("#boot-notice").hidden, S.bootTrouble);
intervals[0][0](); await settle();
out.after = asked();                                   // nothing missing: only the check state
done({ ...out, toasts });
""", {"deals": "throw", "steam_status": "throw"})
        self.assertEqual(r["timers"], [30000])
        self.assertEqual(r["listens"], ["visibilitychange"])
        self.assertIn("特價清單暫時讀不到", r["first"])
        self.assertEqual(r["back"], [["deals", "state", "steam_status"], True, 0])
        self.assertEqual(r["hidden"], [])
        self.assertEqual(r["timer"], [["deals", "state", "steam_status"], True, 0])
        asked, view, badges, failed, steam = r["loaded"]
        self.assertEqual(asked, ["deals", "state", "steam_status"])
        self.assertNotIn("特價清單暫時讀不到", view)
        self.assertIn("還沒有特價資料", view)                         # the deals page, drawn again
        self.assertEqual((badges, failed, steam), (1, False, ANSWERS["steam_status"]))
        self.assertEqual(r["notice"], [False, True, None])
        self.assertEqual(r["after"], ["state"])
        self.assertEqual(r["toasts"], [])

    def test_a_part_that_comes_back_draws_the_rules_and_settings_pages_again(self):
        """The settings page shows the Steam and Epic state, the rules page counts deals: each is
        drawn again when a part it shows has loaded, and left alone otherwise."""
        cases = [("settings", {"steam_status": "throw"}, 1, 0),   # view, missing at start, redraws, badge updates
                 ("settings", {"epic_status": "throw"}, 1, 0),
                 ("settings", {"deals": "throw"}, 1, 1),
                 ("rules", {"deals": "throw"}, 1, 1),
                 ("rules", {"steam_status": "throw"}, 0, 0)]      # the rules page does not show Steam's state
        for name, missing, redraws, badge in cases:
            with self.subTest(view=name, missing=missing):
                r = self.booted(f"""
setView("{name}");
const shown = view();
intervals[0][0](); await settle();                     // still failing: nothing is drawn again
const still = [drawn, view() === shown];
failures = {{}};
const before = [drawn, badges];
intervals[0][0](); await settle();
done({{ shown, still, redraws: drawn - before[0], badge: badges - before[1], view: view(),
  notice: $("#boot-notice").hidden, toasts }});
""", missing)
                self.assertEqual(r["shown"], f"{name} page 1")
                self.assertEqual(r["still"], [1, True])
                self.assertEqual((r["redraws"], r["badge"]), (redraws, badge))
                self.assertEqual(r["view"], f"{name} page {1 + redraws}")
                self.assertTrue(r["notice"])                         # the part loaded: the notice is gone
                self.assertEqual(r["toasts"], [])

    def test_the_state_refresh_failing_after_the_start_says_so(self):
        """Booted with nothing wrong; then the 30-second refresh's own call (the check state)
        answers {"error": ...}: that is not a boot part being retried, so it toasts."""
        r = self.booted("""
const before = [toasts.length, S.bootTrouble ?? null];
failures = { state: "error" };
intervals[0][0](); await settle();
done({ before, asked: asked(), toasts, notice: $("#boot-notice").hidden });
""", {})
        self.assertEqual(r["before"], [0, None])
        self.assertEqual(r["asked"], ["state"])
        self.assertEqual(r["toasts"], ["設定尚未載入"])
        self.assertTrue(r["notice"])                                 # no notice comes up for it

    def test_the_deals_page_keeps_its_button_when_the_notice_about_steam_goes(self):
        """The notice lists only Steam's state; the list fails later, on the deals page. Steam's
        state then loads and the notice goes: the page, drawn again, has 再讀一次特價."""
        r = self.booted("""
const buttons = (x) => (x && typeof x === "object" ? (x.tag === "button" ? [text(x)] : (x.kids || []).flatMap(buttons)) : []);
const seen = [];
const look = () => seen.push([S.bootTrouble?.keys ?? null, $("#boot-notice").hidden, S.dealsFailed, buttons($("#view")), view()]);
failures = { deals: "throw", steam_status: "throw" };
await reloadDeals(); look();                           // the real rerenderDeals → rerender → render
failures = { deals: "throw" };
const ok = await refreshSteam(); rerender(); look();
done({ ok, view: S.view, seen });
""", {"steam_status": "throw"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["view"], "deals")
        first, second = r["seen"]
        self.assertEqual(first[:4], [["steam"], False, True, ["再讀一次特價"]])
        self.assertEqual(second[:4], [None, True, True, ["再讀一次特價"]])
        for words in (first[4], second[4]):
            self.assertIn("特價清單暫時讀不到", words)
            self.assertIn("按「再讀一次特價」再試一次", words)
            self.assertNotIn("上方", words)

    def test_another_call_failing_during_the_retry_still_toasts(self):
        """Quiet belongs to the retry's own calls, not to the page: while two retries overlap and
        are still unanswered, saving the settings fails and the state refresh fails, and both say
        so. The retries' own failures stay silent. (A page-wide flag swallowed the others, and the
        first retry to finish switched it off under the second.)"""
        r = page("""
const loaded = await bootLoad();
S.config = loaded.config.config; S.info = loaded.info;
showBootTrouble(bootTrouble(loaded.failed, null));
// from here every answer is held until release(): the calls below are all in flight together
const held = [];
const api = window.pywebview.api;
globalThis.window = { pywebview: { api: new Proxy({}, { get: (_, name) => (...args) =>
  new Promise((resolve, reject) => held.push(() => api[name](...args).then(resolve, reject))) }) } };
const release = async () => { held.splice(0).forEach((go) => go()); await new Promise((r) => setTimeout(r, 10)); };
together = false;
failures = { deals: "error", steam_status: "error", save_config: "error", state: "error", claim: "error" };
const first = retryBootParts(), second = retryBootParts();
let threw = 0;
const save = call("save_config", {}).catch(() => { threw++; });
const state = refreshState();
const inFlight = held.length;
await release();
await Promise.all([first, second, save, state]);
const during = [...toasts];
const claim = call("claim", 1).catch(() => { threw++; });   // and after the retries are over
await release(); await claim;
done({ inFlight, during, toasts, threw, notice: $("#boot-notice").hidden });
""", {"deals": "throw", "steam_status": "throw"})
        self.assertEqual(r["inFlight"], 6)                           # 2 retries x 2 parts, the save, the state
        self.assertEqual(r["during"], ["設定尚未載入", "設定尚未載入"])   # the save and the state; no retry toast
        self.assertEqual(r["toasts"], ["設定尚未載入"] * 3)
        self.assertEqual(r["threw"], 2)
        self.assertFalse(r["notice"])                                # still listed: nothing loaded

    def test_quiet_is_per_call_not_a_flag_on_the_page(self):
        src = jsrun.source()
        self.assertNotIn("S.quiet", src)
        self.assertIn("p.load(true)", jsrun.function("bootLoad", src))
        self.assertIn("p.load(true)", jsrun.function("retryBootParts", src))
        r = jsrun.run("\n".join([
            "const toasts = []; const toast = (m) => toasts.push(m);",
            "const window = { pywebview: { api: { x: async () => ({ error: 'no' }) } } };",
            *[jsrun.function(n, src) for n in ("callApi", "call", "callQuiet", "caller")],
            "const threw = [];",
            "for (const ask of [call, callQuiet, caller(true), caller(false), caller(undefined), caller({ type: 'click' })]) {",
            "  try { await ask('x'); threw.push(false); } catch (e) { threw.push(e.message); }",
            "  toasts.push('|'); }",
            "done({ toasts: toasts.join(''), threw });"]))
        self.assertEqual(r["threw"], ["no"] * 6)                     # quiet or not, the error is thrown
        self.assertEqual(r["toasts"], "no|||no|no|no|")              # only callQuiet and caller(true) are quiet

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
