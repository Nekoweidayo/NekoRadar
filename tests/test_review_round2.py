"""Fixes from the second review: duplicate sources, rule errors, quiet hours, claim notices."""
import json
import sys
import time
import unittest
from unittest import mock

from nekoradar.engine import ScanReport
from nekoradar.models import Deal
from nekoradar.store import Store
import test_engine
from test_engine import CONFIG, FakeAccount


class EngineTest(unittest.TestCase):
    """The helpers of test_engine.EngineTest, without re-running its tests."""
    setUp = test_engine.EngineTest.setUp
    make = test_engine.EngineTest.make
    sent = test_engine.EngineTest.sent
    tearDown = test_engine.EngineTest.tearDown


class Src:
    def __init__(self, deals):
        self.deals = deals

    def fetch(self):
        return [Deal.from_dict(d.to_dict()) for d in self.deals]


def deal(i, **kw):
    base = dict(store="steam", id=str(i), title=f"Game {i}", url=f"https://s/{i}",
                price_final=100, price_original=300, discount_pct=67)
    return Deal(**{**base, **kw})


class ScanFixesTest(EngineTest):
    def setUp(self):
        super().setUp()
        self.app = self.make(CONFIG)
        self.app.config.rules = [r for r in self.app.config.rules if r.name == "big"]

    def test_same_game_from_two_sources_is_one_notice(self):
        self.app.sources = {"a": Src([deal(1)]), "b": Src([deal(1)])}
        self.app.scan()
        self.assertEqual([x["key"] for x in self.sent()], ["steam:1"])
        stored = self.app.store.active_deals(["a", "b"])
        self.assertEqual(stored[0].sources, ["a", "b"])

    def test_deal_stays_active_while_any_source_lists_it(self):
        s = self.app.store
        s.save_deals("a", [deal(1)], now=1)
        s.save_deals("b", [deal(1)], now=1)
        s.save_deals("b", [], now=2)
        self.assertEqual([d.key for d in s.active_deals()], ["steam:1"])
        self.assertEqual(s.count_active("a"), 1)
        self.assertEqual(s.count_active("b"), 0)
        s.save_deals("a", [], now=3)
        self.assertEqual(s.active_deals(), [])

    def test_rule_scoped_to_a_source_sees_shared_games(self):
        from nekoradar.rules import Rule
        s = self.app.store
        s.save_deals("Steam 特價", [deal(1)], now=1)
        s.save_deals("Steam 指定遊戲", [deal(1)], now=2)   # saved last
        rule = Rule.from_config({"name": "r", "sources": ["Steam 特價"],
                                 "conditions": [{"field": "discount_pct", "op": ">=", "value": 50}]})
        d = s.active_deals(["Steam 特價", "Steam 指定遊戲"])[0]
        self.assertTrue(rule.matches(d))

    def test_division_by_zero_skips_nothing_else(self):
        from nekoradar.rules import Rule
        self.app.config.rules = [Rule.from_config({"name": "ratio", "expr": "price_final / price_original < 0.5"})]
        self.app.sources = {"a": Src([deal(1, price_original=0, price_final=0, discount_pct=0), deal(2)])}
        rep = self.app.scan()
        self.assertEqual([x["key"] for x in self.sent()], ["steam:2"])
        self.assertNotIn("rule:ratio", rep.errors)

    def test_ended_deals_are_not_notified(self):
        self.app.sources = {"a": Src([deal(1, ends_at=int(time.time()) - 60), deal(2)])}
        self.app.scan()
        self.assertEqual([x["key"] for x in self.sent()], ["steam:2"])

    def test_old_database_gets_source_membership(self):
        import sqlite3
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.db"
            db = sqlite3.connect(path)
            db.executescript("CREATE TABLE deals (key TEXT PRIMARY KEY, store TEXT, source TEXT, data TEXT,"
                             " first_seen INTEGER, last_seen INTEGER, active INTEGER DEFAULT 1);")
            db.execute("INSERT INTO deals VALUES (?,?,?,?,?,?,1)",
                       ("steam:1", "steam", "a", json.dumps(deal(1).to_dict()), 1, 1))
            db.commit()
            db.close()
            s = Store(path)
            self.assertEqual(s.count_active("a"), 1)
            self.assertEqual([x.key for x in s.active_deals(["a"])], ["steam:1"])
            s.close()


class ClaimNoticeTest(EngineTest):
    def free(self):
        return Deal(store="steam", id="2", title="Free A", price_final=0, price_original=100, discount_pct=100,
                    free_to_keep=True, extra={"steam_appid": 2, "steam_packageid": 5})

    def setUp(self):
        super().setUp()
        self.app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        self.app.steam = FakeAccount()
        self.app.claimable = lambda: [self.free()]
        self.app._batch = {}

    def test_success_during_quiet_hours_is_sent_later(self):
        self.app.auto_claim(ScanReport(), held=True)
        self.assertEqual(self.sent(), [])
        self.app.sources = {}
        self.app.claimable = lambda: []
        self.app.scan()
        self.assertEqual([x["rule"] for x in self.sent()], ["自動領取"])
        self.app.scan()  # only once
        self.assertEqual(len(self.sent()), 1)

    def test_failure_is_announced_once(self):
        from nekoradar.steam_account import SteamError

        def refuse(packageid, appid=None):
            raise SteamError("你所在的地區不能領取這個項目")
        self.app.steam.claim = refuse
        self.app.auto_claim(ScanReport(), held=False, now=1000)
        self.app.auto_claim(ScanReport(), held=False, now=2000)
        notes = [x for x in self.sent() if x["rule"] == "自動領取失敗"]
        self.assertEqual(len(notes), 1)
        self.assertIn("地區", json.dumps(notes[0], ensure_ascii=False))

    def test_unexpected_error_counts_as_a_try(self):
        def boom(packageid, appid=None):
            raise ConnectionResetError("reset")
        self.app.steam.claim = boom
        rep = ScanReport()
        self.app.auto_claim(rep, held=False, now=1000)
        self.assertIn("claim:Free A", rep.errors)
        self.assertEqual(self.app.store.get("claim:steam:2")["tries"], 1)


class SmallFixesTest(unittest.TestCase):
    def test_quiet_hours_range(self):
        from nekoradar.config import parse_quiet_hours
        self.assertEqual(parse_quiet_hours("23:00-08:00"), (1380, 480))
        for bad in ("8:75-9:00", "25:00-08:00", "24:30-08:00"):
            with self.assertRaises(ValueError):
                parse_quiet_hours(bad)

    def test_console_without_a_console_is_not_a_delivery(self):
        from nekoradar.notifiers.basic import Console
        with mock.patch.object(sys, "stdout", None):
            with self.assertRaises(RuntimeError):
                Console("c", {}, None, None).send("r", [{"title": "x"}])

    def test_logged_urls_hide_secret_paths(self):
        from nekoradar.net import _short
        self.assertEqual(_short("https://ntfy.sh/my-secret-topic?x=1"), "https://ntfy.sh/…")
        self.assertEqual(_short("https://hooks.slack.com/services/T1/B2/secret"), "https://hooks.slack.com/…")
        self.assertEqual(_short("https://store.steampowered.com/search/results/?q=1"),
                         "https://store.steampowered.com/search/results/")

    def test_expression_size_guard(self):
        from nekoradar.rules import Rule, RuleError
        rule = Rule.from_config({"name": "x", "expr": 'len("x" * 1000 * 1000) > 1'})
        with self.assertRaises(RuleError):
            rule.matches(deal(1))

    def test_navigation_pins_the_local_port(self):
        from nekoradar.gui.app import _is_own_page
        self.assertTrue(_is_own_page("http://127.0.0.1:5000/index.html", 5000))
        self.assertFalse(_is_own_page("http://127.0.0.1:6000/", 5000))
        self.assertFalse(_is_own_page("https://example.com/", None))
