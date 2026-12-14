"""The 紀錄 page's filters: every line gets a tag, lines from older versions are sorted when the
database opens (none lost), filters and search run in SQLite, and the page's pure helpers
(app.js logFilter / logEmpty / logOptionLabel) say the right thing."""
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers  # noqa: F401  (puts the repo on sys.path)
import jsrun

from nekoradar import store as store_mod
from nekoradar.engine import App
from nekoradar.models import Deal
from nekoradar.store import EVENT_FILTERS, Store, event_tag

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


def _epic(result):
    return [{"key": "epic:ns:offer", "title": "Old Free Game", "url": "https://store.epicgames.com/p/old",
             "store": "epic", "result": result, "how": "自動"}]


# Every kind of line Epic auto-claim and its sign-in wrote until they were removed, with the tag
# that version gave it: (level, kind, message, data, tag). Nothing writes these any more, but they
# are still in people's databases, tagged or (from before tags) not.
OLD_EPIC = [
    ("info", "claim", "自動領取《Old Free Game》（Epic）：成功，已加入 Epic 收藏庫", _epic("claimed"), "claimed"),
    ("info", "claim", "自動領取《Old Free Game》（Epic）：已經擁有", _epic("owned"), "claimed"),
    ("warn", "claim", "自動領取《Old Free Game》（Epic）：改成手動領取。需要人機驗證", _epic("manual"), "manual"),
    ("warn", "claim", "自動領取《Old Free Game》（Epic）：結果不確定。已按下「下訂單」但沒看到完成畫面，請到 Epic 收藏庫確認",
     _epic("unsure"), "manual"),
    ("error", "claim", "自動領取《Old Free Game》（Epic）：已中止。總價不是 0", _epic("aborted"), "failed"),
    ("error", "claim", "Epic 自動領取發生錯誤", None, "failed"),
    ("info", "epic", "已登入 Epic（自動領取用的專用視窗）", None, "login"),
    ("info", "epic", "Epic 登入視窗已關閉，但還沒有登入", None, "login"),
    ("info", "epic", "Epic 登入視窗已關閉，無法確認是否已登入。按「登入 Epic」打開視窗看看，已登入的話直接關掉就好", None, "login"),
    ("info", "epic", "已登出 Epic，並刪除自動領取用的登入資料", None, "login"),
    ("error", "epic", "Epic 登入資料沒有完全刪除，請關掉所有 Edge 視窗後再試一次", None, "login"),
    ("error", "epic", "Epic 結帳頁可能改版：找不到下訂單按鈕，改成手動領取", None, "other"),
    ("info", "epic", "已同意 Epic 自動領取的說明", None, "other"),
    ("info", "epic", "已撤回 Epic 自動領取的同意，並關閉自動領取", None, "other"),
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
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.path = Path(tmp) / "old.db"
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
        line = s.events(1)[0]   # (with the rest of the check it is guessed to be in)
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
        s = self.open()                                                # opening again: still told apart
        self.assertEqual([e["tag"] for e in s.events(500) if e["ts"] == 300], ["scan"])
        s.db.execute("INSERT INTO events VALUES (400, 'info', 'steam', '已登入 Steam', NULL)")   # ... and stored
        s.db.commit()                                                  # once the older version adds one at the end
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

    def test_with_a_search_each_count_is_the_lines_its_filter_shows(self):
        # a search is counted in Python (_count_found), not by the SQL the filters use: they agree
        s = self.open()
        for q in ("Steam", "失敗", "old free", "hades", "zzz"):
            counts = s.event_counts(q)
            self.assertEqual(counts["error"], len(s.events(500, "error", q)), q)
            for show in set(EVENT_FILTERS) - {"scan"}:   # 「檢查」 counts checks, not lines
                self.assertEqual(counts[show], len(s.events(500, show, q)), (q, show))
        self.assertGreater(s.event_counts("失敗")["error"], 0)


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
        # the page gets the rest of the check too, marked as not found (hit: False)
        self.assertEqual([(e["kind"], e["hit"]) for e in api.events(300, "error", "")], [("notify", False), ("source", True)])
        self.assertEqual([(e["kind"], e["hit"]) for e in api.events(300, "all", "hades")], [("notify", True), ("source", False)])
        self.assertEqual(len(api.events(300, None, None)), 2)

    def test_data_comes_read_not_as_json_text_under_a_filter(self):
        # the lines a filter or search sends (and the rest of their checks) carry data as list/dict,
        # the way 「全部」 does: app.js reads e.data[0].reason, e.data.found and so on
        from types import SimpleNamespace
        from nekoradar.gui.api import Api
        s = Store(":memory:")
        self.addCleanup(s.close)
        with s.check_run():
            s.log_event("error", "claim", "自動領取《Hades》（Steam）：失敗。Steam 拒絕",
                        [{"key": "steam:1", "title": "Hades", "result": "failed", "reason": "Steam 拒絕"}])
            s.log_event("info", "source", "檢查「Steam 特價」：找到 3 款", {"found": 3, "source": "Steam 特價"})
        api = Api(SimpleNamespace(require_app=lambda: SimpleNamespace(store=s)))
        for show, q in (("error", ""), ("all", "hades"), ("error", "hades"), ("all", "")):
            evs = api.events(300, show, q)
            self.assertEqual(len(evs), 2, (show, q))
            for e in evs:
                self.assertIsInstance(e["data"], (list, dict), (show, q, e["message"]))
            claim = next(e for e in evs if e["kind"] == "claim")
            self.assertEqual(claim["data"][0]["reason"], "Steam 拒絕")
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



class OldEpicLines(unittest.TestCase):
    """Epic auto-claim is gone, its lines are not: they keep their filters, whether the version
    that wrote them tagged them or not."""
    COUNTS = {"all": 14, "claimed": 2, "manual": 2, "error": 4, "notify": 0, "login": 5, "scan": 0}

    def check(self, s):
        got = list(reversed(s.events(300)))
        self.assertEqual([(e["message"], e["tag"]) for e in got], [(x[2], x[4]) for x in OLD_EPIC])
        self.assertEqual(s.event_counts(), self.COUNTS)
        for show, n in self.COUNTS.items():
            self.assertEqual(len(s.events(300, show)), n, show)
        self.assertEqual([e["tag"] for e in s.events(300, "all", "old free game")], ["failed", "manual", "manual", "claimed", "claimed"])
        tags = {e["message"].split("：")[0]: e["tag"] for e in got}
        self.assertEqual(tags["Epic 結帳頁可能改版"], "other")     # not a login line, though it is about Epic
        self.assertEqual(got[2]["data"], _epic("manual"))           # the data the page draws is as it was saved

    def test_untagged_in_a_database_from_before_filters(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = Path(tmp) / "old.db"
        db = sqlite3.connect(path)
        db.executescript(OLD_SCHEMA)
        db.executemany("INSERT INTO events VALUES (?,?,?,?,?)",
                       [(200 + i, lv, kind, msg, json.dumps(data, ensure_ascii=False) if data else None)
                        for i, (lv, kind, msg, data, _) in enumerate(OLD_EPIC)])
        db.commit()
        db.close()
        s = Store(path)
        self.addCleanup(s.close)
        self.check(s)

    def test_tagged_by_the_version_that_wrote_them(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = Path(tmp) / "nekoradar.db"
        Store(path).close()                       # this version's tables
        db = sqlite3.connect(path)
        for i, (lv, kind, msg, data, tag) in enumerate(OLD_EPIC):
            cur = db.execute("INSERT INTO events VALUES (?,?,?,?,?)",
                             (200 + i, lv, kind, msg, json.dumps(data, ensure_ascii=False) if data else None))
            db.execute("INSERT INTO event_tags VALUES (?,?,?)", (cur.lastrowid, 200 + i, tag))
        db.commit()
        db.close()
        with mock.patch.object(store_mod, "event_tag", side_effect=AssertionError("already tagged")):
            s = Store(path)
            self.addCleanup(s.close)
            self.check(s)

    def test_the_tags_they_were_given_are_the_ones_worked_out(self):
        for level, kind, message, data, tag in OLD_EPIC:
            self.assertEqual(event_tag(level, kind, message, data), tag, message)


# ---------------------------------------------------------------- review fixes
class DamagedAndBusy(unittest.TestCase):
    """Whatever is in the database, and whoever holds it, it opens."""

    def make(self, lines, tagged=False, deal_sources=True):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = Path(tmp) / "nekoradar.db"
        if tagged:  # a database this version already opened once: every table there
            Store(path).close()
        db = sqlite3.connect(path)
        db.executescript(OLD_SCHEMA if not tagged else "")
        db.executemany("INSERT INTO events VALUES (?,?,?,?,?)", lines)
        if deal_sources:
            db.executescript("CREATE TABLE IF NOT EXISTS deal_sources (key TEXT, source TEXT, PRIMARY KEY (key, source));"
                             "INSERT INTO deal_sources VALUES ('steam:1', 'x');")
        db.commit()
        db.close()
        return path

    def open(self, path):
        s = Store(path)
        self.addCleanup(s.close)
        return s

    def test_a_result_that_is_not_text(self):
        bad = [(1, "info", "claim", "自動領取《X》", json.dumps([{"title": "X", "result": []}])),
               (2, "error", "claim", "自動領取《Y》", json.dumps([{"title": "Y", "result": {"a": 1}}])),
               (3, "info", "claim", "已自動領取 1 款", json.dumps([{"title": "Z", "result": None}]))]
        self.assertEqual([event_tag(lv, k, m, json.loads(d)) for _, lv, k, m, d in bad], ["other", "other", "claimed"])
        s = self.open(self.make(bad))
        self.assertEqual([e["tag"] for e in reversed(s.events())], ["other", "other", "claimed"])

    def test_the_sql_function_never_fails(self):
        self.assertEqual(store_mod._sql_event_tag("info", "claim", "x", '[{"result": []}]'), "other")
        with mock.patch.object(store_mod, "event_tag", side_effect=RuntimeError("boom")):
            self.assertEqual(store_mod._sql_event_tag("info", "source", "x", None), "other")

    def test_read_only_database_opens_and_sorts_when_read(self):
        path = self.make(OLD_LINES[:3], tagged=True)
        os.chmod(path, stat.S_IREAD)
        self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
        with self.assertLogs("nekoradar.store", "WARNING"):
            s = self.open(path)
        self.assertEqual([e["tag"] for e in reversed(s.events())], ["scan", "scan", "claimed"])
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM event_tags").fetchone()[0], 0)

    def test_nothing_to_sort_means_no_write(self):
        path = self.make([], tagged=True)
        os.chmod(path, stat.S_IREAD)
        self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
        with self.assertNoLogs("nekoradar.store", "WARNING"):
            self.open(path)

    def test_another_program_holding_the_write_lock(self):
        path = self.make(OLD_LINES[:3], tagged=True)
        other = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        self.addCleanup(other.execute, "ROLLBACK")
        began = time.monotonic()
        with self.assertLogs("nekoradar.store", "WARNING") as logs:
            s = self.open(path)
        self.assertLess(time.monotonic() - began, 2)          # a short wait, not sqlite3's usual 5 seconds
        self.assertIn("locked", "\n".join(logs.output))
        self.assertEqual(self.busy_timeout(s), 5000)          # and the usual wait is back afterwards
        self.assertEqual([e["tag"] for e in reversed(s.events())], ["scan", "scan", "claimed"])

    @staticmethod
    def busy_timeout(s):
        return s.db.execute("PRAGMA busy_timeout").fetchone()[0]

    def test_the_usual_wait_is_back_after_a_write_that_worked(self):
        path = self.without_deal_sources([self.DEAL])          # both the sources and the tags get written
        s = self.open(path)
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM deal_sources").fetchone()[0], 1)
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM event_tags").fetchone()[0], 3)
        self.assertEqual(self.busy_timeout(s), 5000)
        self.assertEqual(self.busy_timeout(self.open(self.make([], tagged=True))), 5000)   # nothing written


    DEAL = ("steam:1", "steam", "x", "{}", 1, 1, 1)

    def without_deal_sources(self, deals=()):
        path = self.make(OLD_LINES[:3], tagged=True, deal_sources=False)
        db = sqlite3.connect(path)
        db.executemany("INSERT INTO deals VALUES (?,?,?,?,?,?,?)", deals)
        db.commit()
        db.close()
        return path

    def test_a_new_install_opens_read_only(self):
        path = self.without_deal_sources()
        Store(path).close()                                   # sorts the lines: now nothing is left to write
        os.chmod(path, stat.S_IREAD)
        self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
        with self.assertNoLogs("nekoradar.store", "WARNING"):
            s = self.open(path)
        self.assertEqual(len(s.events()), 3)

    def test_a_new_install_opens_while_the_write_lock_is_held(self):
        path = self.without_deal_sources()
        Store(path).close()
        other = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        self.addCleanup(other.execute, "ROLLBACK")
        with self.assertNoLogs("nekoradar.store", "WARNING"):  # no deals: nothing asks for the lock
            s = self.open(path)
        self.assertEqual(len(s.events()), 3)

    def test_sources_that_cannot_be_added_wait_for_next_time(self):
        for hold in ("read-only", "locked"):
            with self.subTest(hold):
                path = self.without_deal_sources([self.DEAL])
                Store(path).close()                           # tags sorted, so only the sources are left to add
                db = sqlite3.connect(path)
                db.execute("DELETE FROM deal_sources")
                db.commit()
                db.close()
                if hold == "read-only":
                    os.chmod(path, stat.S_IREAD)
                    self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
                else:
                    other = sqlite3.connect(path, isolation_level=None)
                    self.addCleanup(other.close)
                    other.execute("BEGIN IMMEDIATE")
                began = time.monotonic()
                with self.assertLogs("nekoradar.store", "WARNING") as logs:
                    s = self.open(path)
                self.assertLess(time.monotonic() - began, 2)
                self.assertEqual(len(logs.output), 1)         # only the sources: this is their wait alone
                self.assertIn("特價的來源", logs.output[0])
                self.assertEqual(self.busy_timeout(s), 5000)
                self.assertEqual(s.db.execute("SELECT COUNT(*) FROM deal_sources").fetchone()[0], 0)
                if hold == "locked":
                    other.execute("ROLLBACK")
                    s.close()
                    s = self.open(path)                       # free again: filled in this time
                    self.assertEqual([tuple(r) for r in s.db.execute("SELECT * FROM deal_sources")], [("steam:1", "x")])

    def test_text_too_deep_to_read_is_no_data(self):
        deep = "[" * 200000 + "]" * 200000
        self.assertIsNone(store_mod._json(deep))
        self.assertIsNone(store_mod._json("{not json"))
        self.assertEqual(store_mod._sql_event_tag("info", "claim", "x", deep), "claimed")
        s = self.open(self.make([(1, "info", "source", "deep", deep)]))
        self.assertEqual([(e["message"], e["data"]) for e in s.events()], [("deep", None)])


class Limits(unittest.TestCase):
    def store(self):
        s = Store(":memory:")
        self.addCleanup(s.close)
        return s

    def test_api_cuts_searches_at_100_characters(self):
        from nekoradar.gui.api import Api
        s = self.store()
        s.log_event("info", "source", "前" + "x" * 100 + "後")
        api = Api(SimpleNamespace(require_app=lambda: SimpleNamespace(store=s)))
        self.assertEqual(len(api.events(300, "all", "x" * 100 + "zzz")), 1)  # zzz is past the cut
        self.assertEqual(api.event_counts("x" * 100 + "zzz")["counts"]["all"], 1)
        self.assertEqual(api.events(300, "all", "x" * 99 + "zzz"), [])

    def test_only_the_first_five_words_count(self):
        s = self.store()
        s.log_event("info", "source", "a b c d e")
        self.assertEqual(len(s.events(10, "all", "a b c d e nothere")), 1)
        self.assertEqual(s.events(10, "all", "a b c d nothere e"), [])

    def test_old_tags_go_with_their_lines(self):
        s = self.store()
        s.log_event("info", "source", "old")
        later = store_mod.time.time() + 61 * 86400
        with mock.patch.object(store_mod.time, "time", return_value=later):
            s.log_event("info", "source", "new")
        self.assertEqual([e["message"] for e in s.events()], ["new"])
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM event_tags").fetchone()[0], 1)

    def test_nested_titles_are_not_searched(self):
        s = self.store()
        s.log_event("info", "notify", "x", [{"title": "Top", "more": {"title": "Deep"}, "list": [{"title": "Deeper"}]}])
        s.log_event("info", "notify", "y", {"title": "NotAList"})
        s.log_event("info", "notify", "z", ["plain", 1, None])          # items that are not objects
        s.log_event("info", "notify", "w", {"x": {"title": "Deep2"}})   # not a list at all
        s.log_event("info", "notify", "n", [{"title": 12345}, {"title": ["Listed"]}, {"title": None}])
        self.assertEqual([e["message"] for e in s.events(10, "all", "top")], ["x"])
        self.assertEqual(s.events(10, "all", "deep"), [])
        self.assertEqual(s.events(10, "all", "deep2"), [])
        self.assertEqual(s.events(10, "all", "notalist"), [])
        self.assertEqual(s.events(10, "all", "plain"), [])
        self.assertEqual(s.events(10, "all", "234"), [])                # a title that is a number
        self.assertEqual(s.events(10, "all", "listed"), [])
        self.assertEqual(s.event_counts("234")["all"], 0)
        self.assertEqual(len(s.events(10, "all", "")), 5)

    def test_failed_claims_count_as_failures(self):
        s = self.store()
        s.log_event("warn", "claim", "odd", tag="failed")       # a failure that isn't an error line
        s.log_event("error", "source", "down")
        s.log_event("info", "source", "fine")
        self.assertEqual([e["message"] for e in s.events(10, "error")], ["down", "odd"])
        self.assertEqual(s.event_counts()["error"], 2)
        self.assertEqual(s.event_counts("o")["error"], len(s.events(10, "error", "o")))   # with a search too: 2
        self.assertEqual(s.event_counts("o")["error"], 2)


class SteamLogout(unittest.TestCase):
    def setUp(self):
        from nekoradar.gui.api import Api
        from nekoradar.steam_account import KV_KEY, OWNED_KEY, SteamAccount
        self.KV_KEY, self.OWNED_KEY = KV_KEY, OWNED_KEY
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.steam = SteamAccount(self.store, transport=lambda *a, **kw: self.fail("no network here"))
        self.api = Api(SimpleNamespace(steam=lambda: self.steam, store=self.store))

    def sign_in(self):
        self.store.put(self.KV_KEY, {"refresh": "secret", "account_name": "neko", "steamid": "1"})
        self.store.put(self.OWNED_KEY, {"apps": [1, 2], "ts": 1})

    def lines(self):
        return [(e["message"], e["tag"]) for e in self.store.events()]

    def test_signing_out_is_a_login_line(self):
        self.sign_in()
        self.assertIs(self.api.steam_logout(), True)       # the name is read before logout forgets it
        self.assertFalse(self.steam.status()["logged_in"])
        self.assertEqual(self.lines(), [("已登出 Steam：neko", "login")])
        self.assertIs(self.api.steam_logout(), True)       # not signed in: nothing to write down
        self.assertEqual(len(self.lines()), 1)

    def test_damaged_saved_data_still_signs_out(self):
        self.sign_in()
        with mock.patch.object(self.steam, "status", side_effect=TypeError("damaged")), \
                self.assertLogs("nekoradar.gui", "ERROR"):
            self.assertIs(self.api.steam_logout(), True)
        self.assertEqual(self.store.get(self.KV_KEY), {})   # the sign-in is gone
        self.assertEqual(self.store.get(self.OWNED_KEY), {})
        self.assertEqual(self.lines(), [])

    def test_a_line_that_cannot_be_written_is_not_a_failed_sign_out(self):
        self.sign_in()
        with mock.patch.object(self.store, "log_event", side_effect=sqlite3.OperationalError("disk full")), \
                self.assertLogs("nekoradar.gui", "ERROR"):
            self.assertIs(self.api.steam_logout(), True)
        self.assertFalse(self.steam.status()["logged_in"])


class TagsAgree(unittest.TestCase):
    """Callers that pass a tag (claim lines) pass what event_tag would say about the line,
    so a line reads the same whether it was tagged when written or sorted later."""

    def setUp(self):
        self.seen = []
        real = Store.log_event
        def spy(store, level, kind, message, data=None, tag=None):
            self.seen.append((level, kind, message, data, tag))
            return real(store, level, kind, message, data, tag)
        patcher = mock.patch.object(Store, "log_event", spy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_every_tag_a_caller_passes(self):
        s = Store(":memory:")
        self.addCleanup(s.close)
        app = App.__new__(App)
        app.store = s
        d = Deal(store="steam", id="1", title="Free", url="https://store.steampowered.com/app/1/")
        for result in ("claimed", "owned", "skipped", "failed"):
            app.log_claim(d, result, "原因")
            app.log_claim(d, result, "原因", manual=True)
        tagged = [x for x in self.seen if x[4] is not None]
        self.assertEqual(len(tagged), 8)
        for level, kind, message, data, tag in tagged:
            self.assertEqual(event_tag(level, kind, message, json.loads(json.dumps(data, default=str))), tag, message)
        self.assertEqual({x[1] for x in self.seen if x[4] is None}, set())   # every claim line here had one

    def test_claim_lines_always_pass_a_tag(self):
        root = Path(store_mod.__file__).parent
        calls = 0
        for path in root.rglob("*.py"):
            src = path.read_text(encoding="utf-8")
            for m in re.finditer(r"log_event\(", src):
                if src[m.start() - 4:m.start()] == "def ":
                    continue
                depth, j = 0, m.end() - 1
                for j in range(m.end() - 1, len(src)):
                    depth += {"(": 1, ")": -1}.get(src[j], 0)
                    if depth == 0:
                        break
                text = src[m.start():j + 1]
                kind = re.match(r'log_event\(\s*[^,]+,\s*"(\w+)"', text)
                if kind and kind.group(1) in ("claim", "epic"):
                    calls += 1
                    self.assertIn("tag=", text, f"{path.name}: {text[:80]}")
        self.assertGreaterEqual(calls, 3)


# ---------------------------------------------------------------- app.js
def js_pieces():
    src = jsrun.source()
    return [src[src.index("const LOG_FILTERS"):src.index("function logFilter(")],
            jsrun.function("logFilter", src), jsrun.const("LOG_LIMIT", src), jsrun.const("logName", src),
            jsrun.function("logWords", src), jsrun.function("logEmpty", src), jsrun.function("logOptionLabel", src),
            jsrun.function("logPaint", src), jsrun.function("fetchLog", src), "let dataEndpoint = false, dataFellBack = true;", jsrun.function("callApi", src), jsrun.function("callQuiet", src),
            jsrun.function("dataServer", src), jsrun.function("dataFetch", src), jsrun.function("getData", src), jsrun.function("loadLog", src), jsrun.function("logAsk", src), jsrun.function("retryLog", src), jsrun.function("logRefocus", src),
            jsrun.function("pickLog", src),
            jsrun.function("refreshViewAfterScan", src)]


def run_js(script: str):
    """Run app.js's 紀錄 pieces plus script in Node; script prints JSON through out(value)."""
    code = "\n".join([*js_pieces(), "const out = (v) => process.stdout.write(JSON.stringify(v));", script])
    res = subprocess.run([jsrun.NODE, "-e", code], capture_output=True, check=True)
    return json.loads(res.stdout.decode("utf-8"))


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class Page(unittest.TestCase):
    def test_filters_match_the_database(self):
        names = jsrun.call(js_pieces(), "((x) => LOG_FILTERS.map(([k]) => k))", [[0]])[0]
        self.assertEqual(names, list(EVENT_FILTERS))

    def test_saved_filter(self):
        got = jsrun.call(js_pieces(), "logFilter", [["claimed"], ["nonsense"], [None], ["toString"]])
        self.assertEqual(got, ["claimed", "all", "all", "all"])

    def test_empty_states(self):
        got = jsrun.call(js_pieces(), "logEmpty", [
            ["all", "", 0], ["claimed", "", 5], ["error", " ", 2], ["all", "hades", 0], ["manual", " hades ", 4],
            ["bogus", "", 0], ["manual", "hades", 0], ["claimed", "", 0], ["all", "y" * 40, 0]])
        self.assertEqual(got[0], ["還沒有紀錄", "按右上角的「立即檢查」試試看。", False])
        self.assertEqual(got[1][0], "沒有「已領取」的紀錄")
        self.assertTrue(got[1][2])
        self.assertEqual(got[2], ["沒有「失敗或錯誤」的紀錄", "最近 60 天沒有失敗或錯誤。", True])
        self.assertEqual(got[3], ["找不到符合「hades」的紀錄", "試試別的關鍵字，例如遊戲名稱的一部分。", False])
        self.assertEqual(got[4], ["找不到符合「hades」的紀錄", "目前只看「需要手動」，全部紀錄裡有 4 筆符合。", True])
        self.assertEqual(got[5], got[0])                              # an unknown filter is 「全部」
        self.assertEqual(got[6], got[3])                              # 全部 has none either: no button
        self.assertFalse(got[7][2])
        self.assertEqual(got[8][0], f"找不到符合「{'y' * 30}…」的紀錄")  # long words cut short

    def test_dropdown_labels(self):
        # one dropdown instead of seven chips; each choice still says how many lines it has
        got = jsrun.call(js_pieces(), "logOptionLabel", [["claimed", "已領取", None], ["claimed", "已領取", 0],
                                                        ["scan", "檢查", 1234], ["all", "全部", 40], ["all", "全部", None]])
        self.assertEqual(got, ["已領取", "已領取（0）", "檢查（999+）", "全部類型", "全部類型"])

    def test_the_dropdown_lists_every_filter(self):
        # what the user picks from: 全部類型、已領取、需要手動、失敗或錯誤、通知、登入相關、檢查
        got = jsrun.call(js_pieces(), "((x) => LOG_FILTERS.map(([k, l]) => logOptionLabel(k, l)))", [[0]])[0]
        self.assertEqual(got, ["全部類型", "已領取", "需要手動", "失敗或錯誤", "通知", "登入相關", "檢查"])

    def test_status_line_and_cut_note(self):
        evs = lambda n: [{"ts": i} for i in range(n)]
        got = jsrun.call(js_pieces(), "logPaint", [
            [{"evs": evs(3), "counts": {"claimed": 3}}, "claimed"], [{"evs": evs(300), "counts": {"all": 2524}}, "all"],
            [{"evs": [], "counts": {"scan": 0}}, "scan"], [{"evs": [], "counts": {}}, "all"],
            [{"failed": True}, "all"], [None, "all"]])
        # the dropdown already shows the number: on screen only when the list is cut short
        self.assertEqual([got[0]["status"], got[0]["quiet"], got[0]["cut"]], ["已領取：3 筆", True, ""])
        self.assertEqual([got[1]["status"], got[1]["quiet"], got[1]["cut"]],
                         ["全部：2524 筆（列出最近 300 筆）", False, "只顯示最近 300 筆，可以用搜尋或篩選縮小範圍。"])
        self.assertEqual([got[2]["status"], got[2]["quiet"], got[2]["cut"]], ["檢查：0 次", True, ""])
        self.assertEqual([got[3]["status"], got[3]["quiet"], got[3]["cut"]], ["", True, ""])
        self.assertEqual(got[4], {"failed": True, "status": "讀不到紀錄", "quiet": True, "cut": ""})  # read out, old note gone
        self.assertIsNone(got[5])
        self.assertEqual(len(got[1]["evs"]), 300)
        self.assertEqual(got[1]["counts"], {"all": 2524})

    def test_only_the_newest_answer_is_drawn(self):
        got = run_js("""
            const ticket = {n: 0}, f = {show: "all", q: ""}, drawn = [];
            const ask = (delay) => async (name, ...a) => { await new Promise((r) => setTimeout(r, delay));
              return name === "events" ? [{q: a[2]}] : {counts: {all: 1}}; };
            const draw = (p) => drawn.push([p.evs[0].q, p.status]);
            Promise.all([loadLog(ask(80), {...f, q: "old"}, ticket, draw), loadLog(ask(5), {...f, q: "new"}, ticket, draw)])
              .then(() => out(drawn));""")
        self.assertEqual(got, [["new", "全部：1 筆"]])

    def test_the_status_is_about_the_filter_that_was_asked_for(self):
        got = run_js("""
            const drawn = [];
            const ask = async (name) => name === "events" ? [{ts: 1}] : {counts: {all: 500, claimed: 1}};
            loadLog(ask, {show: "claimed", q: ""}, {n: 0}, (p) => drawn.push([p.status, p.quiet, p.cut]))
              .then(() => out(drawn));""")
        self.assertEqual(got, [["已領取：1 筆", True, ""]])      # not 全部's 500: nothing was cut short

    def test_a_failed_read_makes_no_toast(self):
        got = run_js("""
            const toasts = [], toast = (m) => toasts.push(m);
            const window = {pywebview: {api: {
              events: async (...a) => a[2] === "boom" ? {error: "database is locked"} : [{ts: 1, a}],
              event_counts: async (q) => q === "boom" ? {error: "database is locked"} : {counts: {all: 1}},
              broken: async () => { throw new Error("bridge"); }}}};
            (async () => {
              const drawn = [];
              await loadLog(logAsk, {show: "all", q: "boom"}, {n: 0}, (p) => drawn.push(p.status));
              await loadLog(logAsk, {show: "scan", q: "ok"}, {n: 0}, (p) => drawn.push([p.status, p.evs[0].a]));
              const thrown = await logAsk("broken").then(() => "no", (e) => e.message);
              out({drawn, toasts, thrown});
            })();""")
        self.assertEqual(got, {"drawn": ["讀不到紀錄", ["", [300, "scan", "ok"]]], "toasts": [], "thrown": "bridge"})

    FAKE_BUTTON = """
            const button = (text) => { const at = {}; return {textContent: text, disabled: false,
              getAttribute: (k) => at[k] ?? null, setAttribute: (k, v) => { at[k] = String(v); }}; };"""

    def test_reload_after_a_failed_read(self):
        got = run_js(self.FAKE_BUTTON + """
            const btn = button("重新載入"), status = {textContent: "讀不到紀錄"}, ticket = {n: 4};
            const seen = [];
            const load = () => { seen.push([btn.getAttribute("aria-disabled"), btn.disabled, btn.textContent, status.textContent]); ticket.n++; };
            retryLog(btn, status, load, ticket);
            retryLog(btn, status, load, ticket);     // pressed again while it waits: nothing
            out([ticket, seen]);""")
        # the button waits (aria-disabled, so it keeps the focus) and the status changes before the ask
        # goes out, once; ticket.retried is the press's own ask
        self.assertEqual(got, [{"n": 5, "retried": 5}, [["true", False, "讀取中…", "讀取中…"]]])

    def test_only_the_answer_to_reload_may_move_the_focus(self):
        got = run_js(self.FAKE_BUTTON + """
            const ticket = {n: 0}, f = {show: "all", q: ""}, drawn = [], status = {};
            const fail = async () => { throw new Error("x"); };
            const ok = async (name) => name === "events" ? [{ts: 1}] : {counts: {all: 1}};
            let ask = fail;
            const draw = (p, mine) => drawn.push([p.status, mine]);
            const load = () => loadLog(ask, f, ticket, draw);
            (async () => {
              await load();                                   // the page opens and the read fails: nobody pressed
              await load();                                   // the search box asks again
              retryLog(button("重新載入"), status, load, ticket); await new Promise((r) => setTimeout(r, 20));
              ask = ok;
              retryLog(button("重新載入"), status, load, ticket); await new Promise((r) => setTimeout(r, 20));
              await load();                                   // typing after that
              const slow = async (name) => { await new Promise((r) => setTimeout(r, 30)); return ok(name); };
              ask = slow; retryLog(button("重新載入"), status, load, ticket);
              ask = ok; await load();                         // typed while 重新載入 was out: its answer is dropped
              await new Promise((r) => setTimeout(r, 60));
              out(drawn);
            })();""")
        self.assertEqual(got, [["讀不到紀錄", False], ["讀不到紀錄", False], ["讀不到紀錄", True],
                               ["全部：1 筆", True], ["全部：1 筆", False], ["全部：1 筆", False]])

    def test_where_the_focus_goes_after_reload(self):
        got = run_js("""
            const run = (mine, where, target = "new") => {
              const log = [], body = {isConnected: true}, old = {isConnected: true}, search = {isConnected: true};
              const chip = {isConnected: true};   // something with the focus that put() takes off the page
              const next = {focus: () => log.push("focus")};
              const doc = {body, activeElement: {body, old, search, chip, gone: {isConnected: false}, none: null}[where]};
              const put = () => { log.push("put"); old.isConnected = false; chip.isConnected = false; };
              logRefocus(mine, doc, old, put, () => target === "new" ? next : null);
              return log.join(">");
            };
            out([run(false, "old"), run(false, "body"), run(true, "search"), run(true, "old"), run(true, "body"),
                 run(true, "gone"), run(true, "none"), run(true, "chip"), run(true, "old", "nothing")]);""")
        self.assertEqual(got, ["put",          # nobody pressed 重新載入 (the first read failed): the focus stays
                               "put",
                               "put",          # the user went to the search box meanwhile: not taken away
                               "put>focus",    # still on the pressed button: onto the new one, once it is on the page
                               "put>focus",    # fell to the body
                               "put>focus", "put>focus",   # on nothing that is on the page
                               "put>focus",    # on something this redraw removed
                               "put"])         # nothing to put it on

    def test_a_failed_load_draws_the_failure(self):
        got = run_js("""
            const drawn = [];
            loadLog(async () => { throw new Error("x"); }, {show: "all", q: ""}, {n: 0}, (p) => drawn.push(p))
              .then(() => out(drawn));""")
        self.assertEqual(got, [{"failed": True, "status": "讀不到紀錄", "quiet": True, "cut": ""}])

    def test_load_asks_with_the_filter_and_search(self):
        got = run_js("""
            const asked = [];
            const ask = async (...a) => { asked.push(a); return a[0] === "events" ? [{ts: 1}] : {counts: {all: 1}}; };
            fetchLog(ask, {show: "claimed", q: "hades"}, {n: 0}).then((r) => out({asked, r}));""")
        self.assertEqual(got["asked"], [["events", 300, "claimed", "hades"], ["event_counts", "hades"]])
        self.assertEqual(got["r"], {"evs": [{"ts": 1}], "counts": {"all": 1}})

    def test_an_older_answer_never_replaces_a_newer_one(self):
        got = run_js("""
            const ticket = {n: 0}, f = {show: "all", q: ""};
            const slowFirst = (delay) => async (name, ...a) => { await new Promise((r) => setTimeout(r, delay));
              return name === "events" ? [{q: a[2]}] : {counts: {}}; };
            const first = fetchLog(slowFirst(80), {...f, q: "old"}, ticket);
            const second = fetchLog(slowFirst(5), {...f, q: "new"}, ticket);
            Promise.all([first, second]).then(([a, b]) => out([a, b]));""")
        self.assertIsNone(got[0])
        self.assertEqual(got[1]["evs"], [{"q": "new"}])

    def test_a_failed_ask(self):
        got = run_js("""
            const ticket = {n: 0};
            const fail = async () => { throw new Error("x"); };
            Promise.all([fetchLog(fail, {show: "all", q: ""}, ticket)]).then(async ([a]) => {
              const stale = fetchLog(fail, {show: "all", q: ""}, ticket); ticket.n++;
              out([a, await stale]); });""")
        self.assertEqual(got, [{"failed": True}, None])

    def test_picking_a_filter_is_remembered(self):
        got = run_js("""
            const saved = [], loads = [], f = {show: "all", q: ""};
            const save = async (p) => { saved.push(p); };
            const load = () => loads.push(f.show);   // the page loads again, with the new filter
            out([pickLog(f, "claimed", save, load), pickLog(f, "claimed", save, load), f.show, saved, loads]);""")
        self.assertEqual(got, [True, False, "claimed", [{"log_filter": "claimed"}], ["claimed"]])

    def test_a_finished_scan_reloads_the_open_log(self):
        got = run_js("""
            const calls = []; let S = {view: "activity"};
            let reloadLog = () => calls.push("reload"); const rerender = () => calls.push("rerender");
            refreshViewAfterScan(); S.view = "sources"; refreshViewAfterScan(); S.view = "deals"; refreshViewAfterScan();
            reloadLog = null; S.view = "activity"; refreshViewAfterScan();
            out(calls);""")
        self.assertEqual(got, ["reload", "rerender"])

    def test_the_page_uses_these_pieces(self):
        # the view must go through the tested helpers, not around them
        view = jsrun.source()
        view = view[view.index("VIEWS.activity = () => {"):view.index("// ------------------------------------------------------------------ settings")]
        for piece in ("loadLog(logAsk, f, ticket, draw)", "onclick: () => retryLog(btn, status, load, ticket) }",
                      "const ticket = { n: 0 };", "const draw = (p, mine) => {", "const old = again;",
                      "logRefocus(mine, document, old, () => box.replaceChildren(el), () => btn);", "again = btn;",
                      "logRefocus(mine, document, old, () => { drawFilter(); box.replaceChildren(",
                      "timelineView(p.evs, now(), f.open, narrowed) : [empty()])); }, () => filter);",
                      "onchange: (e) => pick(e.target.value) }", "pickLog(f, k, saveUi, load)", "logEmpty(f.show, f.q, counts.all)",
                      "status.textContent = p.status;", 'status.classList.toggle("sr-only", p.quiet);',
                      "cut.textContent = p.cut;", "reloadLog = () => { attn.load(); return load(); };"):
            self.assertIn(piece, view)
        self.assertNotIn("fetchLog(", view)   # only through loadLog, which drops late answers
        self.assertNotIn('class: "pill', view)   # the seven chips are one dropdown now
        self.assertIn('"aria-label": "篩選紀錄類型"', view)
        # the dropdown is relabelled in place (never replaced), so it keeps the keyboard focus
        self.assertIn("filter.options[i].textContent = logOptionLabel(k, label, counts[k]);", view)
        self.assertEqual(view.count('h("select"'), 1)
        self.assertNotIn('class: "muted" }', view)   # 讀取中 and 讀不到紀錄 sit in .empty, not against the edge
        css = (jsrun.APP_JS.parent / "style.css").read_text(encoding="utf-8")
        self.assertIn('.btn[aria-disabled="true"] { opacity: .5; pointer-events: none; }', css)
        self.assertNotIn(".focus()", view)    # only logRefocus moves the focus
        self.assertNotIn("disabled = true", jsrun.function("retryLog"))   # a disabled button drops the focus
        self.assertRegex(css, r"\.sr-only \{[^}]*position: absolute;[^}]*clip-path: inset\(50%\)")
        self.assertIn("refreshViewAfterScan();", jsrun.source()[jsrun.source().index('kind === "scan_done"'):])


if __name__ == "__main__":
    unittest.main()
