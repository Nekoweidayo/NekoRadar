"""Choosing which kinds of giveaways get auto-claimed (claim_filter), and Epic using it."""
import copy
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401  (puts the repo on sys.path)
from helpers import fixture
from test_epic_claim import NOW, FakeDriver, Harness, giveaway, live_feed, make_app

from nekoradar import claim_filter, epic_claim, registry
from nekoradar.config import load
from nekoradar.epic_claim import driver as drv
from nekoradar.models import Deal
from nekoradar.sources.epic import parse_feed

OTHER_NS, OTHER_OFFER = "c" * 32, "d" * 32


def tagged(tags=(), cats=(), **kw):
    d = giveaway(**kw)
    d.extra = {**d.extra, "epic_tag_ids": list(tags), "epic_categories": list(cats)}
    return d


def other(tags=(), cats=()):
    d = tagged(tags, cats, id=f"{OTHER_NS}:{OTHER_OFFER}", title="Puzzle Game")
    d.extra.update(epic_namespace=OTHER_NS, epic_offer_id=OTHER_OFFER)
    return d


class FilterTest(unittest.TestCase):
    def test_nothing_selected_allows_everything(self):
        for sel in (None, [], [""], "  "):
            self.assertTrue(claim_filter.allows(tagged(), sel))
            self.assertTrue(claim_filter.allows(tagged(["1216"]), sel))

    def test_any_selected_label_is_enough(self):
        d = tagged(["1216", "1370"], ["games"])
        self.assertTrue(claim_filter.allows(d, ["epic-tag:1117", "epic-tag:1216"]))
        self.assertTrue(claim_filter.allows(d, ["epic-cat:games"]))
        self.assertFalse(claim_filter.allows(d, ["epic-tag:1117"]))
        self.assertFalse(claim_filter.allows(tagged(), ["epic-tag:1117"]))  # no tags at all: not picked

    def test_a_single_string_is_one_item(self):
        self.assertEqual(claim_filter.normalize("epic-tag:1216"), ["epic-tag:1216"])
        self.assertTrue(claim_filter.allows(tagged(["1216"]), "epic-tag:1216"))
        self.assertFalse(claim_filter.allows(tagged(["1117"]), "epic-tag:1216"))

    def test_platform_tags_and_unknown_categories_are_not_labels(self):
        d = tagged(["9547", "1216"], ["freegames", "games"])
        self.assertEqual(claim_filter.labels(d), {"epic-tag:1216", "epic-cat:games"})

    def test_malformed_extra_values_are_ignored(self):
        d = tagged([True, None, {"x": 1}, 1216, ""], [None, 3, ["games"], "addons"])
        self.assertEqual(claim_filter.labels(d), {"epic-tag:1216", "epic-cat:addons"})
        d.extra["epic_tag_ids"] = "1216"   # not a list
        d.extra["epic_categories"] = {"path": "games"}
        self.assertEqual(claim_filter.labels(d), set())

    def test_stores_without_a_labeler_have_no_labels(self):
        d = Deal(store="steam", id="1", title="x", tags=["動作"])
        self.assertNotIn("steam", registry.CLAIM_LABELS)
        self.assertEqual(claim_filter.labels(d), set())
        self.assertEqual(claim_filter.options("steam", [d]), [])

    def test_names(self):
        self.assertEqual(claim_filter.name("epic", "epic-tag:1216"), "動作")
        self.assertEqual(claim_filter.name("epic", "epic-tag:99999"), "Epic 標籤 #99999")
        self.assertEqual(claim_filter.name("epic", "epic-cat:addons"), "DLC")
        for raw in ("動作", "epic-tag:", ":"):   # never an empty button
            self.assertTrue(claim_filter.name("epic", raw))


class OptionsTest(unittest.TestCase):
    def setUp(self):
        self.deals = parse_feed(live_feed(), "x", "zh-Hant", True)

    def test_first_four_are_the_categories_in_order(self):
        opts = claim_filter.options("epic", self.deals)
        self.assertEqual([o["label"] for o in opts[:4]], ["遊戲", "主程式", "DLC", "組合包"])
        self.assertTrue(all(o["group"] == "category" for o in opts[:4]))
        self.assertTrue(all(o["hint"] for o in opts[:4]))

    def test_known_genres_always_listed_in_order_single_and_multi_last(self):
        opts = claim_filter.options("epic", [])
        genres = [o["label"] for o in opts if o["group"] == "genre"]
        self.assertEqual(genres[:2], ["動作", "冒險"])
        self.assertEqual(genres[-2:], ["單人", "多人"])
        self.assertEqual(len(genres), 10)

    def test_unknown_tags_are_folded_unless_picked(self):
        opts = claim_filter.options("epic", self.deals, ["epic-tag:424242"])
        by = {o["key"]: o for o in opts}
        self.assertEqual(by["epic-tag:21122"]["group"], "more")      # seen in the feed, name unknown
        self.assertEqual(by["epic-tag:424242"]["group"], "genre")    # picked: stays in view
        self.assertNotIn("epic-tag:9547", by)                         # platform

    def test_counts_only_claimable_deals_of_this_store(self):
        steam = Deal(store="steam", id="9", title="s", extra={"epic_tag_ids": ["1216"]})
        opts = claim_filter.options("epic", self.deals + [steam], countable=epic_claim.claimable)
        by = {o["key"]: o["count"] for o in opts}
        live = [d for d in self.deals if epic_claim.claimable(d)]
        self.assertEqual(by["epic-tag:1216"], sum("1216" in d.extra["epic_tag_ids"] for d in live))
        self.assertEqual(by["epic-cat:bundles"], 0)   # the bundle in the feed is a paid sale / upcoming

    def test_counts_by_default_include_every_deal_of_the_store(self):
        opts = claim_filter.options("epic", self.deals)
        self.assertGreater({o["key"]: o["count"] for o in opts}["epic-cat:bundles"], 0)

    def test_default_counts_skip_other_stores(self):
        # The default countable takes every deal, so only the store check keeps the Steam one out.
        steam = Deal(store="steam", id="9", title="s", extra={"epic_tag_ids": ["1216"]})
        alone = {o["key"]: o["count"] for o in claim_filter.options("epic", self.deals)}
        mixed = {o["key"]: o["count"] for o in claim_filter.options("epic", self.deals + [steam])}
        self.assertEqual(mixed["epic-tag:1216"], alone["epic-tag:1216"])


class FeedTest(unittest.TestCase):
    def test_feed_keeps_tag_ids_and_categories(self):
        d = next(d for d in parse_feed(live_feed(), "x", "zh-Hant", True)
                 if d.id.endswith("c76046dddcdb43619c33ce0395941033"))
        self.assertEqual(d.extra["epic_tag_ids"], ["1216", "1370", "9547"])
        self.assertIn("games/edition/base", d.extra["epic_categories"])

    def test_malformed_feed(self):
        data = copy.deepcopy(live_feed())
        e = data["data"]["Catalog"]["searchStore"]["elements"][0]
        e["tags"] = [{"id": 1216}, {"id": True}, {"id": None}, {"id": ["x"]}, "1117", {"name": "x"}, {"id": " 1117 "}]
        e["categories"] = [{"path": "games"}, {"path": 5}, {"path": None}, "addons", {"path": ["bundles"]}]
        d = next(d for d in parse_feed(data, "x", "zh-Hant", True) if d.id.endswith(e["id"]))
        self.assertEqual(d.extra["epic_tag_ids"], ["1216", "1117"])
        self.assertEqual(d.extra["epic_categories"], ["games"])
        e["tags"], e["categories"] = "oops", {"path": "games"}
        d = next(d for d in parse_feed(data, "x", "zh-Hant", True) if d.id.endswith(e["id"]))
        self.assertEqual((d.extra["epic_tag_ids"], d.extra["epic_categories"]), ([], []))


class EpicClaimTagsTest(unittest.TestCase):
    def test_only_picked_kinds_are_claimed(self):
        h = Harness(self)
        h.settings["auto_claim_epic_tags"] = ["epic-tag:1216"]
        action, puzzle = tagged(["1216"]), other(["1298"])
        h.driver.open_checkout = lambda ns, offer: (h.driver.opened.append((ns, offer)) or
                                                   drv.PageState(drv.READY, offer=f"{ns}-{offer}", total=0.0))
        results = h.claimer.run([action, puzzle], NOW)
        self.assertEqual([r.deal.key for r in results], [action.key])
        self.assertEqual(h.driver.opened, [("a" * 32, "b" * 32)])
        # picking it later claims it
        h.settings["auto_claim_epic_tags"] = []
        self.assertEqual([r.deal.key for r in h.claimer.run([action, puzzle], NOW)], [puzzle.key])

    def test_nothing_picked_claims_all(self):
        h = Harness(self)
        h.settings["auto_claim_epic_tags"] = []
        self.assertEqual(len(h.claimer.run([tagged(["1298"])], NOW)), 1)

    def test_skipping_is_logged_once_per_giveaway(self):
        h = Harness(self)
        h.settings["auto_claim_epic_tags"] = ["epic-tag:1216"]
        for t in (NOW, NOW + 60, NOW + 86400):
            self.assertEqual(h.claimer.run([other(["1298"])], t), [])
        lines = [e["message"] for e in h.store.events() if "不在所選類型" in e["message"]]
        self.assertEqual(lines, ["《Puzzle Game》不在所選類型，沒有自動領（Epic）"])
        self.assertEqual(h.made, 0)

    def test_not_picked_is_still_notified_by_the_rules(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        made = []
        app = make_app(self, tmp.name)
        app.epic.driver_factory = lambda: made.append(1) or FakeDriver()
        app.config.settings["auto_claim_epic_tags"] = ["epic-tag:1117"]  # none of the free ones is 冒險
        from nekoradar.rules import Rule
        app.config.rules = [Rule.from_config({"name": "Epic 免費", "conditions": [
            {"field": "store", "op": "==", "value": "epic"}, {"field": "is_free", "op": "==", "value": True}]})]
        live = [d for d in parse_feed(live_feed(), "x", "zh-Hant", False) if epic_claim.claimable(d)]
        report = app.scan(now=max(d.starts_at for d in live) + 60)
        self.assertEqual((report.claimed, made), ([], []))
        self.assertTrue({d.title for d in live} <= {v["title"] for v in report.matched["Epic 免費"]})


class ApiTest(unittest.TestCase):
    def api(self, tags_toml):
        from nekoradar.gui.api import Api
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name)
        app.config.settings["auto_claim_epic_tags"] = tags_toml
        claim_filter.problems(app.config.settings)   # normalizes it, as config.load does
        live = parse_feed(live_feed(), "Epic 免費遊戲", "zh-Hant", True)
        steam = Deal(store="steam", id="77", title="Steam game", extra={"epic_tag_ids": ["1216"]})
        app.store.save_deals("Epic 免費遊戲", live, NOW)
        app.store.save_deals("Steam 限時免費", [steam], NOW)
        return Api(mock.Mock(require_app=lambda: app, raw={"settings": {"auto_claim_epic_tags": tags_toml}})), app

    def test_a_string_setting_comes_back_as_one_item(self):
        api, _ = self.api("epic-tag:1216")
        r = api.epic_tag_options()
        self.assertEqual(r["selected"], ["epic-tag:1216"])
        self.assertNotIn("e", [o["key"] for o in r["options"]])

    def test_options_read_only_epic_deals_and_count_only_claimable(self):
        api, app = self.api([])
        with mock.patch.object(app.store, "active_deals", wraps=app.store.active_deals) as seen:
            r = api.epic_tag_options()
        self.assertEqual(seen.call_args.kwargs.get("store"), "epic")
        by = {o["key"]: o["count"] for o in r["options"]}
        live = [d for d in parse_feed(live_feed(), "x", "zh-Hant", True) if epic_claim.claimable(d)]
        self.assertEqual(by["epic-tag:1216"], sum("1216" in d.extra["epic_tag_ids"] for d in live))
        self.assertEqual([o["label"] for o in r["options"][:4]], ["遊戲", "主程式", "DLC", "組合包"])


class ConfigTest(unittest.TestCase):
    def write(self, text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = f"{tmp.name}/config.toml"
        open(p, "w", encoding="utf-8").write("[settings]\n" + text)
        return p

    def test_default_is_all(self):
        self.assertEqual(load(self.write("")).settings["auto_claim_epic_tags"], [])

    def test_single_string_is_a_list(self):
        self.assertEqual(load(self.write('auto_claim_epic_tags = "epic-tag:1216"\n')).settings["auto_claim_epic_tags"],
                         ["epic-tag:1216"])

    def test_wrong_type_is_reported(self):
        from nekoradar.config import ConfigError
        with self.assertRaises(ConfigError):
            load(self.write("auto_claim_epic_tags = [1, 2]\n"))

    def test_every_auto_claim_tags_setting_is_checked(self):
        from nekoradar.config import ConfigError
        with self.assertRaises(ConfigError) as e:
            load(self.write("auto_claim_steam_tags = 3\n"))
        self.assertIn("auto_claim_steam_tags", str(e.exception))
        self.assertEqual(load(self.write('auto_claim_steam_tags = "steam-tag:19"\n')).settings["auto_claim_steam_tags"],
                         ["steam-tag:19"])


if __name__ == "__main__":
    unittest.main()
