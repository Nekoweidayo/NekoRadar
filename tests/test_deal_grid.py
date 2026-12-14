"""The deals grid's 顯示更多 (app.js fillGrid), run in Node."""
import unittest

import helpers  # noqa: F401
import jsrun
from test_data_fetch import run


@unittest.skipUnless(jsrun.NODE, "Node is not installed")
class MoreCardsTest(unittest.TestCase):
    """顯示更多 adds the next 120 cards; it no longer draws every card again."""

    def test_more_appends_only_the_new_cards(self):
        src = jsrun.source()
        r = run("\n".join([
            # Just enough of the DOM for fillGrid: elements with children, append, remove.
            "class El { constructor(tag, attrs, kids) { this.tag = tag; this.attrs = attrs || {}; this.children = [];"
            "  this.parentNode = null; for (const k of kids || []) this.appendChild(k); }",
            "  appendChild(k) { if (k && typeof k === 'object') { k.parentNode = this; this.children.push(k); } }",
            "  append(...ks) { ks.forEach((k) => this.appendChild(k)); }",
            "  replaceChildren(...ks) { this.children.forEach((k) => { k.parentNode = null; }); this.children = []; this.append(...ks); }",
            "  remove() { const p = this.parentNode; if (p) { p.children = p.children.filter((k) => k !== this); this.parentNode = null; } } }",
            "const h = (tag, attrs, ...kids) => new El(tag, attrs, kids.flat());",
            "const $ = () => null;",
            "const document = null;",
            "let observed = 0; class IntersectionObserver { observe() { observed++; } disconnect() {} }",
            "let drawn = 0; const dealCard = (d) => { drawn++; return new El('card', { id: d.id }); };",
            "const S = { deals: Array.from({ length: 300 }, (_, i) => ({ id: i })), shown: 0, keepShown: 0 };",
            "const filteredDeals = () => S.deals;",
            "function rerender() {}",
            jsrun.const("PAGE", src),
            "let moreObserver = null;",
            "let gridNow = null;",
            jsrun.function("fillGrid", src),
            jsrun.function("moreRow", src),
            """
async function main() {
  const grid = new El('grid');
  const steps = [];
  const look = () => ({ drawn, shown: S.shown, cards: grid.children.filter((k) => k.tag === 'card').map((k) => k.attrs.id),
                        more: grid.children.filter((k) => k.attrs.class === 'more-row').length,
                        last: grid.children[grid.children.length - 1].attrs.class || 'card' });
  fillGrid(grid); steps.push(look());
  fillGrid(grid, null, true); steps.push(look());
  fillGrid(grid, null, true); steps.push(look());
  fillGrid(grid); steps.push(look());   // a new filter: starts again from the top
  return steps.map((s) => ({ ...s, cards: [s.cards.length, s.cards[0], s.cards[s.cards.length - 1],
                                          s.cards.every((v, i) => v === i)] }));
}"""]))
        self.assertEqual(r[0], {"drawn": 120, "shown": 120, "cards": [120, 0, 119, True], "more": 1, "last": "more-row"})
        self.assertEqual(r[1], {"drawn": 240, "shown": 240, "cards": [240, 0, 239, True], "more": 1, "last": "more-row"})
        self.assertEqual(r[2], {"drawn": 300, "shown": 360, "cards": [300, 0, 299, True], "more": 0, "last": "card"})
        self.assertEqual(r[3], {"drawn": 420, "shown": 120, "cards": [120, 0, 119, True], "more": 1, "last": "more-row"})


if __name__ == "__main__":
    unittest.main()
