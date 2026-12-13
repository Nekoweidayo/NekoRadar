"""The 規則 and 來源 cards: every icon is the same quiet colour, and the cards in a grid are one height."""
import re
import unittest
from pathlib import Path

import jsrun

WEB = Path(__file__).resolve().parents[1] / "nekoradar" / "gui" / "web"
CSS = (WEB / "style.css").read_text(encoding="utf-8")


def rule(selector):
    found = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", CSS)
    return found.group(1) if found else None


class OneColourIcons(unittest.TestCase):
    def test_an_icon_carries_no_colour_of_its_own(self):
        src = jsrun.source()
        self.assertNotIn("TINT", src)
        self.assertNotIn("--tint", src)
        self.assertNotIn("--tint", CSS)
        self.assertIn('h("span", { class: "ico" }, icon(name))', jsrun.function("tileIcon", src))

    def test_rules_templates_and_sources_all_draw_it_the_same_way(self):
        src = jsrun.source()
        for call in ("tileIcon(ruleIcon(r))", "tileIcon(t.icon)", 'tileIcon(SRC_ICON[s.type] || "globe")'):
            self.assertIn(call, src)

    def test_the_icon_is_grey_in_both_themes(self):
        body = rule(".tile .ico, .tpl .ico, .scard .ico")
        self.assertIsNotNone(body)
        self.assertIn("background: var(--panel-3)", body)
        self.assertIn("color: var(--muted)", body)
        self.assertNotIn("accent", body)


class OneHeight(unittest.TestCase):
    def test_every_card_in_the_grid_is_as_tall_as_the_tallest(self):
        self.assertIn("grid-auto-rows: 1fr", rule(".tiles"))

    def test_the_bottom_line_keeps_its_height_with_or_without_a_control(self):
        self.assertIn("min-height", rule(".tile .foot"))


if __name__ == "__main__":
    unittest.main()
