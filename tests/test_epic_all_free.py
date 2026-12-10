"""Epic auto-claim takes every live 0-yuan giveaway, like Steam: there is no kind filter.
The feed still keeps tag ids and categories (sources/epic.py); old config files that still
name auto_claim_epic_tags load without errors."""
import copy
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the repo on sys.path)
from test_epic_claim import NOW, Harness, giveaway, live_feed

from nekoradar import registry
from nekoradar.config import load
from nekoradar.epic_claim import driver as drv
from nekoradar.sources.epic import parse_feed

OTHER_NS, OTHER_OFFER = "c" * 32, "d" * 32


class AllFreeTest(unittest.TestCase):
    def test_every_live_giveaway_is_claimed_whatever_its_tags(self):
        h = Harness(self)
        h.settings["auto_claim_epic_tags"] = ["epic-tag:1216"]   # left over from an older version: ignored
        action = giveaway()
        action.extra = {**action.extra, "epic_tag_ids": ["1216"], "epic_categories": ["games"]}
        puzzle = giveaway(id=f"{OTHER_NS}:{OTHER_OFFER}", title="Puzzle Game")
        puzzle.extra = {**puzzle.extra, "epic_namespace": OTHER_NS, "epic_offer_id": OTHER_OFFER,
                        "epic_tag_ids": ["1298"], "epic_categories": ["addons"]}
        h.driver.open_checkout = lambda ns, offer: (h.driver.opened.append((ns, offer)) or
                                                   drv.PageState(drv.READY, offer=f"{ns}-{offer}", total=0.0))
        results = h.claimer.run([action, puzzle], NOW)
        self.assertEqual(sorted(r.deal.key for r in results), sorted([action.key, puzzle.key]))
        self.assertEqual(len(h.driver.opened), 2)

    def test_no_kind_filter_is_left(self):
        from nekoradar import epic_claim
        from nekoradar.gui.api import Api
        self.assertFalse(hasattr(registry, "CLAIM_LABELS"))
        self.assertFalse(hasattr(epic_claim, "TAGS_SETTING"))
        self.assertFalse(hasattr(Api, "epic_tag_options"))


class OldConfigTest(unittest.TestCase):
    def write(self, text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = f"{tmp.name}/config.toml"
        Path(p).write_text("[settings]\n" + text, encoding="utf-8")
        return p

    def test_old_tags_setting_is_ignored_whatever_its_value(self):
        for value in ('["epic-tag:1216"]', '"epic-tag:1216"', "[1, 2]", "3"):
            settings = load(self.write(f"auto_claim_epic_tags = {value}\n")).settings
            self.assertNotIn("auto_claim_epic_tags", settings, value)

    def test_not_in_the_defaults(self):
        from nekoradar.config import DEFAULT_SETTINGS
        self.assertNotIn("auto_claim_epic_tags", DEFAULT_SETTINGS)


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


if __name__ == "__main__":
    unittest.main()
