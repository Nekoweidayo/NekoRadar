"""app.js boot: the six calls of the first screen go out together, and one that fails leaves only
its own part empty with a notice that says so (optimization report item 4). Runs in Node."""
import json
import unittest

import jsrun

PIECES = ["call", "loadDeals", "refreshSteam", "refreshEpic", "refreshState", "bootLoad", "bootTrouble"]

# Just enough of the page for those functions: S, a toast that records, a DOM that does nothing.
STUBS = """
const S = { f: { sort: "-discount_pct" }, deals: [], state: null };
const toasts = [];
const toast = (msg) => toasts.push(msg);
const el = () => ({ hidden: true, replaceChildren() {}, classList: { toggle() {} } });
const $ = () => el();
const h = () => el();
const setBusy = () => {}, showProgress = () => {}, statusText = () => "", editRawConfig = () => {};
"""

ANSWERS = {
    "info": {"version": "9.9.9"},
    "get_config": {"config": {"rules": []}, "ui": {"theme": "dark"}},
    "steam_status": {"logged_in": False},
    "epic_status": {"automatic": False},
    "state": {"scanning": False, "sources": [], "config_error": None},
    "deals": {"deals": [{"key": "steam:1", "title": "A"}]},
}


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class BootLoadTest(unittest.TestCase):
    def load(self, failures=None):
        """bootLoad() against a fake pywebview api. failures: {name: "throw" | "error"}; "throw" is a
        Python exception (the promise rejects), "error" is the {"error": ...} answer of @safe."""
        src = jsrun.source()
        code = "\n".join([
            STUBS, *[jsrun.function(n, src) for n in PIECES],
            f"const answers = {json.dumps(ANSWERS, ensure_ascii=False)};",
            f"const failures = {json.dumps(failures or {})};",
            "const started = [], pending = [];",
            # Each call stays open until every call has started: a sequential boot would hang here.
            "globalThis.window = { pywebview: { api: new Proxy({}, { get: (_, name) => () => {",
            "  started.push(name);",
            "  return new Promise((resolve, reject) => { pending.push(() => {",
            "    if (failures[name] === 'throw') reject(new Error('database is locked'));",
            "    else if (failures[name] === 'error') resolve({ error: '設定尚未載入' });",
            "    else resolve(JSON.parse(JSON.stringify(answers[name])));",
            "  }); if (started.length === 6) pending.forEach((go) => go()); });",
            "} }) } };",
            "const timer = setTimeout(() => { done({ hung: started }); process.exit(0); }, 3000);",
            "const r = await bootLoad();",
            "clearTimeout(timer);",
            "done({ started, info: r.info, config: r.config, failed: r.failed, deals: S.deals, steam: S.steam,",
            "  epic: S.epic, state: S.state, toasts, trouble: bootTrouble(r.failed, S.state?.config_error) });",
        ])
        return jsrun.run(code)

    def test_all_six_calls_go_out_together(self):
        r = self.load()
        self.assertNotIn("hung", r, "boot waited for one call before starting the next")
        self.assertEqual(sorted(r["started"]), sorted(ANSWERS))
        self.assertEqual(r["failed"], [])
        self.assertIsNone(r["trouble"])
        self.assertEqual(r["info"], ANSWERS["info"])
        self.assertEqual(r["config"], ANSWERS["get_config"])
        self.assertEqual(r["deals"], ANSWERS["deals"]["deals"])

    def test_a_failed_part_is_named_and_the_rest_loads(self):
        r = self.load({"deals": "throw"})
        self.assertEqual(r["failed"], ["特價清單"])
        self.assertEqual(r["deals"], [])
        self.assertEqual(r["steam"], ANSWERS["steam_status"])        # the other parts are there
        self.assertEqual(r["state"], ANSWERS["state"])
        self.assertFalse(r["trouble"]["fatal"])
        self.assertIn("讀不到特價清單", r["trouble"]["text"])
        self.assertIn("其他功能照常可以用", r["trouble"]["text"])

    def test_error_answers_count_as_failed_too(self):
        r = self.load({"steam_status": "error", "epic_status": "throw", "state": "throw"})
        self.assertEqual(r["failed"], ["Steam 登入狀態", "Epic 狀態", "檢查狀態"])
        self.assertIsNone(r["steam"])
        self.assertIn("讀不到Steam 登入狀態、Epic 狀態、檢查狀態", r["trouble"]["text"])
        self.assertEqual(r["deals"], ANSWERS["deals"]["deals"])

    def test_without_settings_or_info_the_page_says_what_to_do(self):
        for name, what in (("get_config", "設定"), ("info", "程式資訊")):
            with self.subTest(name=name):
                r = self.load({name: "throw"})
                self.assertEqual(r["failed"], [what])
                self.assertTrue(r["trouble"]["fatal"])
                self.assertIn("重新載入", r["trouble"]["text"])
                self.assertIn("重新開啟", r["trouble"]["text"])

    def test_a_broken_config_is_left_to_the_red_banner(self):
        """With a config error the store calls fail too; the banner already says why."""
        answers_state = {**ANSWERS["state"], "config_error": "TOML 語法錯誤"}
        src = jsrun.source()
        r = jsrun.call([jsrun.function("bootTrouble", src)], "bootTrouble",
                       [[["Steam 登入狀態", "特價清單"], answers_state["config_error"]],
                        [["設定"], answers_state["config_error"]], [[], None]])
        self.assertIsNone(r[0])
        self.assertTrue(r[1]["fatal"])                               # still says it when nothing can draw
        self.assertIsNone(r[2])


class BootUsesBootLoadTest(unittest.TestCase):
    def test_boot_shows_the_notice_and_stops_only_when_fatal(self):
        boot = jsrun.function("boot")
        self.assertIn("await bootLoad()", boot)
        for sequential in ('await call("info")', "await refreshSteam()", "await loadDeals()"):
            self.assertNotIn(sequential, boot)
        self.assertLess(boot.index("showBootTrouble(trouble)"), boot.index("if (trouble?.fatal) return"))
        self.assertLess(boot.index("if (trouble?.fatal) return"), boot.index('setView("deals")'))
        self.assertIn('id="boot-notice"', (jsrun.APP_JS.parent / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
