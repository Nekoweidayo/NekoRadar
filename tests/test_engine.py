import json
import tempfile
import time
import tomllib
import unittest
from datetime import datetime
from pathlib import Path

from helpers import ROOT, FakeHttp, fix_clock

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
        fix_clock(self)   # the fixtures' offers are running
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
        self.assertTrue(any(x.get("store") == "steam" for x in first))   # the fixture's Steam sale is on at the fixed time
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
        now = datetime.fromtimestamp(time.time())   # the fixed clock, not the real one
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

    def check_login(self):
        return None

    def lost(self):
        return None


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

    # ---- the 紀錄 page: one line per giveaway, saying what happened
    def claim_events(self, app):
        return [(e["level"], e["message"], e["data"][0]["result"], e["data"][0]["how"])
                for e in reversed(app.store.events()) if e["kind"] == "claim"]

    def assert_no_account(self, app):
        text = json.dumps(app.store.events(), ensure_ascii=False)
        for secret in ("neko_account", "76561190000000001", "refresh", "token"):
            self.assertNotIn(secret, text)

    def claim_app(self):
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        app.steam = FakeAccount()
        app.steam.account_name, app.steam.steamid = "neko_account", "76561190000000001"
        return app

    def free(self, id, title, **extra):
        return Deal(store="steam", id=id, title=title, price_final=0, price_original=100, discount_pct=100,
                    free_to_keep=True, url=f"https://store.steampowered.com/app/{id}/",
                    extra={"steam_appid": int(id), "steam_packageid": int(id) + 100, **extra})

    def test_claim_log_success_and_owned(self):
        from nekoradar.engine import ScanReport
        app = self.claim_app()
        app.claimable = lambda: [self.free("2", "Free A"), self.free("1", "Owned")]
        app.auto_claim(ScanReport(), held=False, now=1000)
        self.assertEqual(self.claim_events(app), [
            ("info", "自動領取《Free A》（Steam）：成功，已加入 Steam 收藏庫", "claimed", "自動"),
            ("info", "自動領取《Owned》（Steam）：已經擁有，不用領取", "owned", "自動")])
        app.steam.owned = lambda refresh=False: {"apps": {1, 2}, "packages": set()}
        app.auto_claim(ScanReport(), held=False, now=2000)
        self.assertEqual(len(self.claim_events(app)), 2)              # owned now, but said once
        self.assert_no_account(app)

    def test_claim_log_failure(self):
        from nekoradar.engine import ScanReport
        from nekoradar.steam_account import SteamError
        app = self.claim_app()
        app.steam.claim = lambda packageid, appid=None: (_ for _ in ()).throw(SteamError("Steam 暫時限制領取次數，過一陣子再試"))
        app.claimable = lambda: [self.free("2", "Free A")]
        app.auto_claim(ScanReport(), held=False, now=1000)
        self.assertEqual(self.claim_events(app), [
            ("error", "自動領取《Free A》（Steam）：失敗。Steam 暫時限制領取次數，過一陣子再試", "failed", "自動")])
        self.assert_no_account(app)

    def test_claim_log_skipped_for_the_base_game(self):
        from nekoradar.engine import ScanReport
        app = self.claim_app()
        app.http = self._base_http(True)
        app.claimable = lambda: [self._dlc()]
        for t in (1000, 2000):
            app.auto_claim(ScanReport(), held=False, now=t)
        [(level, message, result, how)] = self.claim_events(app)     # once, not every scan
        self.assertEqual((level, result, how), ("warn", "skipped", "自動"))
        self.assertTrue(message.startswith("自動領取《Pack》（Steam）：略過。"), message)
        self.assertIn("《Base Game》", message)
        self.assert_no_account(app)

    def test_manual_claims_say_manual(self):
        from unittest import mock
        from nekoradar.gui.api import Api
        from nekoradar.steam_account import SteamError
        app = self.claim_app()
        deal = self.free("2", "Free A")
        app.store.active_deals = lambda *a, **k: [deal, self._dlc()]
        api = Api(mock.Mock(require_app=lambda: app))
        self.assertEqual(api.steam_claim("steam:2"), {"ok": True})
        app.http = self._base_http(False)
        self.assertIn("error", api.steam_claim("steam:3"))
        app.steam.claim = lambda packageid, appid=None: (_ for _ in ()).throw(SteamError("Steam 拒絕存取"))
        self.assertEqual(api.steam_claim("steam:2"), {"error": "Steam 拒絕存取"})
        events = self.claim_events(app)
        self.assertEqual([(lv, r, how) for lv, _, r, how in events],
                         [("info", "claimed", "手動"), ("warn", "skipped", "手動"), ("error", "failed", "手動")])
        self.assertEqual(events[0][1], "手動領取《Free A》（Steam）：成功，已加入 Steam 收藏庫")
        self.assertEqual(events[2][1], "手動領取《Free A》（Steam）：失敗。Steam 拒絕存取")
        self.assert_no_account(app)

    def test_other_errors_are_logged_in_plain_words(self):
        """Not Steam's refusal but e.g. a dropped connection, also one that says nothing: auto and manual."""
        from unittest import mock
        from nekoradar.engine import ScanReport
        from nekoradar.gui.api import Api
        cases = [(ConnectionError(), "連不上 Steam（可能是網路問題），稍後會自動再試"),
                 (RuntimeError(), "Steam 沒有說明原因"),
                 (RuntimeError("回應壞掉了"), "回應壞掉了")]
        for n, (exc, why) in enumerate(cases):
            app = self.claim_app()
            app.steam.claim = lambda packageid, appid=None, exc=exc: (_ for _ in ()).throw(exc)
            deal = self.free(str(10 + n), "Free A")
            app.claimable = lambda: [deal]
            app.auto_claim(ScanReport(), held=False, now=1000)
            app.store.active_deals = lambda *a, **k: [deal]
            self.assertEqual(Api(mock.Mock(require_app=lambda: app)).steam_claim(deal.key), {"error": why})
            self.assertEqual(self.claim_events(app), [
                ("error", f"自動領取《Free A》（Steam）：失敗。{why}", "failed", "自動"),
                ("error", f"手動領取《Free A》（Steam）：失敗。{why}", "failed", "手動")])
            for _, message, _, _ in self.claim_events(app):
                self.assertNotIn("Error", message)

    def test_a_log_that_cannot_be_written_does_not_stop_the_claims(self):
        from nekoradar.engine import ScanReport
        app = self.claim_app()
        app.claimable = lambda: [self.free("2", "Free A"), self.free("3", "Free B")]
        app.store.log_event = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))
        with self.assertLogs("nekoradar", "ERROR"):
            self.assertEqual(app.auto_claim(ScanReport(), held=False, now=1000), {"steam:2", "steam:3"})
        self.assertEqual(app.steam.claimed, [102, 103])
        self.assertTrue(app.store.get("claim:steam:2")["done"])      # marked even though the line failed

    def test_a_manual_claim_of_an_owned_game_says_owned(self):
        from unittest import mock
        from nekoradar.engine import ScanReport
        from nekoradar.gui.api import Api
        app = self.claim_app()                                        # FakeAccount owns app 1
        deal = self.free("1", "Owned")
        app.store.active_deals = lambda *a, **k: [deal]
        self.assertEqual(Api(mock.Mock(require_app=lambda: app)).steam_claim("steam:1"), {"ok": True, "owned": True})
        self.assertEqual(app.steam.claimed, [])                       # Steam wasn't asked to add it
        self.assertEqual(self.claim_events(app), [("info", "手動領取《Owned》（Steam）：已經擁有，不用領取", "owned", "手動")])
        app.claimable = lambda: [deal]
        app.auto_claim(ScanReport(), held=False, now=time.time() + 60)
        self.assertEqual(len(self.claim_events(app)), 1)              # auto-claim doesn't say it again

    def test_a_manual_claim_is_not_logged_again_by_auto_claim(self):
        from unittest import mock
        from nekoradar.engine import ScanReport
        from nekoradar.gui.api import Api
        app = self.claim_app()
        deal = self.free("2", "Free A")
        app.store.active_deals = lambda *a, **k: [deal]
        self.assertEqual(Api(mock.Mock(require_app=lambda: app)).steam_claim("steam:2"), {"ok": True})
        app.steam.owned = lambda refresh=False: {"apps": {1, 2}, "packages": set()}   # now in the library
        app.claimable = lambda: [deal]
        app.auto_claim(ScanReport(), held=False, now=time.time() + 60)
        self.assertEqual([r for _, _, r, _ in self.claim_events(app)], ["claimed"])  # no 「已經擁有」 after it

    def test_claim_page_tells_new_lines_from_0_1_0_ones(self):
        """The 紀錄 page shows 「打開商店頁面」 only for one-claim lines; 0.1.0's batch line keeps its game names."""
        import jsrun
        if not jsrun.NODE:
            self.skipTest("Node.js is not installed")
        from nekoradar.engine import ScanReport
        app = self.claim_app()
        app.claimable = lambda: [self.free("2", "Free A")]
        app.auto_claim(ScanReport(), held=False, now=1000)
        new = next(e for e in app.store.events() if e["kind"] == "claim")
        old = {"kind": "claim", "level": "info", "message": "已自動領取 2 款到 Steam 收藏庫",
               "data": [{"key": "steam:1", "title": "A", "url": "u1", "discount_pct": 100, "price_text": "免費"},
                        {"key": "steam:2", "title": "B", "url": "u2", "discount_pct": 100, "price_text": "免費"}]}
        other = {"kind": "notify", "data": [{"key": "k", "title": "C", "result": "x"}]}
        half = {"kind": "claim", "data": [new["data"][0], old["data"][0]]}
        got = jsrun.call([jsrun.function("isClaimLine")], "isClaimLine",
                         [[new], [old], [other], [half], [{"kind": "claim", "data": None}]])
        self.assertEqual(got, [True, False, False, False, False])
        # What the 紀錄 page draws under each line, with a minimal fake document.
        fake_dom = """
class Node { constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; }
  append(...k) { this.kids.push(...k); } setAttribute(k, v) { this.attrs[k] = v; } addEventListener() {} }
class Text extends Node { constructor(t) { super("#text"); this.text = t; } }
const document = { createElement: (t) => new Node(t), createTextNode: (t) => new Text(t) };
const call = () => Promise.resolve();
const show = (n) => ({ tag: n.tag, text: n.kids.map((k) => k.text).join(""), label: n.attrs["aria-label"] || "" });
const drawn = (e) => eventItems(e).map(show);
"""
        pieces = [fake_dom, jsrun.function("h"), jsrun.function("isClaimLine"), jsrun.function("offText"), jsrun.function("eventItems")]
        new_items, old_items = jsrun.call(pieces, "drawn", [[new], [old]])
        self.assertEqual(new_items, [{"tag": "button", "text": "打開商店頁面", "label": "打開《Free A》的商店頁面"}])
        self.assertEqual(old_items, [{"tag": "button", "text": "A 免費", "label": ""},       # 0.1.0: names, as before
                                     {"tag": "button", "text": "B 免費", "label": ""}])   # 100% off reads 免費
        self.assertIn('h("div", { class: "items" }, eventItems(e))', jsrun.function("eventItems") + jsrun.source())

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

    def _base_http(self, free, calls=None):
        def get_json(_self, url, params=None):
            if calls is not None:
                calls.append(url)
            return {"response": {"store_items": [{"name": "Base Game", "is_free": free}]}}
        return type("H", (), {"get_json": get_json})()

    def _dlc(self):
        return Deal(store="steam", id="3", title="Pack", kind="dlc", price_final=0, price_original=100,
                    discount_pct=100, free_to_keep=True,
                    extra={"steam_appid": 3, "steam_packageid": 7, "steam_parent_appid": 99})

    def test_free_base_game_says_how_to_add_it(self):
        from nekoradar.steam_account import NeedsBaseGame
        app = self.make()
        app.steam = FakeAccount()
        app.http = self._base_http(True)
        with self.assertRaises(NeedsBaseGame) as cm:
            app.claim_one(self._dlc())
        self.assertEqual((cm.exception.appid, cm.exception.name, cm.exception.free), (99, "Base Game", True))
        self.assertIn("加入收藏庫", str(cm.exception))
        app.http = self._base_http(False)
        with self.assertRaises(NeedsBaseGame) as cm:
            app.claim_one(self._dlc())
        self.assertFalse(cm.exception.free)
        self.assertIn("要付費", str(cm.exception))
        self.assertEqual(app.base_game(self._dlc())["url"], "https://store.steampowered.com/app/99/")

    def test_base_game_words_come_from_one_place(self):
        from nekoradar.steam_account import NeedsBaseGame
        app = self.make()
        app.steam = FakeAccount()
        for free in (True, False):
            app.http = self._base_http(free)
            with self.assertRaises(NeedsBaseGame) as cm:
                app.claim_one(self._dlc())
            drawer = app.base_game(self._dlc())
            self.assertEqual(drawer["notice"], str(cm.exception))       # the drawer and the notice come from one place
            self.assertIs(drawer["free"], free)

    def test_engine_does_not_reach_into_the_steam_source(self):
        import nekoradar.engine as engine
        src = Path(engine.__file__).read_text(encoding="utf-8")
        self.assertNotIn("sources.steam", src)
        self.assertNotIn("的 DLC", src)                                 # the words live in steam_dlc

    def test_base_game_added_just_now_is_seen(self):
        app = self.make()
        acc = FakeAccount()
        acc.owned = lambda refresh=False: {"apps": {1, 99} if refresh else {1}, "packages": set()}
        app.steam = acc
        self.assertTrue(app.claim_one(self._dlc()))                  # stale cache, but a fresh read has it
        self.assertEqual(acc.claimed, [7])

    def test_bundle_counts_owned_games(self):
        app = self.make()
        app.steam = FakeAccount()                                     # owns app 1
        b = Deal(store="steam", id="bundle5", title="B", kind="bundle", price_final=10, price_original=20,
                 discount_pct=50, extra={"steam_appid": None, "steam_included_appids": [1, 2, 3]})
        v = app.values(b)
        self.assertEqual((v["included_count"], v["owned_count"], v["owned"]), (3, 1, False))
        b.extra["steam_included_appids"] = [1]
        self.assertTrue(app.values(b)["owned"])

    def test_needs_base_flag(self):
        app = self.make()
        app.steam = FakeAccount()
        self.assertEqual(app.values(self._dlc())["needs_base"], 99)
        owned_base = self._dlc()
        owned_base.extra["steam_parent_appid"] = 1
        self.assertIsNone(app.values(owned_base)["needs_base"])
        app.steam.cached_owned_apps = lambda: None                    # signed out: unknown, no hint
        app._owned = (0.0, None)
        self.assertIsNone(app.values(self._dlc())["needs_base"])

    def test_auto_claim_waits_for_the_base_game(self):
        from nekoradar.engine import ScanReport
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        acc = FakeAccount()
        apps = {1}
        acc.owned = lambda refresh=False: {"apps": set(apps), "packages": set()}
        app.steam = acc
        calls = []
        app.http = self._base_http(True, calls)
        dlc = self._dlc()
        app.claimable = lambda: [dlc]
        self.assertEqual(app.auto_claim(ScanReport(), held=False, now=1000), set())
        self.assertEqual([x["rule"] for x in self.sent()], ["自動領取失敗"])
        self.assertIn("加入收藏庫", self.sent()[0]["claim_error"])
        asked = len(calls)
        for t in (2000, 3000, 1000 + 13 * 3600, 1000 + 40 * 3600):   # still missing, also past the 12 h retry reset
            self.assertEqual(app.auto_claim(ScanReport(), held=False, now=t), set())
        self.assertEqual(len(self.sent()), 1)                          # told once
        self.assertEqual(len(calls), asked)                            # and Steam wasn't asked again
        self.assertEqual(acc.claimed, [])
        apps.add(99)                                                   # the user added the base game
        self.assertEqual(app.auto_claim(ScanReport(), held=False, now=1000 + 41 * 3600), {"steam:3"})
        self.assertEqual(acc.claimed, [7])
        self.assertEqual(self.sent()[-1]["rule"], "自動領取")

    def _down_http(self, status=503):
        from nekoradar.net import HttpError

        def get_json(_self, url, params=None):
            raise HttpError(url, status, "Service Unavailable" if status else "timed out")
        return type("H", (), {"get_json": get_json})()

    def test_steam_503_is_not_called_paid(self):
        from nekoradar.steam_account import NeedsBaseGame
        app = self.make()
        app.steam = FakeAccount()
        app.http = self._down_http(503)
        with self.assertRaises(NeedsBaseGame) as cm:
            app.claim_one(self._dlc())
        self.assertIsNone(cm.exception.free)
        self.assertNotIn("要付費", str(cm.exception))
        self.assertIn("連不上 Steam", str(cm.exception))
        b = app.base_game(self._dlc())
        self.assertIsNone(b["free"])
        self.assertEqual(b["name"], "AppID 99")
        self.assertEqual(app.steam.claimed, [])

    def test_steam_timeout_is_not_called_paid(self):
        """The real HTTP client, every try timing out."""
        import urllib.error
        from unittest import mock
        from nekoradar.net import Http
        from nekoradar.steam_account import NeedsBaseGame
        app = self.make()
        app.steam = FakeAccount()
        app.http = Http(min_interval=0, retries=1)
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")), mock.patch("time.sleep"):
            with self.assertRaises(NeedsBaseGame) as cm:
                app.claim_one(self._dlc())
            self.assertIsNone(app.base_game(self._dlc())["free"])
        self.assertIsNone(cm.exception.free)
        self.assertNotIn("要付費", str(cm.exception))
        err = urllib.error.HTTPError("u", 503, "Service Unavailable", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err), mock.patch("time.sleep"):
            with self.assertRaises(NeedsBaseGame) as cm:
                app.claim_one(self._dlc())
        self.assertIsNone(cm.exception.free)

    def test_an_item_steam_does_not_know_is_not_called_paid(self):
        app = self.make()
        app.steam = FakeAccount()
        for answer in ({"response": {"store_items": []}}, {"response": {"store_items": [{"success": 2}]}}):
            app.http = type("H", (), {"get_json": lambda self, url, params=None, a=answer: a})()
            b = app.base_game(self._dlc())
            self.assertIsNone(b["free"])                                # unknown, not "costs money"
            self.assertNotIn("要付費", b["message"])

    def test_base_game_words_name_the_game_and_the_buttons(self):
        from nekoradar import steam_dlc
        buttons = ("「先加入主程式」", "「查看主程式」", "「領取到 Steam 收藏庫」")
        for free in (None, True, False):
            for auto in (False, True):
                drawer = steam_dlc.message("Base", free, auto)
                notice = steam_dlc.message("Base", free, auto, buttons=False)
                for text in (drawer, notice):
                    self.assertIn("《Base》", text)
                    self.assertNotIn("（Base）", text)
                    self.assertTrue(text.endswith("。"), text)
                    self.assertNotIn("。。", text)
                for b in buttons:                                       # notifications have no buttons
                    self.assertNotIn(b, notice)
                self.assertTrue(any(b in drawer for b in buttons))
        self.assertIn("「領取到 Steam 收藏庫」", steam_dlc.message("Base", True))

    def test_base_game_words_follow_auto_claim(self):
        from nekoradar import steam_dlc
        self.assertIn("下次檢查時會再查一次", steam_dlc.message("X", None, auto_claim=True))
        self.assertNotIn("下次檢查", steam_dlc.message("X", None, auto_claim=False))
        self.assertIn("會自己領", steam_dlc.message("X", True, auto_claim=True))
        self.assertNotIn("會自己領", steam_dlc.message("X", True, auto_claim=False))
        self.assertIn("查看主程式", steam_dlc.message("X", False))
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        app.steam = FakeAccount()
        app.http = self._down_http(503)
        self.assertIn("下次檢查時會再查一次", app.base_game(self._dlc())["message"])
        app.steam.logged_in = False                                     # auto-claim needs a sign-in
        self.assertNotIn("下次檢查", app.base_game(self._dlc())["message"])

    def test_auto_claim_corrects_the_notice_after_an_outage(self):
        from nekoradar.engine import ScanReport
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        acc = FakeAccount()
        app.steam = acc
        dlc = self._dlc()
        app.claimable = lambda: [dlc]
        app.http = self._down_http(503)
        self.assertEqual(app.auto_claim(ScanReport(), held=False, now=1000), set())
        self.assertEqual(len(self.sent()), 1)
        self.assertNotIn("要付費", self.sent()[0]["claim_error"])
        mark = app.store.get("claim:steam:3")
        self.assertEqual((mark["tries"], mark["told"], mark["wait_base"]), (0, "unknown", 99))  # not a failed try
        app.auto_claim(ScanReport(), held=False, now=2000)            # Steam still down: no second notice
        self.assertEqual(len(self.sent()), 1)
        calls = []
        app.http = self._base_http(True, calls)                       # Steam is back: the real answer
        app.auto_claim(ScanReport(), held=False, now=1000 + 13 * 3600)  # also past the 12 h reset
        self.assertEqual(len(self.sent()), 2)
        self.assertIn("加入收藏庫", self.sent()[1]["claim_error"])
        self.assertEqual(app.store.get("claim:steam:3")["told"], "free")
        asked = len(calls)
        for t in (1000 + 14 * 3600, 1000 + 30 * 3600):
            app.auto_claim(ScanReport(), held=False, now=t)
        self.assertEqual(len(self.sent()), 2)                          # told once more, then quiet
        self.assertEqual(len(calls), asked)
        self.assertEqual(app.store.get("claim:steam:3")["tries"], 0)
        self.assertEqual(acc.claimed, [])

    def test_a_wait_saved_by_0_1_0_is_corrected(self):
        """0.1.0 kept no "told" and said "paid" during outages: ask once more, correct if free."""
        from nekoradar.engine import ScanReport
        for free, notices in ((True, 1), (False, 0)):
            app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
            (self.dir / "out.jsonl").unlink(missing_ok=True)
            app.steam = FakeAccount()
            dlc = self._dlc()
            app.claimable = lambda: [dlc]
            app.store.put("claim:steam:3", {"done": False, "tries": 0, "ts": 500, "ends_at": None, "wait_base": 99})
            calls = []
            app.http = self._base_http(free, calls)
            app.auto_claim(ScanReport(), held=False, now=1000)
            self.assertEqual(len(self.sent()), notices, free)
            self.assertEqual(app.store.get("claim:steam:3")["told"], "free" if free else "paid")
            asked = len(calls)
            app.auto_claim(ScanReport(), held=False, now=2000)
            self.assertEqual(len(calls), asked)                            # then quiet again
            self.assertEqual(len(self.sent()), notices)
            app.store.close()

    def test_a_0_1_0_wait_during_an_outage_never_says_paid_again(self):
        """A 0.1.0 record already said "paid": an outage, then a "paid" answer, must stay quiet."""
        from nekoradar.engine import ScanReport
        for final, notices in ((False, 0), (True, 1)):
            app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
            (self.dir / "out.jsonl").unlink(missing_ok=True)
            app.steam = FakeAccount()
            dlc = self._dlc()
            app.claimable = lambda: [dlc]
            app.store.put("claim:steam:3", {"done": False, "tries": 0, "ts": 500, "ends_at": None, "wait_base": 99})
            app.http = self._down_http(503)
            app.auto_claim(ScanReport(), held=False, now=1000)
            self.assertEqual(app.store.get("claim:steam:3")["told"], "legacy_unknown")
            self.assertEqual(len(self.sent()), 0)                          # an outage is no news
            app.auto_claim(ScanReport(), held=False, now=1500)
            self.assertEqual(app.store.get("claim:steam:3")["told"], "legacy_unknown")
            app.http = self._base_http(final)
            app.auto_claim(ScanReport(), held=False, now=2000)
            self.assertEqual(len(self.sent()), notices, final)             # only "free" is a correction
            self.assertEqual(app.store.get("claim:steam:3")["told"], "free" if final else "paid")
            app.store.close()

    def test_waiting_for_the_base_game_is_not_a_failed_try(self):
        from nekoradar.engine import ScanReport
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        app.steam = FakeAccount()
        app.http = self._base_http(False)
        dlc = self._dlc()
        app.claimable = lambda: [dlc]
        for t in range(5):                                             # more than the 3 tries a failure gets
            app.auto_claim(ScanReport(), held=False, now=1000 + t * 13 * 3600)
        self.assertEqual(app.store.get("claim:steam:3")["tries"], 0)
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("要付費", self.sent()[0]["claim_error"])

    def test_scan_with_the_fake_account_raises_nothing(self):
        """The fake must have everything a scan asks the account for, so a scan doesn't swallow
        an AttributeError (scan() logs and goes on when the sign-in check fails)."""
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        app.steam = FakeAccount()
        app.store.put("steam:login_checked", 0)
        with self.assertNoLogs("nekoradar", level="WARNING"):
            app.check_steam_login(now=10 ** 9)
        rep = app.scan()
        self.assertNotIn("steam", rep.errors)

    def test_a_lost_sign_in_stops_claiming(self):
        from nekoradar.engine import ScanReport
        from nekoradar.steam_account import SteamLoginLost
        app = self.make(CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true"))
        acc = FakeAccount()
        tried = []

        def claim(packageid, appid=None):
            tried.append(packageid)
            raise SteamLoginLost("Steam 不再接受這次登入，請重新登入 Steam")
        acc.claim = claim
        app.steam = acc
        first = Deal(store="steam", id="2", title="Free A", price_final=0, price_original=100, discount_pct=100,
                     free_to_keep=True, extra={"steam_appid": 2, "steam_packageid": 5})
        second = Deal(store="steam", id="4", title="Free B", price_final=0, price_original=100, discount_pct=100,
                      free_to_keep=True, extra={"steam_appid": 4, "steam_packageid": 9})
        app.claimable = lambda: [first, second]
        self.assertEqual(app.auto_claim(ScanReport(), held=False, now=1000), set())
        self.assertEqual(tried, [5])                                     # the second giveaway wasn't tried
        self.assertIsNone(app.store.get("claim:steam:2"))                 # and no failed try was counted
        self.assertFalse(any(x["rule"] == "自動領取失敗" for x in self.sent()))

    def test_off_by_default(self):
        app = self.make()
        app.steam = FakeAccount()
        app.claimable = lambda: 1 / 0
        from nekoradar.engine import ScanReport
        self.assertEqual(app.auto_claim(ScanReport(), held=False), set())


class StoreTest(unittest.TestCase):
    def test_bundles_saved_by_0_1_0_only_reach_rules_that_ask_for_them(self):
        from nekoradar.rules import KIND_RULES_ONLY, Rule
        s = Store(":memory:")
        old = Deal(store="steam", id="bundle5", title="B", kind="bundle", price_final=10, price_original=20,
                   discount_pct=50, ends_at=4_000_000_000, extra={"steam_appid": None, "steam_included_appids": [1, 2]})
        free = Deal(store="steam", id="sub6", title="F", kind="bundle", price_final=0, price_original=20,
                    discount_pct=100, free_to_keep=True, ends_at=4_000_000_000,
                    extra={"steam_appid": None, "steam_included_appids": [3]})
        game = Deal(store="steam", id="7", title="G", discount_pct=50, ends_at=4_000_000_000, extra={"steam_appid": 7})
        s.save_deals("s", [old, free, game], 1)                       # saved as 0.1.0 did: no flag
        loaded = {d.id: d for d in s.active_deals()}
        plain = Rule.from_config({"name": "a", "conditions": [{"field": "discount_pct", "op": ">=", "value": 5}]})
        typed = Rule.from_config({"name": "b", "conditions": [{"field": "kind", "op": "==", "value": "bundle"}]})
        self.assertFalse(plain.matches(loaded["bundle5"]))
        self.assertTrue(typed.matches(loaded["bundle5"]))
        self.assertTrue(plain.matches(loaded["sub6"]))                   # a giveaway reaches every rule
        self.assertNotIn(KIND_RULES_ONLY, loaded["7"].extra)
        self.assertFalse(plain.matches(s.deal("steam:bundle5")))
        s.close()

    def test_loading_keeps_a_flag_already_saved(self):
        from nekoradar.rules import KIND_RULES_ONLY
        s = Store(":memory:")
        # Saved by 0.1.1 with an explicit value that differs from what _load would guess.
        flagged = Deal(store="steam", id="bundle8", title="B", kind="bundle", price_final=10, price_original=20,
                       discount_pct=50, ends_at=4_000_000_000,
                       extra={"steam_appid": None, "steam_included_appids": [1], KIND_RULES_ONLY: False})
        s.save_deals("s", [flagged], 1)
        self.assertIs(s.deal("steam:bundle8").extra[KIND_RULES_ONLY], False)
        self.assertIs(s.active_deals()[0].extra[KIND_RULES_ONLY], False)
        s.close()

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
