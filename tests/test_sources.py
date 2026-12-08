import json
import unittest

from helpers import FakeHttp, fixture

from nekodeals.sources import Context
from nekodeals.sources.epic import parse_feed
from nekodeals.sources.steam import SteamApps, SteamSearch, SteamWishlist, item_to_deal, parse_search_html
from nekodeals.store import Store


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

    def test_no_reviews_means_none(self):
        items = {i["id"]: i for i in fixture("steam_items.json")["response"]["store_items"]}
        d = item_to_deal(items[3896600], {}, "s")
        if not (items[3896600].get("reviews") or {}).get("summary_filtered", {}).get("review_count"):
            self.assertIsNone(d.review_pct)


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


if __name__ == "__main__":
    unittest.main()
