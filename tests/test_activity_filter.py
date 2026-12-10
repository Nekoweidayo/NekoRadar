"""The 紀錄 page's filters: every line gets a tag, lines from older versions are sorted when the
database opens (none lost), filters and search run in SQLite, and the page's pure helpers
(app.js logFilter / logEmpty / logChipLabel) say the right thing."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the repo on sys.path)
import jsrun

from nekoradar import epic_claim, store as store_mod
from nekoradar.engine import App
from nekoradar.epic_claim import driver as drv
from nekoradar.models import Deal
from nekoradar.store import EVENT_FILTERS, Store, event_tag

from test_epic_claim import FakeDriver, Harness, giveaway, NOW

OLD_SCHEMA = "CREATE TABLE events (ts INTEGER, level TEXT, kind TEXT, message TEXT, data TEXT);"
# what 0.1.0 / 0.1.1 wrote, before tags
OLD_LINES = [
    (100, "info", "source", "檢查「Steam 特價」：找到 120 款", None),
    (101, "error", "source", "檢查「Epic 免費遊戲」失敗：連不上", '{"detail": "timeout"}'),
    (102, "info", "claim", "已自動領取 2 款", json.dumps([{"key": "steam:1", "title": "Old Free", "url": "u"}])),
    (103, "info", "claim", "自動領取《A》（Steam）：成功，已加入 Steam 收藏庫",
     json.dumps([{"key": "steam:2", "title": "A", "url": "https://store.steampowered.com/app/2/", "result": "claimed"}])),
    (104, "warn", "claim", "自動領取《DLC》（Steam）：略過。需要先擁有主程式",
     json.dumps([{"key": "steam:3", "title": "DLC", "url": "u", "result": "skipped"}])),
    (105, "error", "claim", "手動領取《B》（Steam）：失敗。Steam 拒絕",
     json.dumps([{"key": "steam:4", "title": "B", "url": "u", "result": "failed"}])),
    (106, "error", "claim", "自動領取：Steam 沒有回應", None),
    (107, "info", "notify", "「免費」通知了 1 款", json.dumps([{"key": "epic:1", "title": "Hades", "url": "u"}])),
    (108, "error", "notify", "用「discord」通知失敗：403", None),
    (109, "info", "steam", "已登入 Steam：someone", None),
    (110, "error", "steam", "Steam 登入失效：憑證過期，請重新掃 QR Code 登入", None),
    (111, "info", "epic", "已登入 Epic（自動領取用的專用視窗）", None),
    (112, "info", "epic", "已登出 Epic，並刪除自動領取用的登入資料", None),
    (113, "error", "epic", "Epic 結帳頁可能改版：讀不出總價，改成手動領取", None),
    (114, "info", "epic", "已同意 Epic 自動領取的說明", None),
    (115, "error", "rule", "規則「x」有錯誤：欄位不存在", None),
    (116, "info", "claim", "自動領取《C》（Epic）：結果不確定。請到收藏庫確認",
     json.dumps([{"key": "epic:9", "title": "C", "url": "u", "result": "unsure"}])),
    (117, "error", "claim", "自動領取《D》（Epic）：已中止。總價不是 0",
     json.dumps([{"key": "epic:8", "title": "D", "url": "u", "result": "aborted"}])),
    (118, "info", "source", "壞掉的資料", "{not json"),
]
EXPECTED = ["scan", "scan", "claimed", "claimed", "manual", "failed", "failed", "notify", "notify", "login",
            "login", "login", "login", "other", "other", "other", "manual", "failed", "scan"]


class Tags(unittest.TestCase):
    def test_every_old_line_gets_a_sensible_tag(self):
        got = [event_tag(lv, kind, msg, store_mod._json(data)) for _, lv, kind, msg, data in OLD_LINES]
        self.assertEqual(got, EXPECTED)

    def test_explicit_tag_wins_and_unknown_tags_fall_back(self):
        s = Store(":memory:")
        self.addCleanup(s.close)
        s.log_event("info", "epic", "已登入 Epic", tag="other")
        s.log_event("info", "source", "檢查", tag="nonsense")
        self.assertEqual([e["tag"] for e in s.events()], ["scan", "other"])


class OldDatabase(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "old.db"
        db = sqlite3.connect(self.path)
        db.executescript(OLD_SCHEMA)
        db.executemany("INSERT INTO events VALUES (?,?,?,?,?)", OLD_LINES)
        db.commit()
        db.close()

    def open(self):
        s = Store(self.path)
        self.addCleanup(s.close)
        return s

    def test_old_lines_are_kept_and_sorted_when_opened(self):
        s = self.open()
        evs = s.events(500)
        self.assertEqual(len(evs), len(OLD_LINES))                     # nothing lost
        self.assertEqual([e["tag"] for e in reversed(evs)], EXPECTED)
        self.assertIsNone(evs[0]["data"])                              # bad JSON reads as nothing, not an error

    def test_opening_twice_changes_nothing(self):
        self.open().close()
        s = self.open()
        self.assertEqual([e["tag"] for e in reversed(s.events(500))], EXPECTED)

    def test_older_versions_can_still_write_and_their_lines_are_sorted(self):
        s = self.open()
        cols = [r[1] for r in s.db.execute("PRAGMA table_info(events)")]
        self.assertEqual(cols, ["ts", "level", "kind", "message", "data"])  # the table older versions write to
        # what 0.1.1 does on the same database (a downgrade, or two versions sharing a folder)
        s.db.execute("INSERT INTO events VALUES (?,?,?,?,?)", (200, "error", "notify", "用「x」通知失敗", None))
        s.db.commit()
        [line] = s.events(1)
        self.assertEqual(line["tag"], "notify")                        # sorted when read
        self.assertEqual(s.event_counts()["notify"], 3)
        s.close()
        s = self.open()                                                # and stored the next time
        self.assertEqual(s.db.execute("SELECT tag FROM event_tags WHERE ts=200").fetchone()[0], "notify")

    def test_a_tag_never_sticks_to_another_line(self):
        s = self.open()
        # an older version removed lines and wrote new ones; a stale tag must not label them
        s.db.execute("DELETE FROM events WHERE ts=103")
        s.db.execute("INSERT INTO events(rowid, ts, level, kind, message, data) VALUES (4, 300, 'info', 'source', '檢查', NULL)")
        s.db.commit()
        self.assertEqual(s.events(1)[0]["tag"], "scan")                # the claim tag on rowid 4 was for ts 103
        s.close()
        s = self.open()
        self.assertEqual(tuple(s.db.execute("SELECT ts, tag FROM event_tags WHERE id=4").fetchone()), (300, "scan"))

    def test_filters_and_counts(self):
        s = self.open()
        def ts(show, q=""):
            return [e["ts"] for e in reversed(s.events(500, show, q))]
        self.assertEqual(ts("claimed"), [102, 103])
        self.assertEqual(ts("manual"), [104, 116])
        self.assertEqual(ts("error"), [101, 105, 106, 108, 110, 113, 115, 117])  # any error, whatever it is about
        self.assertEqual(ts("notify"), [107, 108])                     # a failed notification is still about notifying
        self.assertEqual(ts("login"), [109, 110, 111, 112])
        self.assertEqual(ts("scan"), [100, 101, 118])
        self.assertEqual(ts("nonsense"), ts("all"))                    # an unknown filter shows everything
        counts = s.event_counts()
        self.assertEqual(set(counts), set(EVENT_FILTERS))
        self.assertEqual(counts["all"], len(OLD_LINES))
        self.assertEqual(counts["error"], 8)
        self.assertEqual(counts["claimed"], 2)

    def test_search_finds_messages_and_game_names_only(self):
        s = self.open()
        def ts(q, show="all"):
            return [e["ts"] for e in reversed(s.events(500, show, q))]
        self.assertEqual(ts("hades"), [107])                           # a game named under a notification
        self.assertEqual(ts("Old Free"), [102])                        # both words, anywhere
        self.assertEqual(ts("old  free", "claimed"), [102])
        self.assertEqual(ts("old free", "manual"), [])
        self.assertEqual(ts("steampowered"), [])                       # not urls
        self.assertEqual(ts("timeout"), [])                            # not technical details
        self.assertEqual(ts("%"), [])                                  # wildcards are plain text
        self.assertEqual(ts("_"), [])
        self.assertEqual(ts("登入失效"), [110])
        self.assertEqual(s.event_counts("Steam")["login"], 2)


class PageApi(unittest.TestCase):
    """What the window calls (gui/api.py)."""

    def api(self):
        from types import SimpleNamespace
        from nekoradar.gui.api import Api
        s = Store(":memory:")
        self.addCleanup(s.close)
        s.log_event("error", "source", "檢查「Steam 特價」失敗：連不上")
        s.log_event("info", "notify", "「免費」通知了 1 款", [{"key": "epic:1", "title": "Hades"}])
        app = SimpleNamespace(store=s)
        return Api(SimpleNamespace(require_app=lambda: app))

    def test_counts_never_look_like_a_failed_call(self):
        # app.js call() treats a top-level "error" as a failure: the 失敗或錯誤 count must not be one
        r = self.api().event_counts("")
        self.assertNotIn("error", r)
        self.assertEqual(r["counts"]["error"], 1)
        self.assertEqual(r["counts"]["all"], 2)

    def test_events_with_filter_and_search(self):
        api = self.api()
        self.assertEqual([e["kind"] for e in api.events(300, "error", "")], ["source"])
        self.assertEqual([e["kind"] for e in api.events(300, "all", "hades")], ["notify"])
        self.assertEqual(len(api.events(300, None, None)), 2)
        self.assertEqual(api.events(300, "all", "x" * 500), [])        # long searches are cut, not an error


class Writers(unittest.TestCase):
    """The places that write claim lines say which filter they belong to."""

    def test_steam_claim_lines(self):
        s = Store(":memory:")
        self.addCleanup(s.close)
        app = App.__new__(App)
        app.store = s
        d = Deal(store="steam", id="1", title="Free", url="https://store.steampowered.com/app/1/")
        for result in ("claimed", "owned", "skipped", "failed"):
            app.log_claim(d, result, "原因")
        self.assertEqual([e["tag"] for e in reversed(s.events())], ["claimed", "claimed", "manual", "failed"])

    def test_epic_claim_lines(self):
        for after, tag in ((drv.DONE, "claimed"), (drv.CAPTCHA, "manual"), (drv.NOT_FREE, "failed"),
                           (drv.NO_CONFIRMATION, "manual")):
            h = Harness(self, driver=FakeDriver(after=after))
            h.claimer.run([giveaway()], NOW)
            self.assertEqual([e["tag"] for e in h.store.events() if e["kind"] == "claim"], [tag], after)

    def test_epic_redesign_is_not_a_login_line(self):
        h = Harness(self, driver=FakeDriver(after=drv.NOT_PRESSED))
        h.claimer.run([giveaway()], NOW)
        tags = {e["message"].split("：")[0]: e["tag"] for e in h.store.events()}
        self.assertEqual(tags["Epic 結帳頁可能改版"], "other")


# ---------------------------------------------------------------- app.js
def js_pieces():
    src = jsrun.source()
    return [src[src.index("const LOG_FILTERS"):src.index("function logFilter(")],
            jsrun.function("logFilter", src), jsrun.function("logEmpty", src), jsrun.function("logChipLabel", src)]


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class Page(unittest.TestCase):
    def test_filters_match_the_database(self):
        names = jsrun.call(js_pieces(), "((x) => LOG_FILTERS.map(([k]) => k))", [[0]])[0]
        self.assertEqual(names, list(EVENT_FILTERS))

    def test_saved_filter(self):
        got = jsrun.call(js_pieces(), "logFilter", [["claimed"], ["nonsense"], [None], ["toString"]])
        self.assertEqual(got, ["claimed", "all", "all", "all"])

    def test_empty_states(self):
        got = jsrun.call(js_pieces(), "logEmpty", [["all", ""], ["claimed", ""], ["error", " "],
                                                   ["all", "hades"], ["manual", " hades "], ["bogus", ""]])
        self.assertEqual(got[0], ["還沒有紀錄", "按右上角的「立即檢查」試試看。", False])
        self.assertEqual(got[1][0], "沒有「已領取」的紀錄")
        self.assertTrue(got[1][2])
        self.assertEqual(got[2], ["沒有「失敗或錯誤」的紀錄", "最近 60 天沒有失敗或錯誤。", True])
        self.assertEqual(got[3], ["找不到符合「hades」的紀錄", "試試別的關鍵字，例如遊戲名稱的一部分。", False])
        self.assertEqual(got[4], ["找不到符合「hades」的紀錄", "目前只看「需要手動」，可以改看全部紀錄再找一次。", True])
        self.assertEqual(got[5], got[0])                              # an unknown filter is 「全部」

    def test_chip_labels(self):
        got = jsrun.call(js_pieces(), "logChipLabel", [["已領取", None], ["已領取", 0], ["全部", 1234]])
        self.assertEqual(got, ["已領取", "已領取 0", "全部 999+"])


if __name__ == "__main__":
    unittest.main()
