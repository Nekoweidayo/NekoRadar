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
        for selector in (".btn.primary", ".nav.active", ".tchip.on", ".ctag.on", "#scan-progress .bar i"):
            self.assertIn("var(--accent)", body(selector), selector)
        for selector in (".linkish", ".nav.active i"):                       # as text: the readable shade of it
            self.assertIn("var(--accent-text)", body(selector), selector)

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

    def test_accent_text_is_the_readable_shade_on_both_themes(self):
        self.assertIsNone(body('[data-theme="light"] .linkish:not(.muted), [data-theme="light"] .update-pill'))
        self.assertIn("color: var(--accent-text)", body(".update-pill"))


def theme_vars(theme):
    block = re.search(r'\[data-theme="%s"\]\s*\{([^}]*)\}' % theme, CSS).group(1)
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", block))


ACCENT_JS = ["ACCENTS", "hexRgb", "rgbHex", "mixRgb", "PANELS"]


def accent_colors(cases):
    src = jsrun.source()
    return jsrun.call([*[jsrun.const(c, src) for c in ACCENT_JS], *[jsrun.function(f, src) for f in ("luminance", "contrast", "accentColors")],
                       """const check = (a, th) => { const v = accentColors(a, th), A = hexRgb(a), c = (x, y) => contrast(hexRgb(x), hexRgb(y));
                            return [c(v["--on-accent"], a), c(v["--on-accent"], v["--accent-hover"]),
                                    Math.min(...PANELS[th].map((p) => c(v["--accent-text"], p)))]; };"""], "check", cases)


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class ColoursThatGoWithTheAccent(unittest.TestCase):
    """The text on the accent, the main button under the mouse and the accent as text are worked out
    from the accent in use (not a fixed white), and every one reads (WCAG 4.5:1)."""

    def test_every_accent_reads_on_both_themes(self):
        src = jsrun.source()
        six = re.search(r'^const ACCENTS = \[(.*)\];', src, re.M).group(1).replace('"', "").split(", ")
        odd = ["#ffffff", "#000000", "#777777", "#808080", "#ffff00", "#0000ff", "#3050a0", "#ff0000", "#00ff00", "#5a5a5a", "#e0e0e0"]
        import random
        rnd = random.Random(21)
        some = ["#%06x" % rnd.randrange(0x1000000) for _ in range(120)]
        cases = [[a, th] for a in six + odd + some for th in ("dark", "light")]
        for (a, th), (on, hover, text) in zip(cases, accent_colors(cases)):
            self.assertGreaterEqual(on, 4.5, (a, th, "text on the accent"))
            self.assertGreaterEqual(hover, 4.5, (a, th, "text on the button under the mouse"))
            self.assertGreaterEqual(text, 4.5, (a, th, "the accent as text"))

    def test_the_panels_it_checks_against_are_the_themes_own(self):
        src = jsrun.source()
        panels = jsrun.run(jsrun.const("PANELS", src) + "\ndone(PANELS);")
        for theme in ("dark", "light"):
            v = theme_vars(theme)
            self.assertEqual(panels[theme], [v["--bg"], v["--panel"], v["--panel-2"], v["--panel-3"]], theme)

    def test_the_window_sets_them_with_the_accent(self):
        apply = jsrun.function("applyTheme")
        self.assertIn("accentColors(accent, theme)", apply)
        self.assertNotIn('"#fff"', apply)
        self.assertIn("var(--accent-hover)", body(".btn.primary:hover"))

    def test_no_button_tag_or_badge_is_painted_a_fixed_white(self):
        fixed = re.compile(r"(?<![\w-])color:\s*#fff\b|background:\s*#fff\b", re.I)
        allowed = {".qr"}                                                    # a QR code must be scanned on white
        strays = [sel for sel, b in rules() if fixed.search(b) and sel not in allowed]
        self.assertEqual(strays, [])
        self.assertIn("color: var(--on-bad)", body(".btn.danger-solid"))
        self.assertIn("color: var(--on-gold)", body(".badge.free"))
        self.assertIn("color: var(--text)", body(".thumb .mark span"))
        for theme in ("dark", "light"):
            self.assertIn("--on-bad", theme_vars(theme))

if __name__ == "__main__":
    unittest.main()
