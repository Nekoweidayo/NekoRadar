"""Regression tests for the robustness fixes found in the code review."""
import unittest

from nekoradar.config import ConfigError, load
from nekoradar.engine import ScanReport, friendly_error
from nekoradar.models import Deal
from nekoradar.net import HttpError
from nekoradar.rules import Rule, RuleError
from nekoradar.store import Store

import test_engine
from test_engine import CONFIG


class EngineTest(unittest.TestCase):
    """Same setup as test_engine.EngineTest, without re-running its tests."""
    setUp = test_engine.EngineTest.setUp
    tearDown = test_engine.EngineTest.tearDown
    make = test_engine.EngineTest.make
    sent = test_engine.EngineTest.sent


class BackoffTest(EngineTest):
    def test_failed_source_waits_and_backs_off(self):
        app = self.make()
        src = app.sources["steam"]
        src.fetch = lambda: (_ for _ in ()).throw(HttpError("x", None, "ERR down"))
        app.scan(only=["steam"], now=1000)
        self.assertFalse(app.due("steam", 1000 + 60))        # not every 30 s
        self.assertTrue(app.due("steam", 1000 + 301))        # 5 min later
        app.scan(only=["steam"], now=1400)
        self.assertFalse(app.due("steam", 1400 + 301))       # then 10 min
        self.assertTrue(app.due("steam", 1400 + 601))

    def test_friendly_errors(self):
        self.assertEqual(friendly_error(HttpError("u", None, "ERR")), "連不上商店（可能是網路問題），稍後會自動再試")
        self.assertEqual(friendly_error(HttpError("https://store.steampowered.com/x", 503, "x")),
                         "Steam 伺服器忙線中，稍後會自動再試")
        self.assertEqual(friendly_error(HttpError("https://store.steampowered.com/x", 403, "x")),
                         "Steam 拒絕了這次查詢，稍後會再試；一直這樣的話請回報")

    def test_notification_errors_name_the_service_not_a_store(self):
        hook = "https://discord.com/api/webhooks/1/abc"
        self.assertEqual(friendly_error(HttpError(hook, 404, "x"), notify=True),
                         "Discord 拒絕了這則通知，請檢查這個通知管道的設定（例如 Webhook 網址是否正確）")
        self.assertEqual(friendly_error(HttpError(hook, 503, "x"), notify=True),
                         "Discord 伺服器忙線中，下次檢查時會再送一次")
        # a webhook of the user's own: "the receiver", not its host name
        self.assertEqual(friendly_error(HttpError("https://hooks.example.com/x", None, "x"), notify=True),
                         "連不上接收端（可能是網路問題），下次檢查時會再送一次")
        self.assertEqual(friendly_error(HttpError("", 500, "x"), notify=True), "接收端伺服器暫時出錯，下次檢查時會再送一次")
        for status in (None, 404, 503):
            self.assertNotIn("商店", friendly_error(HttpError(hook, status, "x"), notify=True))

    def test_status_codes_go_to_the_details_not_the_words(self):
        app = self.make()
        app.sources["steam"].fetch = lambda: (_ for _ in ()).throw(HttpError("https://store.steampowered.com/x", 403, "x"))
        rep = app.scan(only=["steam"], now=1000)
        name = next(iter(rep.errors))
        self.assertNotIn("403", rep.errors[name])
        self.assertEqual(rep.details, {name: "HTTP 403"})
        ev = next(e for e in app.store.events() if e["level"] == "error")
        self.assertNotIn("403", ev["message"])
        self.assertEqual(ev["data"], {"detail": "HTTP 403"})
        rep = ScanReport()
        rep.fail("x", ValueError("壞掉了"))
        self.assertEqual((rep.errors, rep.details), ({"x": "壞掉了"}, {}))   # no detail: no tooltip

    def test_errors_never_show_a_password_in_the_address(self):
        """A webhook the user typed may carry user:password@; neither the message nor the reason shows it."""
        from nekoradar.engine import http_reason
        for status in (None, 403, 429, 503):
            err = HttpError("https://neko:s3cretpass@hooks.example.com:8443/x", status, "x")
            for text in (friendly_error(err), http_reason(err)):
                self.assertNotIn("s3cretpass", text)
                self.assertNotIn("neko:", text)
            self.assertIn("hooks.example.com", http_reason(err))


class BrokenRuleTest(EngineTest):
    def test_bad_regex_is_a_config_error(self):
        with self.assertRaises(RuleError):
            Rule.from_config({"name": "x", "conditions": [{"field": "title", "op": "regex", "value": "[Demo"}]})

    def test_rule_crash_does_not_stop_other_rules(self):
        app = self.make()
        app.config.rules[0].matches = lambda d, v: 1 / 0
        rep = app.scan()
        self.assertTrue(any(k.startswith("rule:") for k in rep.errors))
        self.assertTrue(self.sent())                          # the other rules still notified

    def test_steam_crash_does_not_stop_notifications(self):
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        app.auto_claim = lambda *a, **k: (_ for _ in ()).throw(OSError("dpapi"))
        rep = app.scan()
        self.assertIn("steam", rep.errors)
        self.assertTrue(self.sent())

    def test_stored_only_scan_uses_saved_deals(self):
        app = self.make()
        app.scan(dry_run=True)
        n = len(self.sent())
        rep = app.scan(stored_only=True)
        self.assertEqual(rep.fetched, {})
        self.assertGreater(len(self.sent()), n)


class ClaimRetryTest(EngineTest):
    def test_tries_reset_after_12_hours(self):
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))

        class Acc:
            logged_in = True
            calls = 0
            def owned(self, refresh=False): return {"apps": set(), "packages": set()}
            def cached_owned_apps(self): return set()
        app.steam = Acc()
        d = Deal(store="steam", id="2", title="A", price_final=0, price_original=100, discount_pct=100,
                 free_to_keep=True, ends_at=99999, extra={"steam_appid": 2, "steam_packageid": 5})
        app.claimable = lambda: [d]
        tries = []
        app.claim_one = lambda deal: tries.append(1) or False
        for t in (0, 10, 20, 30):
            app.auto_claim(ScanReport(), False, now=t)
        self.assertEqual(len(tries), 3)                       # gives up for now
        app.auto_claim(ScanReport(), False, now=13 * 3600)
        self.assertEqual(len(tries), 4)                       # tries again later


class OneToastPerScanTest(EngineTest):
    def _batched(self, app, fail=False):
        calls = []
        for n in app.notifiers.values():
            n.batch = True
            def send_batch(groups, n=n):
                calls.append((n.name, [r for r, _, _ in groups]))
                if fail:
                    raise OSError("toast failed")
            n.send_batch = send_batch
        return calls

    def test_one_call_per_scan_for_all_rules(self):
        app = self.make()
        calls = self._batched(app)
        rep = app.scan()
        self.assertEqual(len(calls), len({c[0] for c in calls}))   # each notifier once
        self.assertGreaterEqual(len(calls[0][1]), 2)               # several rules in that one call
        self.assertTrue(rep.sent)
        calls.clear()
        app.scan()
        self.assertEqual(calls, [])                                # already notified

    def test_failed_batch_is_retried_next_scan(self):
        app = self.make()
        self._batched(app, fail=True)
        rep = app.scan()
        self.assertFalse(rep.sent)
        calls = self._batched(app)
        app.scan()
        self.assertTrue(calls)

    def test_toast_summary(self):
        from nekoradar.notifiers.toast import WindowsToast
        t = WindowsToast("w", {"type": "windows_toast"}, None)
        one = t.build_batch([("free", [{"key": "a", "title": "A", "url": "u"}], "")])
        self.assertEqual(len(one), 1)
        many = t.build_batch([("free", [{"key": "a", "title": "A", "url": "u"}], ""),
                              ("big", [{"key": "b", "title": "B"}, {"key": "a", "title": "A"}], "")])
        self.assertEqual(len(many), 1)
        self.assertIn("2 款", many[0]["title"])


class DiscordPartialTest(unittest.TestCase):
    def test_reports_how_many_arrived(self):
        from nekoradar.notifiers import PartialSend
        from nekoradar.notifiers.discord import DiscordWebhook as Discord
        calls = []

        class H:
            def post_json(self, url, body):
                calls.append(1)
                if len(calls) == 2:
                    raise HttpError(url, 500, "x")
        n = Discord("d", {"type": "discord", "url": "https://discord.com/api/webhooks/1/x"}, H(), None)
        with self.assertRaises(PartialSend) as cm:
            n.send("r", [{"title": str(i), "store": "steam"} for i in range(15)])
        self.assertEqual(cm.exception.sent, 10)


class DownloadButtonTest(unittest.TestCase):
    def test_only_when_url_set(self):
        from unittest import mock
        from nekoradar.notifiers import discord as dm
        sent = []

        class H:
            def post_json(self, url, body): sent.append(body)
        n = dm.DiscordWebhook("d", {"type": "discord_webhook", "url": "https://discord.com/api/webhooks/1/x"}, H(), None)
        items = [{"title": str(i), "store": "epic", "url": f"https://e/{i}"} for i in range(5)]
        with mock.patch.object(dm, "DOWNLOAD_URL", ""):
            n.send("r", items)
        self.assertNotIn("下載 NekoRadar", str(sent))
        sent.clear()
        with mock.patch.object(dm, "DOWNLOAD_URL", "https://github.com/x/y/releases/latest"):
            n.send("r", items)
        self.assertEqual([len(b["embeds"]) for b in sent], [5])
        self.assertEqual(sent[0]["components"][-1]["components"][0]["label"], "下載 NekoRadar")


class BuiltinSourcesTest(unittest.TestCase):
    def test_builtins_and_old_configs(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text("""[settings]
region = "jp"
[sources."Steam 特價"]
type = "steam_search"
enabled = false
params = { specials = 1 }
[sources.mine]
type = "steam_apps"
appids = [620]
""", encoding="utf-8")
            c = load(p)
        self.assertIn("Epic 免費遊戲", c.sources)
        self.assertEqual(c.sources["Epic 免費遊戲"]["country"], "JP")
        self.assertEqual(c.sources["Steam 特價"]["enabled"], False)              # old switch kept
        self.assertEqual(c.sources["Steam 特價"]["params"]["category1"], 998)   # query is built in
        self.assertEqual(c.sources["mine"]["appids"], [620])                    # extra sources still work

    def test_wishlist_without_sign_in(self):
        from nekoradar.sources import Context
        from nekoradar.sources.steam import SteamWishlist
        from unittest import mock
        w = SteamWishlist("w", {"steamid": "auto"}, Context(None, Store(":memory:"), {}))
        with mock.patch("nekoradar.local_steam.detect", return_value=None):  # nor a local Steam account
            self.assertEqual(w.app_ids(), [])

    def _load(self, text):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text(text, encoding="utf-8")
            return load(p)

    def test_specials_count(self):
        self.assertEqual(self._load("").sources["Steam 特價"]["pages"], 20)        # default 1000
        c = self._load('[settings]' + chr(10) + 'steam_specials_count = 500' + chr(10))
        self.assertEqual(c.sources["Steam 特價"]["pages"], 10)
        c = self._load('[settings]' + chr(10) + 'steam_specials_count = 99999' + chr(10))             # capped
        self.assertEqual(c.sources["Steam 特價"]["pages"], 60)
        c = self._load('[settings]' + chr(10) + 'steam_specials_count = "lots"' + chr(10))            # nonsense: default
        self.assertEqual(c.sources["Steam 特價"]["pages"], 20)

    def test_title_rules_feed_the_search(self):
        c = self._load("""
[[rules]]
name = "a"
conditions = [{ field = "title", op = "contains", value = "Hollow Knight" }]
[[rules]]
name = "b"
enabled = false
conditions = [{ field = "title", op = "contains", value = "Celeste" }]
[[rules]]
name = "c"
conditions = [{ field = "title", op = "contains", value = "hollow knight" }]
""")
        self.assertEqual(c.sources["Steam 指定遊戲"]["terms"], ["Hollow Knight"])  # enabled only, no duplicates

    def test_terms_search_steam(self):
        import json
        from pathlib import Path
        from nekoradar.sources import Context
        from nekoradar.sources.steam import SteamTerms
        page = json.loads((Path(__file__).parent / "fixtures" / "steam_search.json").read_text(encoding="utf-8"))
        asked = []

        class Http:
            def get_json(self, url, params=None):
                asked.append(params)
                return page

        t = SteamTerms("t", {"terms": ["Hollow Knight", "Celeste"]}, Context(Http(), Store(":memory:"), {}))
        ids = t.app_ids()
        self.assertTrue(ids)
        self.assertEqual([a["term"] for a in asked], ["Hollow Knight", "Celeste"])
        self.assertTrue(all(a["specials"] == 1 for a in asked))
        self.assertEqual(SteamTerms("t", {"terms": []}, Context(Http(), Store(":memory:"), {})).fetch(), [])


class EpicDecimalsTest(unittest.TestCase):
    def test_zero_decimals(self):
        from nekoradar.sources import epic
        src = open(epic.__file__, encoding="utf-8").read()
        self.assertIn("2 if dec is None else int(dec)", src)


class SaleGapTest(unittest.TestCase):
    def test_two_sales_at_same_price_stay_separate(self):
        s = Store(":memory:")
        sale = dict(store="steam", id="1", title="x", price_final=50, price_original=100, discount_pct=50)
        s.save_deals("steam", [Deal(**sale, ends_at=2000)], 1000)
        s.save_deals("steam", [], 3000)                       # sale over, gone from the list
        s.save_deals("steam", [Deal(**sale, ends_at=9000)], 5000)
        prices = [p["price_final"] for p in s.price_history("steam:1", now=6000)]
        self.assertEqual(prices, [50, 100, 50])


class ConfigMinimumTest(EngineTest):
    def test_interval_floor_and_bad_type(self):
        self.make(CONFIG.replace('quiet_hours = ""', 'quiet_hours = ""\ninterval_minutes = 1'))
        self.assertEqual(self.app.config.settings["interval_minutes"], 15)
        (self.dir / "config.toml").write_text(CONFIG.replace('quiet_hours = ""', 'quiet_hours = ""\nrequest_interval_seconds = "x"'), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load(self.dir / "config.toml")


if __name__ == "__main__":
    unittest.main()


class RenameMigrationTest(unittest.TestCase):
    """The app was called NekoDeals: its database is picked up under the new name."""

    def test_old_database_is_renamed(self):
        import tempfile
        from pathlib import Path
        from nekoradar import paths
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "nekodeals.db").write_bytes(b"old")
            (d / "nekodeals.db-wal").write_bytes(b"wal")
            self.assertEqual(paths.db_file(d), d / "nekoradar.db")
            self.assertEqual((d / "nekoradar.db").read_bytes(), b"old")
            self.assertTrue((d / "nekoradar.db-wal").exists())
            self.assertFalse((d / "nekodeals.db").exists())

    def test_new_database_wins(self):
        import tempfile
        from pathlib import Path
        from nekoradar import paths
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "nekodeals.db").write_bytes(b"old")
            (d / "nekoradar.db").write_bytes(b"new")
            paths.db_file(d)
            self.assertEqual((d / "nekoradar.db").read_bytes(), b"new")
