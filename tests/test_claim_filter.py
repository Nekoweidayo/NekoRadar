"""Choosing which kinds of giveaways get auto-claimed (claim_filter), and Epic using it."""
import tempfile
import unittest

import helpers  # noqa: F401  (puts the repo on sys.path)
from helpers import fixture
from test_epic_claim import NOW, FakeDriver, Harness, giveaway, live_feed, make_app

from nekoradar import claim_filter, epic_claim
from nekoradar.config import load
from nekoradar.models import Deal
from nekoradar.sources.epic import parse_feed


def tagged(tags=(), cats=(), **kw):
    d = giveaway(**kw)
    d.extra = {**d.extra, "epic_tag_ids": list(tags), "epic_categories": list(cats)}
    return d


class FilterTest(unittest.TestCase):
    def test_nothing_selected_allows_everything(self):
        for sel in (None, [], [""]):
            self.assertTrue(claim_filter.allows(tagged(), sel))
            self.assertTrue(claim_filter.allows(tagged(["1216"]), sel))

    def test_any_selected_label_is_enough(self):
        d = tagged(["1216", "1370"], ["games"])
        self.assertTrue(claim_filter.allows(d, ["epic-tag:1117", "epic-tag:1216"]))
        self.assertTrue(claim_filter.allows(d, ["epic-cat:games"]))
        self.assertFalse(claim_filter.allows(d, ["epic-tag:1117"]))
        self.assertFalse(claim_filter.allows(tagged(), ["epic-tag:1117"]))  # no tags at all: not picked

    def test_platform_tags_and_unknown_categories_are_not_labels(self):
        d = tagged(["9547", "1216"], ["freegames", "games"])
        self.assertEqual(claim_filter.labels(d), {"epic-tag:1216", "epic-cat:games"})

    def test_steam_can_use_the_same_rule(self):
        d = Deal(store="steam", id="1", title="x", tags=["動作", "獨立"])
        self.assertTrue(claim_filter.allows(d, ["steam-tag:獨立"]))
        self.assertFalse(claim_filter.allows(d, ["steam-tag:策略"]))
        self.assertFalse(claim_filter.allows(d, ["epic-tag:1216"]))

    def test_names(self):
        self.assertEqual(claim_filter.label_name("epic-tag:1216"), "動作")
        self.assertEqual(claim_filter.label_name("epic-tag:99999"), "Epic 標籤 #99999")
        self.assertEqual(claim_filter.label_name("epic-cat:addons"), "追加內容（DLC）")

    def test_options_from_the_feed(self):
        deals = parse_feed(fixture("epic_promotions.json"), "x", "zh-Hant", True)
        opts = claim_filter.options("epic", deals, ["epic-tag:424242"])
        keys = [o["key"] for o in opts]
        self.assertEqual(keys[0].split(":")[0], "epic-cat")           # categories first
        self.assertIn("epic-tag:1216", keys)                           # known genre, always offered
        self.assertIn("epic-tag:21122", keys)                          # seen in the feed, name unknown
        self.assertIn("epic-tag:424242", keys)                         # already picked stays visible
        self.assertNotIn("epic-tag:9547", keys)                        # platform
        self.assertGreater(next(o for o in opts if o["key"] == "epic-tag:1216")["count"], 0)
        self.assertLess(keys.index("epic-tag:1216"), keys.index("epic-tag:21122"))  # named before #id


class FeedTest(unittest.TestCase):
    def test_feed_keeps_tag_ids_and_categories(self):
        d = next(d for d in parse_feed(live_feed(), "x", "zh-Hant", True)
                 if d.id.endswith("c76046dddcdb43619c33ce0395941033"))
        self.assertEqual(d.extra["epic_tag_ids"], ["1216", "1370", "9547"])
        self.assertIn("games/edition/base", d.extra["epic_categories"])


class EpicClaimTagsTest(unittest.TestCase):
    def test_only_picked_kinds_are_claimed(self):
        h = Harness(self)
        h.settings["auto_claim_epic_tags"] = ["epic-tag:1216"]
        action, puzzle = tagged(["1216"]), tagged(["1298"], id="c" * 32 + ":" + "d" * 32)
        puzzle.extra.update(epic_namespace="c" * 32, epic_offer_id="d" * 32)
        results = h.claimer.run([action, puzzle], NOW)
        self.assertEqual([r.deal.key for r in results], [action.key])
        self.assertEqual(h.driver.opened, [("a" * 32, "b" * 32)])
        # not picked: no mark, so picking it later claims it
        h.settings["auto_claim_epic_tags"] = []
        self.assertEqual([r.deal.key for r in h.claimer.run([action, puzzle], NOW)], [puzzle.key])

    def test_nothing_picked_claims_all(self):
        h = Harness(self)
        h.settings["auto_claim_epic_tags"] = []
        self.assertEqual(len(h.claimer.run([tagged(["1298"])], NOW)), 1)

    def test_not_picked_is_still_notified_by_the_rules(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake = FakeDriver()
        fake.open_checkout = lambda ns, offer: __import__("nekoradar.epic_claim.driver", fromlist=["x"]).PageState(
            "ready", offer=f"{ns}-{offer}", total=0.0)
        app = make_app(self, tmp.name, driver=fake)
        app.config.settings["auto_claim_epic_tags"] = ["epic-tag:1117"]  # nobody in the feed is 冒險 among the free ones
        from nekoradar.rules import Rule
        app.config.rules = [Rule.from_config({"name": "Epic 免費", "conditions": [
            {"field": "store", "op": "==", "value": "epic"}, {"field": "is_free", "op": "==", "value": True}]})]
        live = [d for d in parse_feed(live_feed(), "x", "zh-Hant", False) if epic_claim.claimable(d)]
        report = app.scan(now=max(d.starts_at for d in live) + 60)
        self.assertEqual(report.claimed, [])
        notified = {v["title"] for v in report.matched["Epic 免費"]}
        self.assertTrue({d.title for d in live} <= notified)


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


if __name__ == "__main__":
    unittest.main()
