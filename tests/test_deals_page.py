"""The 特價 page: everything that narrows the list (a dropdown, 8 chips) sits in one panel behind
「篩選」, whose button says how many filters are on; the order is a dropdown right of it; a card says
the name, the price with its discount, the store and how long is left; the giveaways are cards of
one height at the top. Runs app.js's pieces in Node with a small fake document."""
import json
import unittest

import jsrun

from test_timeline import FAKE_DOM

PIECES = ["h", "span", "select", "pills", "filterCount", "filterPanel", "filteredDeals", "sortDeals", "dealMeta", "dealCard"]
CONSTS = ["FILTER_DEFAULTS", "KIND_FILTERS", "STORE", "KIND", "now", "left"]
SORTS = 'const SORTS = [["-discount_pct", "折扣最多"], ["price_final", "價格最低"]];'
STATE = """
const S = { deals: [], f: { q: "", store: "all", kind: "game", min: 0, sort: "-discount_pct", matched: false, hideOwned: false } };
const img = () => null; let shown = null; const openDeal = (d) => { shown = d.key; };
const changes = [];
const make = (steamIn = true) => filterPanel(S.f, steamIn, () => changes.push(true));
const rows = (p) => cls(p.panel, "fp-row").map((r) => text(r.children[0]));
const pick = (p, label) => p.panel.all((k) => k.tag === "button" && text(k) === label)[0];
const sel = (p, label) => p.panel.all((k) => k.tag === "select" && k.attrs["aria-label"] === label)[0];
const badge = (p) => { const n = cls(p.btn, "n")[0]; return n.hidden ? "" : text(n); };
"""


def page(script):
    src = jsrun.source()
    return jsrun.run("\n".join([FAKE_DOM, *[jsrun.const(c, src) for c in CONSTS], SORTS,
                                *[jsrun.function(n, src) for n in PIECES], STATE, script]))


def deal(**kw):
    d = {"key": "steam:1", "store": "steam", "kind": "game", "title": "Dying Light", "price_final": 79, "price_text": "NT$ 79",
         "price_original": 790, "original_text": "NT$ 790", "discount_pct": 90, "ends_at": None, "ends_text": "", "image": "",
         "free_to_keep": False, "owned": False, "at_history_low": False, "tags": ["動作"], "matched_rules": ["好評大作"],
         "review_pct": 96, "review_count": 1000, "review_label": "壓倒性好評"}
    return {**d, **kw}


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class FilterPanel(unittest.TestCase):
    def test_how_many_filters_are_on(self):
        f = {"q": "", "store": "all", "kind": "game", "min": 0, "sort": "-discount_pct", "matched": False, "hideOwned": False}
        cases = [[f, True], [{**f, "q": "hades", "sort": "price_final"}, True], [{**f, "store": "epic"}, True],
                 [{**f, "kind": "all"}, True], [{**f, "min": 75, "matched": True}, True],
                 [{**f, "store": "steam", "kind": "dlc", "min": 50, "matched": True, "hideOwned": True}, True],
                 [{**f, "hideOwned": True}, False]]
        got = page(f"done({json.dumps(cases)}.map(([f, steamIn]) => filterCount(f, steamIn)));")
        # searching and sorting are not filters; 「隱藏已擁有」 does nothing without a Steam sign-in
        self.assertEqual(got, [0, 0, 1, 1, 2, 5, 0])

    def test_closed_until_the_button_is_pressed(self):
        got = page("""const p = make();
            const before = [p.panel.hidden, p.btn.attrs["aria-expanded"], p.btn.attrs["aria-controls"] === p.panel.attrs.id, text(p.btn), badge(p)];
            p.btn.click(); const open = [p.panel.hidden, p.btn.attrs["aria-expanded"], S.f.panel];
            p.btn.click();
            done({ before, open, after: [p.panel.hidden, p.btn.attrs["aria-expanded"]], rows: rows(p), label: p.panel.attrs["aria-label"] });""")
        self.assertEqual(got["before"], [True, "false", True, "篩選", ""])      # just 「篩選」, no number
        self.assertEqual(got["open"], [False, "true", True])
        self.assertEqual(got["after"], [True, "false"])
        self.assertEqual(got["rows"], ["商店", "折扣", "類型", "只看"])   # every filter is in here; the order is not a filter
        self.assertEqual(got["label"], "篩選特價")

    def test_the_panel_holds_every_old_filter(self):
        got = page("""const p = make();
            done({ buttons: p.panel.all((k) => k.tag === "button").map(text),
                   kinds: sel(p, "類型").children.map(text), sorts: sel(p, "排序") || null,
                   owned: text(cls(p.panel, "check")[0]) });""")
        self.assertEqual(got["buttons"], ["全部", "Steam", "Epic", "所有折扣", "-50% 以上", "-75% 以上", "-90% 以上", "符合我的規則", "清除篩選"])
        self.assertEqual(got["kinds"], ["只看遊戲", "只看 DLC", "只看組合包", "只看其他類型", "全部類型"])
        self.assertIsNone(got["sorts"])
        self.assertEqual(got["owned"], "隱藏已擁有")

    def test_picking_filters_shows_the_number_and_filters_the_list(self):
        deals = [deal(), deal(key="epic:1", store="epic", title="Epic Game", discount_pct=40, matched_rules=[]),
                 deal(key="steam:2", kind="dlc", title="A DLC", discount_pct=80, owned=True)]
        got = page(f"""S.deals = {json.dumps(deals, ensure_ascii=False)};
            const p = make(); const seen = []; const titles = () => filteredDeals().map((d) => d.title);
            const note = () => seen.push([badge(p), p.btn.attrs["aria-label"], titles()]);
            note();
            pick(p, "Epic").click(); note();
            pick(p, "全部").click(); pick(p, "-75% 以上").click(); note();
            sel(p, "類型").on.change({{ target: {{ value: "all" }} }}); note();
            pick(p, "符合我的規則").click(); note();
            cls(p.panel, "check")[0].children[0].on.change({{ target: {{ checked: true }} }}); note();
            const pressed = p.panel.all((k) => k.attrs["aria-pressed"] === "true").map(text);
            done({{ seen, pressed, changes, foot: cls(p.panel, "fp-foot")[0].hidden }});""")
        self.assertEqual(got["seen"], [
            ["", "篩選", ["Dying Light", "Epic Game"]],
            ["1", "篩選，已套用 1 項", ["Epic Game"]],
            ["1", "篩選，已套用 1 項", ["Dying Light"]],
            ["2", "篩選，已套用 2 項", ["Dying Light", "A DLC"]],
            ["3", "篩選，已套用 3 項", ["Dying Light", "A DLC"]],
            ["4", "篩選，已套用 4 項", ["Dying Light"]]])
        self.assertEqual(got["pressed"], ["全部", "-75% 以上", "符合我的規則"])     # read out as pressed, not only coloured
        self.assertEqual(got["changes"], [True] * 6)                            # every pick redraws the list
        self.assertFalse(got["foot"])

    def test_clear_puts_everything_back(self):
        got = page("""Object.assign(S.f, { store: "epic", kind: "dlc", min: 90, matched: true, hideOwned: true, q: "hades", sort: "price_final", panel: true });
            const p = make();
            const before = [badge(p), cls(p.panel, "fp-foot")[0].hidden, p.panel.hidden];
            pick(p, "清除篩選").click();
            done({ before, f: S.f, badge: badge(p), foot: cls(p.panel, "fp-foot")[0].hidden, focus: focused === p.btn,
                   pressed: p.panel.all((k) => k.attrs["aria-pressed"] === "true").map(text), changes });""")
        self.assertEqual(got["before"], ["5", False, False])                   # the panel was open: it stays open across redraws
        self.assertEqual(got["f"], {"q": "hades", "store": "all", "kind": "game", "min": 0, "sort": "price_final",
                                    "matched": False, "hideOwned": False, "panel": True})   # the search and the order are kept
        self.assertEqual((got["badge"], got["foot"]), ("", True))
        self.assertTrue(got["focus"])                                           # the button that vanished gives the focus to 「篩選」
        self.assertEqual(got["pressed"], ["全部", "所有折扣"])
        self.assertEqual(got["changes"], [True])

    def test_hide_owned_needs_a_steam_sign_in(self):
        got = page("""S.f.hideOwned = true; const p = make(false); done([cls(p.panel, "check").length, badge(p)]);""")
        self.assertEqual(got, [0, ""])

    def test_a_picked_chip_keeps_the_keyboard_focus(self):
        got = page("""const p = make(); pick(p, "Steam").click(); done([text(focused), focused.attrs["aria-pressed"], S.f.store]);""")
        self.assertEqual(got, ["Steam", "true", "steam"])

    def test_the_page_shows_the_search_box_the_button_and_the_order(self):
        view = jsrun.block("VIEWS.deals = () => {")
        self.assertIn('h("span", { class: "title-tools" }, h("div", { class: "search" }, icon("search"), search), filters.btn, sort)),', view)
        self.assertIn("filters.panel,", view)
        self.assertNotIn("pills(", view)                 # the chips are inside the panel only
        self.assertEqual(view.count("select("), 1)       # the one dropdown outside it: the order
        self.assertIn("select(f.sort, SORTS,", view)
        self.assertIn('Object.assign(S.f, FILTER_DEFAULTS, { q: "", tags: [], tagQ: "" }); rerender();', jsrun.function("fillGrid"))


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class Card(unittest.TestCase):
    def card(self, d, compact="false"):
        return page(f"""const c = dealCard({json.dumps(d, ensure_ascii=False)}, {compact});
            const body = cls(c, "body")[0];
            c.click();
            done({{ body: body.children.map((k) => [k.className, text(k)]), thumb: text(cls(c, "thumb")[0]),
                   cls: c.className.trim(), tab: c.attrs.tabindex, shown, tip: cls(c, "info")[0].attrs.title || "" }});""")

    def test_four_things(self):
        got = self.card(deal(ends_at=4102444800, ends_text="2100-01-01 08:00"))
        self.assertEqual([k[0] for k in got["body"]], ["title", "price-row", "info", "card-tags"])   # no review or rule line
        self.assertEqual(got["body"][3][1], "動作")                          # its Steam tags (the first three)
        self.assertEqual(got["body"][0][1], "Dying Light")
        self.assertEqual(got["body"][1][1], "NT$ 79NT$ 790")
        self.assertRegex(got["body"][2][1], r"^Steam・剩 \d+ 天$")
        self.assertEqual(got["thumb"], "-90%")                               # the discount is on the picture
        self.assertEqual(got["tip"], "2100-01-01 08:00 結束")
        self.assertEqual((got["tab"], got["shown"]), ("0", "steam:1"))       # still opens the details, also from the keyboard

    def test_no_review_or_rule_on_the_card(self):
        got = self.card(deal())
        text = json.dumps(got, ensure_ascii=False)
        self.assertNotIn("壓倒性好評", text)
        self.assertNotIn("96", text)
        self.assertNotIn("好評大作", text)
        self.assertEqual(got["body"][2][1], "Steam")                         # no end time known: just the store

    def test_marks_on_the_picture(self):
        got = self.card(deal(owned=True, at_history_low=True))
        self.assertEqual(got["thumb"], "-90%史低已擁有")

    def test_not_a_game_says_what_it_is(self):
        self.assertEqual(self.card(deal(kind="bundle"))["body"][2][1], "Steam・組合包")

    def test_a_small_card_has_no_picture_so_the_price_line_carries_the_discount(self):
        got = self.card(deal(), compact="true")
        self.assertEqual(got["cls"], "card compact")
        self.assertEqual(got["body"][1][1], "NT$ 79NT$ 790-90%")

    def test_a_free_one_has_no_discount_badge(self):
        got = self.card(deal(price_final=0, price_text="免費", discount_pct=100), compact="true")
        self.assertEqual((got["thumb"], got["body"][1][1]), ("", "免費NT$ 790"))

    def test_the_details_still_have_what_left_the_card(self):
        drawer = jsrun.function("openDeal")
        self.assertIn('["評價", `${d.review_label || ""} ${d.review_pct}%，${d.review_count.toLocaleString()} 則評論`]', drawer)
        self.assertIn('d.matched_rules.length ? ["符合規則", d.matched_rules.join("、")] : null', drawer)
        css = (jsrun.APP_JS.parent / "style.css").read_text(encoding="utf-8")
        self.assertNotIn(".flag", css)
        self.assertNotIn(".info .good", css)


DEALS_PAGE = ["h", "span", "select", "pills", "filterCount", "filterPanel", "filteredDeals", "sortDeals", "dealMeta", "dealCard",
              "freeRow", "freeSection", "ownedText", "fillGrid", "moreRow", "debounce", "steamTags", "toggleTag", "tagsShown", "tagQueryFor", "tagBar"]
DEALS_STATE = """
const S = { deals: [], f: { q: "", store: "all", kind: "game", min: 0, sort: "-discount_pct", matched: false, hideOwned: false },
            ui: { card_size: "normal" }, steam: { logged_in: true }, shown: 0 };
const PAGE = 60, img = () => null, openDeal = () => {}, rerender = () => {}, ended = () => false, later = () => "",
      fmtTime = () => "", moreObserver = null, IntersectionObserver = undefined, debounce = (f) => f;
let gridNow = null, tagCount = { deals: null, list: [] };
let built = 0;
const _dealCard = dealCard; dealCard = (d, c) => { built++; return _dealCard(d, c); };
const elById = {}; const $ = (sel, root) => (root || document).all ? (root || document).all((k) => "#" + k.attrs.id === sel || "#" + k.id === sel)[0] : null;
"""


def deals_page(script):
    src = jsrun.source()
    pieces = [jsrun.function(n, src) for n in DEALS_PAGE if n != "debounce"]
    view = jsrun.block("VIEWS.deals = () => {", src)
    return jsrun.run("\n".join([FAKE_DOM, "const VIEWS = {};", *[jsrun.const(c, src) for c in CONSTS + ["TAGS_SHOWN", "tagKey"]], SORTS,
                                *[p.replace("function dealCard(", "let dealCard = function dealCard(", 1) if p.startswith("function dealCard(") else p for p in pieces],
                                DEALS_STATE, view, script]))


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class DealsPage(unittest.TestCase):
    def deals(self, n=5, frees=0):
        return ([deal(key=f"steam:{i}", title=f"Game {i}", discount_pct=90 - i % 50) for i in range(n)]
                + [deal(key=f"steam:f{i}", title=f"Free {i}", price_final=0, discount_pct=100, free_to_keep=True,
                        ends_at=4102444800 + i) for i in range(frees)])

    def test_changing_a_filter_redraws_the_list(self):
        got = page_titles = deals_page(f"""S.deals = {json.dumps(self.deals(), ensure_ascii=False)};
            const root = VIEWS.deals();
            const grid = root.all((k) => k.attrs.id === "deal-grid" || k.id === "deal-grid")[0];
            const titles = () => cls(grid, "title").map(text);
            const before = titles();
            const panel = root.all((k) => k.attrs.id === "filter-panel" || k.id === "filter-panel")[0];
            panel.all((k) => k.tag === "button" && text(k) === "-90% 以上")[0].click();
            const after = titles();
            const sort = root.all((k) => k.tag === "select" && k.attrs["aria-label"] === "排序")[0];
            sort.on.change({{ target: {{ value: "price_final" }} }});
            done({{ before, after, sorted: S.f.sort }});""")
        self.assertEqual(got["before"], ["Game 0", "Game 1", "Game 2", "Game 3", "Game 4"])
        self.assertEqual(got["after"], ["Game 0"])                              # the list was drawn again, filtered
        self.assertEqual(got["sorted"], "price_final")

    def test_changing_the_order_redraws_the_list_in_that_order(self):
        deals = [deal(key=f"steam:{i}", title=f"Game {i}", discount_pct=90 - i, price_final=50 + (i * 37) % 100) for i in range(4)]
        got = deals_page(f"""S.deals = {json.dumps(deals, ensure_ascii=False)};
            const root = VIEWS.deals();
            const grid = root.all((k) => k.attrs.id === "deal-grid" || k.id === "deal-grid")[0];
            const titles = () => cls(grid, "title").map(text);
            const before = titles();
            const sort = root.all((k) => k.tag === "select" && k.attrs["aria-label"] === "排序")[0];
            sort.on.change({{ target: {{ value: "price_final" }} }});
            const cheap = titles();
            sort.on.change({{ target: {{ value: "-discount_pct" }} }});
            done({{ before, cheap, back: titles() }});""")
        self.assertEqual(got["before"], ["Game 0", "Game 1", "Game 2", "Game 3"])      # biggest discount first
        self.assertEqual(got["cheap"], ["Game 0", "Game 3", "Game 1", "Game 2"])       # NT$50, 61, 87, 124
        self.assertEqual(got["back"], got["before"])

    def test_the_small_cards_setting_reaches_every_card(self):
        got = deals_page(f"""S.deals = {json.dumps(self.deals(3), ensure_ascii=False)};
            const draw = () => VIEWS.deals().all((k) => k.className.split(" ").includes("card")).map((c) => c.className.trim());
            const normal = draw(); S.ui.card_size = "compact"; const small = draw();
            done({{ normal, small }});""")
        self.assertEqual(got["normal"], ["card"] * 3)
        self.assertEqual(got["small"], ["card compact"] * 3)

    def test_giveaways_are_rows_in_one_panel(self):
        for n in (1, 2, 5):
            got = deals_page(f"""S.deals = {json.dumps(self.deals(2, frees=n), ensure_ascii=False)};
                const root = VIEWS.deals(); const g = cls(root, "free-list")[0];
                done({{ head: text(cls(g, "free-head")[0]), label: g.attrs["aria-label"],
                        rows: cls(g, "free-row").map((r) => [text(cls(r, "free-title")[0]), text(cls(r, "free-price")[0]),
                          r.children.filter((k) => k.className.startsWith("badge")).map(text), r.attrs.tabindex, r.attrs.role]),
                        buttons: g.all((k) => k.tag === "button").length, cards: cls(root, "card").length }});""")
            self.assertEqual(got["head"], f"限時免費{n} 款")
            self.assertEqual(got["label"], "限時免費")
            self.assertEqual([r[0] for r in got["rows"]], [f"Free {i}" for i in range(n)])   # every giveaway, in order
            self.assertTrue(all(r[1] == "NT$ 790免費" for r in got["rows"]))                   # the price it had, then 免費
            self.assertTrue(all(r[2] == ["限時免費"] for r in got["rows"]))                     # its state at the end
            self.assertTrue(all(r[3:] == ["0", "listitem"] for r in got["rows"]))               # opens from the keyboard too
            self.assertEqual(got["buttons"], 0)                                 # claiming is in the details
            self.assertEqual(got["cards"], 2)                                   # not in the list below

    def test_no_giveaways_no_panel(self):
        got = deals_page(f"""S.deals = {json.dumps(self.deals(2), ensure_ascii=False)};
            done(cls(VIEWS.deals(), "free-list").length);""")
        self.assertEqual(got, 0)

    def test_css_draws_the_rows(self):
        from test_tiles import rule
        self.assertIn("border-top: 3px solid var(--gold)", rule(".free-list"))
        self.assertIn("display: flex", rule(".free-row"))
        self.assertIn("aspect-ratio: 460 / 215", rule(".free-thumb"))


if __name__ == "__main__":
    unittest.main()
