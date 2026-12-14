import json
import unittest
from unittest import mock

from helpers import FIXED_NOW, FakeHttp, fixture

from nekoradar.sources import Context
from nekoradar.sources.epic import parse_feed
from nekoradar.sources.steam import SteamApps, SteamSearch, SteamWishlist, item_to_deal, parse_search_html
from nekoradar.store import Store


class EpicFeed(unittest.TestCase):
    def setUp(self):
        self.deals = {d.title: d for d in parse_feed(fixture("epic_promotions.json"), "epic", "zh-Hant", True)}

    def test_active_discount_uses_share_paid(self):
        d = self.deals["TerraScape"]
        self.assertEqual(d.discount_pct, 30)           # Epic's 70 means you pay 70%
        self.assertEqual(d.price_final, 164.5)
        self.assertEqual(d.price_original, 235.0)
        self.assertFalse(d.upcoming)
        self.assertEqual(d.url, "https://store.epicgames.com/zh-Hant/p/terrascape-2b12b1")

    def test_upcoming_price_is_computed(self):
        d = self.deals["Eternal Threads"]
        self.assertTrue(d.upcoming)
        self.assertEqual(d.discount_pct, 80)
        self.assertAlmostEqual(d.price_final, 55.6)
        self.assertIsNotNone(d.starts_at)

    def test_mystery_free_game(self):
        d = self.deals["Mystery Game 1 - Holiday Sale 2026"]
        self.assertTrue(d.free_to_keep)
        self.assertEqual(d.price_final, 0)
        self.assertIn("/free-games", d.url)
        self.assertTrue(d.extra["mystery"])
        self.assertEqual(d.kind, "other")

    def test_the_giveaway_is_running_at_the_tests_fixed_time(self):
        """helpers.fix_clock puts the scanning tests at FIXED_NOW; the fixture's giveaway must be on then."""
        d = self.deals["Mystery Game 1 - Holiday Sale 2026"]
        self.assertLess(d.starts_at, FIXED_NOW)
        self.assertGreater(d.ends_at, FIXED_NOW + 86400)

    def test_without_upcoming(self):
        deals = parse_feed(fixture("epic_promotions.json"), "epic", "zh-Hant", False)
        self.assertTrue(deals)
        self.assertFalse(any(d.upcoming for d in deals))

    def test_items_without_offer_are_skipped(self):
        self.assertNotIn("Luftrausers", self.deals)

    def test_empty_feed(self):
        self.assertEqual(parse_feed({}, "epic", "en-US", True), [])


class SteamParsing(unittest.TestCase):
    def test_search_rows(self):
        rows = parse_search_html(fixture("steam_search.json")["results_html"])
        self.assertGreaterEqual(len(rows), 5)
        self.assertTrue(all(r["appid"] > 0 for r in rows))
        self.assertTrue(any(r["discount_pct"] > 0 for r in rows))

    def test_item_to_deal(self):
        items = {i["id"]: i for i in fixture("steam_items.json")["response"]["store_items"]}
        d = item_to_deal(items[1361210], {1663: "第一人稱射擊"}, "s")
        self.assertEqual((d.currency, d.price_final, d.price_original, d.discount_pct), ("TWD", 287.0, 1149.0, 75))
        self.assertEqual(d.kind, "game")
        self.assertIn("第一人稱射擊", d.tags)
        self.assertIsNotNone(d.ends_at)
        self.assertIsInstance(d.review_pct, int)
        self.assertTrue(d.image.startswith("https://"))
        self.assertTrue(d.extra["steam_packageid"])
        dlc = item_to_deal(items[844890], {}, "s")
        self.assertEqual(dlc.kind, "dlc")
        self.assertTrue(dlc.free_to_keep)
        self.assertIsNone(item_to_deal(items[999999999], {}, "s"))

    def test_the_sales_are_running_at_the_tests_fixed_time(self):
        """helpers.fix_clock puts the scanning tests at FIXED_NOW; every Steam sale in the fixture must still be on then."""
        from datetime import datetime, timezone
        items = fixture("steam_items.json")["response"]["store_items"]
        ends = [d.ends_at for d in (item_to_deal(i, {}, "s") for i in items) if d and d.ends_at]
        self.assertTrue(ends, "steam_items.json has no sale with an end date: this guard checks nothing")
        first = min(ends)
        at = lambda ts: datetime.fromtimestamp(ts, timezone.utc).isoformat()
        self.assertGreater(first, FIXED_NOW,
                           f"the earliest Steam sale in steam_items.json ends at {at(first)}, before the tests' "
                           f"fixed time {at(FIXED_NOW)} (helpers.FIXED_NOW): move FIXED_NOW to when the fixtures were captured")

    def test_no_reviews_means_none(self):
        items = {i["id"]: i for i in fixture("steam_items.json")["response"]["store_items"]}
        d = item_to_deal(items[3896600], {}, "s")
        if not (items[3896600].get("reviews") or {}).get("summary_filtered", {}).get("review_count"):
            self.assertIsNone(d.review_pct)


class ItemInfo(unittest.TestCase):
    def info(self, answer):
        from nekoradar.sources.steam import item_info
        http = FakeHttp()
        http.get_json = lambda url, params=None, **kw: answer() if callable(answer) else answer
        return item_info(http, 10)

    def test_found_unknown_and_unreachable(self):
        from nekoradar.net import HttpError
        ok = {"response": {"store_items": [{"success": 1, "name": "G", "is_free": True,
                                            "related_items": {"parent_appid": 5}}]}}
        self.assertEqual(self.info(ok), {"name": "G", "parent_appid": 5, "is_free": True})
        self.assertEqual(self.info({"response": {"store_items": [{"success": 2}]}}), {})   # Steam doesn't know it
        self.assertEqual(self.info({"response": {}}), {})
        self.assertIsNone(self.info(lambda: (_ for _ in ()).throw(HttpError("u", 503, "x"))))  # can't ask


class SteamSources(unittest.TestCase):
    def ctx(self, http):
        return Context(http, Store(":memory:"), {})

    def test_search_passes_params_and_enriches(self):
        http = FakeHttp()
        src = SteamSearch("s", {"pages": 1, "params": {"specials": 1, "tags": 19}}, self.ctx(http))
        deals = src.fetch()
        self.assertTrue(deals)
        self.assertTrue(all(d.discount_pct > 0 for d in deals))
        search = [p for u, p in http.gets if "search" in u][0]
        self.assertEqual((search["specials"], search["tags"], search["cc"]), (1, 19, "tw"))
        items = [p for u, p in http.gets if "GetItems" in u][0]
        self.assertEqual(json.loads(items["input_json"])["context"]["country_code"], "TW")

    def test_tag_list_cached(self):
        http = FakeHttp()
        ctx = self.ctx(http)
        SteamApps("a", {"appids": [1361210]}, ctx).fetch()
        SteamApps("a", {"appids": [1361210]}, ctx).fetch()
        self.assertEqual(sum("GetTagList" in u for u, _ in http.gets), 1)

    def test_watch_list_keeps_undiscounted_when_asked(self):
        http = FakeHttp()
        deals = SteamApps("a", {"appids": [1361210, 844890], "only_discounted": False}, self.ctx(http)).fetch()
        self.assertEqual(len(deals), 2)

    def test_wishlist_needs_steamid(self):
        with self.assertRaises(ValueError):
            SteamWishlist("w", {"steamid": "me"}, self.ctx(FakeHttp())).fetch()

    def test_wishlist(self):
        http = FakeHttp()
        http.routes["https://api.steampowered.com/IWishlistService/GetWishlist/v1/"] = {
            "response": {"items": [{"appid": 1361210, "priority": 1}]}}
        deals = SteamWishlist("w", {"steamid": "76561190000000000"}, self.ctx(http)).fetch()
        self.assertEqual([d.id for d in deals], ["1361210"])


def _app(appid, options):
    best = options[0]
    return {"item_type": 0, "id": appid, "appid": appid, "success": 1, "visible": True, "name": f"Game {appid}",
            "type": 0, "best_purchase_option": best, "purchase_options": options}


SALE_BUNDLE = {"item_type": 2, "id": 98115, "success": 1, "visible": True, "name": "Edge Collection",
               "store_url_path": "bundle/98115/Edge_Collection", "included_appids": [10, 20, 30],
               "reviews": {"summary_filtered": {"review_count": 500000, "percent_positive": 90}},
               "best_purchase_option": {"bundleid": 98115, "final_price_in_cents": "107400",
                                        "original_price_in_cents": "114700", "discount_pct": 6,
                                        "bundle_discount_pct": 5, "price_before_bundle_discount": "120800",
                                        "combined_discount_pct": 11, "formatted_final_price": "NT$ 1,074.00"}}
FIXED_BUNDLE = {"item_type": 2, "id": 232, "success": 1, "visible": True, "name": "Complete Pack",
                "store_url_path": "bundle/232/Complete_Pack", "included_appids": [10, 40],
                "best_purchase_option": {"bundleid": 232, "final_price_in_cents": "236200", "bundle_discount_pct": 10,
                                         "price_before_bundle_discount": "262800", "combined_discount_pct": 10,
                                         "formatted_final_price": "NT$ 2,362.00"}}
SUB = {"item_type": 1, "id": 1686532, "success": 1, "visible": True, "name": "Game + DLC",
       "store_url_path": "sub/1686532/", "included_appids": [10, 11],
       "best_purchase_option": {"packageid": 1686532, "final_price_in_cents": "116000",
                                "original_price_in_cents": "145000", "discount_pct": 20,
                                "active_discounts": [{"discount_end_date": 1797530400}],
                                "formatted_final_price": "NT$ 1,160.00"}}


class SteamBundles(unittest.TestCase):
    def http(self):
        app = _app(10, [{"packageid": 1, "final_price_in_cents": "500", "original_price_in_cents": "1000",
                         "discount_pct": 50, "formatted_final_price": "NT$ 5"},
                        {"bundleid": 98115, "discount_pct": 6, "bundle_discount_pct": 5},
                        {"bundleid": 232, "bundle_discount_pct": 10}])        # fixed discount only: not a sale
        http = FakeHttp()
        http.routes["https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"] = {
            "response": {"store_items": [app, SALE_BUNDLE, FIXED_BUNDLE, SUB]}}
        rows = ('<a href="x" data-ds-appid="10" data-ds-itemkey="App_10"><span class="title">Game</span></a>'
                '<a href="y" data-ds-packageid="1686532" data-ds-appid="10,11" data-ds-itemkey="Sub_1686532"></a>'
                '<a href="z" data-ds-packageid="777" data-ds-appid="10" data-ds-itemkey="Sub_777"></a>')
        http.routes["https://store.steampowered.com/search/results/"] = {"results_html": rows, "total_count": 3}
        return http

    def test_search_rows_with_packages(self):
        from nekoradar.sources.steam import parse_search_others
        rows = self.http().routes["https://store.steampowered.com/search/results/"]["results_html"]
        self.assertEqual(parse_search_others(rows), [("packageid", 1686532)])   # a one-game package is the game
        self.assertEqual(parse_search_others('<a data-ds-bundleid="5" data-ds-appid="1,2">'), [("bundleid", 5)])

    def test_bundle_prices(self):
        d = item_to_deal(SALE_BUNDLE, {}, "s")
        self.assertEqual((d.id, d.kind, d.url), ("bundle98115", "bundle",
                                                 "https://store.steampowered.com/bundle/98115/Edge_Collection"))
        self.assertEqual((d.price_final, d.price_original, d.discount_pct), (1074.0, 1208.0, 11))
        self.assertTrue(d.extra["on_sale"])
        self.assertEqual(d.extra["bundle_discount_pct"], 5)
        self.assertIsNone(d.extra["steam_appid"])
        self.assertIsNone(d.extra["steam_packageid"])                           # never auto-claimed
        self.assertFalse(item_to_deal(FIXED_BUNDLE, {}, "s").extra["on_sale"])
        self.assertEqual(d.image, "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/10/header.jpg")
        s = item_to_deal(SUB, {}, "s")
        self.assertEqual((s.id, s.kind, s.discount_pct, s.extra["steam_packageid"]), ("sub1686532", "bundle", 20, 1686532))
        self.assertEqual(s.extra["steam_included_appids"], [10, 11])

    def test_search_finds_packages_and_bundles_on_sale(self):
        src = SteamSearch("s", {"pages": 1}, Context(self.http(), Store(":memory:"), {}))
        ids = sorted(d.id for d in src.fetch())
        self.assertEqual(ids, ["10", "bundle98115", "sub1686532"])               # not the fixed-discount bundle

    def test_bundles_can_be_turned_off(self):
        src = SteamSearch("s", {"pages": 1, "bundles": False}, Context(self.http(), Store(":memory:"), {}))
        self.assertEqual([d.id for d in src.fetch()], ["10"])

    def test_a_bundle_without_id_is_skipped_not_fatal(self):
        broken = {k: v for k, v in SALE_BUNDLE.items() if k != "id"}
        self.assertIsNone(item_to_deal(broken, {}, "s"))
        odd = {**SUB, "best_purchase_option": {**SUB["best_purchase_option"], "final_price_in_cents": "x"}}
        http = self.http()
        http.get_json = lambda url, params=None, **kw: (
            {"response": {"store_items": [odd, SALE_BUNDLE]}} if "GetItems" in url else FakeHttp.get_json(http, url, params))
        src = SteamApps("a", {"appids": [10], "bundles": False, "only_discounted": False},
                        Context(http, Store(":memory:"), {}))
        self.assertEqual([d.id for d in src.fetch()], ["bundle98115"])           # the odd item alone is left out

    def test_only_discounted_drops_a_bundle_whose_games_are_not_on_sale(self):
        # The game lists bundle 232 as on sale, but the bundle's own answer has only its fixed discount.
        app = _app(10, [{"packageid": 1, "final_price_in_cents": "500", "original_price_in_cents": "1000",
                         "discount_pct": 50}, {"bundleid": 232, "discount_pct": 4}])
        http = FakeHttp()
        http.routes["https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"] = {
            "response": {"store_items": [app, FIXED_BUNDLE]}}

        def ids(only):
            src = SteamApps("a", {"appids": [10], "only_discounted": only}, Context(http, Store(":memory:"), {}))
            return sorted(d.id for d in src.fetch())
        self.assertEqual(ids(False), ["10", "bundle232"])
        self.assertEqual(ids(True), ["10"])

    def test_a_bundle_seen_from_two_games_keeps_its_biggest_discount(self):
        a = _app(10, [{"packageid": 1, "final_price_in_cents": "500", "original_price_in_cents": "1000",
                       "discount_pct": 50}, {"bundleid": 7, "discount_pct": 5, "combined_discount_pct": 9}])
        b = _app(20, [{"packageid": 2, "final_price_in_cents": "500", "original_price_in_cents": "1000",
                       "discount_pct": 50}, {"bundleid": 7, "discount_pct": 30, "combined_discount_pct": 35},
                      {"bundleid": 8, "discount_pct": 10, "combined_discount_pct": 12}])
        http = FakeHttp()
        http.routes["https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"] = {"response": {"store_items": [a, b]}}
        src = SteamApps("a", {"appids": [10, 20]}, Context(http, Store(":memory:"), {}))
        with mock.patch("nekoradar.sources.steam.MAX_BUNDLES", 1):
            deals, found = src._details([10, 20], find_bundles=True)
        self.assertEqual(found, [("bundleid", 7)])                               # 35 % beats 12 %; capped at 1

    def test_search_pages_shrink_to_what_steam_has(self):
        http = self.http()
        http.routes["https://store.steampowered.com/search/results/"]["total_count"] = 120
        steps = []
        ctx = Context(http, Store(":memory:"), {})
        src = SteamSearch("s", {"pages": 5, "page_size": 50, "bundles": False}, ctx)
        src.step = lambda text, frac=None: steps.append(text)
        src.fetch()
        searches = [t for t in steps if t.startswith("搜尋特價")]
        self.assertEqual(searches, ["搜尋特價", "搜尋特價，第 1/5 頁", "搜尋特價，第 2/3 頁", "搜尋特價，第 3/3 頁"])  # 120 = 3 pages
        self.assertEqual(sum("search" in u for u, _ in http.gets), 3)

    def test_name_search_finds_packages(self):
        from nekoradar.sources.steam import SteamTerms
        src = SteamTerms("t", {"terms": ["Game"]}, Context(self.http(), Store(":memory:"), {}))
        ids, others = src.targets()
        self.assertEqual((set(ids), others), ({10}, [("packageid", 1686532)]))
        self.assertIn("sub1686532", [d.id for d in src.fetch()])

    def test_no_bundle_state_left_on_the_source(self):
        src = SteamSearch("s", {"pages": 1}, Context(self.http(), Store(":memory:"), {}))
        src.fetch()
        self.assertFalse(hasattr(src, "others") or hasattr(src, "_found_bundles"))

    def test_rules_skip_bundles_unless_they_ask(self):
        from nekoradar.rules import Rule
        d = item_to_deal(SALE_BUNDLE, {}, "s")
        plain = Rule.from_config({"name": "a", "conditions": [{"field": "discount_pct", "op": ">=", "value": 5}]})
        typed = Rule.from_config({"name": "b", "conditions": [{"field": "kind", "op": "==", "value": "bundle"}]})
        expr = Rule.from_config({"name": "c", "expr": "kind == 'bundle' and discount_pct > 5"})
        self.assertFalse(plain.matches(d))
        self.assertTrue(typed.matches(d))
        self.assertTrue(expr.matches(d))
        self.assertFalse(plain.matches(item_to_deal(SUB, {}, "s")))              # packages too
        free = json.loads(json.dumps(SALE_BUNDLE))
        free["best_purchase_option"].update(final_price_in_cents="0", combined_discount_pct=100)
        self.assertTrue(plain.matches(item_to_deal(free, {}, "s")))              # a free bundle still reaches everyone

    def test_only_a_real_kind_name_counts(self):
        from nekoradar.rules import Rule
        d = item_to_deal(SALE_BUNDLE, {}, "s")
        for text in ("title == 'kind'", "'kind' in title", "has(tags, 'kind of fun')", "discount_pct > 5"):
            r = Rule.from_config({"name": "x", "expr": text})
            self.assertFalse(r.mentions_kind, text)
            self.assertFalse(r.matches(d), text)
        for text in ("kind != 'dlc'", "kind in ['bundle', 'game'] or discount_pct > 50"):
            self.assertTrue(Rule.from_config({"name": "y", "expr": text}).mentions_kind, text)
        self.assertTrue(Rule.from_config({"name": "z", "conditions": [
            {"field": "kind", "op": "in", "value": ["bundle"]}]}).mentions_kind)

    def test_other_stores_can_use_the_same_flag(self):
        from nekoradar.models import Deal
        from nekoradar.rules import KIND_RULES_ONLY, Rule
        plain = Rule.from_config({"name": "a", "conditions": [{"field": "discount_pct", "op": ">=", "value": 5}]})
        d = Deal(store="epic", id="x", title="Pack", kind="bundle", discount_pct=50)
        self.assertTrue(plain.matches(d))                                        # nothing special about the name "bundle"
        d.extra[KIND_RULES_ONLY] = True
        self.assertFalse(plain.matches(d))


if __name__ == "__main__":
    unittest.main()
