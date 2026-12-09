import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

from nekoradar import __version__, changelog
from nekoradar.gui.api import Api

import jsrun

ROOT = Path(__file__).resolve().parents[1]

README = """# NekoRadar

## 更新紀錄

### 0.2.0

新功能
- 新的東西
- 另一個 `東西`，見 [說明](https://example.com)

修正
- 修好了

### 0.1.1

- 舊的

## 授權

GPL
"""


class SectionTest(unittest.TestCase):
    def test_section_stops_at_next_version(self):
        self.assertEqual(changelog.section(README, "0.1.1"), "- 舊的")

    def test_section_stops_at_next_chapter_and_accepts_v(self):
        self.assertIn("修好了", changelog.section(README, "v0.2.0"))
        self.assertNotIn("舊的", changelog.section(README, "0.2.0"))
        self.assertNotIn("GPL", changelog.section(README, "0.1.1"))

    def test_missing_version(self):
        self.assertEqual(changelog.section(README, "9.9.9"), "")
        self.assertEqual(changelog.notes("9.9.9", text=README), [])

    def test_blocks_titles_lists_and_inline_markup(self):
        self.assertEqual(changelog.notes("0.2.0", text=README), [
            {"type": "heading", "text": "新功能"},
            {"type": "list", "items": ["新的東西", "另一個 東西，見 說明"]},
            {"type": "heading", "text": "修正"},
            {"type": "list", "items": ["修好了"]},
        ])

    def test_release_body_with_headings_and_paragraphs(self):
        body = "第一個正式版。\r\n\r\n## 安裝\r\n下載下面的 `x.exe`。\r\n執行就好。\r\n\r\n## 檔案\r\n- `a`：`123`\r\n"
        self.assertEqual(changelog.blocks(body), [
            {"type": "text", "text": "第一個正式版。"},
            {"type": "heading", "text": "安裝"},
            {"type": "text", "text": "下載下面的 x.exe。\n執行就好。"},
            {"type": "heading", "text": "檔案"},
            {"type": "list", "items": ["a：123"]},
        ])
        self.assertEqual(changelog.blocks(""), [])

    def test_only_a_short_line_alone_above_a_list_is_its_title(self):
        self.assertEqual(changelog.blocks("新功能\n- a"), [{"type": "heading", "text": "新功能"},
                                                            {"type": "list", "items": ["a"]}])
        for text in ("這次修好了下面幾件事：", "這次修好了下面幾件事。", "第一行\n第二行",
                     "這是一個超過二十個字的長句子所以它不會被當成標題來顯示"):
            out = changelog.blocks(text + "\n- a")
            self.assertEqual(out[0], {"type": "text", "text": text}, text)
            self.assertEqual(out[1], {"type": "list", "items": ["a"]})

    def test_code_blocks_stay_as_they_are(self):
        md = "安裝：\n\n```powershell\n# 不是標題\n- 也不是清單\n  .\\setup.exe `/S`\n```\n\n## 之後"
        self.assertEqual(changelog.blocks(md), [
            {"type": "text", "text": "安裝："},
            {"type": "text", "text": "# 不是標題\n- 也不是清單\n  .\\setup.exe `/S`"},
            {"type": "heading", "text": "之後"}])
        self.assertEqual(changelog.blocks("```\n# x"), [{"type": "text", "text": "# x"}])   # never closed

    def test_html_stays_text(self):
        self.assertEqual(changelog.blocks("- <img src=x onerror=alert(1)>"),
                         [{"type": "list", "items": ["<img src=x onerror=alert(1)>"]}])


class ShippedNotesTest(unittest.TestCase):
    """The window reads README.md, so every version must have its notes there and in the build."""

    def test_readme_has_notes_for_this_version(self):
        blocks = changelog.notes(__version__, text=(ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertTrue(any(b["type"] == "list" and b["items"] for b in blocks), __version__)

    def test_readme_found_from_source(self):
        self.assertIn(f"### {__version__}", changelog.readme_text())

    def test_build_bundles_readme(self):
        self.assertIn('--add-data "README.md;."', (ROOT / "build.ps1").read_text(encoding="utf-8"))

    def test_frozen_looks_inside_the_bundle_first(self):
        with mock.patch.object(changelog.sys, "frozen", True, create=True), \
                mock.patch.object(changelog.sys, "_MEIPASS", "C:/app/_internal", create=True):
            first = changelog.readme_candidates()[0]
        self.assertEqual(first, Path("C:/app/_internal") / "README.md")


class ShowOnceTest(unittest.TestCase):
    def test_fresh_install_gets_the_guide_not_the_notes(self):
        self.assertFalse(changelog.should_show({}, "0.1.1"))

    def test_updated_from_0_1_0(self):
        # 0.1.0 saved seen_intro but knew nothing about seen_changelog
        self.assertTrue(changelog.should_show({"seen_intro": True}, "0.1.1"))
        self.assertTrue(changelog.should_show({"seen_intro": True, "seen_changelog": "0.1.0"}, "0.1.1"))

    def test_once_per_version(self):
        self.assertFalse(changelog.should_show({"seen_intro": True, "seen_changelog": "0.1.1"}, "0.1.1"))
        self.assertTrue(changelog.should_show({"seen_intro": True, "seen_changelog": "0.1.1"}, "0.1.2"))
        self.assertTrue(changelog.should_show({"seen_intro": True, "seen_changelog": "0.1.9"}, "0.1.10"))

    def test_going_back_to_an_older_version_stays_quiet(self):
        self.assertFalse(changelog.should_show({"seen_intro": True, "seen_changelog": "0.2.0"}, "0.1.1"))


class ApiTest(unittest.TestCase):
    def api(self, ui):
        return Api(mock.Mock(ui=ui))

    def test_whats_new_auto_after_update(self):
        r = self.api({"seen_intro": True, "seen_changelog": "0.1.0"}).whats_new()
        self.assertEqual(r["version"], __version__)
        self.assertTrue(r["auto"])
        self.assertTrue(r["blocks"])

    def test_whats_new_quiet_once_seen(self):
        r = self.api({"seen_intro": True, "seen_changelog": __version__}).whats_new()
        self.assertFalse(r["auto"])
        self.assertTrue(r["blocks"])  # 查看更新內容 still opens it

    def test_whats_new_never_auto_without_notes(self):
        with mock.patch.object(changelog, "readme_text", return_value=""):
            r = self.api({"seen_intro": True}).whats_new()
        self.assertEqual((r["blocks"], r["auto"]), ([], False))

    def test_update_check_draws_release_notes_as_blocks(self):
        from nekoradar import updates
        found = {"current": __version__, "latest": "9.0.0", "newer": True, "url": "https://x",
                 "notes": "## 新功能\n- 很棒", "checked": 1}
        with mock.patch.object(updates, "check", return_value=dict(found)):
            r = Api(mock.Mock()).check_update(True)
        self.assertEqual(r["notes_blocks"], [{"type": "heading", "text": "新功能"},
                                             {"type": "list", "items": ["很棒"]}])


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class FirstWindowTest(unittest.TestCase):
    """app.js whatsNewAction with the real Api.whats_new: what opens after starting, and what is saved."""

    def start(self, ui, version=__version__, wn=None):
        """One start of the window: returns (what it shows, ui.json afterwards)."""
        if wn is None:
            with mock.patch("nekoradar.gui.api.__version__", version):
                wn = Api(mock.Mock(ui=dict(ui))).whats_new()
        r = jsrun.call([jsrun.function("whatsNewAction")], "whatsNewAction", [[ui, wn, version]])[0]
        return r["show"], {**ui, **(r["save"] or {})}

    def test_fresh_install_gets_the_guide_and_never_the_notes(self):
        show, ui = self.start({})
        self.assertEqual(show, "guide")
        self.assertEqual(ui, {"seen_intro": True, "seen_changelog": __version__})
        self.assertEqual(self.start(ui)[0], "none")

    def test_updated_from_0_1_0_shows_the_notes_once(self):
        show, ui = self.start({"seen_intro": True, "theme": "dark"})      # 0.1.0 never wrote seen_changelog
        self.assertEqual(show, "notes")
        self.assertEqual(ui, {"seen_intro": True, "theme": "dark", "seen_changelog": __version__})
        self.assertEqual(self.start(ui), ("none", ui))                   # the next start stays quiet

    def test_already_seen(self):
        ui = {"seen_intro": True, "seen_changelog": __version__}
        self.assertEqual(self.start(ui), ("none", ui))

    def test_going_back_to_an_older_version_stays_quiet(self):
        ui = {"seen_intro": True, "seen_changelog": "9.0.0"}
        self.assertEqual(self.start(ui), ("none", ui))                   # and seen_changelog is not lowered

    def opened(self, first, wn=None):
        """openFirstWindow(first, wn) with recording window functions: the calls it made."""
        rec = """
function run(first, wn) {
  const calls = [];
  const rec = (name) => (...args) => { calls.push([name, ...args]); };
  openFirstWindow(first, wn, { showGuide: rec("showGuide"), showWhatsNew: rec("showWhatsNew"), saveUi: rec("saveUi") });
  return calls;
}"""
        return jsrun.call([jsrun.function("openFirstWindow"), rec], "run", [[first, wn]])[0]

    def test_boot_carries_out_the_action(self):
        self.assertIn("openFirstWindow(whatsNewAction(S.ui, wn, S.info.version), wn);", jsrun.function("boot"))
        save = {"seen_intro": True, "seen_changelog": "0.1.1"}
        self.assertEqual(self.opened({"show": "guide", "save": save}),
                         [["showGuide", "start"], ["saveUi", save]])
        wn = {"version": "0.1.1", "auto": True, "blocks": []}
        self.assertEqual(self.opened({"show": "notes", "save": {"seen_changelog": "0.1.1"}}, wn),
                         [["showWhatsNew", wn, True], ["saveUi", {"seen_changelog": "0.1.1"}]])
        self.assertEqual(self.opened({"show": "none", "save": None}, wn), [])

    def test_a_start_after_an_update_opens_the_notes_once_and_saves(self):
        """whatsNewAction and openFirstWindow together, with the real Api.whats_new."""
        ui = {"seen_intro": True}
        wn = Api(mock.Mock(ui=dict(ui))).whats_new()
        first = jsrun.call([jsrun.function("whatsNewAction")], "whatsNewAction", [[ui, wn, __version__]])[0]
        calls = self.opened(first, wn)
        self.assertEqual([c[0] for c in calls], ["showWhatsNew", "saveUi"])
        self.assertEqual(calls[1][1], {"seen_changelog": __version__})

    def test_the_intro_line_only_when_it_opens_by_itself(self):
        src = jsrun.source()
        intro = jsrun.call([jsrun.function("whatsNewIntro")], "whatsNewIntro", [["0.1.1"]])[0]
        self.assertEqual(intro, "NekoRadar 已更新到 0.1.1。這個說明只會自動顯示一次，"
                                "之後可以在「設定」最下面的「查看更新內容」再打開。")
        self.assertIn('ui.showWhatsNew(wn, true)', jsrun.function("openFirstWindow"))  # after an update: with it
        self.assertIn('onclick: () => showWhatsNew() }, "查看更新內容"', src)          # from 設定: without it
        self.assertIn("auto ? h(", jsrun.function("showWhatsNew"))

    def test_whats_new_failing_shows_nothing_and_saves_nothing(self):
        ui = {"seen_intro": True, "seen_changelog": "0.1.0"}
        for wn in ({"error": "讀不到 README"}, False):                    # an error answer, or the call threw
            self.assertEqual(self.start(ui, wn=wn), ("none", ui))


class ReleaseNotesFor010Test(unittest.TestCase):
    """The Release notes are README's section plus the SHA-256 list (tools/release_notes.py).

    0.1.0 shows them as plain text in a 500px window with a 260px box and cuts them at 2000
    characters, so the section keeps short items with a blank line between them; 0.1.1's parser
    must still read the same text as 新功能／修正 lists."""
    SUMS = ("833181d5de3d6bc3a1216aa93d69a7c96ecd3c7aa57c64f62ec70fcb9fa8535b  NekoRadar-0.1.1-setup.exe\n"
            "5900e30850c79a72d1d5fabef210073a12370b6c1630a9463f395a5a7438874e  NekoRadar-0.1.1-win64.zip\n")

    def setUp(self):
        sys.path.insert(0, str(ROOT / "tools"))
        self.addCleanup(sys.path.remove, str(ROOT / "tools"))
        import release_notes
        self.readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.section = changelog.section(self.readme, __version__)
        self.body = release_notes.body(__version__, self.readme, self.SUMS.replace("0.1.1", __version__))

    def test_fits_in_010s_limit(self):
        self.assertLess(len(self.body), 1800)  # 0.1.0 keeps notes[:2000]; leave room

    def test_items_are_short_and_spaced(self):
        lines = self.section.split("\n")
        items = [i for i, l in enumerate(lines) if l.startswith("- ")]
        self.assertGreater(len(items), 3)
        for i in items:
            self.assertLessEqual(len(lines[i]), 90, lines[i])  # about three lines in 0.1.0's box
        for a, b in zip(items, items[1:]):
            if not lines[b - 1].strip() == "" and lines[b - 1] not in ("新功能", "修正"):
                self.fail(f"no blank line before: {lines[b]}")

    def test_010_parser_still_reads_titles_and_lists(self):
        blocks = changelog.blocks(self.body)
        self.assertEqual([b["text"] for b in blocks if b["type"] == "heading"], ["新功能", "修正", "檔案 SHA-256"])
        self.assertEqual([b["type"] for b in blocks], ["heading", "list"] * 3)
        lists = [b["items"] for b in blocks if b["type"] == "list"]
        self.assertEqual(sum(map(len, lists[:2])), self.section.count("\n- ") + self.section.startswith("- "))
        self.assertEqual(lists[2][0], f"NekoRadar-{__version__}-setup.exe 833181d5de3d6bc3a1216aa93d69a7c96ecd3c7aa57c64f62ec70fcb9fa8535b")

    def test_same_parser_as_the_app(self):
        import release_notes
        src = (ROOT / "tools" / "release_notes.py").read_text(encoding="utf-8")
        self.assertIn("selfupdate.parse_sums(", src)
        self.assertNotIn("def sums_lines", src)
        with mock.patch.object(release_notes.selfupdate, "parse_sums", return_value={"x.exe": "ab" * 32}):
            self.assertIn("- x.exe\n  " + "ab" * 32, release_notes.body(__version__, self.readme, "anything"))

    def test_build_writes_sha256sums(self):
        ps = (ROOT / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("Get-FileHash -Algorithm SHA256", ps)
        self.assertIn('"dist\\SHA256SUMS"', ps)
        self.assertIn("@($setup, $zip)", ps)
        self.assertIn('"{0}  {1}"', ps)          # sha256sum format: hash, two spaces, file name
        self.assertIn(".Hash.ToLower()", ps)

    def test_the_app_leaves_the_hashes_out(self):
        """「檔案 SHA-256」 stays on the GitHub page; the windows show only 新功能 and 修正."""
        shown = changelog.for_app(changelog.blocks(self.body))
        self.assertEqual([b["text"] for b in shown if b["type"] == "heading"], ["新功能", "修正"])
        self.assertNotIn("833181d5", json.dumps(shown, ensure_ascii=False))
        shown = changelog.notes(__version__, text=f"### {__version__}\n\n{self.body}")   # 更新內容 window
        self.assertEqual([b["text"] for b in shown if b["type"] == "heading"], ["新功能", "修正"])
        api = Api(mock.Mock())
        with mock.patch("nekoradar.updates.check", return_value={"notes": self.body}):
            r = api.check_update(True)
        self.assertEqual([b["text"] for b in r["notes_blocks"] if b["type"] == "heading"], ["新功能", "修正"])

    def test_body_is_section_plus_hashes(self):
        self.assertTrue(self.body.startswith(self.section + "\n\n檔案 SHA-256\n- "))


class NotesWindowLayoutTest(unittest.TestCase):
    """The 有新版 and 更新內容 windows grow with the app window and keep the notes readable.

    0.1.0's 有新版 window was 500px wide with a 260px box: the 0.1.1 notes were four screens of
    scrolling squeezed into it."""
    CSS = (jsrun.APP_JS.parent / "style.css").read_text(encoding="utf-8")

    def rule(self, selector: str) -> str:
        m = re.search(r"^" + re.escape(selector) + r" \{([^}]*)\}", self.CSS, re.M)
        self.assertIsNotNone(m, selector)
        return m.group(1)

    def test_both_windows_use_the_notes_size(self):
        for name in ("showUpdate", "showWhatsNew"):
            self.assertIn('cls: "notes"', jsrun.function(name), name)
        self.assertIn('opts.cls', jsrun.function("openModal"))

    def test_size_follows_the_app_window(self):
        r = self.rule("#modal.notes")
        self.assertRegex(r, r"width: min\((7[0-9]{2}|[89][0-9]{2})px, 9[0-9]vw\)")  # 700px+ wide, or most of a narrow window
        self.assertRegex(r, r"max-height: min\(8[0-9]vh")

    def test_notes_box_scrolls_and_fills_instead_of_a_fixed_height(self):
        box = self.rule(".release-notes")
        self.assertIn("overflow: auto", box)
        self.assertNotIn("max-height", box)
        self.assertIn("flex: 1 1 auto", self.rule("#modal.notes .release-notes:not(.plain)"))

    def test_readable_spacing(self):
        box = self.rule(".release-notes")
        self.assertGreaterEqual(float(re.search(r"line-height: ([\d.]+)", box).group(1)), 1.7)
        self.assertGreaterEqual(int(re.search(r"font-size: (\d+)px", box).group(1)), 14)
        self.assertGreaterEqual(int(re.search(r"margin: 0 0 (\d+)px", self.rule(".release-notes li")).group(1)), 8)


class NotesStayTextTest(unittest.TestCase):
    """Release notes come from GitHub; the window must draw them as text, never as HTML."""
    HTML_SINKS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser")

    def test_no_html_sinks_in_the_notes_windows(self):
        for name in ("h", "notesEl", "showWhatsNew", "showUpdate"):
            body = jsrun.function(name)
            for sink in self.HTML_SINKS:
                self.assertNotIn(sink, body, name)

    @unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
    def test_markup_in_notes_ends_up_as_text_nodes(self):
        fake_dom = """
class Node { constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; }
  append(...k) { this.kids.push(...k); } setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener() {}
  set innerHTML(v) { throw new Error("innerHTML used"); } }
class Text extends Node { constructor(t) { super("#text"); this.text = t; } }
const document = { createElement: (t) => new Node(t), createTextNode: (t) => new Text(t) };
const dump = (n) => n.tag === "#text" ? n.text : { tag: n.tag, kids: n.kids.map(dump) };
const notes = (blocks) => dump(notesEl(blocks));
"""
        evil = "<img src=x onerror=alert(1)>"
        blocks = [{"type": "heading", "text": evil}, {"type": "list", "items": [evil]}, {"type": "para", "text": evil}]
        tree = jsrun.call([fake_dom, jsrun.function("h"), jsrun.function("notesEl")], "notes", [[blocks]])[0]
        self.assertEqual(tree, {"tag": "div", "kids": [
            {"tag": "h4", "kids": [evil]},
            {"tag": "ul", "kids": [{"tag": "li", "kids": [evil]}]},
            {"tag": "p", "kids": [evil]}]})


if __name__ == "__main__":
    unittest.main()
