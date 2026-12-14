"""The 設定 page: the Steam group is the account, then the switch, and every row explains itself
in one line (Epic has no group: it is only announced, see test_epic_claim_removed). Drawn by app.js in Node on a small fake document."""
import json
import re
import unittest

import jsrun

from test_timeline import FAKE_DOM

STUBS = """
const S = { steam: null };
function switchEl(on, fn, label) { const el = new Node("label"); el.className = "switch"; el.attrs.on = String(!!on); el.input = {}; return el; }
function steamLogin() {}
const tree = (g) => g && { title: text(g.children[0]), rows: cls(g, "setting").map((r) => {
  const txt = cls(r, "txt")[0], small = txt.children.filter((k) => k.tag === "small");
  return { title: text(txt.children[0]), lines: small.map((x) => [text(x.children.length && x.children[0].tag === "span" ? { kids: x.children[0].kids.filter((k) => k instanceof Text) } : x),
                                                               x.all((k) => k.tag === "small").map(text)]),
           side: r.children.slice(1).flatMap((c) => [c, ...c.all(() => true)]).filter((k) => ["button", "label"].includes(k.tag) || k.className === "muted")
             .map((k) => k.tag === "label" ? "switch" : text(k)) }; }) };
"""


def page(script):
    src = jsrun.source()
    lines = src.split("\n")
    row = next(l for l in lines if "const row = (title, sub, control) =>" in l).strip()
    group = next(l for l in lines if "const group = (title, ...rows) =>" in l).strip()
    return jsrun.run("\n".join([FAKE_DOM, STUBS, jsrun.const("pad", src), jsrun.function("h", src), jsrun.function("fmtTime", src),
                                jsrun.function("steamGroup", src), row, group, script]))


def steam_group(steam, settings=None):
    return page(f"""S.steam = {json.dumps(steam, ensure_ascii=False)};
        const raw = {{ settings: {json.dumps(settings or {})} }};
        done(tree(steamGroup(group, row, raw, null)));""")


STEAM_IN = {"logged_in": True, "account_name": "someone", "steamid": "7656", "owned_apps": 412, "owned_checked": 1797000000}
LOST = {"logged_in": False, "lost": {"account_name": "someone", "reason": "憑證過期", "ts": 5}}


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class SteamGroup(unittest.TestCase):
    def test_signed_in(self):
        steam = steam_group(STEAM_IN, {"auto_claim_steam": True})
        self.assertEqual(steam["title"], "Steam 自動領取")
        # the account, then the switch
        self.assertEqual([r["title"] for r in steam["rows"]], ["Steam 帳號", "自動領取 Steam 限時免費遊戲"])
        self.assertEqual(steam["rows"][0]["side"], ["更新收藏庫", "登出"])
        self.assertEqual(steam["rows"][1]["side"], ["switch"])
        self.assertRegex(steam["rows"][0]["lines"][0][0], r"^已登入：someone・收藏庫 412 款，\d+/\d+ \d\d:\d\d 更新$")
        self.assertEqual(steam["rows"][1]["lines"][0][0], "只領免費的，不會購買；Epic 不能自動領，只會通知你")

    def test_every_row_explains_itself_in_one_line(self):
        for steam in (STEAM_IN, {"logged_in": False}, LOST):
            for r in steam_group(steam)["rows"]:
                self.assertEqual(len(r["lines"]), 1, r)             # one <small> under the title ...
                self.assertEqual(r["lines"][0][1], [], r)          # ... with no line nested inside it
                self.assertLessEqual(len(r["lines"][0][0]), 60, r)  # short enough for one line at the usual width
                self.assertNotIn("\n", r["lines"][0][0])

    def test_not_signed_in(self):
        steam = steam_group({"logged_in": False})
        self.assertEqual(steam["rows"][0], {"title": "Steam 帳號", "lines": [["還沒登入。登入後可以自動領取，也會標出已經擁有的遊戲", []]], "side": ["登入 Steam"]})
        self.assertEqual(steam["rows"][1]["side"], ["需要先登入"])

    def test_steam_sign_in_lost(self):
        steam = steam_group(LOST)
        self.assertEqual(steam["rows"][0], {"title": "Steam 帳號", "lines": [["登入已失效（someone）：憑證過期。重新登入前不會自動領取", []]],
                                            "side": ["重新登入", "知道了"]})


class OtherRows(unittest.TestCase):
    def view(self):
        src = jsrun.source()
        return src[src.index("VIEWS.settings = () => {"):src.index("async function editRawConfig()")]

    def test_checking_for_updates_is_one_row(self):
        view = self.view()
        self.assertNotIn('row("檢查更新"', view)
        row = view[view.index('row("自動檢查新版本"'):view.index('group("不想看到的"')]
        for piece in ("checkUpdate(true, e.currentTarget)", "showUpdate()", "saveUi({ check_updates: on })",
                      "`目前版本 ${S.info.version}・每天看一次，不會自動下載或安裝`", '"下載新版本" : "檢查更新"'):
            self.assertIn(piece, row)
        self.assertNotIn('"立即檢查"', row)            # 立即檢查 is the scan button at the top; this one checks for updates

    def test_explanations_are_short(self):
        # the text of every row(...) explanation written as a plain string in the page and its helpers
        src = jsrun.source()
        text = self.view() + jsrun.function("itadRow", src)
        subs = re.findall(r'row\((?:"[^"]*"|h\("span", \{\}, "[^"]*", [^)]*\)\)), "([^"]*)"', text)
        self.assertGreaterEqual(len(subs), 9)
        for sub in subs:
            self.assertLessEqual(len(sub), 40, sub)
            self.assertLessEqual(sub.count("。"), 0, sub)                   # one sentence, no full stop needed

    def test_nothing_was_dropped(self):
        view = self.view()
        for title in ("勿擾時段", "主題", "主色", "特價卡片", "開機時自動執行", "關閉視窗時留在系統匣", "打開程式時不顯示視窗",
                      "名稱有這些字就不顯示", "不再顯示的遊戲", "重新通知全部", "下載共享價格紀錄", "對同一個網站的請求間隔", "設定檔"):
            self.assertIn(f'"{title}"', view)
        self.assertIn("steamGroup(group, row, raw, saveSetting)", view)
        self.assertNotIn("epicGroup", view)


if __name__ == "__main__":
    unittest.main()
