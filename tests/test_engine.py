import json
import tempfile
import time
import tomllib
import unittest
from datetime import datetime
from pathlib import Path

from helpers import ROOT, FakeHttp

from nekoradar import tomlw
from nekoradar.config import ConfigError, load
from nekoradar.engine import App
from nekoradar.models import Deal
from nekoradar.store import Store

CONFIG = """
[settings]
default_notify = ["log"]
sources_off = ["Epic 免費遊戲", "Steam 限時免費", "Steam 特價", "Steam 願望清單", "Steam 指定遊戲"]
quiet_hours = ""

[sources.epic]
type = "epic_promotions"

[sources.steam]
type = "steam_search"
pages = 1

[notifiers.log]
type = "file"
path = "out.jsonl"
format = "jsonl"

[[rules]]
name = "free"
priority = 10
stop = true
conditions = [{ field = "free_to_keep", op = "==", value = true }]

[[rules]]
name = "big"
conditions = [{ field = "discount_pct", op = ">=", value = 50 }]
"""


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "config.toml").write_text(CONFIG, encoding="utf-8")

    def tearDown(self):
        self.app.store.close() if hasattr(self, "app") else None
        self.tmp.cleanup()

    def make(self, text=None):
        if text:
            (self.dir / "config.toml").write_text(text, encoding="utf-8")
        self.app = App(load(self.dir / "config.toml"), http=FakeHttp(), store=Store(":memory:"))
        return self.app

    def sent(self):
        p = self.dir / "out.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def test_scan_notifies_once(self):
        app = self.make()
        rep = app.scan()
        self.assertEqual(set(rep.fetched), {"epic", "steam"})
        first = self.sent()
        self.assertTrue(any(x["rule"] == "free" for x in first))
        # stop=true: free deals are not repeated under "big"
        free_keys = {x["key"] for x in first if x["rule"] == "free"}
        self.assertFalse(free_keys & {x["key"] for x in first if x["rule"] == "big"})
        app.scan()
        self.assertEqual(len(self.sent()), len(first))

    def test_dry_run_sends_nothing(self):
        rep = self.make().scan(dry_run=True)
        self.assertTrue(rep.matched)
        self.assertEqual(self.sent(), [])

    def test_only_due(self):
        app = self.make()
        app.scan()
        rep = app.scan(only_due=True)
        self.assertEqual(sorted(rep.skipped), ["epic", "steam"])

    def test_source_error_is_isolated(self):
        app = self.make()
        app.http.routes["https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"] = RuntimeError("down")
        rep = app.scan()
        self.assertIn("epic", rep.errors)
        self.assertIn("steam", rep.fetched)
        self.assertTrue(any(e["level"] == "error" for e in app.store.events()))

    def test_quiet_hours_hold_then_send(self):
        now = datetime.now()
        start = f"{now.hour:02d}:00"
        end = f"{(now.hour + 1) % 24:02d}:00"
        app = self.make(CONFIG.replace('quiet_hours = ""', f'quiet_hours = "{start}-{end}"'))
        rep = app.scan()
        self.assertTrue(rep.held)
        self.assertEqual(self.sent(), [])
        rep = app.scan(now=time.time() + 2 * 3600)
        self.assertFalse(rep.held)
        self.assertTrue(self.sent())

    def test_ignore(self):
        app = self.make(CONFIG.replace('quiet_hours = ""', 'ignore_title_regex = "(?i)mystery"'))
        rep = app.scan(dry_run=True)
        titles = [v["title"] for items in rep.matched.values() for v in items]
        self.assertFalse(any("Mystery" in t for t in titles))

    def test_config_with_bom_loads(self):
        (self.dir / "bom.toml").write_text(CONFIG, encoding="utf-8-sig")  # Notepad / PowerShell 5 style
        self.assertEqual(len(load(self.dir / "bom.toml").rules), 2)

    def test_config_errors_are_collected(self):
        (self.dir / "bad.toml").write_text(
            '[sources.x]\ntype = "nope"\n[[rules]]\nname = "a"\nnotify = ["ghost"]\nexpr = "1 +"\n', encoding="utf-8")
        with self.assertRaises(ConfigError) as cm:
            load(self.dir / "bad.toml")
        self.assertGreaterEqual(len(cm.exception.problems), 2)


class FakeAccount:
    logged_in = True

    def __init__(self):
        self.claimed = []

    def owned(self, refresh=False):
        return {"apps": {1}, "packages": set()}

    def claim(self, packageid, appid=None):
        self.claimed.append(packageid)
        return True

    def cached_owned_apps(self):
        return {1}


class AutoClaimTest(EngineTest):
    def test_claims_unowned_free_steam_games_once(self):
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        app.steam = FakeAccount()
        new = Deal(store="steam", id="2", title="Free A", price_final=0, price_original=100, discount_pct=100,
                   free_to_keep=True, extra={"steam_appid": 2, "steam_packageid": 5})
        have = Deal(store="steam", id="1", title="Owned", price_final=0, price_original=100, discount_pct=100,
                    free_to_keep=True, extra={"steam_appid": 1, "steam_packageid": 6})
        app.claimable = lambda: [new, have]
        from nekoradar.engine import ScanReport
        rep = ScanReport()
        self.assertEqual(app.auto_claim(rep, held=False), {"steam:2"})
        self.assertEqual(app.steam.claimed, [5])
        self.assertEqual(rep.claimed, ["Free A"])
        self.assertEqual([x["rule"] for x in self.sent()], ["自動領取"])
        self.assertEqual(app.auto_claim(ScanReport(), held=False), set())  # not again
        self.assertEqual(app.values(have)["owned"], True)
        self.assertEqual(app.values(new)["owned"], False)

    def test_dlc_needs_the_base_game(self):
        app = self.make()
        app.steam = FakeAccount()
        app.http = type("H", (), {"get_json": lambda self, url, params=None:
                                  {"response": {"store_items": [{"name": "Base Game"}]}}})()
        dlc = Deal(store="steam", id="3", title="Pack", price_final=0, price_original=100, discount_pct=100,
                   free_to_keep=True, extra={"steam_appid": 3, "steam_packageid": 7, "steam_parent_appid": 99})
        from nekoradar.steam_account import SteamError
        with self.assertRaises(SteamError) as cm:
            app.claim_one(dlc)
        self.assertIn("《Base Game》的 DLC", str(cm.exception))
        self.assertEqual(app.steam.claimed, [])                      # never asked Steam
        dlc.extra["steam_parent_appid"] = 1                          # base game owned
        self.assertTrue(app.claim_one(dlc))

    def test_old_dlc_without_parent_info_is_looked_up(self):
        app = self.make()
        app.steam = FakeAccount()
        app.http = type("H", (), {"get_json": lambda self, url, params=None: {"response": {"store_items": [
            {"name": "Base Game", "related_items": {"parent_appid": 99}}]}}})()
        dlc = Deal(store="steam", id="3", title="Pack", kind="dlc", price_final=0, price_original=100,
                   discount_pct=100, free_to_keep=True, extra={"steam_appid": 3, "steam_packageid": 7})
        from nekoradar.steam_account import SteamError
        with self.assertRaises(SteamError):
            app.claim_one(dlc)
        self.assertEqual(app.steam.claimed, [])

    def test_off_by_default(self):
        app = self.make()
        app.steam = FakeAccount()
        app.claimable = lambda: 1 / 0
        from nekoradar.engine import ScanReport
        self.assertEqual(app.auto_claim(ScanReport(), held=False), set())


class StoreTest(unittest.TestCase):
    def test_renotify_modes(self):
        s = Store(":memory:")
        d = Deal(store="steam", id="1", title="x", price_final=100, discount_pct=50, ends_at=1000)
        self.assertTrue(s.should_notify("r", "better", 0, d, now=10))
        s.mark_notified("r", d, now=10)
        self.assertFalse(s.should_notify("r", "better", 0, d, now=20))
        cheaper = Deal(store="steam", id="1", title="x", price_final=80, discount_pct=60, ends_at=1000)
        self.assertTrue(s.should_notify("r", "better", 0, cheaper, now=20))
        new_window = Deal(store="steam", id="1", title="x", price_final=100, discount_pct=50, ends_at=5000)
        self.assertTrue(s.should_notify("r", "better", 0, new_window, now=2000))
        self.assertFalse(s.should_notify("r", "never", 0, cheaper, now=20))
        self.assertFalse(s.should_notify("r", "always", 1, d, now=20))
        self.assertTrue(s.should_notify("r", "always", 1, d, now=10 + 3600))

    def test_upcoming_then_active(self):
        s = Store(":memory:")
        up = Deal(store="epic", id="a", title="x", price_final=0, upcoming=True)
        s.mark_notified("r", up, now=1)
        self.assertTrue(s.should_notify("r", "better", 0, Deal(store="epic", id="a", title="x", price_final=0), now=2))

    def test_price_history_only_on_change(self):
        s = Store(":memory:")
        d = Deal(store="steam", id="1", title="x", price_final=100, price_original=200, discount_pct=50)
        s.save_deals("src", [d], now=1)
        s.save_deals("src", [d], now=2)
        d2 = Deal(store="steam", id="1", title="x", price_final=80, price_original=200, discount_pct=60)
        s.save_deals("src", [d2], now=3)
        self.assertEqual([h["price_final"] for h in s.price_history(d.key)], [100, 80])
        s.save_deals("src", [], now=4)
        self.assertEqual(s.active_deals(), [])

    def test_finished_sale_returns_to_original_price(self):
        s = Store(":memory:")
        d = Deal(store="steam", id="1", title="x", price_final=50, price_original=200, discount_pct=75, ends_at=500)
        s.save_deals("src", [d], now=100)
        self.assertEqual([h["price_final"] for h in s.price_history(d.key, now=400)], [50])   # still on sale
        hist = s.price_history(d.key, now=900)
        self.assertEqual([(h["ts"], h["price_final"], h["discount_pct"]) for h in hist], [(100, 50, 75), (500, 200, 0)])
        s.save_deals("src", [], now=900)                       # gone from the sale list: same answer
        self.assertEqual(len(s.price_history(d.key, now=900)), 2)

    def test_removed_source_deals_are_hidden(self):
        s = Store(":memory:")
        s.save_deals("old", [Deal(store="steam", id="1", title="A", price_final=1)], now=1)
        s.save_deals("new", [Deal(store="steam", id="2", title="B", price_final=1)], now=1)
        self.assertEqual([d.title for d in s.active_deals(["new"])], ["B"])
        self.assertEqual(len(s.active_deals()), 2)
        self.assertEqual(s.titles(["steam:1", "steam:9"]), {"steam:1": "A"})

    def test_rename_rule_keeps_notified(self):
        s = Store(":memory:")
        d = Deal(store="steam", id="1", title="x", price_final=100, discount_pct=50)
        s.mark_notified("old", d, now=1)
        s.rename_rule("old", "new")
        self.assertFalse(s.should_notify("new", "better", 0, d, now=2))
        self.assertTrue(s.should_notify("old", "better", 0, d, now=2))


class TomlWriter(unittest.TestCase):
    def test_round_trip_example_config(self):
        raw = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
        self.assertEqual(tomllib.loads(tomlw.dumps(raw)), raw)

    def test_escaping(self):
        raw = {"settings": {"ignore_title_regex": 'a\\b "q"\n\t'}, "sources": {"weird name": {"type": "x"}},
               "rules": [{"name": "規則", "conditions": [{"field": "tags", "op": "in", "value": ["A", 1, 2.5, True]}]}]}
        self.assertEqual(tomllib.loads(tomlw.dumps(raw)), raw)


if __name__ == "__main__":
    unittest.main()
