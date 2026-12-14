"""Epic auto-claim (sign-in, checkout, consent, kind choice) is gone; Epic giveaways are still
found and announced with their store page link. What an earlier build left behind (settings in
config.toml, kv rows, 紀錄 lines) must load without errors and stay where it is."""
import copy
import json
import os
import re
import tempfile
import tomllib
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from helpers import ROOT, FakeHttp, fixture

from nekoradar.config import DEFAULT_SETTINGS, load
from nekoradar.engine import App
from nekoradar.gui.api import Api
from nekoradar.notifiers.discord import DiscordWebhook
from nekoradar.notifiers.toast import WindowsToast
from nekoradar.store import Store

CONFIG = """
[settings]
default_notify = ["log"]
sources_off = ["Epic 免費遊戲", "Steam 限時免費", "Steam 特價", "Steam 願望清單", "Steam 指定遊戲"]
{old}

[sources.epic]
type = "epic_promotions"

[notifiers.log]
type = "file"
path = "out.jsonl"
format = "jsonl"

[notifiers.text]
type = "file"
path = "out.txt"

[[rules]]
name = "free"
notify = ["log", "text"]
conditions = [{{ field = "free_to_keep", op = "==", value = true }}]
"""

OLD_SETTINGS = [
    'auto_claim_epic = true\nauto_claim_epic_tags = ["epic-tag:1216", "epic-cat:addons"]',
    'auto_claim_epic = "yes"\nauto_claim_epic_tags = "epic-tag:1216"',     # hand-edited, wrong types
    "auto_claim_epic = 3\nauto_claim_epic_tags = [1, {x = 2}, \"\"]",
]
# What the removed code kept in the kv table and wrote to the 紀錄 page.
OLD_KV = {"epic:consent": {"version": 1, "mode": "automatic", "ts": 1765000000},
          "epic:login": {"ok": True, "ts": 1765000000},
          "epic_claim:epic:ns:offer": {"ends_at": 1765600000, "tries": 1, "told": True}}
OLD_CLAIM = [{"key": "epic:ns:offer", "title": "Old Free Game", "url": "https://store.epicgames.com/purchase?x=1",
              "store": "epic", "result": "manual", "how": "自動"}]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        if hasattr(self, "app"):
            self.app.store.close()
        self.tmp.cleanup()

    def make(self, old="", store=None):
        (self.dir / "config.toml").write_text(CONFIG.format(old=old), encoding="utf-8")
        self.app = App(load(self.dir / "config.toml"), http=FakeHttp(), store=store or Store(":memory:"))
        return self.app


class OldSettingsTest(Base):
    def test_old_epic_claim_settings_load_and_do_nothing(self):
        for old in OLD_SETTINGS:
            with self.subTest(old=old):
                app = self.make(old)
                rep = app.scan()
                self.assertEqual(rep.errors, {})
                self.assertEqual(rep.claimed, [])
                self.assertGreater(rep.fetched["epic"], 0)
                app.store.close()

    def test_the_settings_are_no_longer_offered(self):
        self.assertFalse([k for k in DEFAULT_SETTINGS if "epic" in k])
        self.assertNotIn("auto_claim_epic", (ROOT / "config.example.toml").read_text(encoding="utf-8"))
        self.assertIn("auto_claim_steam", DEFAULT_SETTINGS)   # Steam's stays

    def test_nothing_is_left_to_sign_in_or_claim_with(self):
        app = self.make(OLD_SETTINGS[0])
        self.assertFalse(hasattr(app, "epic"))
        # What Epic methods there are keep the local 「我已經有了」 list, or belong to the optional
        # sign-in that only reads the library (epic_account.py); none claims anything.
        self.assertFalse([n for n in dir(Api) if n.startswith("epic") and not n.startswith("epic_library_")
                          and n not in ("epic_set_owned", "epic_owned_status", "epic_owned_clear", "epic_owned_remove")])
        self.assertFalse([n for n in dir(Api) if "claim" in n and "epic" in n])
        self.assertFalse((ROOT / "nekoradar" / "epic_claim").exists())
        js = (ROOT / "nekoradar" / "gui" / "web" / "app.js").read_text(encoding="utf-8")
        for gone in ("epic_login", "epic_logout", "epic_consent", "epic_status", "epic_tag_options", "auto_claim_epic"):
            self.assertNotIn(gone, js)


class OldDataTest(Base):
    def test_old_kv_rows_and_records_survive_a_scan_untouched(self):
        store = Store(self.dir / "old.db")
        for k, v in OLD_KV.items():
            store.put(k, v)
        store.log_event("warn", "claim", "自動領取《Old Free Game》（Epic）：改成手動領取。需要人機驗證", OLD_CLAIM)
        store.log_event("info", "epic", "已登入 Epic（自動領取用的專用視窗）")
        store.log_event("error", "epic", "Epic 結帳頁可能改版：找不到下訂單按鈕，改成手動領取")
        store.close()

        app = self.make(OLD_SETTINGS[0], Store(self.dir / "old.db"))   # reopened, as after an update
        self.assertEqual(app.scan().errors, {})
        for k, v in OLD_KV.items():
            self.assertEqual(app.store.get(k), v)
        old = [e for e in app.store.events(300) if "Epic" in e["message"] and e["kind"] in ("claim", "epic")]
        self.assertEqual(len(old), 3)
        self.assertEqual(next(e for e in old if e["kind"] == "claim")["data"], OLD_CLAIM)

    def test_the_records_page_draws_an_old_epic_claim_line(self):
        import jsrun
        if not jsrun.NODE:
            self.skipTest("Node.js is not installed")
        fake_dom = """
class Node { constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; }
  append(...k) { this.kids.push(...k); } setAttribute(k, v) { this.attrs[k] = v; } addEventListener() {} }
class Text extends Node { constructor(t) { super("#text"); this.text = t; } }
const document = { createElement: (t) => new Node(t), createTextNode: (t) => new Text(t) };
const call = () => Promise.resolve();
const drawn = (e) => eventItems(e).map((n) => ({ tag: n.tag, text: n.kids.map((k) => k.text).join(""), label: n.attrs["aria-label"] || "" }));
"""
        pieces = [fake_dom, jsrun.function("h"), jsrun.function("isClaimLine"), jsrun.function("eventItems")]
        line = {"kind": "claim", "level": "warn", "message": "自動領取《Old Free Game》（Epic）：改成手動領取。", "data": OLD_CLAIM}
        self.assertEqual(jsrun.call(pieces, "drawn", [[line]]),
                         [[{"tag": "button", "text": "打開商店頁面", "label": "打開《Old Free Game》的商店頁面"}]])


FEED = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
SLUG = "ghostrunner-2"
PAGE = f"https://store.epicgames.com/zh-Hant/p/{SLUG}"


def feed_with_a_free_game():
    """The fixture feed with one ordinary product (it has a store page slug) free to keep right now."""
    data = copy.deepcopy(fixture("epic_promotions.json"))
    game = next(e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e.get("productSlug") == SLUG)
    day = lambda n: (datetime.now(timezone.utc) + timedelta(days=n)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    game["promotions"] = {"upcomingPromotionalOffers": [], "promotionalOffers": [{"promotionalOffers": [
        {"startDate": day(-1), "endDate": day(6), "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}]}]}
    game["price"]["totalPrice"]["discountPrice"] = 0
    return data


class StillNotifiesTest(Base):
    def scan_lines(self, app):
        rep = app.scan()
        self.assertEqual(rep.errors, {})
        lines = [json.loads(x) for x in (self.dir / "out.jsonl").read_text(encoding="utf-8").splitlines()]
        return [d for line in lines for d in line.get("deals", [line]) if d.get("store") in ("epic", "Epic")]

    def test_an_epic_giveaway_is_announced_with_its_store_page_link(self):
        epic = self.scan_lines(self.make())
        self.assertTrue(epic)
        for d in epic:
            self.assertRegex(d["url"], r"^https://store\.epicgames\.com/")
            self.assertNotIn("purchase", d["url"])   # the store page, not a checkout page
        text = (self.dir / "out.txt").read_text(encoding="utf-8")
        self.assertIn("https://store.epicgames.com/", text)   # the default template prints {url}

    def test_a_giveaway_with_a_store_page_links_to_that_page(self):
        """An ordinary product (not a mystery slot): the link is its own /p/<slug> page."""
        app = self.make()
        app.http.routes[FEED] = feed_with_a_free_game()
        game = [d for d in self.scan_lines(app) if d["url"].endswith("/" + SLUG)]
        self.assertEqual(len(game), 1)
        self.assertEqual(game[0]["url"], PAGE)
        self.assertTrue(game[0]["free_to_keep"])
        for word in ("purchase", "checkout", "offers="):
            self.assertNotIn(word, game[0]["url"])
        self.assertIn(PAGE, (self.dir / "out.txt").read_text(encoding="utf-8"))

    def values(self):
        app = self.make()
        app.http.routes[FEED] = feed_with_a_free_game()
        app.scan()
        deal = next(d for d in app.store.active_deals() if d.url == PAGE)
        return app.values(deal)

    def test_the_windows_notification_opens_the_deal_s_page(self):
        v = self.values()
        toast = WindowsToast("t", {"type": "windows_toast"}, FakeHttp(), self.dir)
        one = toast.build("free", [v])
        self.assertEqual([t["url"] for t in one], [PAGE])
        other = {**v, "title": "Other", "url": "https://store.epicgames.com/zh-Hant/p/other"}
        many = toast.build("free", [v, other])   # more than max_each: one summary, opening the first
        self.assertEqual([t["url"] for t in many], [PAGE])

    def test_the_discord_embed_links_to_the_deal_s_page(self):
        v = self.values()
        discord = DiscordWebhook("d", {"type": "discord_webhook", "url": "https://discord.invalid/hook"}, FakeHttp(), self.dir)
        self.assertEqual(discord.embed("free", v)["url"], v["url"])
        self.assertEqual(v["url"], PAGE)


class SavingKeepsOldKeysTest(unittest.TestCase):
    def test_saving_from_the_settings_page_keeps_the_old_epic_keys(self):
        """The window saves the whole config back: the keys nothing reads any more stay in the file."""
        from nekoradar.gui.app import Controller
        tags = ["epic-tag:1216", "epic-cat:addons"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(CONFIG.format(old=f"auto_claim_epic = true\nauto_claim_epic_tags = {json.dumps(tags)}"),
                            encoding="utf-8")
            env = {"NEKORADAR_HOME": tmp, "NEKORADAR_CONFIG": str(path)}
            with mock.patch.dict(os.environ, env):
                c = Controller()
                try:
                    self.assertIsNone(c.config_error)
                    api = Api(c)
                    raw = copy.deepcopy(api.get_config()["config"])
                    raw["settings"]["quiet_hours"] = "23:30-08:00"
                    self.assertTrue(api.save_config(raw).get("ok"))
                    self.assertIsNone(c.config_error)
                    saved = tomllib.loads(path.read_text(encoding="utf-8"))["settings"]
                    self.assertEqual(saved["quiet_hours"], "23:30-08:00")   # the change was written
                    self.assertIs(saved["auto_claim_epic"], True)
                    self.assertEqual(saved["auto_claim_epic_tags"], tags)
                finally:
                    if c.store is not None:
                        c.store.close()


class DependenciesTest(unittest.TestCase):
    def test_no_browser_automation_is_needed_or_bundled(self):
        self.assertFalse((ROOT / "requirements-epic.txt").exists())
        for name in ("requirements.txt", "requirements-build.txt", "build.ps1", "tools/collect_licenses.py"):
            text = (ROOT / name).read_text(encoding="utf-8").lower()
            for gone in ("playwright", "greenlet"):
                self.assertNotIn(gone, text, name)
        for f in (ROOT / "nekoradar").rglob("*.py"):
            self.assertIsNone(re.search(r"^\s*(import|from)\s+(playwright|greenlet)\b",
                                        f.read_text(encoding="utf-8"), re.M), f.name)

    def test_the_readme_says_where_the_old_sign_in_folder_is(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(r"%LOCALAPPDATA%\NekoRadar\epic-profile", readme)
        self.assertNotIn("WithEpicAutoClaim", readme)


if __name__ == "__main__":
    unittest.main()
