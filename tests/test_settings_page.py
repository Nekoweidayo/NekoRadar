"""The 設定 page: the Steam and Epic groups are built the same way (the account, then the switch),
and every row explains itself in one line. Drawn by app.js in Node on a small fake document."""
import json
import re
import unittest

import jsrun

from test_timeline import FAKE_DOM

STUBS = """
const S = { steam: null, epic: null };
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
    consts = [jsrun.const(n, src) for n in ("pad", "EPIC_BETA", "EPIC_BETA_CONSENT", "EPIC_CHECKING", "EPIC_UNKNOWN_HINT")]
    return jsrun.run("\n".join([FAKE_DOM, STUBS, *consts, jsrun.function("h", src), jsrun.function("fmtTime", src),
                                jsrun.function("steamGroup", src), jsrun.function("epicGroup", src), row, group, script]))


def groups(steam, epic, settings=None):
    return page(f"""S.steam = {json.dumps(steam, ensure_ascii=False)}; S.epic = {json.dumps(epic, ensure_ascii=False)};
        const raw = {{ settings: {json.dumps(settings or {})} }};
        done([tree(steamGroup(group, row, raw, null)), tree(epicGroup(group, row, raw, null))]);""")


STEAM_IN = {"logged_in": True, "account_name": "someone", "steamid": "7656", "owned_apps": 412, "owned_checked": 1797000000}
EPIC_IN = {"automatic": True, "consented": True, "consented_at": 1797000000, "profile": True, "logged_in": True,
           "login_checked": 1797000000, "needs_reconsent": False, "consent_text": "說明"}


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class TwoGroupsOneShape(unittest.TestCase):
    def test_signed_in_to_both(self):
        steam, epic = groups(STEAM_IN, EPIC_IN, {"auto_claim_steam": True, "auto_claim_epic": True})
        self.assertEqual(steam["title"], "Steam 自動領取")
        self.assertEqual(epic["title"], "Epic 自動領取Beta")
        # the same two rows in the same order: the account, then the switch
        self.assertEqual([r["title"] for r in steam["rows"]], ["Steam 帳號", "自動領取 Steam 限時免費遊戲"])
        self.assertEqual([r["title"] for r in epic["rows"]], ["Epic 帳號", "自動領取 Epic 限時免費遊戲"])
        self.assertEqual(steam["rows"][0]["side"], ["更新收藏庫", "登出"])
        self.assertEqual(epic["rows"][0]["side"], ["重新登入", "登出"])
        self.assertEqual(steam["rows"][1]["side"], ["switch"])
        self.assertEqual(epic["rows"][1]["side"], ["撤回同意", "switch"])
        self.assertRegex(steam["rows"][0]["lines"][0][0], r"^已登入：someone・收藏庫 412 款，\d+/\d+ \d\d:\d\d 更新$")
        self.assertRegex(epic["rows"][0]["lines"][0][0], r"^已登入（\d+/\d+ \d\d:\d\d 確認）。登入資料只存在這台電腦$")

    def test_every_row_explains_itself_in_one_line(self):
        for steam in (STEAM_IN, {"logged_in": False}, {"logged_in": False, "lost": {"account_name": "someone", "reason": "憑證過期", "ts": 5}}):
            for epic in (EPIC_IN, {**EPIC_IN, "consented": False, "logged_in": False}, {**EPIC_IN, "automatic": False}):
                for g in groups(steam, epic):
                    for r in g["rows"]:
                        self.assertEqual(len(r["lines"]), 1, r)             # one <small> under the title ...
                        self.assertEqual(r["lines"][0][1], [], r)          # ... with no line nested inside it
                        self.assertLessEqual(len(r["lines"][0][0]), 60, r)  # short enough for one line at the usual width
                        self.assertNotIn("\n", r["lines"][0][0])

    def test_not_signed_in(self):
        steam, epic = groups({"logged_in": False}, {**EPIC_IN, "consented": False, "logged_in": False, "profile": False, "login_checked": None})
        self.assertEqual(steam["rows"][0], {"title": "Steam 帳號", "lines": [["還沒登入。登入後可以自動領取，也會標出已經擁有的遊戲", []]], "side": ["登入 Steam"]})
        self.assertEqual(steam["rows"][1]["side"], ["需要先登入"])
        self.assertEqual(epic["rows"][0], {"title": "Epic 帳號", "lines": [["還沒登入。登入資料只存在這台電腦", []]], "side": ["登入 Epic"]})
        self.assertEqual(epic["rows"][1]["side"], ["switch"])              # nothing agreed to yet: nothing to withdraw

    def test_steam_sign_in_lost(self):
        steam, _ = groups({"logged_in": False, "lost": {"account_name": "someone", "reason": "憑證過期", "ts": 5}}, EPIC_IN)
        self.assertEqual(steam["rows"][0], {"title": "Steam 帳號", "lines": [["登入已失效（someone）：憑證過期。重新登入前不會自動領取", []]],
                                            "side": ["重新登入", "知道了"]})

    def test_epic_says_what_it_does_and_that_it_is_beta_in_one_line(self):
        _, epic = groups(STEAM_IN, EPIC_IN)
        self.assertEqual(epic["rows"][1]["lines"][0][0],
                         "非官方功能，只領 0 元限免，遇到驗證或異常就改成通知你。試驗性功能：Epic 改版時可能會失效。")
        _, semi = groups(STEAM_IN, {**EPIC_IN, "automatic": False, "profile": False})
        self.assertEqual([r["title"] for r in semi["rows"]], ["自動領取 Epic 限時免費遊戲只能半自動"])
        self.assertEqual(semi["rows"][0]["lines"][0][0],
                         "這個版本只會通知你並打開結帳頁，要自己按「下訂單」。試驗性功能：Epic 改版時可能會失效。")

    def test_what_needs_doing_still_gets_its_own_line(self):
        got = page(f"""S.epic = {json.dumps({**EPIC_IN, 'needs_reconsent': True}, ensure_ascii=False)};
            const g = epicGroup(group, row, {{ settings: {{}} }}, null);
            done([cls(g, "reconsent-line").map(text), cls(g, "mode-tag").map(text)]);""")
        self.assertEqual(got[0], ["已換成可以全自動領取的版本，要重新同意一次才會繼續：打開右邊的開關，看完說明並同意。"])
        self.assertIn("待重新同意", got[1])

    def test_withdraw_and_sign_out_say_what_they_do(self):
        got = page(f"""S.epic = {json.dumps(EPIC_IN)};
            const g = epicGroup(group, row, {{ settings: {{}} }}, null);
            const b = (t) => g.all((k) => k.tag === "button" && text(k) === t)[0];
            done([b("撤回同意").attrs["aria-label"], b("撤回同意").attrs.title, b("登出").attrs["aria-label"], b("登出").attrs.title]);""")
        self.assertRegex(got[0], r"^已同意說明（\d+/\d+），撤回同意$")       # when it was agreed to is still there to read
        self.assertRegex(got[1], r"^已同意說明（\d+/\d+）$")
        self.assertEqual(got[2:], ["登出並刪除 Epic 登入", "登出並刪除這台電腦上的 Epic 登入資料"])


class OtherRows(unittest.TestCase):
    def view(self):
        src = jsrun.source()
        return src[src.index("VIEWS.settings = () => {"):src.index("async function editRawConfig()")]

    def test_checking_for_updates_is_one_row(self):
        view = self.view()
        self.assertNotIn('row("檢查更新"', view)
        row = view[view.index('row("自動檢查新版本"'):view.index('group("不想看到的"')]
        for piece in ("checkUpdate(true, e.currentTarget)", "showUpdate()", "saveUi({ check_updates: on })",
                      "`目前版本 ${S.info.version}・每天看一次，不會自動下載或安裝`"):
            self.assertIn(piece, row)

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
        self.assertIn("steamGroup(group, row, raw, saveSetting),\n    epicGroup(group, row, raw, saveSetting),", view.replace("\r", ""))


if __name__ == "__main__":
    unittest.main()
