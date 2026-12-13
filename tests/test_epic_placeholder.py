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
NOTE = "epic-checkout-diagnostic.txt"
SAVED = "data 裡（epic-checkout-diagnostic.png 和 .txt）"   # how the log names what was kept
SAVED_NOTE = "data 裡（epic-checkout-diagnostic.txt）"
FORBIDDEN = HttpError("https://store-content.ak.epicgames.com/x", 403, "Forbidden")
CLOCK = [0.0]   # what the Epic source takes for "now" in this module (see setUpModule)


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


def setUpModule():
    real = src.EpicPromotions.clock
    unittest.addModuleCleanup(setattr, src.EpicPromotions, "clock", staticmethod(real))
    src.EpicPromotions.clock = staticmethod(lambda: CLOCK[0])
    CLOCK[0] = now_for(skull())


def at(test, when):
    """Set the source's clock for one test."""
    test.addCleanup(CLOCK.__setitem__, 0, CLOCK[0])
    CLOCK[0] = when
    return when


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
        self.assertEqual(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"),
                         (src.FOUND, (REAL_NS, REAL_OFFER)))
        self.assertEqual(http.gets, [(CONTENT_URL + "zh-Hant/content/products/skull-and-bones", None)])

    def test_lookup_404_tries_english_then_gives_up(self):
        http = FakeHttp({CONTENT_URL: not_found()})
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            self.assertEqual(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"), (src.ABSENT, None))
        self.assertEqual([u for u, _ in http.gets], [CONTENT_URL + "zh-Hant/content/products/skull-and-bones",
                                                     CONTENT_URL + "en-US/content/products/skull-and-bones"])

    def test_lookup_404_in_one_language_only(self):
        http = FakeHttp({CONTENT_URL + "zh-Hant/": not_found(), CONTENT_URL + "en-US/": product()})
        self.assertEqual(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"),
                         (src.FOUND, (REAL_NS, REAL_OFFER)))

    def test_an_answer_without_the_offer_is_absent(self):
        no_sale = product()
        [page] = [x for x in no_sale["pages"] if x["_slug"] == "deluxe-edition"]
        page["offer"]["hasOffer"] = False
        gone = product()
        gone["pages"] = [x for x in gone["pages"] if x["_slug"] != "deluxe-edition"]
        for answer in (no_sale, gone, {"error": True, "message": "Page was not found"}, [], {"pages": []}):
            http = FakeHttp({CONTENT_URL: answer})
            with self.assertLogs("nekoradar.source.epic", logging.WARNING):
                self.assertEqual(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"),
                                 (src.ABSENT, None), answer)
            self.assertEqual(len(http.gets), 1)   # only "no such page" is worth asking in English

    def test_no_answer_this_time_is_unknown_not_absent(self):
        for answer in (HttpError("https://store-content.ak.epicgames.com/x", 503, "busy"),
                       HttpError("https://store-content.ak.epicgames.com/x", 403, "Forbidden"),
                       HttpError("https://store-content.ak.epicgames.com/x", None, "timed out", kind="timeout"),
                       HttpError("https://store-content.ak.epicgames.com/x", None, "refused", kind="connect"),
                       ValueError("not json")):
            http = FakeHttp({CONTENT_URL: answer})
            with self.assertLogs("nekoradar.source.epic", logging.WARNING):
                self.assertEqual(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"),
                                 (src.UNKNOWN, None), answer)
            self.assertEqual(len(http.gets), 1)

    def test_404_then_trouble_in_english_is_unknown(self):
        http = FakeHttp({CONTENT_URL + "zh-Hant/": not_found(),
                         CONTENT_URL + "en-US/": HttpError("https://store-content.ak.epicgames.com/x", 502, "bad")})
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            self.assertEqual(src.resolve_offer(http, "zh-Hant", "skull-and-bones", "deluxe-edition"), (src.UNKNOWN, None))

    def test_lookup_never_asks_for_something_that_is_not_a_slug(self):
        http = FakeHttp({})
        for bad in ("", "../x", "a/b", "a?b"):
            self.assertEqual(src.resolve_offer(http, "zh-Hant", bad, ""), (src.ABSENT, None))
        self.assertEqual(http.gets, [])

    def test_the_locale_cannot_change_the_address(self):
        http = FakeHttp({CONTENT_URL: product()})
        src.resolve_offer(http, "../../x?y", "skull-and-bones", "deluxe-edition")
        self.assertEqual(http.gets[0][0], CONTENT_URL + "..%2F..%2Fx%3Fy/content/products/skull-and-bones")

    def source(self, content):
        http = FakeHttp({FEED_URL: feed(), CONTENT_URL: content})
        store = Store(":memory:")
        self.addCleanup(store.close)
        self.store = store
        return src.EpicPromotions("epic", {}, Context(http, store, {})), http

    def test_fetch_puts_the_real_offer_in_extra(self):
        source, http = self.source(product())
        [d] = [d for d in source.fetch() if d.title == TITLE]
        self.assertEqual((d.extra["epic_namespace"], d.extra["epic_offer_id"]), (REAL_NS, REAL_OFFER))
        self.assertTrue(d.extra["epic_resolved"] and d.extra["epic_placeholder"])
        self.assertEqual(d.extra["epic_lookup"], src.FOUND)
        self.assertTrue(epic_claim.claimable(d))
        self.assertEqual(epic_claim.checkout_url(d), f"https://store.epicgames.com/purchase?offers=1-{REAL_NS}-{REAL_OFFER}")
        # one lookup: the unrevealed, upcoming mystery game has no page to ask about
        self.assertEqual(len([u for u, _ in http.gets if u.startswith(CONTENT_URL)]), 1)

    def test_fetch_does_not_look_up_a_revealed_giveaway_that_has_not_started(self):
        data = feed()
        [soon] = [e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e["title"] != TITLE]
        self.assertTrue(soon["promotions"]["upcomingPromotionalOffers"] and not soon["promotions"]["promotionalOffers"])
        soon["title"], soon["productSlug"] = "Next Game Gold Edition", "next-game--gold-edition"   # revealed early
        http = FakeHttp({FEED_URL: data, CONTENT_URL: product()})
        store = Store(":memory:")
        self.addCleanup(store.close)
        deals = src.EpicPromotions("epic", {}, Context(http, store, {})).fetch()
        [d] = [d for d in deals if d.title == "Next Game Gold Edition"]
        self.assertTrue(d.upcoming and d.extra["epic_placeholder"] and not d.extra["mystery"])
        self.assertEqual((d.extra["epic_product"], d.extra["epic_page"]), ("next-game", "gold-edition"))
        asked = [u for u, _ in http.gets if u.startswith(CONTENT_URL)]
        self.assertEqual(asked, [CONTENT_URL + "zh-Hant/content/products/skull-and-bones"])   # the live one only
        self.assertNotIn("epic_lookup", d.extra)
        self.assertIsNone(d.extra["epic_namespace"])
        self.assertFalse(epic_claim.claimable(d) or epic_claim.unresolved(d))

    def test_fetch_does_not_look_up_a_live_mystery_placeholder(self):
        # Live but not revealed (productSlug "[]"): there is no store page to ask about.
        data = feed()
        elements = data["data"]["Catalog"]["searchStore"]["elements"]
        [mystery] = [e for e in elements if e["title"] != TITLE]
        [live] = [e for e in elements if e["title"] == TITLE]
        mystery["promotions"] = live["promotions"]
        data["data"]["Catalog"]["searchStore"]["elements"] = [mystery]
        http = FakeHttp({FEED_URL: data, CONTENT_URL: product()})
        store = Store(":memory:")
        self.addCleanup(store.close)
        source = src.EpicPromotions("epic", {}, Context(http, store, {}))
        made = []
        source._lookup_http = lambda: made.append(1) or http
        [d] = source.fetch()
        self.assertTrue(d.extra["mystery"] and d.extra["epic_placeholder"] and d.free_to_keep and not d.upcoming)
        self.assertEqual([u for u, _ in http.gets if u.startswith(CONTENT_URL)], [])
        self.assertEqual(made, [])                                   # not even a client for it
        self.assertNotIn("epic_lookup", d.extra)                     # nothing was looked up or recorded
        self.assertEqual(store.keys_like(src.OFFER_KEY + "%"), [])

    def test_the_lookups_go_through_their_own_client_not_the_shared_one(self):
        shared = FakeHttp({FEED_URL: feed()})          # the scan's client: the feed only
        own = FakeHttp({CONTENT_URL: product()})       # stands in for the short one of _lookup_http
        store = Store(":memory:")
        self.addCleanup(store.close)
        source = src.EpicPromotions("epic", {}, Context(shared, store, {}))
        source._lookup_http = lambda: own
        [d] = [d for d in source.fetch() if d.title == TITLE]
        self.assertEqual([u for u, _ in own.gets], [CONTENT_URL + "zh-Hant/content/products/skull-and-bones"])
        self.assertEqual([u for u, _ in shared.gets], [FEED_URL])   # no product content asked of the shared client
        self.assertEqual((src.lookup_state(d), epic_claim.offer_key(d)), (src.FOUND, f"{REAL_NS}-{REAL_OFFER}"))

    def test_fetch_without_an_answer_leaves_no_offer(self):
        source, _ = self.source(not_found())
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            deals = source.fetch()
        [d] = [d for d in deals if d.title == TITLE]
        self.assertTrue(epic_claim.unresolved(d))
        self.assertEqual(d.extra["epic_lookup"], src.ABSENT)
        self.assertNotIn("epic_resolved", d.extra)
        self.assertEqual(d.url, STORE_PAGE)
        self.assertEqual(len(deals), 2)   # the feed itself is still shown

    def test_an_error_inside_the_lookup_does_not_take_the_feed_down(self):
        import http.client
        for error in (http.client.IncompleteRead(b"half"), OSError(f"reset {SECRET}"), RuntimeError("anything")):
            source, _ = self.source(error)
            with self.assertLogs("nekoradar.source.epic", logging.WARNING) as logs:
                deals = source.fetch()
            self.assertEqual(len(deals), 2, error)
            [d] = [d for d in deals if d.title == TITLE]
            self.assertEqual(d.extra["epic_lookup"], src.UNKNOWN)
            self.assertFalse(epic_claim.claimable(d) or epic_claim.unresolved(d))   # undecided: nothing is done or said
            text = "\n".join(logs.output)
            self.assertIn(type(error).__name__, text)
            self.assertNotIn(SECRET, text)     # the kind of error only

    def test_no_answer_uses_the_offer_found_last_time(self):
        source, http = self.source(product())
        source.fetch()
        http.routes[CONTENT_URL] = HttpError("https://store-content.ak.epicgames.com/x", None, "timed out", kind="timeout")
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            [d] = [d for d in source.fetch() if d.title == TITLE]
        self.assertEqual((d.extra["epic_lookup"], epic_claim.offer_key(d)), (src.FOUND, f"{REAL_NS}-{REAL_OFFER}"))
        self.assertTrue(epic_claim.claimable(d))
        [key] = self.store.keys_like(src.OFFER_KEY + "%")
        self.assertEqual(key, f"{src.OFFER_KEY}skull-and-bones:deluxe-edition:{d.ends_at}")   # this giveaway's only

    def test_no_answer_and_nothing_remembered_stays_undecided(self):
        source, _ = self.source(HttpError("https://store-content.ak.epicgames.com/x", 503, "busy"))
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            [d] = [d for d in source.fetch() if d.title == TITLE]
        self.assertEqual(d.extra["epic_lookup"], src.UNKNOWN)
        self.assertIsNone(d.extra["epic_namespace"])

    def test_absent_forgets_what_was_found_before(self):
        source, http = self.source(product())
        source.fetch()
        http.routes[CONTENT_URL] = not_found()
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            source.fetch()
        http.routes[CONTENT_URL] = ValueError("not json")
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            [d] = [d for d in source.fetch() if d.title == TITLE]
        self.assertEqual(d.extra["epic_lookup"], src.UNKNOWN)

    def test_a_remembered_offer_that_is_not_two_ids_is_not_used(self):
        source, _ = self.source(ValueError("not json"))
        d0 = skull()
        for bad in (["x/../y", REAL_OFFER], [REAL_NS], "text", {"ns": REAL_NS}, [REAL_NS, 5]):
            self.store.put(f"{src.OFFER_KEY}skull-and-bones:deluxe-edition:{d0.ends_at}", bad)
            with self.assertLogs("nekoradar.source.epic", logging.WARNING):
                [d] = [d for d in source.fetch() if d.title == TITLE]
            self.assertEqual(d.extra["epic_lookup"], src.UNKNOWN, bad)

    def test_the_lookup_has_its_own_short_client(self):
        from nekoradar.net import Http
        shared = Http()
        store = Store(":memory:")
        self.addCleanup(store.close)
        own = src.EpicPromotions("epic", {}, Context(shared, store, {}))._lookup_http()
        self.assertIsNot(own, shared)
        self.assertEqual((own.timeout, own.retries), (8, 1))
        self.assertLess(own.timeout * (own.retries + 1), shared.timeout)


class NoOfferTest(unittest.TestCase):
    """The real offer wasn't found: no try, the user goes to the store page."""

    def test_manual_with_the_store_page_and_no_checkout_address(self):
        h = Harness(self)
        d = skull()
        [r] = h.claimer.run([d], now_for(d))
        self.assertEqual((r.outcome, r.reason),
                         (epic_claim.MANUAL, "Epic 這次的限免資料只是佔位項目，查不到真正能結帳的商品，請到商店頁手動領取"))
        [line] = [e["message"] for e in h.store.events() if e["kind"] == "claim"]
        self.assertEqual(line, f"自動領取《{TITLE}》（Epic）：{r.reason}")
        self.assertEqual(line.count("手動領取"), 1)   # not "改成手動領取。…請到商店頁手動領取"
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

    def test_command_line_tells_a_looked_up_giveaway_once(self):
        h = Harness(self)
        d = skull(resolved=True)
        now = now_for(d)
        [r] = h.claimer.run([d], now, interactive=False)
        self.assertEqual((r.outcome, r.tell), (epic_claim.MANUAL, True))
        self.assertEqual(r.url, f"https://store.epicgames.com/purchase?offers=1-{REAL_NS}-{REAL_OFFER}")
        mark = h.store.get(epic_claim.MARK + d.key)
        self.assertEqual(mark["offer"], f"{REAL_NS}-{REAL_OFFER}")
        self.assertNotIn("day", mark)                       # no try was made: the desktop app still may today
        for later in (60, 3600, 86400):
            self.assertEqual(h.claimer.run([skull(resolved=True)], now + later, interactive=False), [], later)
        self.assertEqual((h.made, h.opened_urls), (0, []))

    def test_the_desktop_try_after_a_command_line_notice_is_told_once_more(self):
        # The command line only said "not claimed here"; what the real try came to is news.
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.CAPTCHA)))
        d = skull(resolved=True)
        now = now_for(d)
        h.claimer.run([d], now, interactive=False)
        [r] = h.claimer.run([d], now + 600)                 # the same day: the command line used no try
        self.assertEqual((r.outcome, r.tell, r.reason), (epic_claim.MANUAL, True, "Epic 要求人機驗證"))
        self.assertEqual(len(h.opened_urls), 1)
        [again] = h.claimer.run([d], now + 86400)
        self.assertFalse(again.tell)                        # once more, not every day
        self.assertEqual(h.claimer.run([d], now + 86400 + 60, interactive=False), [])
        self.assertEqual(len(h.opened_urls), 1)

    def test_a_command_line_run_does_not_use_up_the_corrected_offers_try(self):
        # desktop tried offer A today -> the offer is corrected to B -> command line -> desktop still tries B today
        h = Harness(self, driver=Matching(after=drv.CAPTCHA))
        wrong = skull(resolved=True)
        wrong.extra["epic_offer_id"] = HOME_OFFER
        now = now_for(wrong)
        h.claimer.run([wrong], now)
        self.assertEqual(h.driver.opened, [(REAL_NS, HOME_OFFER)])
        right = skull(resolved=True)
        [r] = h.claimer.run([right], now + 600, interactive=False)
        self.assertTrue(r.tell)
        mark = h.store.get(epic_claim.MARK + right.key)
        self.assertEqual(mark["offer"], f"{REAL_NS}-{REAL_OFFER}")
        self.assertNotIn("day", mark)                       # that day was offer A's
        [r] = h.claimer.run([right], now + 1200)
        self.assertEqual(h.driver.opened, [(REAL_NS, HOME_OFFER), (REAL_NS, REAL_OFFER)])
        self.assertEqual(h.claimer.run([right], now + 1800), [])   # and that was today's try of B

    def test_a_command_line_run_keeps_the_day_of_the_same_offer(self):
        h = Harness(self, driver=Matching(after=drv.CAPTCHA))
        d = skull(resolved=True)
        now = now_for(d)
        h.claimer.run([d], now)
        h.store.put(epic_claim.MARK + d.key, {k: v for k, v in h.store.get(epic_claim.MARK + d.key).items() if k != "told"})
        h.claimer.run([d], now + 600, interactive=False)    # tells; the try of today stays counted
        self.assertEqual(h.store.get(epic_claim.MARK + d.key)["day"], epic_claim._day(now))
        self.assertEqual(h.claimer.run([d], now + 1200), [])
        self.assertEqual(len(h.driver.opened), 1)

    def test_the_same_for_an_ordinary_offer(self):
        from test_epic_claim import NOW, giveaway
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.CAPTCHA)))
        h.claimer.run([giveaway()], NOW, interactive=False)
        self.assertEqual(h.claimer.run([giveaway()], NOW + 60, interactive=False), [])
        [r] = h.claimer.run([giveaway()], NOW + 600)
        self.assertTrue(r.tell)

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


class UndecidedTest(unittest.TestCase):
    """The lookup got no answer and nothing was remembered: not claimed, not told, nothing recorded."""

    def undecided(self):
        d = skull()
        d.extra["epic_lookup"] = src.UNKNOWN
        return d

    def test_nothing_is_done_or_recorded(self):
        d = self.undecided()
        self.assertFalse(epic_claim.claimable(d) or epic_claim.unresolved(d))
        for interactive in (True, False):
            h = Harness(self)
            self.assertEqual(h.claimer.pending([d], now_for(d), interactive), [])
            self.assertEqual(h.claimer.run([d], now_for(d), interactive=interactive), [])
            self.assertEqual((h.made, h.opened_urls, h.store.events()), (0, [], []))
            self.assertEqual(h.store.keys_like(epic_claim.MARK + "%"), [])

    def scan_app(self, content):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name)
        app.http.routes = {FEED_URL: feed(), CONTENT_URL: content}
        return app

    def test_a_scan_says_nothing_and_the_next_one_claims(self):
        driver = Matching()
        app = self.scan_app(HttpError("https://store-content.ak.epicgames.com/x", None, "timed out", kind="timeout"))
        app.epic.driver_factory = lambda: driver
        now = now_for(skull())
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            report = app.scan(now=now)
        self.assertEqual([s for s in app.notifiers["out"].sent if s[0].startswith("Epic") or s[0] == "自動領取"], [])
        self.assertEqual((app.opened, driver.opened, report.claimed), ([], [], []))
        self.assertEqual(app.store.keys_like(epic_claim.MARK + "%"), [])
        self.assertFalse([k for k in report.errors if k.startswith("claim:")])
        app.http.routes[CONTENT_URL] = product()
        report = app.scan(now=now + 600)             # the same day
        self.assertEqual(report.claimed, [TITLE])
        self.assertEqual(driver.opened, [(REAL_NS, REAL_OFFER)])

    def test_a_scan_that_gets_no_answer_after_a_good_one_still_claims(self):
        driver = Matching(after=drv.CAPTCHA)
        app = self.scan_app(product())
        app.epic.driver_factory = lambda: driver
        now = now_for(skull())
        app.scan(now=now)                             # found; the try needs the user
        app.http.routes[CONTENT_URL] = HttpError("https://store-content.ak.epicgames.com/x", 503, "busy")
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            app.scan(now=now + 86400)                 # no answer: the remembered offer is tried
        self.assertEqual(driver.opened, [(REAL_NS, REAL_OFFER)] * 2)
        manual = [s for s in app.notifiers["out"].sent if s[0] == "Epic 需要手動領取"]
        self.assertEqual(len(manual), 1)              # no "go to the store page" notice in between


class NoAnswerTest(unittest.TestCase):
    """The product page never answers: undecided has a limit, then one manual notice."""

    def source(self, content, data=None):
        http = FakeHttp({FEED_URL: data or feed(), CONTENT_URL: content})
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        return src.EpicPromotions("epic", {}, Context(http, self.store, {})), http

    def state(self, source, when):
        at(self, when)
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            [d] = [d for d in source.fetch() if d.title == TITLE]
        return d

    def test_undecided_for_a_day_then_no_answer(self):
        source, _ = self.source(FORBIDDEN)
        start = now_for(skull())
        for after, want in ((0, src.UNKNOWN), (3600, src.UNKNOWN), (86400 - 60, src.UNKNOWN),
                            (86400, src.NO_ANSWER), (86400 * 3, src.NO_ANSWER)):
            d = self.state(source, start + after)
            self.assertEqual(src.lookup_state(d), want, after)
            self.assertIs(epic_claim.unresolved(d), want == src.NO_ANSWER, after)
        [key] = self.store.keys_like(src.OFFER_KEY + "%")
        self.assertEqual(self.store.get(key), {"unknown_since": int(start)})   # the first time, kept

    def test_an_undecided_since_in_the_future_starts_over_now(self):
        # A record written while the clock was wrong (or by hand): it must not put the limit off.
        source, _ = self.source(FORBIDDEN)
        d = skull()
        start = now_for(d)
        key = f"{src.OFFER_KEY}skull-and-bones:deluxe-edition:{d.ends_at}"
        self.store.put(key, {"unknown_since": int(start) + 86400 * 30})
        self.assertEqual(src.lookup_state(self.state(source, start)), src.UNKNOWN)
        self.assertEqual(self.store.get(key), {"unknown_since": int(start)})   # reset to now
        self.assertEqual(src.lookup_state(self.state(source, start + 86400 - 60)), src.UNKNOWN)
        self.assertEqual(src.lookup_state(self.state(source, start + 86400)), src.NO_ANSWER)
        self.assertEqual(self.store.get(key), {"unknown_since": int(start)})

    def test_less_than_six_hours_left_does_not_wait(self):
        self.assertEqual((src.NO_ANSWER_AFTER, src.NO_ANSWER_MARGIN), (24 * 3600, 6 * 3600))
        d = skull()
        for left, want in ((86400 - 60, src.UNKNOWN),      # under a day left is no reason by itself
                           (6 * 3600 + 60, src.UNKNOWN), (6 * 3600 - 60, src.NO_ANSWER), (60, src.NO_ANSWER)):
            source, _ = self.source(ValueError("not json"))
            self.assertEqual(src.lookup_state(self.state(source, d.ends_at - left)), want, left)

    def one_day_app(self, content):
        """A scan app whose giveaway lasts 24 hours (the holiday ones); returns (app, start, end)."""
        import datetime
        data = feed()
        [e] = [e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e["title"] == TITLE]
        start = skull().starts_at
        end = datetime.datetime.fromtimestamp(start + 86400, datetime.timezone.utc)
        e["promotions"]["promotionalOffers"][0]["promotionalOffers"][0]["endDate"] = end.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        app = self.scan_app(content)
        app.http.routes[FEED_URL] = data
        return app, start, start + 86400

    def test_a_one_day_giveaway_is_not_given_up_on_at_its_first_403(self):
        driver = Matching()
        app, start, _ = self.one_day_app(FORBIDDEN)
        app.epic.driver_factory = lambda: driver
        self.scan(app, start + 60)                           # 24 h left, one failed lookup
        self.assertEqual((self.epic_notices(app), app.opened, driver.opened), ([], [], []))
        self.assertEqual(app.store.keys_like(epic_claim.MARK + "%"), [])
        app.http.routes[CONTENT_URL] = product()
        at(self, start + 3600)
        report = app.scan(now=start + 3600)                  # found: tried automatically, no manual notice ever
        self.assertEqual(report.claimed, [TITLE])
        self.assertEqual([s[0] for s in self.epic_notices(app)], ["自動領取"])
        self.assertEqual(app.opened, [])

    def test_a_one_day_giveaway_never_answered_is_told_once_near_its_end(self):
        app, start, end = self.one_day_app(FORBIDDEN)
        when = start + 60
        while when < end - 6 * 3600:                          # every hour until six hours are left
            self.scan(app, when)
            when += 3600
        self.assertEqual((self.epic_notices(app), app.opened), ([], []))
        while when < end:
            self.scan(app, when)
            when += 3600
        [(label, [item], _)] = self.epic_notices(app)
        self.assertEqual((label, item["claim_error"]), ("Epic 需要手動領取", epic_claim.NO_ANSWER_REASON))
        self.assertEqual(app.opened, [STORE_PAGE])

    def test_a_giveaway_without_an_end_time_keeps_no_record(self):
        for content, want in ((FORBIDDEN, src.NO_ANSWER), (product(), src.FOUND), (not_found(), src.ABSENT)):
            data = feed()
            [e] = [e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e["title"] == TITLE]
            del e["promotions"]["promotionalOffers"][0]["promotionalOffers"][0]["endDate"]
            source, _ = self.source(content, data)
            at(self, now_for(skull()))
            [d] = [d for d in source.fetch() if d.title == TITLE]
            self.assertIsNone(d.ends_at)
            self.assertEqual(src.lookup_state(d), want)       # no record to wait with: not left undecided
            self.assertEqual(self.store.keys_like(src.OFFER_KEY + "%"), [], want)   # no "...:None" key that never goes

    def test_ended_records_are_dropped_once_a_fetch_and_only_after_lookups(self):
        data = feed()
        [soon] = [e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e["title"] != TITLE]
        [live] = [e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e["title"] == TITLE]
        soon.update(title="Second Game", productSlug="second-game", promotions=live["promotions"])
        source, _ = self.source(product(), data)
        calls = []
        source._forget_ended = lambda store, now: calls.append(now)
        now = at(self, now_for(skull()))
        source.fetch()                                        # two lookups
        self.assertEqual(calls, [now])
        source, _ = self.source(product(), fixture("epic_promotions.json"))   # nothing to look up
        source._forget_ended = lambda store, now: calls.append(now)
        source.fetch()
        self.assertEqual(calls, [now])

    def test_ended_records_go_even_while_a_lookup_stays_undecided(self):
        source, _ = self.source(FORBIDDEN)
        d = skull()
        now = now_for(d)
        self.state(source, now)                               # undecided since now
        old = f"{src.OFFER_KEY}old-game::{int(now) - 60}"
        self.store.put(old, [REAL_NS, HOME_OFFER])
        self.state(source, now + 600)                         # still undecided: nothing new is written
        self.assertEqual(self.store.keys_like(src.OFFER_KEY + "%"),
                         [f"{src.OFFER_KEY}skull-and-bones:deluxe-edition:{d.ends_at}"])

    def test_ended_records_go_when_epic_says_there_is_no_offer(self):
        # "Absent" writes nothing for this giveaway (it drops its record): the tidying still runs.
        source, _ = self.source(not_found())
        d = skull()
        now = now_for(d)
        mine = f"{src.OFFER_KEY}skull-and-bones:deluxe-edition:{d.ends_at}"
        old, other = f"{src.OFFER_KEY}old-game::{int(now) - 60}", f"{src.OFFER_KEY}other-game:gold:{int(now) + 60}"
        self.store.put(mine, [REAL_NS, REAL_OFFER])
        self.store.put(old, [REAL_NS, HOME_OFFER])
        self.store.put(other, {"unknown_since": int(now) - 5})
        self.assertEqual(src.lookup_state(self.state(source, now)), src.ABSENT)
        self.assertIsNone(self.store.get(mine))               # this giveaway's own answer is forgotten
        self.assertNotIn(old, self.store.keys_like(src.OFFER_KEY + "%"))    # ended: gone
        self.assertEqual(self.store.get(other), {"unknown_since": int(now) - 5})   # still on: kept

    def test_found_after_no_answer(self):
        source, http = self.source(FORBIDDEN)
        start = now_for(skull())
        self.state(source, start)
        self.assertEqual(src.lookup_state(self.state(source, start + 86400 * 2)), src.NO_ANSWER)
        http.routes[CONTENT_URL] = product()
        at(self, start + 86400 * 2 + 600)
        [d] = [d for d in source.fetch() if d.title == TITLE]
        self.assertEqual((src.lookup_state(d), epic_claim.offer_key(d)), (src.FOUND, f"{REAL_NS}-{REAL_OFFER}"))

    def test_lookup_state_of_other_entries(self):
        from test_epic_claim import giveaway
        self.assertEqual(src.lookup_state(giveaway()), src.FOUND)          # the feed's own offer
        self.assertEqual(src.lookup_state(skull()), src.ABSENT)            # a placeholder nothing was asked about
        d = skull()
        d.extra["epic_lookup"] = "something else"
        self.assertEqual(src.lookup_state(d), src.ABSENT)

    def test_records_of_ended_giveaways_are_dropped(self):
        source, http = self.source(product())
        d = skull()
        now = at(self, now_for(d))
        old, other = f"{src.OFFER_KEY}old-game::{int(now) - 60}", f"{src.OFFER_KEY}other-game:gold:{int(now) + 60}"
        self.store.put(old, [REAL_NS, HOME_OFFER])
        self.store.put(other, {"unknown_since": int(now) - 5})
        self.store.put("epic:consent", {"version": 1})
        source.fetch()
        mine = f"{src.OFFER_KEY}skull-and-bones:deluxe-edition:{d.ends_at}"
        self.assertEqual(sorted(self.store.keys_like("epic:%")), sorted(["epic:consent", other, mine]))

    def test_one_client_for_all_the_lookups_of_a_fetch(self):
        data = feed()
        [soon] = [e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e["title"] != TITLE]
        [live] = [e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e["title"] == TITLE]
        soon.update(title="Second Game", productSlug="second-game", promotions=live["promotions"])
        source, http = self.source(product(), data)
        made = []
        source._lookup_http = lambda: made.append(1) or http
        at(self, now_for(skull()))
        deals = source.fetch()
        self.assertEqual([src.lookup_state(d) for d in deals], [src.FOUND, src.FOUND])
        self.assertEqual(len([u for u, _ in http.gets if u.startswith(CONTENT_URL)]), 2)
        self.assertEqual(made, [1])

    def scan_app(self, content):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name)
        app.http.routes = {FEED_URL: feed(), CONTENT_URL: content}
        return app

    def scan(self, app, when):
        at(self, when)
        with self.assertLogs("nekoradar.source.epic", logging.WARNING):
            return app.scan(now=when)

    def epic_notices(self, app):
        return [s for s in app.notifiers["out"].sent if s[0].startswith("Epic") or s[0] == "自動領取"]

    def test_403_from_start_to_end_is_one_manual_notice(self):
        from nekoradar.notifiers import render
        made = []
        app = self.scan_app(FORBIDDEN)
        app.epic.driver_factory = lambda: made.append(1) or FakeDriver()
        d = skull()
        start = now_for(d)
        self.scan(app, start)
        self.scan(app, start + 6 * 3600)
        self.assertEqual((self.epic_notices(app), app.opened), ([], []))          # still waiting
        when = start + 86400
        while when < d.ends_at:                                                    # every 6 hours to the end
            self.scan(app, when)
            when += 6 * 3600
        [(label, [item], template)] = self.epic_notices(app)
        self.assertEqual(label, "Epic 需要手動領取")
        self.assertEqual(render(template, item), f"{TITLE}：沒有自動領到，這幾次都查不到 Epic 的商品資料，"
                                                 f"請到商店頁手動領取。商店頁：{STORE_PAGE}")
        self.assertNotIn("佔位項目", render(template, item))
        self.assertEqual((app.opened, made), ([STORE_PAGE], []))

    def test_found_midway_is_tried_and_told(self):
        driver = Matching(after=drv.CAPTCHA)
        app = self.scan_app(FORBIDDEN)
        app.epic.driver_factory = lambda: driver
        start = now_for(skull())
        self.scan(app, start)
        self.scan(app, start + 86400 + 60)                 # gave up waiting: the store page notice
        self.assertEqual(len(self.epic_notices(app)), 1)
        app.http.routes[CONTENT_URL] = product()
        at(self, start + 86400 + 3600)
        app.scan(now=start + 86400 + 3600)                 # the same day
        self.assertEqual(driver.opened, [(REAL_NS, REAL_OFFER)])
        _, [item], template = self.epic_notices(app)[-1]
        self.assertEqual(len(self.epic_notices(app)), 2)   # this try's outcome is told as well
        self.assertEqual(item["claim_error"], "Epic 要求人機驗證")
        self.assertIn("purchase?offers=1-" + REAL_NS, item["url"])

    def test_found_before_the_limit_claims_without_any_manual_notice(self):
        driver = Matching()
        app = self.scan_app(FORBIDDEN)
        app.epic.driver_factory = lambda: driver
        start = now_for(skull())
        self.scan(app, start)
        app.http.routes[CONTENT_URL] = product()
        at(self, start + 3600)
        report = app.scan(now=start + 3600)
        self.assertEqual(report.claimed, [TITLE])
        self.assertEqual([s[0] for s in self.epic_notices(app)], ["自動領取"])


class ResolvedTest(unittest.TestCase):
    def test_claims_the_real_offer(self):
        h = Harness(self, driver=Matching())
        d = skull(resolved=True)
        [r] = h.claimer.run([d], now_for(d))
        self.assertEqual(r.outcome, epic_claim.CLAIMED)
        self.assertEqual(h.driver.opened, [(REAL_NS, REAL_OFFER)])
        self.assertEqual(h.store.get(epic_claim.MARK + d.key)["offer"], f"{REAL_NS}-{REAL_OFFER}")

    def test_no_button_on_a_looked_up_offer_is_not_called_a_redesign(self):
        page = drv.PageState(drv.UNKNOWN, missing=drv.MISSING_BUTTON, diagnostic=SAVED)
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
        [e] = [e["message"] for e in h.store.events() if e["kind"] == "epic"]
        self.assertTrue(e.endswith("。畫面截圖和摘要存在 NekoRadar 資料夾的 data 裡（epic-checkout-diagnostic.png 和 .txt），"
                                   "只在這台電腦"), e)

    def test_no_total_on_a_looked_up_offer_is_still_a_redesign(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.UNKNOWN, missing=drv.MISSING_TOTAL)))
        d = skull(resolved=True)
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            [r] = h.claimer.run([d], now_for(d))
        self.assertIn("改版", r.reason)
        self.assertFalse(r.store_page)   # the button is there: the checkout page is still the place
        self.assertEqual(r.url, f"https://store.epicgames.com/purchase?offers=1-{REAL_NS}-{REAL_OFFER}")

    def test_redesign_event_names_the_diagnostic(self):
        from test_epic_claim import giveaway
        for kept, words in ((SAVED, "畫面截圖和摘要存在 NekoRadar 資料夾的 data 裡（epic-checkout-diagnostic.png 和 .txt），只在這台電腦"),
                            (SAVED_NOTE, "畫面摘要存在 NekoRadar 資料夾的 data 裡（epic-checkout-diagnostic.txt），只在這台電腦")):
            page = drv.PageState(drv.UNKNOWN, missing=drv.MISSING_BUTTON, diagnostic=kept)
            h = Harness(self, driver=FakeDriver(page=page))
            with self.assertLogs("nekoradar.epic", logging.WARNING):
                [r] = h.claimer.run([giveaway()], 1_800_000_000)
            [e] = [e for e in h.store.events() if e["kind"] == "epic" and "改版" in e["message"]]
            self.assertTrue(e["message"].endswith(words), e["message"])
            self.assertEqual(r.reason, "Epic 結帳頁可能改版了（找不到「下訂單」按鈕），請到商店頁手動領取")
            [line] = [e["message"] for e in h.store.events() if e["kind"] == "claim"]
            self.assertEqual(line.count("手動領取"), 1)
            # an ordinary offer too: without the button, the link is the store page
            self.assertEqual((r.url, r.store_page, h.opened_urls), (giveaway().url, True, [giveaway().url]))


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

    def test_a_retry_after_the_offer_was_corrected_is_told_again(self):
        # 12/13: the version that tried the placeholder told "手動" and opened the dead checkout page.
        d = skull(resolved=True)
        now = now_for(d)
        old = {"ends_at": d.ends_at, "day": epic_claim._day(now), "outcome": epic_claim.MANUAL, "told": True}
        no_button = FakeDriver(page=drv.PageState(drv.UNKNOWN, missing=drv.MISSING_BUTTON))
        for driver, outcome, opened in ((self.paid(), epic_claim.ABORTED, []),      # aborted: told, no browser
                                        (no_button, epic_claim.MANUAL, [STORE_PAGE])):
            h = Harness(self, driver=driver)
            h.store.put(epic_claim.MARK + d.key, dict(old))
            with self.assertLogs("nekoradar.epic", logging.INFO):
                [r] = h.claimer.run([d], now)
            self.assertEqual((r.outcome, r.tell, r.url), (outcome, True, STORE_PAGE))
            self.assertEqual(h.opened_urls, opened)
            self.assertTrue(h.store.get(epic_claim.MARK + d.key)["told"])
            self.assertEqual(h.claimer.run([d], now + 600), [])          # and once: not again today
            [again] = h.claimer.run([d], now + 86400)
            self.assertFalse(again.tell)                                 # nor tomorrow, the offer is the same

    def test_told_again_when_a_recorded_offer_changes(self):
        d = skull(resolved=True)
        now = now_for(d)
        h = Harness(self, driver=self.paid())
        h.store.put(epic_claim.MARK + d.key, {"ends_at": d.ends_at, "day": epic_claim._day(now), "told": True,
                                              "outcome": epic_claim.ABORTED, "offer": f"{REAL_NS}-{HOME_OFFER}"})
        [r] = h.claimer.run([d], now)
        self.assertEqual((r.outcome, r.tell), (epic_claim.ABORTED, True))

    def test_the_store_page_notice_then_the_found_offer_is_told_again(self):
        # told "go to the store page" while Epic had no offer; later it has one and the try needs the user
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.CAPTCHA)))
        d = skull()
        now = now_for(d)
        h.claimer.run([d], now)
        [r] = h.claimer.run([skull(resolved=True)], now + 600)
        self.assertEqual((r.outcome, r.tell), (epic_claim.MANUAL, True))
        self.assertEqual(r.url, f"https://store.epicgames.com/purchase?offers=1-{REAL_NS}-{REAL_OFFER}")

    def test_an_ordinary_offer_is_not_told_twice(self):
        from test_epic_claim import NOW, giveaway
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.CAPTCHA)))
        g = giveaway()
        h.store.put(epic_claim.MARK + g.key, {"ends_at": g.ends_at, "day": "2000-01-01", "told": True,
                                              "outcome": epic_claim.MANUAL})     # an old record: no "offer"
        [r] = h.claimer.run([g], NOW)
        self.assertFalse(r.tell)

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

    def test_retries_again_only_while_the_giveaway_outlasts_today(self):
        import time
        d = skull(resolved=True)
        noon = time.mktime((2026, 12, 13, 12, 0, 0, 0, 0, -1))
        midnight = time.mktime((2026, 12, 14, 0, 0, 0, 0, 0, -1))
        for ends, want in ((midnight + 3600, True), (midnight + 1, True), (midnight, False),
                           (noon + 3600, False), (None, True)):
            d.ends_at = ends
            self.assertIs(epic_claim.retries_again(d, noon), want, ends)

    def notice(self, ends_in):
        from nekoradar.notifiers import render
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name)
        data = feed()
        now = now_for(skull())
        [e] = [e for e in data["data"]["Catalog"]["searchStore"]["elements"] if e["title"] == TITLE]
        import datetime
        end = datetime.datetime.fromtimestamp(now + ends_in, datetime.timezone.utc)
        e["promotions"]["promotionalOffers"][0]["promotionalOffers"][0]["endDate"] = end.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        app.http.routes = {FEED_URL: data, CONTENT_URL: product()}
        app.epic.driver_factory = self.paid
        app.scan(now=now)
        [(label, [item], template)] = [s for s in app.notifiers["out"].sent if s[0] == "Epic 自動領取已中止"]
        return render(template, item)

    def test_the_notice_says_what_really_happens_next(self):
        text = self.notice(86400 * 3)
        self.assertEqual(text, f"{TITLE}：結帳頁的總價不是 0，沒有下訂單。限免結束前每天會再自動試一次"
                               "（還是不符就一樣不下訂單），想領可以自己到 Epic 商店頁確認。")
        self.assertNotIn("明天", text)

    def test_the_notice_on_the_last_day_does_not_promise_another_try(self):
        text = self.notice(60)   # over within the minute: before any tomorrow
        self.assertEqual(text, f"{TITLE}：結帳頁的總價不是 0，沒有下訂單。這次限免今天結束，不會再自動試，"
                               "想領請到商店頁手動領取。")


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
        self.assertEqual(render(template, item), f"{TITLE}：沒有自動領到，Epic 這次的限免資料只是佔位項目，"
                                                 f"查不到真正能結帳的商品，請到商店頁手動領取。商店頁：{STORE_PAGE}")
        self.assertEqual(item["url"], STORE_PAGE)
        self.assertEqual((app.opened, made), ([STORE_PAGE], []))
        self.assertNotIn("正在自動領取 Epic 限免…", seen)
        self.assertEqual(report.errors[f"claim:{TITLE}"], epic_claim.NO_OFFER)
        everything = repr(app.notifiers["out"].sent) + repr(app.store.events()) + repr(report.errors)
        for word in ("改版", "purchase?offers"):
            self.assertNotIn(word, everything)
        self.assertNotIn(FEED_ID, item["url"] + item["url_text"])
        self.assertNotIn("下訂單", render(template, item) + item["url_hint"] + repr(app.store.events()))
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

    def locator(self, selector):
        assert selector == pwd.DIAG_BUTTON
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
            kept = pwd.save_diagnostic(FakePage(), self.folder, drv.MISSING_BUTTON)
        self.assertEqual(kept, SAVED)
        self.assertEqual(self.names(), ["epic-checkout-diagnostic.png", "epic-checkout-diagnostic.txt"])
        text = (self.folder / NOTE).read_text(encoding="utf-8")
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

    def test_the_button_list_is_capped_over_all_frames_and_each_text_is_cut(self):
        page = FakePage()
        page.frames = [FakeFrame("https://store.epicgames.com/purchase", [(f"a{i} " + "y" * 200, True) for i in range(30)]),
                       FakeFrame("https://payment.example.com/x", [(f"b{i}", True) for i in range(30)])]
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            pwd.save_diagnostic(page, self.folder, drv.MISSING_BUTTON)
        lines = (self.folder / NOTE).read_text(encoding="utf-8").splitlines()
        buttons = [ln for ln in lines if ln.startswith("- ")]
        self.assertEqual(len(buttons), 40)                                   # 30 + the first 10 of the next frame
        self.assertEqual(lines[-40:], buttons)                               # and nothing after them
        self.assertEqual(buttons[30], "- b0（payment.example.com）")
        self.assertEqual(buttons[-1], "- b9（payment.example.com）")
        for i, ln in enumerate(buttons[:30]):
            text = ln[2:ln.index("（")]
            self.assertEqual(len(text), 80, ln)                              # each text cut to 80 characters
            self.assertTrue(text.startswith(f"a{i} yyy"))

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
            kept = pwd.save_diagnostic(failing, self.folder, drv.MISSING_BUTTON)
        self.assertEqual(kept, SAVED_NOTE)   # says only what is really there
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
            pwd.save_diagnostic(Gone(), self.folder, drv.MISSING_BUTTON)
        text = (self.folder / NOTE).read_text(encoding="utf-8")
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
        for part in ("截圖可能拍到你的 Epic 帳號名稱和 IP 位址", "摘要也可能有帳號名稱", "要給別人看之前請自己先檢查"):
            self.assertIn(part, line)
        self.assertNotIn("上傳", line)
        source = (ROOT / "nekoradar" / "epic_claim" / "playwright_driver.py").read_text(encoding="utf-8")
        body = source[source.index("def describe_page"):source.index("def _plain")]
        for word in ("cookies(", "content(", "storage_state", "evaluate", "inner_html", "urlopen", "post_json", "request("):
            self.assertNotIn(word, body)


if __name__ == "__main__":
    unittest.main()
