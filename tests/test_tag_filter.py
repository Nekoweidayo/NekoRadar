"""The 特價 page's Steam tags: a column of the tags the Steam deals carry (most common first, with how
many), picked by clicking, several at once (a deal must have every picked tag); a card's own tags pick
too. Runs app.js's pieces in Node with the small fake document of test_deals_page."""
import json
import unittest

import jsrun
from test_deals_page import deal, deals_page

EXTRA = """
Node.prototype.contains = function (n) { return n === this || this.all((k) => k === n).length > 0; };
Node.prototype.querySelectorAll = function () { return this.all((k) => k.attrs["data-tag"] !== undefined); };
Node.prototype.scrollIntoView = function () { scrolled++; };
Object.defineProperty(Node.prototype, "dataset", { get() { return { tag: this.attrs["data-tag"] }; } });
let scrolled = 0; document.activeElement = null;
const page = () => VIEWS.deals();
const grid = (root) => root.all((k) => k.attrs.id === "deal-grid" || k.id === "deal-grid")[0];
const titles = (root) => cls(grid(root), "title").map(text);
const chips = (root) => cls(root, "tchip").map((c) => [c.kids[0].text, text(c.children.find((k) => k.tag === "small")), c.attrs["aria-pressed"]]);
const chip = (root, t) => cls(root, "tchip").find((c) => c.kids[0].text === t);
const link = (root, words) => (cls(root, "tagbar")[0] || root).all((k) => k.tag === "button" && text(k).startsWith(words))[0];
"""


def run(deals, script):
    return deals_page(f"{EXTRA}\nS.deals = {json.dumps(deals, ensure_ascii=False)};\n{script}")


def game(i, tags, **kw):
    return deal(key=f"steam:{i}", title=f"Game {i}", tags=tags, discount_pct=90 - i, **kw)


DEALS = [game(0, ["動作", "Roguelike", "獨立"]), game(1, ["動作", "獨立"]), game(2, ["Roguelike", "卡牌構築"]),
         game(3, ["動作"]), deal(key="epic:9", store="epic", title="Epic One", tags=["動作", "Epic 才有"], discount_pct=50),
         deal(key="steam:f", title="Free", tags=["送的"], price_final=0, discount_pct=100, free_to_keep=True)]


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class TagColumn(unittest.TestCase):
    def test_lists_the_steam_tags_most_common_first(self):
        got = run(DEALS, "const root = page(); done({ chips: chips(root), cls: cls(root, 'deal-body')[0].className });")
        # the tags of Steam deals only (not Epic's, not the giveaways), the most common first; the
        # number is what picking it would show, Epic One included (it has 動作 too); nothing picked yet
        self.assertEqual(got["chips"][0], ["動作", "4", "false"])
        self.assertCountEqual(got["chips"][1:3], [["Roguelike", "2", "false"], ["獨立", "2", "false"]])
        self.assertEqual(got["chips"][3], ["卡牌構築", "1", "false"])
        self.assertEqual(got["cls"], "deal-body")

    def test_several_tags_narrow_the_list_all_must_match(self):
        got = run(DEALS, """const root = page(); const seen = [titles(root)];
            chip(root, "動作").click(); seen.push(titles(root));
            chip(root, "獨立").click(); seen.push(titles(root));
            chip(root, "Roguelike").click(); seen.push(titles(root));
            const pressed = chips(root).filter((c) => c[2] === "true").map((c) => c[0]);
            chip(root, "動作").click(); seen.push(titles(root));
            done({ seen, pressed, tags: S.f.tags });""")
        self.assertEqual(got["seen"], [["Game 0", "Game 1", "Game 2", "Game 3", "Epic One"],
                                       ["Game 0", "Game 1", "Game 3", "Epic One"],
                                       ["Game 0", "Game 1"],
                                       ["Game 0"],
                                       ["Game 0"]])                          # 獨立 and Roguelike: still only one has both
        self.assertCountEqual(got["pressed"], ["動作", "Roguelike", "獨立"])  # read out as pressed, not only coloured
        self.assertEqual(got["tags"], ["獨立", "Roguelike"])

    def test_a_tag_on_a_card_picks_it_without_opening_the_card(self):
        got = run(DEALS, """let clicks = 0; const root = page();
            const card = cls(grid(root), "card")[2];
            card.on.click = () => { clicks++; };
            const tag = cls(card, "ctag").find((b) => text(b) === "卡牌構築");
            let stopped = 0; tag.on.click({ stopPropagation: () => { stopped++; } });
            const after = titles(root);
            const on = cls(grid(root), "ctag").filter((b) => b.className.includes("on")).map(text);
            done({ after, on, stopped, opened: clicks, picked: chips(root).filter((c) => c[2] === "true").map((c) => c[0]), scrolled });""")
        self.assertEqual(got["after"], ["Game 2"])
        self.assertEqual(got["on"], ["卡牌構築"])                             # the card shows it is the filter now
        self.assertEqual((got["stopped"], got["opened"]), (1, 0))
        self.assertEqual(got["picked"], ["卡牌構築"])                        # and so does the column
        self.assertEqual(got["scrolled"], 1)                                 # brought into view from far down the list

    def test_clear_and_the_clear_filters_button_drop_the_tags(self):
        got = run(DEALS, """const root = page(); chip(root, "動作").click(); chip(root, "獨立").click();
            link(root, "清除標籤").click();
            const cleared = [S.f.tags, titles(root).length, !!link(root, "清除標籤")];
            S.f.tags = ["卡牌構築", "動作"];
            const again = page(); const empty = cls(grid(again), "empty").length;
            done({ cleared, empty, fill: jsrun_fill });""".replace("jsrun_fill", "0"))
        self.assertEqual(got["cleared"], [[], 5, False])
        self.assertEqual(got["empty"], 1)                                     # nothing has both: 清除篩選 is offered
        self.assertIn('Object.assign(S.f, FILTER_DEFAULTS, { q: "", tags: [] })', jsrun.function("fillGrid"))

    def test_fourteen_shown_until_all_are_asked_for_picked_ones_stay(self):
        many = [game(i, [f"標籤{i:02d}"] * 1 + ["共同"]) for i in range(20)]
        got = run(many, """const root = page(); const first = chips(root).map((c) => c[0]);
            link(root, "全部").click(); const all = chips(root).length;
            chip(root, "標籤19").click(); link(root, "收起").click();
            done({ first, more: link(root, "全部") ? text(link(root, "全部")) : null, all, kept: chips(root).map((c) => c[0]) });""")
        self.assertEqual(len(got["first"]), 14)
        self.assertEqual(got["first"][0], "共同")
        self.assertEqual(got["all"], 21)
        self.assertEqual(got["more"], "全部 21 個標籤")
        self.assertEqual(got["kept"][:2], ["標籤19", "共同"])                # a picked tag is not hidden by 收起
        self.assertEqual(len(got["kept"]), 15)

    def test_no_tags_no_column(self):
        got = run([game(0, []), game(1, [])], "const root = page(); done([cls(root, 'tagbar').length, cls(root, 'deal-body')[0].className]);")
        self.assertEqual(got, [0, "deal-body no-tags"])

    def test_tags_are_counted_once_per_list(self):
        got = run(DEALS, """const a = steamTags(); const b = steamTags(); S.deals = S.deals.slice(0, 1); const c = steamTags();
            done([a === b, c.map((t) => t[0])]);""")
        self.assertTrue(got[0])
        self.assertCountEqual(got[1], ["動作", "Roguelike", "獨立"])


    def test_the_numbers_follow_the_other_filters_and_the_picked_tags(self):
        got = run(DEALS, """const root = page(); const seen = [];
            const nums = () => Object.fromEntries(chips(root).map((c) => [c[0], [c[1], chip(root, c[0]).attrs.disabled !== undefined]]));
            seen.push(nums());
            chip(root, "Roguelike").click(); seen.push(nums());
            const panel = root.all((k) => k.attrs.id === "filter-panel" || k.id === "filter-panel")[0];
            panel.all((k) => k.tag === "button" && text(k) === "-90% 以上")[0].click(); seen.push(nums());
            done(seen);""")
        self.assertEqual(got[0]["動作"], ["4", False])
        # Roguelike picked: Game 0 and Game 2 are left; 動作 would leave Game 0 only
        self.assertEqual(got[1], {"動作": ["1", False], "Roguelike": ["2", False], "獨立": ["1", False], "卡牌構築": ["1", False]})
        # and only -90%: Game 0 alone; a tag that would show nothing cannot be picked
        self.assertEqual(got[2], {"動作": ["1", False], "Roguelike": ["1", False], "獨立": ["1", False], "卡牌構築": ["0", True]})

    def test_sorting_keeps_the_counted_order_a_new_list_counts_again(self):
        src = jsrun.source()
        got = run(DEALS, """const root = page(); const before = tagCount.list;
            const sort = root.all((k) => k.tag === "select" && k.attrs["aria-label"] === "排序")[0];
            sort.on.change({ target: { value: "price_final" } });
            done([tagCount.list === before, tagCount.deals === S.deals]);""")
        self.assertEqual(got, [True, True])
        self.assertIn("tagCount = { deals: null, list: [] };", jsrun.function("loadDeals", src))
        self.assertIn('if (name !== "deals") S.tagsChanged = null;', jsrun.function("setView", src))

    def test_a_card_shows_three_tags_at_most(self):
        got = run([game(0, ["a", "b", "c", "d", "e"])], "done(cls(grid(page()), 'ctag').map(text));")
        self.assertEqual(got, ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
