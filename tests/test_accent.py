"""The accent colour is kept for the main button, where you are in the menu, links, the picked Steam
tags and the progress bars (plus the focus ring, which has to stand out). Everything else is drawn in
the text colours."""
import re
import unittest
from pathlib import Path

import jsrun

WEB = Path(__file__).resolve().parents[1] / "nekoradar" / "gui" / "web"
CSS = re.sub(r"/\*.*?\*/", "", (WEB / "style.css").read_text(encoding="utf-8"), flags=re.S)

MAIN_BUTTON = (".btn.primary",)
WHERE_YOU_ARE = (".nav.active",)
LINKS = (".linkish", ".update-pill")
FOCUS = (":focus",)   # :focus and :focus-visible
PICKED_TAGS = (".tchip.on", ".ctag.on")
PROGRESS = ("#scan-progress .bar i", ".update-progress .bar i")   # not grey: the owner asked for colour there
ALLOWED = MAIN_BUTTON + WHERE_YOU_ARE + LINKS + FOCUS + PICKED_TAGS + PROGRESS


def rules():
    """(selector, body) for every rule, the ones inside @media included."""
    return [(s.strip(), b) for s, b in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS)]


def body(selector):
    return next((b for s, b in rules() if s == selector), None)


class WhereTheAccentGoes(unittest.TestCase):
    def test_only_the_main_button_the_current_page_links_and_focus_use_it(self):
        strays = [s for s, b in rules() if "var(--accent)" in b and not any(a in s for a in ALLOWED)]
        self.assertEqual(strays, [])

    def test_it_is_still_used_where_it_should_be(self):
        for selector in (".btn.primary", ".nav.active", ".linkish", ".tchip.on", ".ctag.on", "#scan-progress .bar i"):
            self.assertIn("var(--accent)", body(selector), selector)

    def test_a_game_name_is_in_the_text_colour(self):
        self.assertNotIn("color", body(".card .title"))                      # the card's own colour: --text
        self.assertFalse([s for s, _ in rules() if ".title" in s and ":hover" in s])   # and stays so under the mouse
        self.assertIn("color: var(--muted)", body(".game"))                  # a name in a 紀錄 list
        self.assertIn("color: var(--text)", body("button.game:hover, button.game:focus-visible"))   # also from the keyboard
        names = jsrun.function("eventItems", jsrun.source()).split("return e.data.map", 1)[1]
        self.assertIn('class: "game"', names)
        self.assertNotIn("linkish", names)

    def test_a_switch_and_a_chosen_chip_are_drawn_in_the_text_colour(self):
        self.assertIn("background: var(--text)", body(".switch input:checked + span"))
        self.assertIn("background: var(--bg)", body(".switch input:checked + span::after"))   # the knob stays visible on it
        self.assertEqual(body(".chip.on").strip(), "border-color: var(--text); background: var(--text); color: var(--bg);")
        self.assertIn("background: var(--text)", body(".pill.on"))

    def test_counts_and_labels_are_grey(self):
        self.assertIn("background: var(--panel-3)", body(".nav .count"))
        self.assertIsNone(body(".chipline.accent"))
        self.assertIsNone(body(".tagline.accent"))
        src = jsrun.source()
        self.assertNotIn('"tagline accent"', src)
        self.assertNotIn('chipline ${n ? "accent"', src)

    def test_light_theme_links_keep_their_extra_contrast(self):
        light = body('[data-theme="light"] .linkish:not(.muted), [data-theme="light"] .update-pill')
        self.assertIn("var(--accent) 68%, #000", light)


if __name__ == "__main__":
    unittest.main()
