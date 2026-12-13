"""Epic's placeholder feed entries (the holiday "mystery game" slots): recognized, their real
offer looked up from the public product content, and the store page when that can't be found.
Also: an aborted try is tried again, and the one local diagnostic of an unrecognized checkout
page. The feed fixture is the shape Epic served on 2026-12-13, cut down. Nothing here talks to Epic."""
import logging
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the repo on sys.path)
from helpers import ROOT, FakeHttp, fixture

from nekoradar import epic_claim
from nekoradar.engine import App
from nekoradar.epic_claim import driver as drv
from nekoradar.epic_claim import playwright_driver as pwd
from nekoradar.net import HttpError
from nekoradar.sources import Context
from nekoradar.sources import epic as src
from nekoradar.store import Store
from test_epic_claim import FakeDriver, Harness, Matching, make_app

FEED_URL = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
CONTENT_URL = "https://store-content.ak.epicgames.com/api/"
FEED_NS, FEED_ID = "d5241c76f178492ea1540fce45616757", "641526672f1141f68b0c0d2ae293e523"
REAL_NS, REAL_OFFER = "0c05e0889c3e42a4be1d81077d6e653a", "8181b8c334854d65b3e021aa2380dd67"
HOME_OFFER = "903fd2fa644c463e859c99f5955fbb7d"
STORE_PAGE = "https://store.epicgames.com/zh-Hant/p/skull-and-bones--deluxe-edition"
TITLE = "Skull and Bones Deluxe Edition"
SECRET = "EPIC_SSO_TOKEN_SHOULD_NEVER_LEAK"


def feed():
    return fixture("epic_placeholder_feed.json")


def product():
    return fixture("epic_product_skull_and_bones.json")


def skull(resolved=False):
    """Today's giveaway as the feed gives it; resolved=True: after its real offer was looked up."""
    [d] = [d for d in src.parse_feed(feed(), "epic", "zh-Hant", True) if d.title == TITLE]
    if resolved:
        d.extra.update(epic_namespace=REAL_NS, epic_offer_id=REAL_OFFER, epic_resolved=True)
    return d


def now_for(deal):
    return deal.starts_at + 3600


def not_found(url="https://store-content.ak.epicgames.com/api/x"):
    return HttpError(url, 404, "Not Found")


class PlaceholderTest(unittest.TestCase):
    def test_the_placeholder_is_recognized_and_its_ids_are_not_used(self):
        d = skull()
        self.assertTrue(d.extra["epic_placeholder"])
        self.assertIsNone(d.extra["epic_namespace"])
        self.assertIsNone(d.extra["epic_offer_id"])
        self.assertEqual((d.extra["epic_product"], d.extra["epic_page"]), ("skull-and-bones", "deluxe-edition"))
        self.assertEqual(d.url, STORE_PAGE)
        self.assertEqual(d.id, f"{FEED_NS}:{FEED_ID}")   # still the feed's own key, for dedupe
        self.assertTrue(d.free_to_keep and not d.upcoming and not d.extra["mystery"])
        self.assertFalse(epic_claim.claimable(d))
        self.assertTrue(epic_claim.unresolved(d))
        self.assertEqual(epic_claim.offer_key(d), "")

    def test_the_unrevealed_mystery_game_is_still_a_mystery(self):
        [d] = [d for d in src.parse_feed(feed(), "epic", "zh-Hant", True) if d.title != TITLE]
        self.assertTrue(d.extra["mystery"] and d.extra["epic_placeholder"] and d.upcoming)
        self.assertEqual((d.extra["epic_product"], d.extra["epic_page"]), ("", ""))
        self.assertFalse(epic_claim.claimable(d) or epic_claim.unresolved(d))

    def test_ordinary_offers_keep_their_own_ids(self):
        elements = fixture("epic_promotions.json")["data"]["Catalog"]["searchStore"]["elements"]
        ordinary = [e for e in elements if (e.get("seller") or {}).get("name") != src.TEST_SELLER]
        self.assertGreater(len(ordinary), 3)
        for e in ordinary:
            self.assertFalse(src.is_placeholder(e), e.get("title"))
        titles = {e["title"] for e in ordinary}
        kept = [d for d in src.parse_feed(fixture("epic_promotions.json"), "epic", "zh-Hant", True) if d.title in titles]
        self.assertTrue(kept)
        for d in kept:
            self.assertFalse(d.extra["epic_placeholder"])
            self.assertEqual(d.id, f"{d.extra['epic_namespace']}:{d.extra['epic_offer_id']}")

    def test_one_sign_alone_is_not_a_placeholder(self):
        real = {"isCodeRedemptionOnly": False, "seller": {"name": "Ubisoft"},
                "catalogNs": {"mappings": [{"pageSlug": "x", "pageType": "productHome"}]},
                "categories": [{"path": "freegames"}, {"path": "games"}]}
        self.assertFalse(src.is_placeholder(real))
        for one in ({"isCodeRedemptionOnly": True}, {"seller": {"name": src.TEST_SELLER}},
                    {"catalogNs": {"mappings": []}}, {"categories": [{"path": "freegames/vaulted"}]}):
            self.assertFalse(src.is_placeholder({**real, **one}), one)
        self.assertTrue(src.is_placeholder({**real, "isCodeRedemptionOnly": True, "seller": {"name": src.TEST_SELLER}}))
        self.assertTrue(src.is_placeholder({**real, "catalogNs": {"mappings": []},
                                            "categories": [{"path": "freegames/vaulted"}]}))

    def test_split_slug(self):
        for text, want in {"skull-and-bones--deluxe-edition": ("skull-and-bones", "deluxe-edition"),
                           "some-game/home": ("some-game", ""), "some-game": ("some-game", ""),
                           "some-game/gold-edition": ("some-game", "gold-edition"),
                           "[]": ("", ""), "": ("", ""), None: ("", ""), 5: ("", ""),
                           "a--b--c": ("", ""), "../x--y": ("", ""), "a--b/c": ("", ""),
                           "a?b=1--c": ("", "")}.items():
            self.assertEqual(src.split_slug(text), want, text)


class LookupTest(unittest.TestCase):
    def test_find_offer_takes_the_page_the_slug_names(self):
        self.assertEqual(src.find_offer(product(), "deluxe-edition"), (REAL_NS, REAL_OFFER))
        self.assertEqual(src.find_offer(product(), ""), (REAL_NS, HOME_OFFER))
        self.assertIsNone(src.find_offer(product(), "gold-edition"))   # never another edition instead

    def test_find_offer_refuses_other_shapes(self):
        def changed(**offer):
            p = product()
            [page] = [x for x in p["pages"] if x["_slug"] == "deluxe-edition"]
            page["offer"] = {**page["offer"], **offer}
            return p
        self.assertIsNone(src.find_offer(changed(hasOffer=False), "deluxe-edition"))
        self.assertIsNone(src.find_offer(changed(id="x/../y"), "deluxe-edition"))
        self.assertIsNone(src.find_offer(changed(namespace=None), "deluxe-edition"))
        self.assertIsNone(src.find_offer(changed(id=123), "deluxe-edition"))
        for bad in (None, [], "text", {}, {"pages": "x"}, {"pages": [None, 3]},
                    {"pages": [{"_slug": "deluxe-edition"}]}, {"pages": [{"_slug": "deluxe-edition", "offer": "x"}]}):
            self.assertIsNone(src.find_offer(bad, "deluxe-edition"), bad)

    def test_find_offer_reads_a_product_with_one_page(self):
        one = {"_slug": "home", "type": "productHome", "offer": {"namespace": REAL_NS, "id": HOME_OFFER}}
        self.assertEqual(src.find_offer(one, ""), (REAL_NS, HOME_OFFER))

    def test_lookup_found(self):
        http = FakeHttp({CONTENT_URL: product()})
        self.assertEqual(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"), (REAL_NS, REAL_OFFER))
        self.assertEqual(http.gets, [(CONTENT_URL + "zh-Hant/content/products/skull-and-bones", None)])

    def test_lookup_404_tries_english_then_gives_up(self):
        http = FakeHttp({CONTENT_URL: not_found()})
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            self.assertIsNone(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"))
        self.assertEqual([u for u, _ in http.gets], [CONTENT_URL + "zh-Hant/content/products/skull-and-bones",
                                                     CONTENT_URL + "en-US/content/products/skull-and-bones"])

    def test_lookup_404_in_one_language_only(self):
        http = FakeHttp({CONTENT_URL + "zh-Hant/": not_found(), CONTENT_URL + "en-US/": product()})
        self.assertEqual(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"), (REAL_NS, REAL_OFFER))

    def test_lookup_wrong_shape_or_network_trouble(self):
        for answer in ({"error": True, "message": "Page was not found"}, [], {"pages": []},
                       HttpError("https://store-content.ak.epicgames.com/x", 503, "busy"),
                       HttpError("https://store-content.ak.epicgames.com/x", None, "timed out", kind="timeout"),
                       ValueError("not json")):
            http = FakeHttp({CONTENT_URL: answer})
            with self.assertLogs("nekoradar.source.epic", logging.WARNING):
                self.assertIsNone(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"), answer)
            self.assertEqual(len(http.gets), 1)   # only "no such page" is worth asking in English

    def test_lookup_never_asks_for_something_that_is_not_a_slug(self):
        http = FakeHttp({})
        for bad in ("", "../x", "a/b", "a?b"):
            self.assertIsNone(src.resolve_offer(http, "zh-Hant", bad, ""))
        self.assertEqual(http.gets, [])

    def test_the_locale_cannot_change_the_address(self):
        http = FakeHttp({CONTENT_URL: product()})
        src.resolve_offer(http, "../../x?y", "skull-and-bones", "deluxe-edition")
        self.assertEqual(http.gets[0][0], CONTENT_URL + "..%2F..%2Fx%3Fy/content/products/skull-and-bones")

    def source(self, content):
        http = FakeHttp({FEED_URL: feed(), CONTENT_URL: content})
        store = Store(":memory:")
        self.addCleanup(store.close)
        return src.EpicPromotions("epic", {}, Context(http, store, {})), http

    def test_fetch_puts_the_real_offer_in_extra(self):
        source, http = self.source(product())
        [d] = [d for d in source.fetch() if d.title == TITLE]
        self.assertEqual((d.extra["epic_namespace"], d.extra["epic_offer_id"]), (REAL_NS, REAL_OFFER))
        self.assertTrue(d.extra["epic_resolved"] and d.extra["epic_placeholder"])
        self.assertTrue(epic_claim.claimable(d))
        self.assertEqual(epic_claim.checkout_url(d), f"https://store.epicgames.com/purchase?offers=1-{REAL_NS}-{REAL_OFFER}")
        # one lookup: the unrevealed, upcoming mystery game has no page to ask about
        self.assertEqual(len([u for u, _ in http.gets if u.startswith(CONTENT_URL)]), 1)

    def test_fetch_without_an_answer_leaves_no_offer(self):
        source, _ = self.source(not_found())
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            deals = source.fetch()
        [d] = [d for d in deals if d.title == TITLE]
        self.assertTrue(epic_claim.unresolved(d))
        self.assertNotIn("epic_resolved", d.extra)
        self.assertEqual(d.url, STORE_PAGE)
        self.assertEqual(len(deals), 2)   # the feed itself is still shown


class NoOfferTest(unittest.TestCase):
    """The real offer wasn't found: no try, the user goes to the store page."""

    def test_manual_with_the_store_page_and_no_checkout_address(self):
        h = Harness(self)
        d = skull()
        [r] = h.claimer.run([d], now_for(d))
        self.assertEqual((r.outcome, r.reason), (epic_claim.MANUAL, "找不到可以直接結帳的商品，請到商店頁手動領取"))
        self.assertTrue(r.tell and r.store_page)
        self.assertEqual(r.url, STORE_PAGE)
        self.assertEqual(h.opened_urls, [STORE_PAGE])
        self.assertEqual((h.made, h.driver.opened), (0, []))   # Edge isn't even started
        text = repr(h.store.events()) + r.reason + r.url
        self.assertNotIn("改版", text)
        self.assertNotIn("purchase", text)
        self.assertNotIn(FEED_ID, r.url)

    def test_told_once_and_no_try_is_counted(self):
        h = Harness(self, driver=Matching())
        d = skull()
        now = now_for(d)
        h.claimer.run([d], now)
        [again] = h.claimer.run([d], now + 600)
        self.assertFalse(again.tell)
        self.assertEqual(len(h.opened_urls), 1)
        self.assertNotIn("day", h.store.get(epic_claim.MARK + d.key))
        # the same day the offer is found: claimed at once, not tomorrow
        [r] = h.claimer.run([skull(resolved=True)], now + 1200)
        self.assertEqual(r.outcome, epic_claim.CLAIMED)
        self.assertEqual(h.driver.opened, [(REAL_NS, REAL_OFFER)])

    def test_command_line_gets_the_store_page_too(self):
        h = Harness(self)
        d = skull()
        [r] = h.claimer.run([d], now_for(d), interactive=False)
        self.assertEqual((r.outcome, r.url, r.reason), (epic_claim.MANUAL, STORE_PAGE, epic_claim.NO_OFFER))
        self.assertEqual(h.opened_urls, [])
        self.assertEqual(h.claimer.run([d], now_for(d) + 60, interactive=False), [])   # told once

    def test_does_not_need_the_profile(self):
        h = Harness(self)
        d = skull()
        with epic_claim.BUSY:   # the sign-in window is open
            [r] = h.claimer.run([d], now_for(d))
        self.assertEqual(r.url, STORE_PAGE)
        self.assertFalse(h.claimer.paused)

    def test_mixed_with_a_claimable_one(self):
        from test_epic_claim import giveaway
        h = Harness(self, driver=Matching())
        d = skull()
        results = h.claimer.run([d, giveaway(ends_at=d.ends_at)], now_for(d))
        self.assertEqual([r.outcome for r in results], [epic_claim.MANUAL, epic_claim.CLAIMED])
        self.assertEqual(len(h.driver.opened), 1)

    def test_ordinary_offers_with_bad_ids_are_still_left_alone(self):
        from test_epic_claim import giveaway
        h = Harness(self)
        self.assertEqual(h.claimer.run([giveaway(extra={"epic_namespace": "x/../y", "epic_offer_id": "b"})],
                                       1_800_000_000), [])


class ResolvedTest(unittest.TestCase):
    def test_claims_the_real_offer(self):
        h = Harness(self, driver=Matching())
        d = skull(resolved=True)
        [r] = h.claimer.run([d], now_for(d))
        self.assertEqual(r.outcome, epic_claim.CLAIMED)
        self.assertEqual(h.driver.opened, [(REAL_NS, REAL_OFFER)])
        self.assertEqual(h.store.get(epic_claim.MARK + d.key)["offer"], f"{REAL_NS}-{REAL_OFFER}")

    def test_no_button_on_a_looked_up_offer_is_not_called_a_redesign(self):
        page = drv.PageState(drv.UNKNOWN, missing=drv.MISSING_BUTTON, diagnostic="epic-checkout-diagnostic.txt")
        h = Harness(self, driver=FakeDriver(page=page))
        d = skull(resolved=True)
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            [r] = h.claimer.run([d], now_for(d))
        self.assertEqual((r.outcome, r.url), (epic_claim.MANUAL, STORE_PAGE))
        self.assertTrue(r.store_page)
        self.assertIn("請到商店頁手動領取", r.reason)
        self.assertEqual(h.opened_urls, [STORE_PAGE])
        events = repr(h.store.events())
        self.assertNotIn("改版", r.reason + events)
        self.assertIn("epic-checkout-diagnostic.txt", events)

    def test_no_total_on_a_looked_up_offer_is_still_a_redesign(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.UNKNOWN, missing=drv.MISSING_TOTAL)))
        d = skull(resolved=True)
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            [r] = h.claimer.run([d], now_for(d))
        self.assertIn("改版", r.reason)
        self.assertFalse(r.store_page)

    def test_redesign_event_names_the_diagnostic(self):
        from test_epic_claim import giveaway
        page = drv.PageState(drv.UNKNOWN, missing=drv.MISSING_BUTTON, diagnostic="epic-checkout-diagnostic.txt")
        h = Harness(self, driver=FakeDriver(page=page))
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            h.claimer.run([giveaway()], 1_800_000_000)
        [e] = [e for e in h.store.events() if e["kind"] == "epic" and "改版" in e["message"]]
        self.assertIn("epic-checkout-diagnostic.txt（只在這台電腦）", e["message"])


class AbortedRetryTest(unittest.TestCase):
    """"The total isn't 0" stops that try only: nothing was ordered, so it may be tried again."""

    def paid(self):
        return FakeDriver(page=drv.PageState(drv.READY, offer=f"{REAL_NS}-{REAL_OFFER}", total=268.0))

    def test_not_recorded_as_done_and_tried_again_the_next_day(self):
        h = Harness(self, driver=self.paid())
        d = skull(resolved=True)
        now = now_for(d)
        [r] = h.claimer.run([d], now)
        self.assertEqual(r.outcome, epic_claim.ABORTED)
        mark = h.store.get(epic_claim.MARK + d.key)
        self.assertNotIn("done", mark)
        self.assertEqual((mark["outcome"], mark["offer"]), (epic_claim.ABORTED, f"{REAL_NS}-{REAL_OFFER}"))
        self.assertEqual(h.claimer.run([d], now + 3600), [])        # once a day
        [again] = h.claimer.run([d], now + 86400)
        self.assertEqual(again.outcome, epic_claim.ABORTED)
        self.assertFalse(again.tell)                                # told once
        self.assertEqual((len(h.driver.opened), h.driver.ordered, h.opened_urls), (2, 0, []))

    def test_tried_again_at_once_when_the_offer_was_corrected(self):
        h = Harness(self, driver=self.paid())
        wrong = skull(resolved=True)
        wrong.extra["epic_offer_id"] = HOME_OFFER   # matched to the standard edition by mistake
        now = now_for(wrong)
        h.driver.page = drv.PageState(drv.READY, offer=f"{REAL_NS}-{HOME_OFFER}", total=1790.0)
        [r] = h.claimer.run([wrong], now)
        self.assertEqual(r.outcome, epic_claim.ABORTED)
        h.driver.page = drv.PageState(drv.READY, offer=f"{REAL_NS}-{REAL_OFFER}", total=0.0)
        [r] = h.claimer.run([skull(resolved=True)], now + 600)      # same day, the right offer now
        self.assertEqual(r.outcome, epic_claim.CLAIMED)
        self.assertEqual(h.driver.opened, [(REAL_NS, HOME_OFFER), (REAL_NS, REAL_OFFER)])

    def test_records_of_the_version_that_tried_the_placeholder(self):
        d = skull(resolved=True)
        now = now_for(d)
        today = epic_claim._day(now)
        for old in ({"ends_at": d.ends_at, "day": today, "outcome": epic_claim.MANUAL, "told": True},
                    {"ends_at": d.ends_at, "day": today, "done": True, "outcome": epic_claim.ABORTED, "told": True}):
            h = Harness(self, driver=Matching())
            h.store.put(epic_claim.MARK + d.key, old)
            [r] = h.claimer.run([d], now)
            self.assertEqual(r.outcome, epic_claim.CLAIMED, old)

    def test_an_old_done_aborted_record_of_an_ordinary_offer_waits_for_tomorrow(self):
        from test_epic_claim import NOW, giveaway
        h = Harness(self, driver=Matching())
        g = giveaway()
        h.store.put(epic_claim.MARK + g.key, {"ends_at": g.ends_at, "day": epic_claim._day(NOW), "done": True,
                                              "outcome": epic_claim.ABORTED, "told": True})
        self.assertEqual(h.claimer.run([g], NOW), [])
        [r] = h.claimer.run([g], NOW + 86400)
        self.assertEqual(r.outcome, epic_claim.CLAIMED)

    def test_unsure_and_claimed_stay_final_even_when_the_offer_changes(self):
        d = skull(resolved=True)
        now = now_for(d)
        for outcome in (epic_claim.UNSURE, epic_claim.CLAIMED, epic_claim.OWNED):
            h = Harness(self, driver=Matching())
            h.store.put(epic_claim.MARK + d.key, {"ends_at": d.ends_at, "day": "2000-01-01", "done": True,
                                                  "outcome": outcome, "offer": f"{REAL_NS}-{HOME_OFFER}"})
            self.assertEqual(h.claimer.run([d], now), [], outcome)
            self.assertEqual(h.driver.ordered, 0)

    def test_the_notice_no_longer_says_never(self):
        tmpl = App.EPIC_NOTICES[epic_claim.ABORTED][1]
        self.assertNotIn("不會再自動試", tmpl)
        self.assertIn("明天會再自動試一次", tmpl)
        self.assertIn("沒有下訂單", tmpl)


class EngineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.now = now_for(skull())

    def app(self, content, **kw):
        app = make_app(self, self.home, **kw)
        app.http.routes = {FEED_URL: feed(), CONTENT_URL: content}
        return app

    def test_scan_without_the_real_offer_sends_the_store_page(self):
        from nekoradar.notifiers import render
        from nekoradar.notifiers.toast import WindowsToast
        made, seen = [], []
        app = self.app(not_found())
        app.epic.driver_factory = lambda: made.append(1) or FakeDriver()
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            report = app.scan(now=self.now, progress=lambda stage, info: seen.append(info.get("text")))
        [(label, items, template)] = [s for s in app.notifiers["out"].sent if s[0].startswith("Epic")]
        self.assertEqual(label, "Epic 需要手動領取")
        [item] = items
        self.assertEqual(render(template, item), f"{TITLE}：沒有自動領到，找不到可以直接結帳的商品，請到商店頁手動領取。"
                                                 f"商店頁：{STORE_PAGE}")
        self.assertEqual(item["url"], STORE_PAGE)
        self.assertEqual((app.opened, made), ([STORE_PAGE], []))
        self.assertNotIn("正在自動領取 Epic 限免…", seen)
        self.assertEqual(report.errors[f"claim:{TITLE}"], epic_claim.NO_OFFER)
        everything = repr(app.notifiers["out"].sent) + repr(app.store.events()) + repr(report.errors)
        for word in ("改版", "purchase?offers", "下訂單"):
            self.assertNotIn(word, everything)
        self.assertNotIn(FEED_ID, item["url"] + item["url_text"])
        t = WindowsToast("w", {"type": "windows_toast"}, None, Path("."))
        [shown] = t.build(label, items, template)
        self.assertTrue(shown["body"].endswith("請到商店頁手動領取。點這則通知打開商店頁。"), shown["body"])
        self.assertEqual(shown["url"], STORE_PAGE)
        app.scan(now=self.now + 60)   # told once, the tab opened once
        self.assertEqual(len([s for s in app.notifiers["out"].sent if s[0].startswith("Epic")]), 1)
        self.assertEqual(len(app.opened), 1)

    def test_scan_with_the_real_offer_claims_it(self):
        driver = Matching()
        app = self.app(product())
        app.epic.driver_factory = lambda: driver
        report = app.scan(now=self.now)
        self.assertEqual(report.claimed, [TITLE])
        self.assertEqual(driver.opened, [(REAL_NS, REAL_OFFER)])
        self.assertEqual(app.opened, [])

    def test_the_real_claimer_keeps_diagnostics_in_the_data_folder(self):
        import inspect
        self.assertIn("data_dir=config.resolve(s[\"data_dir\"])", inspect.getsource(App.__init__))
        seen = {}
        claimer = epic_claim.EpicClaimer(None, {}, data_dir=Path(self.home) / "data")
        real = epic_claim._default_driver
        epic_claim._default_driver = lambda diagnostics=None: seen.setdefault("folder", diagnostics)
        self.addCleanup(setattr, epic_claim, "_default_driver", real)
        claimer.driver_factory()
        self.assertEqual(seen["folder"], Path(self.home) / "data")


class FakeLocator:
    def __init__(self, buttons):
        self.buttons = buttons

    def count(self):
        return len(self.buttons)

    def nth(self, i):
        return FakeLocator([self.buttons[i]])

    def is_visible(self):
        return self.buttons[0][1]

    def inner_text(self, timeout=None):
        return self.buttons[0][0]


class FakeFrame:
    def __init__(self, url, buttons=()):
        self.url = url
        self.buttons = list(buttons)

    def get_by_role(self, role):
        assert role == "button"
        return FakeLocator(self.buttons)


class FakePage:
    """Only what save_diagnostic may use. Touching anything else (cookies, the HTML) fails the test."""

    def __init__(self, title="Epic Games Store", shot=b"\x89PNG fake", shot_error=None):
        self.url = f"https://store.epicgames.com/purchase?offers=1-{REAL_NS}-{REAL_OFFER}&token={SECRET}#/{SECRET}"
        self._title = title
        self.shot, self.shot_error = shot, shot_error
        self.frames = [FakeFrame(self.url, [("繼續", True), ("  Hidden one ", False), ("x" * 300, True)]),
                       FakeFrame(f"https://payment.example.com/frame?sid={SECRET}", [("Pay\nnow", True)]),
                       FakeFrame("about:blank")]

    def title(self):
        return self._title

    def screenshot(self, path, timeout=None):
        if self.shot_error:
            raise self.shot_error
        Path(path).write_bytes(self.shot)

    def __getattr__(self, name):   # context (cookies), content(), evaluate(), locator()...
        raise AssertionError(f"the diagnostic must not use page.{name}")


class DiagnosticTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "data"

    def names(self):
        return sorted(p.name for p in self.folder.iterdir())

    def test_a_screenshot_and_a_summary_without_secrets(self):
        with self.assertLogs("nekoradar.epic", logging.WARNING) as logs:
            name = pwd.save_diagnostic(FakePage(), self.folder, drv.MISSING_BUTTON)
        self.assertEqual(name, "epic-checkout-diagnostic.txt")
        self.assertEqual(self.names(), ["epic-checkout-diagnostic.png", "epic-checkout-diagnostic.txt"])
        text = (self.folder / name).read_text(encoding="utf-8")
        for part in ("找不到：「下訂單」按鈕", "網址：https://store.epicgames.com/purchase\n",
                     f"結帳商品：{REAL_NS}-{REAL_OFFER}", "頁面標題：Epic Games Store",
                     "各 frame 的主機：store.epicgames.com、payment.example.com、（空白）",
                     "- 繼續（store.epicgames.com）", "- Pay now（payment.example.com）"):
            self.assertIn(part, text)
        self.assertNotIn("Hidden one", text)                 # only what is on show
        self.assertIn("- " + "x" * 80 + "（", text)           # long texts are cut
        for secret in (SECRET, "token", "sid=", "cookie", "Cookie", "<html", "<button"):
            self.assertNotIn(secret, text + "\n".join(logs.output))
        self.assertEqual((self.folder / "epic-checkout-diagnostic.png").read_bytes(), b"\x89PNG fake")

    def test_only_the_latest_is_kept(self):
        pwd.save_diagnostic(FakePage(title="first", shot=b"one"), self.folder, drv.MISSING_BUTTON)
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            pwd.save_diagnostic(FakePage(title="second", shot=b"two"), self.folder, drv.MISSING_TOTAL)
        self.assertEqual(self.names(), ["epic-checkout-diagnostic.png", "epic-checkout-diagnostic.txt"])
        text = (self.folder / "epic-checkout-diagnostic.txt").read_text(encoding="utf-8")
        self.assertIn("頁面標題：second", text)
        self.assertNotIn("first", text)
        self.assertEqual((self.folder / "epic-checkout-diagnostic.png").read_bytes(), b"two")

    def test_a_failed_screenshot_does_not_keep_the_old_one(self):
        pwd.save_diagnostic(FakePage(shot=b"old"), self.folder, drv.MISSING_BUTTON)
        failing = FakePage(title="second", shot_error=RuntimeError(f"Timeout {SECRET}"))
        with self.assertLogs("nekoradar.epic", logging.INFO) as logs:
            name = pwd.save_diagnostic(failing, self.folder, drv.MISSING_BUTTON)
        self.assertEqual(name, "epic-checkout-diagnostic.txt")
        self.assertEqual(self.names(), ["epic-checkout-diagnostic.txt"])
        self.assertNotIn(SECRET, "\n".join(logs.output))

    def test_a_folder_that_cannot_be_written_is_not_an_error(self):
        self.folder.parent.joinpath("data").write_text("a file, not a folder", encoding="utf-8")
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            self.assertEqual(pwd.save_diagnostic(FakePage(), self.folder, drv.MISSING_BUTTON), "")

    def test_a_page_that_went_away_still_gets_a_summary(self):
        class Gone:
            url = "about:blank"
            frames = []

            def title(self):
                raise RuntimeError(f"Target closed {SECRET}")

            def screenshot(self, path, timeout=None):
                raise RuntimeError("Target closed")
        with self.assertLogs("nekoradar.epic", logging.INFO):
            name = pwd.save_diagnostic(Gone(), self.folder, drv.MISSING_BUTTON)
        text = (self.folder / name).read_text(encoding="utf-8")
        self.assertIn("頁面標題：讀不到（RuntimeError）", text)
        self.assertIn("看得見的按鈕：沒有", text)
        self.assertNotIn(SECRET, text)

    def test_nothing_offers_to_send_the_diagnostic_anywhere(self):
        for name in ("app.js", "index.html"):
            page = (ROOT / "nekoradar" / "gui" / "web" / name).read_text(encoding="utf-8")
            self.assertNotIn("diagnostic", page)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        [line] = [ln for ln in readme.splitlines() if "epic-checkout-diagnostic" in ln]
        self.assertIn("只存在這台電腦", line)
        self.assertNotIn("上傳", line)
        source = (ROOT / "nekoradar" / "epic_claim" / "playwright_driver.py").read_text(encoding="utf-8")
        body = source[source.index("def describe_page"):source.index("def _plain")]
        for word in ("cookies(", "content(", "storage_state", "evaluate", "inner_html", "urlopen", "post_json", "request("):
            self.assertNotIn(word, body)


if __name__ == "__main__":
    unittest.main()
