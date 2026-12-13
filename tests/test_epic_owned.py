"""Epic 「我已經有了」: a list on this PC of the Epic offers the user already has. Marked offers
fill the same "owned" field Steam fills, so the same rules leave them out; the same product in
another offer is only 「可能已擁有」 and is still announced."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, FakeHttp, fixture

from nekoradar import epic_owned, protocol
from nekoradar.config import load
from nekoradar.engine import App
from nekoradar.epic_owned import EpicOwned
from nekoradar.gui.api import Api
from nekoradar.models import Deal
from nekoradar.sources.epic import parse_feed
from nekoradar.store import Store

CONFIG = """
[settings]
default_notify = ["log"]
sources_off = ["Epic 免費遊戲", "Steam 限時免費", "Steam 特價", "Steam 願望清單", "Steam 指定遊戲"]

[sources.epic]
type = "epic_promotions"

[notifiers.log]
type = "file"
path = "out.jsonl"
format = "jsonl"

[[rules]]
name = "free"
conditions = [{ field = "free_to_keep", op = "==", value = true },
              { field = "owned", op = "!=", value = true }]
"""


def offer(ns="ns1", oid="offer1", title="Game", **kw):
    extra = {"epic_namespace": ns, "epic_offer_id": oid, "epic_slug": "game", "mystery": False,
             "epic_items": kw.pop("items", [[ns, f"item-{oid}"]])}
    extra.update(kw.pop("extra", {}))
    return Deal(store="epic", id=f"{ns}:{oid}", title=title, url="https://store.epicgames.com/zh-Hant/p/game",
                price_final=0, price_original=300, discount_pct=100, free_to_keep=True, extra=extra, **kw)


FEED_URL = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
WINDOW = {"startDate": "2026-12-10T16:00:00.000Z", "endDate": "2099-12-17T16:00:00.000Z",
          "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}


def giveaway_feed():
    """The fixture, with its first two real offers turned into running giveaways and the third
    into an announced one that has not started (the fixture itself only has discounts)."""
    feed = fixture("epic_promotions.json")
    real = [e for e in feed["data"]["Catalog"]["searchStore"]["elements"]
            if e.get("promotions") and (e.get("catalogNs") or {}).get("mappings")]
    for i, e in enumerate(real[:3]):
        now, later = ([{"promotionalOffers": [WINDOW]}], []) if i < 2 else ([], [{"promotionalOffers": [WINDOW]}])
        e["promotions"] = {"promotionalOffers": now, "upcomingPromotionalOffers": later}
    return feed


class ListTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.book = EpicOwned(self.store)

    def tearDown(self):
        self.store.close()

    def test_mark_and_unmark(self):
        d = offer()
        self.assertEqual(self.book.lookup(d), epic_owned.Owned())
        self.assertTrue(self.book.mark(d, now=100))
        self.assertFalse(self.book.mark(d))                       # already marked
        self.assertEqual(self.book.lookup(d), epic_owned.Owned("owned", "manual"))
        self.assertEqual(self.book.manual(), [{"key": "ns1:offer1", "title": "Game", "ts": 100}])
        self.assertTrue(self.book.unmark(d))
        self.assertFalse(self.book.unmark(d))
        self.assertEqual(self.book.lookup(d).state, "")

    def test_the_key_is_the_real_namespace_and_offer_not_the_deal_key(self):
        d = offer()
        d.id = "something-else"
        self.book.mark(d)
        self.assertEqual(list(self.store.get(epic_owned.KV_KEY)["manual"]), ["ns1:offer1"])

    def test_same_namespace_other_offer_is_only_maybe(self):
        self.book.mark(offer(oid="offer1"))
        other = self.book.lookup(offer(oid="offer2"))
        self.assertEqual((other.state, other.source, other.owned, other.maybe), ("maybe", "manual", False, True))
        self.assertEqual(self.book.lookup(offer(ns="ns2", oid="offer1")).state, "")   # same offer id, other product

    def test_a_placeholder_of_an_unannounced_game_cannot_be_marked(self):
        mystery = offer(ns="placeholder", oid="p1", extra={"mystery": True, "epic_slug": ""})
        with self.assertRaises(ValueError):
            self.book.mark(mystery)
        self.assertFalse(self.book.unmark(mystery))
        # ...and even when its namespace is on the list, it is neither owned nor maybe
        self.book.mark(offer(ns="placeholder", oid="p0"))
        self.assertEqual(self.book.lookup(mystery).state, "")
        self.assertIsNone(epic_owned.ids(mystery))

    def test_only_epic_offers_with_plain_ids(self):
        for bad in (Deal(store="steam", id="1", title="S", extra={"epic_namespace": "a", "epic_offer_id": "b"}),
                    offer(ns="a/b"), offer(oid="x y"), offer(ns=""), offer(oid=None), offer(ns="n" * 65)):
            self.assertIsNone(epic_owned.ids(bad))
            with self.assertRaises(ValueError):
                self.book.mark(bad)

    def test_clearing_the_marks_keeps_what_a_library_source_filled_in(self):
        self.book.mark(offer(oid="a"))
        self.book.mark(offer(ns="ns2", oid="b"))
        self.book.set_library([("ns9", "item9")], now=50)
        self.assertEqual(self.book.clear_manual(), 2)
        self.assertEqual(self.book.clear_manual(), 0)
        self.assertEqual(self.book.manual(), [])
        self.assertEqual(self.book.library_info(), {"ts": 50, "count": 1})

    def test_library_section_decides_by_the_offers_catalog_items(self):
        self.assertIsNone(self.book.library_info())
        self.assertEqual(self.book.set_library([("ns1", "base"), ("ns1", "base"), ("bad ns", "x"), ("ns3", "i3")]), 2)
        have = offer(items=[["ns1", "base"]])
        self.assertEqual(self.book.lookup(have), epic_owned.Owned("owned", "library"))
        dlc = offer(oid="dlc", items=[["ns1", "dlc-item"]])            # same product, an item the account lacks
        self.assertEqual(self.book.lookup(dlc).state, "")
        bundle = offer(oid="bundle", items=[["ns1", "base"], ["ns1", "dlc-item"]])
        self.assertEqual(self.book.lookup(bundle), epic_owned.Owned("maybe", "library"))
        old = offer(oid="old", items=[])                                # saved before the items were kept
        self.assertEqual(self.book.lookup(old), epic_owned.Owned("maybe", "library"))
        self.book.clear_library()
        self.assertEqual(self.book.lookup(have).state, "")
        self.assertIsNone(self.book.library_info())

    def test_a_manual_mark_wins_over_the_library(self):
        self.book.set_library([("ns1", "other")])
        d = offer()
        self.book.mark(d)
        self.assertEqual(self.book.lookup(d), epic_owned.Owned("owned", "manual"))

    def test_damaged_saved_state_reads_as_empty(self):
        for junk in ("text", [1, 2], {"manual": [1], "library": "x"}, {"manual": {}, "library": {"items": 3}}):
            self.store.put(epic_owned.KV_KEY, junk)
            self.assertEqual(self.book.lookup(offer()).state, "")
            self.assertEqual(self.book.manual(), [])
            self.assertTrue(self.book.mark(offer()))

    def test_rev_changes_with_the_list(self):
        a = self.book.rev()
        self.book.mark(offer())
        b = self.book.rev()
        self.book.unmark(offer())
        self.assertNotEqual(a, b)
        self.assertIsInstance(b, str)

    def test_set_owned_writes_one_record_line_per_change(self):
        d = offer(title="Fun")
        self.assertTrue(epic_owned.set_owned(self.store, d))
        self.assertFalse(epic_owned.set_owned(self.store, d))
        self.assertTrue(epic_owned.set_owned(self.store, d, False))
        lines = [e["message"] for e in self.store.events()]
        self.assertEqual(lines, ["《Fun》（Epic）：取消已擁有的標記", "《Fun》（Epic）：標記為已擁有，之後不再通知"])
        self.assertEqual(self.store.events()[0]["data"][0]["key"], "epic:ns1:offer1")


class SourceTest(unittest.TestCase):
    def test_the_feed_keeps_each_offers_catalog_items_and_flags_the_placeholder(self):
        deals = parse_feed(fixture("epic_promotions.json"), "epic", "zh-Hant", True)
        real = [d for d in deals if not d.extra["mystery"]]
        mystery = [d for d in deals if d.extra["mystery"]]
        self.assertTrue(real and mystery)
        for d in real:
            self.assertEqual(epic_owned.ids(d), (d.extra["epic_namespace"], d.extra["epic_offer_id"]))
            self.assertTrue(d.extra["epic_items"])
            self.assertTrue(all(len(p) == 2 and all(p) for p in d.extra["epic_items"]))
        for d in mystery:
            self.assertIsNone(epic_owned.ids(d))
        json.dumps([d.to_dict() for d in deals])   # still plain JSON for the database


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.app = App(load(self.dir / "config.toml"), http=FakeHttp(), store=Store(":memory:"))
        self.app.http.routes[FEED_URL] = giveaway_feed()
        protocol._registered = False

    def tearDown(self):
        protocol._registered = None
        self.app.store.close()
        self.tmp.cleanup()

    def sent(self):
        p = self.dir / "out.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def free(self):
        return [d for d in parse_feed(giveaway_feed(), "epic", "zh-Hant", True) if d.free_to_keep]

    def test_values_fill_the_same_owned_field_steam_fills(self):
        d = offer()
        v = self.app.values(d)
        self.assertEqual((v["owned"], v["owned_maybe"], v["owned_source"], v["epic_markable"]), (False, False, "", True))
        self.app.epic_owned.mark(d)
        v = self.app.values(d)
        self.assertEqual((v["owned"], v["owned_maybe"], v["owned_source"]), (True, False, "manual"))
        v = self.app.values(offer(oid="offer2"))
        self.assertEqual((v["owned"], v["owned_maybe"], v["owned_source"]), (False, True, "manual"))
        mystery = self.app.values(offer(extra={"mystery": True}))
        self.assertEqual((mystery["owned"], mystery["epic_markable"]), (None, False))
        self.assertNotIn("epic_markable", self.app.values(Deal(store="steam", id="1", title="S")))

    def test_a_marked_giveaway_is_not_announced_the_others_are(self):
        frees = [d for d in self.free() if epic_owned.ids(d) and not d.upcoming]
        self.assertEqual(len(frees), 2)
        self.app.epic_owned.mark(frees[0])
        self.app.scan()
        keys = {x["key"] for x in self.sent()}
        self.assertNotIn(frees[0].key, keys)
        self.assertIn(frees[1].key, keys)

    def test_maybe_owned_is_still_announced_and_says_so(self):
        target = next(d for d in self.free() if epic_owned.ids(d))
        ns = target.extra["epic_namespace"]
        self.app.epic_owned.mark(offer(ns=ns, oid="an-earlier-giveaway"))
        self.app.scan()
        hit = next(x for x in self.sent() if x["key"] == target.key)
        self.assertEqual((hit["owned"], hit["owned_maybe"]), (False, True))

    def test_marking_an_upcoming_giveaway_keeps_it_quiet_when_it_starts(self):
        upcoming = next(d for d in self.free() if d.upcoming and epic_owned.ids(d))
        self.app.scan()
        self.assertIn(upcoming.key, {x["key"] for x in self.sent()})     # announced as 「即將免費」
        before = len(self.sent())

        def started():
            feed = giveaway_feed()
            for e in feed["data"]["Catalog"]["searchStore"]["elements"]:
                if e.get("id") == upcoming.extra["epic_offer_id"]:
                    e["promotions"] = {"promotionalOffers": [{"promotionalOffers": [WINDOW]}],
                                       "upcomingPromotionalOffers": []}
            return feed

        self.app.epic_owned.mark(upcoming)
        self.app.http.routes[FEED_URL] = started()
        self.app.scan()
        self.assertFalse([x for x in self.sent()[before:] if x["key"] == upcoming.key])
        self.app.epic_owned.unmark(upcoming)                              # without the mark it would be news
        self.app.scan()
        self.assertTrue([x for x in self.sent()[before:] if x["key"] == upcoming.key])

    def test_the_notification_link_is_only_offered_while_the_link_type_is_registered(self):
        d = offer()
        self.assertNotIn("mark_owned_url", self.app.values(d))
        protocol._registered = True
        self.assertEqual(self.app.values(d)["mark_owned_url"], "nekoradar://epic-owned/ns1/offer1")
        self.assertNotIn("mark_owned_url", self.app.values(Deal(**{**d.to_dict(), "free_to_keep": False})))
        self.app.epic_owned.mark(d)
        self.assertNotIn("mark_owned_url", self.app.values(d))


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.app = App(load(self.dir / "config.toml"), http=FakeHttp(), store=Store(":memory:"))
        self.app.scan(dry_run=True)
        ctl = mock.Mock(require_app=lambda: self.app, app=self.app, raw={}, scanning=False, progress={},
                        last_scan=None, config_error=None, store=self.app.store)
        self.api = Api(ctl)
        self.deal = next(d for d in self.app.store.active_deals() if epic_owned.ids(d))

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def test_mark_unmark_status_and_clear(self):
        self.assertEqual(self.api.epic_set_owned(self.deal.key), {"ok": True, "owned": True})
        st = self.api.epic_owned_status()
        self.assertEqual([m["title"] for m in st["manual"]], [self.deal.title])
        self.assertIsNone(st["library"])
        row = next(r for r in self.api.deals()["deals"] if r["key"] == self.deal.key)
        self.assertTrue(row["owned"])
        self.assertEqual(self.api.epic_set_owned(self.deal.key, False), {"ok": True, "owned": False})
        self.api.epic_set_owned(self.deal.key)
        self.assertEqual(self.api.epic_owned_clear(), {"removed": 1})
        self.assertEqual(self.api.epic_owned_status()["manual"], [])
        self.assertIn("清除了 1 筆 Epic 已擁有紀錄", [e["message"] for e in self.app.store.events()])

    def test_refuses_what_is_not_a_saved_epic_offer(self):
        self.app.store.save_deals("x", [Deal(store="steam", id="5", title="S")])
        mystery = next(d for d in self.app.store.active_deals() if d.extra.get("mystery"))
        for key in ("epic:nope:nope", "steam:5", "", None, mystery.key):
            self.assertIn("error", self.api.epic_set_owned(key), key)
        self.assertEqual(self.app.epic_owned.manual(), [])

    def test_state_carries_the_list_revision(self):
        before = self.api.state()["epic_owned_rev"]
        self.api.epic_set_owned(self.deal.key)
        self.assertNotEqual(self.api.state()["epic_owned_rev"], before)


class LinkTest(unittest.TestCase):
    """The nekoradar: link behind a notification's button."""

    def setUp(self):
        self.store = Store(":memory:")
        self.deal = offer(ns="abc123", oid="def456", title="Linked")
        self.store.save_deals("epic", [self.deal, offer(ns="mys", oid="tery", extra={"mystery": True})])
        self.told = []

    def tearDown(self):
        self.store.close()

    def test_parse_accepts_only_the_one_action(self):
        self.assertEqual(protocol.parse("nekoradar://epic-owned/abc123/def456"), ("abc123", "def456"))
        self.assertEqual(protocol.parse("NekoRadar://epic-owned/abc123/def456/"), ("abc123", "def456"))
        self.assertEqual(protocol.parse(protocol.mark_url("a-b_c", "D9")), ("a-b_c", "D9"))
        for bad in ("nekoradar://epic-owned/abc", "nekoradar://epic-owned/a/b/c", "nekoradar://quit",
                    "nekoradar://epic-owned/a b/c", "nekoradar://epic-owned/a/b?x=1", "nekoradar://epic-owned/../b",
                    "nekoradar://epic-owned/a/b\" --debug", "nekoradar://epic-owned/a%2Fb/c", "https://x/a/b",
                    "nekoradar://epic-owned/" + "a" * 65 + "/b", "", "nekoradar:", None, 5):
            self.assertIsNone(protocol.parse(bad), bad)
        self.assertTrue(protocol.is_link("nekoradar://anything"))
        self.assertFalse(protocol.is_link("--minimized"))

    def test_the_link_marks_a_saved_offer_and_says_so(self):
        code = protocol.handle("nekoradar://epic-owned/abc123/def456", self.store, lambda *a: self.told.append(a))
        self.assertEqual(code, 0)
        self.assertEqual(EpicOwned(self.store).lookup(self.deal).state, "owned")
        self.assertIn("Linked", self.told[0][0])
        protocol.handle("nekoradar://epic-owned/abc123/def456", self.store, lambda *a: self.told.append(a))
        self.assertIn("之前就標記過了", self.told[1][0])
        self.assertEqual(len(EpicOwned(self.store).manual()), 1)

    def test_unknown_offers_placeholders_and_junk_change_nothing(self):
        tell = lambda *a: self.told.append(a)  # noqa: E731
        self.assertEqual(protocol.handle("nekoradar://epic-owned/not/saved", self.store, tell), 3)
        self.assertEqual(protocol.handle("nekoradar://epic-owned/mys/tery", self.store, tell), 3)
        self.assertEqual(protocol.handle("nekoradar://quit", self.store, tell), 2)
        self.assertEqual(protocol.handle("nekoradar://epic-owned/abc123/def456;calc", self.store, tell), 2)
        self.assertEqual(EpicOwned(self.store).manual(), [])
        self.assertEqual(self.store.events(), [])

    def test_the_registered_command_passes_the_link_as_one_quoted_argument(self):
        self.assertTrue(protocol.command().endswith(' "%1"'))
        self.assertNotIn("--minimized", protocol.command())

    def test_starting_the_app_with_a_link_marks_and_leaves_without_a_window(self):
        from nekoradar.gui import app as gui
        with mock.patch.object(protocol, "handle", return_value=0) as handle, \
                mock.patch.object(gui, "_setup_logging"), \
                mock.patch.object(gui, "_single_instance", side_effect=AssertionError("must not start the app")):
            self.assertEqual(gui.main(["nekoradar://epic-owned/abc123/def456"]), 0)
        handle.assert_called_once_with("nekoradar://epic-owned/abc123/def456")

    def test_the_uninstaller_removes_the_link_type(self):
        self.assertIn(r"Software\Classes\nekoradar", (ROOT / "installer.iss").read_text(encoding="utf-8"))


class NotificationTest(unittest.TestCase):
    URL = "nekoradar://epic-owned/ns1/offer1"

    def toast(self):
        from nekoradar.notifiers.toast import WindowsToast
        return WindowsToast("w", {"type": "windows_toast"}, None)

    def test_one_giveaway_gets_the_plain_button(self):
        v = {"key": "epic:ns1:offer1", "title": "Game", "url": "u", "mark_owned_url": self.URL}
        one = self.toast().build_batch([("free", [v], "")])
        self.assertEqual(one[0]["actions"], [{"label": "我已經有了", "url": self.URL}])

    def test_several_giveaways_get_a_named_button_each_up_to_three(self):
        items = [{"key": f"k{i}", "title": f"A very long game title number {i}", "url": "u",
                  "mark_owned_url": f"nekoradar://epic-owned/ns/o{i}"} for i in range(5)]
        items.insert(1, {"key": "steam:1", "title": "Steam game", "url": "u"})
        many = self.toast().build_batch([("free", items, "")])
        self.assertEqual([a["url"] for a in many[0]["actions"]], [f"nekoradar://epic-owned/ns/o{i}" for i in range(3)])
        self.assertTrue(all(a["label"].startswith("已有：A very long") and len(a["label"]) <= 17
                            for a in many[0]["actions"]))

    def test_no_button_without_a_proper_mark_link(self):
        for v in ({"key": "a", "title": "A", "url": "u"},
                  {"key": "a", "title": "A", "url": "u", "mark_owned_url": "https://evil.example/x"},
                  {"key": "a", "title": "A", "url": "u", "mark_owned_url": None}):
            self.assertNotIn("actions", self.toast().build_batch([("free", [v], "")])[0])

    def test_maybe_owned_is_said_in_the_toast_and_on_discord(self):
        v = {"key": "a", "title": "A", "url": "u", "owned_maybe": True, "price_text": "免費"}
        self.assertIn("可能已擁有", self.toast().build_batch([("free", [v], "")])[0]["body"])
        from nekoradar.notifiers.discord import DiscordWebhook
        d = DiscordWebhook("d", {"type": "discord_webhook", "url": "https://discord.com/api/webhooks/1/x"}, None)
        fields = {f["name"]: f["value"] for f in d.embed("free", {**v, "store": "epic", "price_final": 0})["fields"]}
        self.assertEqual(fields["收藏庫"], "可能已擁有")
        fields = {f["name"]: f["value"] for f in d.embed("free", {**v, "owned": True, "store": "epic"})["fields"]}
        self.assertEqual(fields["收藏庫"], "已擁有")

    def test_the_script_escapes_button_text_and_links(self):
        from nekoradar.notifiers.toast import PS_SCRIPT
        self.assertIn("(& $e $a.label)", PS_SCRIPT)
        self.assertIn("(& $e $a.url)", PS_SCRIPT)

    def test_a_plain_notification_has_no_link(self):
        t = self.toast()
        with mock.patch.object(t, "_show") as show:
            t.show_plain("T", "B")
        show.assert_called_once_with([{"title": "T", "body": "B", "url": "", "image": ""}])


class WindowTest(unittest.TestCase):
    def test_the_badge_says_where_owned_comes_from(self):
        import jsrun
        if not jsrun.NODE:
            self.skipTest("Node.js is not installed")
        out = jsrun.call([jsrun.function("ownedText")], "ownedText", [
            [{"store": "steam", "owned": True}],
            [{"store": "epic", "owned": True, "owned_source": "manual"}],
            [{"store": "epic", "owned": True, "owned_source": "library"}]])
        self.assertEqual(out, ["✓ 已在收藏庫", "✓ 你標記了已擁有", "✓ 已在 Epic 收藏庫"])

    def test_the_window_offers_mark_unmark_and_clear(self):
        js = (ROOT / "nekoradar" / "gui" / "web" / "app.js").read_text(encoding="utf-8")
        for needed in ('"epic_set_owned"', '"epic_owned_clear"', '"epic_owned_status"', "我已經有了", "取消標記",
                       "清除 Epic 已擁有紀錄", "可能已擁有"):
            self.assertIn(needed, js)


if __name__ == "__main__":
    unittest.main()
