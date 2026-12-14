"""The 紀錄 page as a timeline: which check a line belongs to is recorded (Store.check_run) and
guessed by time for lines from before that (older databases open with nothing lost), 「需要你處理」
lists what only the user can do and remembers 「知道了」 (nekoradar/attention.py), and the page's
pure pieces (app.js logTimeline / runSummary / timelineView / attentionBox) arrange it."""
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers  # noqa: F401  (puts the repo on sys.path)
import jsrun

from nekoradar import attention, store as store_mod
from nekoradar.config import load
from nekoradar.models import Deal
from nekoradar.store import GUESS_GAP, Store

from test_activity_filter import EXPECTED, OLD_LINES, OLD_SCHEMA
from test_engine import CONFIG, FakeAccount

NOW = 1797000000

# what 0.1.1 (the release, v0.1.1) made: no table added since
V0_1_1_SCHEMA = """
CREATE TABLE deals (key TEXT PRIMARY KEY, store TEXT, source TEXT, data TEXT,
    first_seen INTEGER, last_seen INTEGER, active INTEGER DEFAULT 1);
CREATE TABLE prices (key TEXT, ts INTEGER, price_final REAL, price_original REAL, discount_pct INTEGER, currency TEXT);
CREATE INDEX prices_key ON prices(key, ts);
CREATE TABLE notified (rule TEXT, key TEXT, ts INTEGER, price_final REAL, ends_at INTEGER, upcoming INTEGER,
    PRIMARY KEY (rule, key));
CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT, ts INTEGER);
CREATE TABLE deal_sources (key TEXT, source TEXT, PRIMARY KEY (key, source));
CREATE TABLE events (ts INTEGER, level TEXT, kind TEXT, message TEXT, data TEXT);
CREATE INDEX events_ts ON events(ts);
"""
# what PR #6's builds made: the filters' table, no table of checks yet
TAGS_SCHEMA = OLD_SCHEMA + "CREATE TABLE event_tags (id INTEGER PRIMARY KEY, ts INTEGER, tag TEXT);"


def at(store, ts):
    """Lines written inside are stamped ts."""
    return mock.patch.object(store_mod.time, "time", lambda: ts)


def groups(store, **kw):
    return [e["group"] for e in reversed(store.events(500, **kw))]


class CheckRuns(unittest.TestCase):
    def store(self):
        s = Store(":memory:")
        self.addCleanup(s.close)
        return s

    def test_lines_of_one_check_share_a_group(self):
        s = self.store()
        with s.check_run():
            s.log_event("info", "source", "檢查「Steam 特價」：找到 1000 款")
            s.log_event("info", "notify", "「免費」通知了 1 款", [{"key": "epic:1", "title": "Hades"}])
        s.log_event("info", "steam", "已登入 Steam：someone")
        with s.check_run():
            s.log_event("info", "source", "檢查「Steam 特價」：找到 1000 款")
        a, b, login, c = groups(s)
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("r"))
        self.assertIsNone(login)                    # not part of any check: a line of its own
        self.assertTrue(c.startswith("r"))
        self.assertNotEqual(a, c)                   # two checks in the same second are still two

    def test_a_check_inside_a_check_is_the_same_check(self):
        s = self.store()
        with s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
            with s.check_run():
                s.log_event("info", "source", "檢查「B」：找到 2 款")
            s.log_event("info", "source", "檢查「C」：找到 3 款")
        self.assertEqual(len(set(groups(s))), 1)

    def test_the_check_ends_when_it_fails(self):
        s = self.store()
        with self.assertRaises(RuntimeError):
            with s.check_run():
                s.log_event("info", "source", "檢查「A」：找到 1 款")
                raise RuntimeError("boom")
        s.log_event("info", "steam", "已登出 Steam")
        self.assertIsNone(groups(s)[1])

    def test_another_thread_is_not_in_the_check(self):
        # signing in from the window while a check runs in the background is not part of that check
        s = self.store()
        with s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
            t = threading.Thread(target=lambda: s.log_event("info", "steam", "已登入 Steam：someone"))
            t.start()
            t.join()
        scan, login = groups(s)
        self.assertTrue(scan.startswith("r"))
        self.assertIsNone(login)

    def test_filters_and_search_keep_the_group(self):
        s = self.store()
        with s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
            s.log_event("info", "notify", "「免費」通知了 1 款", [{"key": "epic:1", "title": "Hades"}])
        [all_scan, all_notify] = groups(s)
        self.assertEqual(all_scan, all_notify)
        for kw in ({"show": "notify"}, {"q": "hades"}):
            got = [(e["kind"], e["group"], e["hit"]) for e in reversed(s.events(500, **kw, checks=True))]
            # the line found, and the rest of its check (only for the card's summary)
            self.assertEqual(got, [("source", all_scan, False), ("notify", all_notify, True)], kw)

    def test_the_oldest_check_is_not_cut_in_half(self):
        s = self.store()
        for n, ts in ((5, 1000), (5, 2000)):
            with at(s, ts), s.check_run():
                for i in range(n):
                    s.log_event("info", "source", f"檢查「S{i}」：找到 1 款")
        evs = s.events(7)                                                # 5 of the newest check, 2 of the older one ...
        self.assertEqual([e["ts"] for e in evs], [2000] * 5 + [1000] * 5)   # ... which comes whole
        self.assertEqual(len({e["group"] for e in evs}), 2)
        with mock.patch.object(Store, "FINISH_SOON", 1), mock.patch.object(Store, "FINISH_CHECK", 10):
            self.assertEqual(len(s.events(7)), 10)                       # a few lines were not enough: read on
        with mock.patch.object(Store, "FINISH_SOON", 1), mock.patch.object(Store, "FINISH_CHECK", 2):
            self.assertEqual([e["ts"] for e in s.events(7)], [2000] * 5)  # it goes on past what is read: left out, not shown in part
        self.assertEqual(len(s.events(7, show="scan")), 7)               # a filter reads lines, not checks

    def test_a_line_on_its_own_at_the_end_of_what_was_read_does_not_end_the_check(self):
        # the older check: A, a sign-in (another thread, on its own), B, C ... read up to the sign-in
        s = self.store()
        with at(s, 1000), s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
            t = threading.Thread(target=lambda: s.log_event("info", "steam", "已登入 Steam：someone"))
            t.start()
            t.join()
            s.log_event("info", "source", "檢查「B」：找到 1 款")
            s.log_event("info", "source", "檢查「C」：找到 1 款")
        with at(s, 2000), s.check_run():
            s.log_event("info", "source", "檢查「D」：找到 1 款")
        # limit 2: D, C | read 2 more: B, sign-in. A is past what was read.
        with mock.patch.object(Store, "FINISH_SOON", 2), mock.patch.object(Store, "FINISH_CHECK", 2):
            self.assertEqual([e["message"][3] for e in s.events(2)], ["D"])                 # left out, not cut
        with mock.patch.object(Store, "FINISH_SOON", 2), mock.patch.object(Store, "FINISH_CHECK", 4):
            self.assertEqual([e["message"][3] for e in s.events(2)], ["D", "C", "B", " ", "A"])  # read on: whole
        # the pure pieces: a line on its own at the end (or just before the limit) keeps the check open
        evs = [{"group": "r2"}, {"group": "r1"}, {"group": None}, {"group": "r1"}, {"group": None}]
        self.assertTrue(store_mod._check_goes_on(evs, 2, 5))
        self.assertEqual(store_mod._finish_last_check(evs, 2, 5), [{"group": "r2"}])
        evs = [{"group": "r2"}, {"group": "r1"}, {"group": None}, {"group": "r1"}, {"group": "r0"}]
        self.assertFalse(store_mod._check_goes_on(evs, 3, 5))                          # cut at the lone line: r1 still finished
        self.assertEqual(store_mod._finish_last_check(evs, 3, 5), evs[:4])

    def test_a_line_on_its_own_inside_the_oldest_check_stays(self):
        s = self.store()
        with at(s, 1000), s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
            t = threading.Thread(target=lambda: s.log_event("info", "steam", "已登入 Steam：someone"))   # not in the check
            t.start()
            t.join()
            s.log_event("info", "source", "檢查「B」：找到 1 款")
        with at(s, 1000), s.check_run():
            s.log_event("info", "source", "檢查「C」：找到 1 款")
        got = [e["message"] for e in s.events(2)]                       # C, B ... and the rest of B's check
        self.assertEqual(got, ["檢查「C」：找到 1 款", "檢查「B」：找到 1 款", "已登入 Steam：someone", "檢查「A」：找到 1 款"])

    def test_the_check_count_with_recorded_and_old_lines(self):
        s = self.store()
        with at(s, 1000):                                                # old (no run): two checks by time
            for t in (0, 60, 100):
                s.db.execute("INSERT INTO events VALUES (?,?,?,?,?)", (1000 + t, "info", "source", f"檢查「O{t}」：找到 1 款", None))
            s.db.execute("INSERT INTO events VALUES (?,?,?,?,?)", (1500, "info", "source", "檢查「P」：找到 1 款", None))
            s.db.commit()
        for ts in (2000, 3000):                                          # recorded: two checks of two lines
            with at(s, ts), s.check_run():
                s.log_event("info", "source", "檢查「A」：找到 1 款")
                s.log_event("info", "source", "檢查「B」：找到 1 款")
        with at(s, 3000):
            s.log_event("info", "steam", "已登入 Steam")                 # not a check
        self.assertEqual(s.event_counts()["scan"], 4)
        self.assertEqual(s.event_counts("檢查")["scan"], 4)               # the search counts the same way
        self.assertEqual(s.event_counts("「A」")["scan"], 2)
        self.assertEqual(s.event_counts("O60")["scan"], 1)
        self.assertEqual(s.event_counts()["all"], 9)

    def test_old_lines_are_dropped_with_their_checks(self):
        s = self.store()
        with at(s, 1000), s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
        with at(s, 1000 + 61 * 86400), s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM event_runs").fetchone()[0], 1)

    def test_a_scan_is_one_check(self):
        from helpers import FakeHttp
        from nekoradar.engine import App
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (Path(tmp) / "config.toml").write_text(CONFIG, encoding="utf-8")
        app = App(load(Path(tmp) / "config.toml"), http=FakeHttp(), store=Store(":memory:"))
        self.addCleanup(app.store.close)
        app.scan()
        first = app.store.events(500)
        self.assertGreaterEqual(len(first), 3)                             # two sources and a notification
        self.assertEqual({e["kind"] for e in first}, {"source", "notify"})
        self.assertEqual(len({e["group"] for e in first}), 1)
        self.assertTrue(first[0]["group"].startswith("r"))
        for e in first:                                                    # the number found is saved on its own
            if e["kind"] == "source":
                self.assertEqual(e["message"], f"檢查「{e['data']['source']}」：找到 {e['data']['found']} 款")
        app.scan()
        self.assertEqual(len({e["group"] for e in app.store.events(500)}), 2)   # the next scan is its own card

    def test_a_claim_during_a_scan_is_in_its_check(self):
        app = steam_app(self)
        with app.store.check_run():
            app.store.log_event("info", "source", "檢查「Steam 限時免費」：找到 1 款", {"found": 1})
            app.log_claim(steam_deal(), "claimed")
        evs = app.store.events()
        self.assertIn("claim", {e["kind"] for e in evs})
        self.assertEqual(len({e["group"] for e in evs}), 1)


class OldDatabases(unittest.TestCase):
    """Databases from before checks were recorded: every line is kept and grouped by time."""

    def make(self, lines, schema=OLD_SCHEMA):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = Path(tmp) / "nekoradar.db"
        db = sqlite3.connect(path)
        db.executescript(schema)
        db.executemany("INSERT INTO events VALUES (?,?,?,?,?)", lines)
        if "event_tags" in schema:
            db.executemany("INSERT INTO event_tags VALUES (?,?,?)",
                           [(i + 1, l[0], store_mod.event_tag(l[1], l[2], l[3], store_mod._json(l[4]))) for i, l in enumerate(lines)])
        db.commit()
        db.close()
        return path

    def open(self, path):
        s = Store(path)
        self.addCleanup(s.close)
        return s

    def test_nothing_is_lost_and_nothing_is_rewritten(self):
        for schema in (OLD_SCHEMA, TAGS_SCHEMA):
            path = self.make(OLD_LINES, schema)
            s = self.open(path)
            evs = s.events(500)
            self.assertEqual(len(evs), len(OLD_LINES))
            self.assertEqual([e["tag"] for e in reversed(evs)], EXPECTED)          # PR #6's filters still sort them
            self.assertEqual([tuple(r) for r in s.db.execute("SELECT * FROM events ORDER BY rowid")],
                             [tuple(l) for l in OLD_LINES])                        # the lines themselves: untouched
            self.assertEqual(s.db.execute("SELECT COUNT(*) FROM event_runs").fetchone()[0], 0)   # no guess is stored
            # the tables older versions write to keep their shape
            self.assertEqual([r[1] for r in s.db.execute("PRAGMA table_info(events)")], ["ts", "level", "kind", "message", "data"])
            self.assertEqual([r[1] for r in s.db.execute("PRAGMA table_info(event_tags)")], ["id", "ts", "tag"])
            s.close()
            again = self.open(path)                                                # opening twice changes nothing
            self.assertEqual(len(again.events(500)), len(OLD_LINES))
            again.close()

    def test_old_lines_are_grouped_by_time(self):
        lines = [
            (1000, "info", "source", "檢查「Epic 免費遊戲」：找到 2 款", None),          # one check ...
            (1001, "info", "source", "檢查「Steam 特價」：找到 1000 款", None),
            (1060, "info", "steam", "已登入 Steam：someone", None),                    # (signed in meanwhile)
            (1100, "info", "notify", "「免費」通知了 1 款", json.dumps([{"key": "epic:1", "title": "Hades"}])),
            (1000 + 1100 + GUESS_GAP + 1, "info", "source", "檢查「Steam 特價」：找到 998 款", None),   # ... the next one
            (9000, "error", "claim", "手動領取《B》（Steam）：失敗。Steam 拒絕",
             json.dumps([{"key": "steam:4", "title": "B", "url": "u", "result": "failed"}])),      # by hand: on its own
            (9001, "info", "epic", "已同意 Epic 自動領取的說明", None),
            (9500, "error", "epic", "Epic 結帳頁可能改版：讀不出總價，改成手動領取", None),             # an automatic claim ...
            (9500, "warn", "claim", "自動領取《C》（Epic）：改成手動領取。Epic 結帳頁可能改版了（讀不出總價）",
             json.dumps([{"key": "epic:9", "title": "C", "url": "u", "result": "manual"}])),
        ]
        s = self.open(self.make(lines))
        got = groups(s)
        self.assertEqual(got[0], got[1])
        self.assertEqual(got[1], got[3])
        self.assertEqual(got[0], "t1100")                 # named after its newest line
        self.assertIsNone(got[2])
        self.assertEqual(got[4], f"t{1000 + 1100 + GUESS_GAP + 1}")
        self.assertEqual(got[5:7], [None, None])
        self.assertEqual(got[7], got[8])
        self.assertEqual(got[8], "t9500")

    def test_an_old_check_longer_than_around_reads_the_same_under_a_filter(self):
        # an old check (no run) whose lines are 100 s apart for 2,000 s, longer than AROUND on
        # either side of the one line 「失敗或錯誤」 finds (in the middle)
        lines = [(10000 + t, "info", "source", f"檢查「S{t}」：找到 1 款", None) for t in range(0, 2001, 100)]
        lines[10] = (11000, "error", "source", "檢查「X」失敗：連不上", None)
        s = self.open(self.make(lines))
        self.assertLess(Store.AROUND, 1000)
        whole = s.events(500)
        found = s.events(500, "error", "", checks=True)
        self.assertEqual({e["group"] for e in whole}, {"t12000"})
        self.assertEqual([(e["ts"], e["group"]) for e in found], [(e["ts"], e["group"]) for e in whole])   # all of it, same name
        self.assertEqual([e["ts"] for e in found if e["hit"]], [11000])
        # and two old checks far apart stay two (the widening stops at the gap)
        s2 = self.open(self.make(lines + [(20000, "error", "source", "檢查「Y」失敗", None)]))
        self.assertEqual(sorted({e["group"] for e in s2.events(500, "error", "", checks=True)}), ["t12000", "t20000"])
        self.assertEqual(store_mod._spans([100, 50, 5000], 60), [(-10, 160), (4940, 5060)])

    def test_lines_exactly_the_gap_apart_are_one_check(self):
        s = self.open(self.make([(1000, "info", "source", "檢查「A」：找到 1 款", None),
                                 (1000 + GUESS_GAP, "info", "source", "檢查「B」：找到 1 款", None),
                                 (1000 + 2 * GUESS_GAP + 1, "info", "source", "檢查「C」：找到 1 款", None)]))
        a, b, c = groups(s)
        self.assertEqual(a, b)
        self.assertNotEqual(b, c)

    def test_new_checks_are_recorded_next_to_old_lines(self):
        s = self.open(self.make(OLD_LINES, TAGS_SCHEMA))
        with at(s, 5000), s.check_run():
            s.log_event("info", "source", "檢查「Steam 特價」：找到 1000 款")
        newest = s.events(1)[0]
        self.assertTrue(newest["group"].startswith("r"))
        self.assertEqual(len(s.events(500)), len(OLD_LINES) + 1)

    def test_an_older_version_writing_later(self):
        # a downgrade, or two versions sharing a folder: its lines have no check and are grouped by time
        path = self.make([])
        s = self.open(path)
        with at(s, 100), s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
        s.db.execute("INSERT INTO events VALUES (?,?,?,?,?)", (500, "info", "source", "檢查「A」：找到 2 款", None))
        s.db.commit()
        new, old = s.events()
        self.assertEqual(new["group"], "t500")
        self.assertTrue(old["group"].startswith("r"))

    def test_a_check_never_sticks_to_another_line(self):
        s = self.open(self.make([]))
        with at(s, 100), s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款")
        # an older version removed that line and wrote another one, which got the same rowid
        s.db.execute("DELETE FROM events")
        s.db.execute("INSERT INTO events(rowid, ts, level, kind, message, data) VALUES (1, 300, 'info', 'steam', '已登入 Steam', NULL)")
        s.db.commit()
        [line] = s.events()
        self.assertIsNone(line["run"])
        self.assertIsNone(line["group"])
        # and this version writing a line on its own over a stale entry clears it
        s.db.execute("DELETE FROM events")
        s.db.commit()
        with at(s, 100):
            s.log_event("info", "steam", "已登出 Steam")
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM event_runs").fetchone()[0], 0)

    def test_a_read_only_old_database_still_opens(self):
        path = self.make(OLD_LINES[:3], TAGS_SCHEMA)
        Store(path).close()                               # everything but the table of checks is there ...
        db = sqlite3.connect(path)
        db.execute("DROP TABLE event_runs")
        db.commit()
        db.close()
        os.chmod(path, stat.S_IREAD)                      # ... and now it can't be added
        self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
        with self.assertLogs("nekoradar.store", "WARNING"):
            s = self.open(path)
        evs = s.events()
        self.assertEqual(len(evs), 3)
        self.assertEqual({e["group"] for e in evs}, {"t102"})
        self.assertIsNone(s.db.execute("SELECT 1 FROM sqlite_master WHERE name='event_runs'").fetchone())

    def test_lines_each_close_to_the_last_are_one_check(self):
        # 0, 100, 200, 300 s: no two more than GUESS_GAP apart, so one check, though it spans 300 s
        s = self.open(self.make([(1000 + t, "info", "source", f"檢查「S{t}」：找到 1 款", None) for t in (0, 100, 200, 300)]))
        self.assertEqual(groups(s), ["t1300"] * 4)
        self.assertEqual(s.event_counts()["scan"], 1)                    # and the dropdown counts it once

    def test_a_read_only_0_1_1_database_opens(self):
        # 0.1.1 (the release before these tables): only events; the file can't be written to
        path = self.make(OLD_LINES, V0_1_1_SCHEMA)
        os.chmod(path, stat.S_IREAD)
        self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
        with self.assertLogs("nekoradar.store", "WARNING"):
            s = self.open(path)
        self.assertEqual([e["tag"] for e in reversed(s.events(500))], EXPECTED)    # sorted when read
        self.assertEqual(s.event_counts()["all"], len(OLD_LINES))
        self.assertEqual(s.side, {"event_tags", "event_runs"})                     # in memory for now
        self.assertEqual(s.db.execute("SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name").fetchall(),
                         s.db.execute("SELECT name FROM main.sqlite_master WHERE type='table' AND name IN "
                                      "('deals', 'prices', 'notified', 'kv', 'deal_sources', 'events') ORDER BY name").fetchall())
        self.assertEqual(attention.pending(s, None, NOW), [])
        from nekoradar.epic_owned import EpicOwned                                  # 「我已經有了」 can be read too
        self.assertEqual((EpicOwned(s).manual(), EpicOwned(s).rev()), ([], 0))

    def test_the_table_of_checks_while_another_program_holds_the_lock(self):
        # as DamagedAndBusy in test_activity_filter: a short wait, a warning, and the lines grouped by time
        path = self.make(OLD_LINES[:3], V0_1_1_SCHEMA + TAGS_SCHEMA.replace(OLD_SCHEMA, ""))
        other = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        began = time.monotonic()
        with self.assertLogs("nekoradar.store", "WARNING") as logs:
            s = self.open(path)
        self.assertLess(time.monotonic() - began, 2)
        self.assertIn("event_runs", "\n".join(logs.output))
        self.assertEqual(s.db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
        self.assertEqual({e["group"] for e in s.events()}, {"t102"})
        self.assertIsNone(s.db.execute("SELECT 1 FROM main.sqlite_master WHERE name='event_runs'").fetchone())
        other.execute("ROLLBACK")
        s.close()
        s = self.open(path)                                              # free again: made this time
        self.assertIsNotNone(s.db.execute("SELECT 1 FROM main.sqlite_master WHERE name='event_runs'").fetchone())

    def test_not_even_a_table_in_memory(self):
        # neither the file nor this connection can make the tables: the lines are still read and written
        real = sqlite3.connect

        class NoTables:
            def __init__(self, *a, **kw):
                object.__setattr__(self, "_c", real(*a, **kw))
            def execute(self, sql, *a):
                if sql.lstrip().upper().startswith("CREATE") and ("event_tags" in sql or "event_runs" in sql):
                    raise sqlite3.OperationalError("attempt to write a readonly database")
                return self._c.execute(sql, *a)
            def __getattr__(self, k):
                return getattr(self._c, k)
            def __setattr__(self, k, v):
                setattr(self._c, k, v)
            def __enter__(self):
                return self._c.__enter__()
            def __exit__(self, *a):
                return self._c.__exit__(*a)

        path = self.make(OLD_LINES[:3])
        with mock.patch.object(store_mod.sqlite3, "connect", NoTables), self.assertLogs("nekoradar.store", "WARNING") as logs:
            s = self.open(path)
        self.assertEqual(s.side, set())
        self.assertEqual(len(logs.output), 4, logs.output)               # each table: the file, then memory
        self.assertEqual([e["tag"] for e in reversed(s.events())], EXPECTED[:3])
        with at(s, 5000), s.check_run():
            s.log_event("info", "source", "檢查「A」：找到 1 款", {"found": 1, "source": "A"})
        self.assertEqual(s.events(1)[0]["tag"], "scan")
        self.assertEqual(s.event_counts()["all"], 4)

    def test_the_wait_is_the_stores_own_after_opening(self):
        path = self.make(OLD_LINES[:3])                                  # opening writes (tags, tables)
        s = Store(path, timeout=2.5)
        self.addCleanup(s.close)
        self.assertEqual(s.db.execute("PRAGMA busy_timeout").fetchone()[0], 2500)

    def test_opening_an_up_to_date_database_writes_nothing(self):
        path = self.make(OLD_LINES[:3], TAGS_SCHEMA)
        Store(path).close()
        os.chmod(path, stat.S_IREAD)
        self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
        with self.assertNoLogs("nekoradar.store", "WARNING"):
            self.assertEqual(len(self.open(path).events()), 3)


# ---------------------------------------------------------------- 需要你處理
def steam_deal(**kw):
    d = Deal(store="steam", id="3", title="Skull DLC", url="https://store.steampowered.com/app/3/", price_final=0,
             price_original=1790, discount_pct=100, free_to_keep=True, ends_at=NOW + 4 * 86400,
             extra={"steam_appid": 3, "steam_packageid": 103})
    for k, v in kw.items():
        setattr(d, k, v)
    return d


def steam_app(test, auto=True):
    from helpers import FakeHttp
    from nekoradar.engine import App
    tmp = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    text = CONFIG.replace('quiet_hours = ""', "auto_claim_steam = true") if auto else CONFIG
    (Path(tmp) / "config.toml").write_text(text, encoding="utf-8")
    app = App(load(Path(tmp) / "config.toml"), http=FakeHttp(), store=Store(Path(tmp) / "nekoradar.db"))
    test.addCleanup(app.store.close)
    app.steam = FakeAccount()
    return app


def claim_line(store, deal, result, text, ts, url=None, level="warn", reason=None):
    item = {"key": deal.key, "title": deal.title, "url": url or deal.url, "store": deal.store, "result": result, "how": "自動"}
    if reason is not None:
        item["reason"] = reason
    with at(store, ts):
        store.log_event(level, "claim", text, [item], tag=store_mod.CLAIM_RESULT_TAGS[result])


SKIPPED = "自動領取《Skull DLC》（Steam）：略過。需要先擁有主程式《Skull》"
# what Epic auto-claim wrote until it was removed (PR #9); such lines stay for 60 days
EPIC_MANUAL = "自動領取《Skull and Bones》（Epic）：改成手動領取。Epic 結帳頁可能改版了（找不到下訂單按鈕）"


def epic_deal(**kw):
    d = Deal(store="epic", id="skull", title="Skull and Bones", url="https://store.epicgames.com/p/skull",
             price_final=0, price_original=1790, discount_pct=100, free_to_keep=True, ends_at=NOW + 4 * 86400)
    for k, v in kw.items():
        setattr(d, k, v)
    return d


class FakeSteam:
    def __init__(self, lost=None, logged_in=False):
        self._lost, self.logged_in, self.dismissed = lost, logged_in, 0

    def lost(self):
        return self._lost

    def dismiss_lost(self):
        self._lost, self.dismissed = None, self.dismissed + 1


class Attention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.path = Path(tmp) / "nekoradar.db"
        self.s = self.open()

    def open(self):
        s = Store(self.path)
        self.addCleanup(s.close)
        return s

    def manual(self, deal=None, ts=NOW - 600, text=SKIPPED, **kw):
        deal = deal or steam_deal()
        self.s.save_deals("Steam 限時免費", [deal], NOW - 900)
        claim_line(self.s, deal, "skipped", text, ts, **kw)
        return deal

    def out_of_tries(self, deal=None, tries=3, ts=NOW - 60, reason="Steam 拒絕了這次領取", url=None):
        deal = deal or steam_deal()
        self.s.save_deals("Steam 限時免費", [deal], NOW - 900)
        self.s.put(f"claim:{deal.key}", {"done": False, "tries": tries, "ts": NOW - 3000, "ends_at": deal.ends_at})
        claim_line(self.s, deal, "failed", f"自動領取《{deal.title}》（Steam）：失敗。{reason}", ts, level="error",
                   reason=reason, url=url)
        return deal

    def ids(self, s=None, steam=None, now=NOW):
        return [i["id"] for i in attention.pending(s or self.s, steam, now)]

    def test_a_giveaway_to_claim_by_hand(self):
        self.manual()
        [item] = attention.pending(self.s, None, NOW)
        self.assertEqual(item["id"], "claim:steam:3")
        self.assertEqual(item["title"], "《Skull DLC》要你自己領")
        self.assertEqual(item["detail"], "需要先擁有主程式《Skull》")       # the reason, not the whole line again
        self.assertEqual(item["ends_at"], NOW + 4 * 86400)
        self.assertEqual((item["action"], item["url"]), ("open_url", "https://store.steampowered.com/app/3/"))
        self.assertEqual(item["action_label"], "打開商店頁面")

    def test_the_saved_reason_is_used_not_the_text(self):
        self.manual(text="隨便寫的一行字", reason="需要先擁有主程式《Skull》")
        self.assertEqual(attention.pending(self.s, None, NOW)[0]["detail"], "需要先擁有主程式《Skull》")

    def test_an_old_epic_line_still_works(self):
        # written by a build from before Epic auto-claim was removed, while the giveaway is still on
        d = epic_deal()
        self.s.save_deals("Epic 免費遊戲", [d], NOW - 900)
        claim_line(self.s, d, "manual", EPIC_MANUAL, NOW - 600, url="https://store.epicgames.com/purchase?offers=1-x-y")
        [item] = attention.pending(self.s, None, NOW)
        self.assertEqual(item["detail"], "Epic 結帳頁可能改版了（找不到下訂單按鈕）")
        self.assertEqual(item["action_label"], "打開領取頁面")                     # the checkout page, not the store page

    def test_nothing_to_do(self):
        self.assertEqual(attention.pending(self.s, None, NOW), [])
        self.assertEqual(attention.pending(self.s, FakeSteam(logged_in=True), NOW), [])

    def test_gone_once_claimed(self):
        d = self.manual()
        claim_line(self.s, d, "claimed", "手動領取《Skull DLC》（Steam）：成功，已加入 Steam 收藏庫", NOW - 60, level="info")
        self.assertEqual(self.ids(), [])

    def test_gone_once_the_giveaway_is_over(self):
        self.manual()
        self.assertEqual(self.ids(now=NOW + 5 * 86400), [])                # past its end
        self.s.save_deals("Steam 限時免費", [], NOW)                        # or no longer listed
        self.assertEqual(self.ids(), [])

    def test_a_game_that_was_never_a_deal_here_is_not_listed(self):
        claim_line(self.s, steam_deal(id="ghost"), "skipped", SKIPPED, NOW - 60)
        self.assertEqual(self.ids(), [])

    def test_only_the_newest_line_of_a_game_counts(self):
        d = self.manual(ts=NOW - 5000)
        claim_line(self.s, d, "skipped", "自動領取《Skull DLC》（Steam）：略過。主程式要付費", NOW - 100)
        [item] = attention.pending(self.s, None, NOW)
        self.assertEqual(item["detail"], "主程式要付費")
        self.assertEqual(item["ts"], NOW - 100)

    # ---- tried as often as it will: 「沒有自動領到」
    def test_out_of_tries(self):
        self.out_of_tries()
        [item] = attention.pending(self.s, None, NOW)
        self.assertEqual(item["id"], "claim:steam:3")
        self.assertEqual(item["title"], "《Skull DLC》沒有自動領到")
        self.assertEqual(item["detail"], "Steam 拒絕了這次領取")
        self.assertEqual((item["action"], item["url"], item["action_label"]),
                         ("open_url", "https://store.steampowered.com/app/3/", "打開商店頁面"))

    def test_out_of_tries_opens_the_deals_store_page(self):
        # the line kept another address (e.g. written before the deal's page moved): the button goes to the deal's
        self.out_of_tries(url="https://store.steampowered.com/sub/103/")
        [item] = attention.pending(self.s, None, NOW)
        self.assertEqual((item["action"], item["url"]), ("open_url", "https://store.steampowered.com/app/3/"))

    def test_a_failed_try_with_tries_left_is_not_listed(self):
        self.out_of_tries(tries=2)
        self.assertEqual(self.ids(), [])

    def test_out_of_tries_and_then_claimed_or_over(self):
        d = self.out_of_tries()
        self.assertEqual(self.ids(now=NOW + 5 * 86400), [])                # the giveaway is over
        claim_line(self.s, d, "claimed", "手動領取《Skull DLC》（Steam）：成功，已加入 Steam 收藏庫", NOW - 10, level="info")
        self.assertEqual(self.ids(), [])

    def test_tries_for_an_earlier_giveaway_of_the_game_do_not_count(self):
        d = self.out_of_tries()
        self.s.put(f"claim:{d.key}", {"done": False, "tries": 3, "ts": 1, "ends_at": NOW - 86400})
        self.assertEqual(self.ids(), [])

    def test_damaged_record_of_tries(self):
        d = self.out_of_tries()
        for bad in ("x", {"tries": "3"}, {"tries": None}, {"done": True, "tries": 3}, []):
            self.s.put(f"claim:{d.key}", bad)
            self.assertEqual(self.ids(), [], bad)

    def test_through_the_real_auto_claim(self):
        # what engine.auto_claim writes is what the box reads: three failed tries, then it is listed
        from nekoradar.engine import ScanReport
        from nekoradar.steam_account import SteamError
        app = steam_app(self)
        d = steam_deal()
        app.store.save_deals("Steam 限時免費", [d], NOW - 900)
        app.claimable = lambda: [d]

        def refuse(packageid, appid=None):
            raise SteamError("Steam 拒絕了這次領取")
        app.steam.claim = refuse
        for i in range(3):
            self.assertEqual(attention.pending(app.store, None, NOW + i), [])
            with at(app.store, NOW + i):
                app.auto_claim(ScanReport(), held=False, now=NOW + i)
        [item] = attention.pending(app.store, None, NOW + 5)
        self.assertEqual((item["title"], item["detail"]), ("《Skull DLC》沒有自動領到", "Steam 拒絕了這次領取"))
        self.assertEqual(item["url"], d.url)
        self.assertTrue(attention.dismiss(app.store, None, item["id"], NOW + 6))
        self.assertEqual(attention.pending(app.store, None, NOW + 7), [])

    def test_a_skipped_claim_through_the_real_engine_saves_its_reason(self):
        app = steam_app(self)
        app.log_claim(steam_deal(), "skipped", "需要先擁有主程式《Skull》")
        app.log_claim(steam_deal(), "failed", "Steam 沒有說明原因")
        app.log_claim(steam_deal(), "claimed", "不會存")
        self.assertEqual([e["data"][0].get("reason") for e in reversed(app.store.events())],
                         ["需要先擁有主程式《Skull》", "Steam 沒有說明原因", None])

    # ---- 知道了
    def test_known_is_remembered_after_a_restart(self):
        self.manual()
        self.assertTrue(attention.dismiss(self.s, None, "claim:steam:3", NOW))
        self.assertEqual(self.ids(), [])
        self.s.close()
        again = self.open()                                                # the program was closed and opened
        self.assertEqual(self.ids(again), [])
        self.assertEqual(len(again.events()), 1)                           # the line itself stays in the timeline

    def test_a_newer_line_shows_again(self):
        d = self.manual()
        attention.dismiss(self.s, None, "claim:steam:3", NOW)
        claim_line(self.s, d, "skipped", SKIPPED, NOW + 86400)              # tomorrow's try needs the user again
        self.assertEqual(self.ids(now=NOW + 86400 + 5), ["claim:steam:3"])

    def test_known_about_one_keeps_the_other(self):
        self.manual()
        other = steam_deal(id="4", title="Other", ends_at=NOW + 86400)
        self.s.save_deals("Steam 限時免費", [steam_deal(), other], NOW - 900)
        claim_line(self.s, other, "skipped", "自動領取《Other》（Steam）：略過。需要先擁有主程式", NOW - 30)
        self.assertEqual(self.ids(), ["claim:steam:4", "claim:steam:3"])   # the one that ends first comes first
        attention.dismiss(self.s, None, "claim:steam:4", NOW)
        self.assertEqual(self.ids(), ["claim:steam:3"])

    def test_the_order(self):
        # the sign-in first, then by when the giveaway ends (soonest first), one without an end last,
        # and of two that end together the newer line first
        steam = FakeSteam({"account_name": "", "reason": "憑證過期", "ts": NOW - 50})
        a = steam_deal(id="10", title="A", ends_at=NOW + 3 * 86400)
        b = steam_deal(id="11", title="B", ends_at=NOW + 86400)
        c = steam_deal(id="12", title="C", ends_at=None)
        d = steam_deal(id="13", title="D", ends_at=NOW + 86400)
        self.s.save_deals("Steam 限時免費", [a, b, c, d], NOW - 900)
        for deal, ts in ((a, NOW - 40), (b, NOW - 30), (c, NOW - 20), (d, NOW - 10)):
            claim_line(self.s, deal, "skipped", SKIPPED, ts)
        self.assertEqual(self.ids(steam=steam), ["steam:lost", "claim:steam:13", "claim:steam:11", "claim:steam:10", "claim:steam:12"])

    def test_what_cannot_be_dismissed(self):
        self.assertFalse(attention.dismiss(self.s, None, "", NOW))
        self.assertFalse(attention.dismiss(self.s, None, "nonsense", NOW))
        self.assertFalse(attention.dismiss(self.s, None, attention.STEAM_LOST, NOW))   # no Steam account to ask
        self.assertIsNone(self.s.get(attention.DISMISSED_KEY))

    def test_old_known_marks_are_forgotten(self):
        self.s.put(attention.DISMISSED_KEY, {"claim:steam:old": NOW - 61 * 86400, "claim:steam:new": NOW - 86400,
                                             "claim:steam:bad": "x"})
        attention.dismiss(self.s, None, "claim:steam:3", NOW)
        self.assertEqual(self.s.get(attention.DISMISSED_KEY), {"claim:steam:new": NOW - 86400, "claim:steam:3": NOW})

    def test_saved_marks_that_are_not_a_dict(self):
        self.manual()
        for bad in (["claim:steam:3"], "claim:steam:3", 5, None, True):
            with self.subTest(bad=bad):
                self.s.put(attention.DISMISSED_KEY, bad)
                self.assertEqual(self.ids(), ["claim:steam:3"])            # as if nothing was ever dismissed
                self.assertTrue(attention.dismiss(self.s, None, "claim:steam:3", NOW))
                self.assertEqual(self.s.get(attention.DISMISSED_KEY), {"claim:steam:3": NOW})
                self.assertEqual(self.ids(), [])

    def test_damaged_saved_state_and_lines(self):
        self.manual()
        self.s.put(attention.DISMISSED_KEY, {"claim:steam:3": "yesterday"})   # not a time: as if never pressed
        with at(self.s, NOW - 10):
            self.s.log_event("warn", "claim", "壞掉", {"not": "a list"}, tag="manual")
            self.s.log_event("warn", "claim", "壞掉", [{"key": 5}], tag="manual")
        self.s.db.execute("INSERT INTO events VALUES (?,?,?,?,?)", (NOW - 5, "warn", "claim", "壞掉", "{not json"))
        self.s.db.commit()
        self.assertEqual(self.ids(), ["claim:steam:3"])

    def test_steam_sign_in_lost(self):
        steam = FakeSteam({"account_name": "someone", "reason": "憑證過期", "ts": NOW - 50})
        self.manual()
        first, second = attention.pending(self.s, steam, NOW)
        self.assertEqual(first["id"], attention.STEAM_LOST)                # the sign-in first
        self.assertEqual(first["title"], "Steam 登入已失效：someone")
        self.assertEqual(first["detail"], "憑證過期。重新登入前不會自動領取")
        self.assertEqual((first["action"], first["action_label"]), ("steam_login", "重新登入"))
        self.assertEqual(second["id"], "claim:steam:3")
        self.assertTrue(attention.dismiss(self.s, steam, attention.STEAM_LOST, NOW))
        self.assertEqual(steam.dismissed, 1)                               # the same state the Settings page clears
        self.assertEqual(self.ids(steam=steam), ["claim:steam:3"])

    def test_a_working_sign_in_is_not_listed(self):
        self.assertEqual(self.ids(steam=FakeSteam({"reason": "x", "ts": 1}, logged_in=True)), [])

    def test_the_real_steam_account_state(self):
        from nekoradar.steam_account import LOST_KEY, SteamAccount
        steam = SteamAccount(self.s)
        self.s.put(LOST_KEY, {"account_name": "", "steamid": "", "reason": "在 Steam 登出了所有裝置", "ts": NOW - 5})
        [item] = attention.pending(self.s, steam, NOW)
        self.assertEqual(item["title"], "Steam 登入已失效")
        attention.dismiss(self.s, steam, attention.STEAM_LOST, NOW)
        self.assertEqual(attention.pending(self.s, steam, NOW), [])
        self.assertIsNone(steam.lost())

    def test_works_without_the_side_tables(self):
        # a database where neither event_tags nor event_runs could be made, not even in memory
        self.manual()
        self.s.side = set()
        self.s.tagged = store_mod.tagged_sql(set())
        self.assertEqual(self.ids(), ["claim:steam:3"])


class AttentionApi(unittest.TestCase):
    """What the window calls (gui/api.py)."""

    def api(self):
        from nekoradar.gui.api import Api
        s = Store(":memory:")
        self.addCleanup(s.close)
        d = steam_deal(ends_at=None)
        s.save_deals("Steam 限時免費", [d])
        s.log_event("warn", "claim", SKIPPED, [{"key": d.key, "title": d.title, "url": d.url, "store": "steam", "result": "skipped"}],
                    tag="manual")
        self.steam = FakeSteam({"account_name": "", "reason": "憑證過期", "ts": 5})
        return Api(SimpleNamespace(require_app=lambda: SimpleNamespace(store=s), steam=lambda: self.steam))

    def test_list_and_dismiss(self):
        api = self.api()
        self.assertEqual([i["id"] for i in api.attention()["items"]], ["steam:lost", "claim:steam:3"])
        self.assertEqual(api.attention_dismiss("claim:steam:3"), {"ok": True})
        self.assertEqual(api.attention_dismiss("steam:lost"), {"ok": True})
        self.assertEqual(api.attention(), {"items": []})
        self.assertEqual(api.attention_dismiss(None), {"ok": False})      # nothing like that: not an error toast

    def test_before_the_settings_are_read(self):
        from nekoradar.gui.api import Api
        def no_app():
            raise ValueError("設定尚未載入")
        self.assertEqual(Api(SimpleNamespace(require_app=no_app, steam=lambda: None)).attention(), {"error": "設定尚未載入"})


# ---------------------------------------------------------------- app.js
FAKE_DOM = """
class Node { constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.className = ""; this.hidden = false; this.style = {}; }
  append(...k) { this.kids.push(...k); } replaceChildren(...k) { this.kids = k; }
  setAttribute(k, v) { this.attrs[k] = String(v); } getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(k, f) { this.on[k] = f; }
  get firstChild() { return this.kids[0] || null; } get children() { return this.kids.filter((k) => !(k instanceof Text)); }
  click() { return this.on.click && this.on.click({ currentTarget: this, target: this }); }
  all(test, out = []) { for (const k of this.children) { if (test(k)) out.push(k); k.all(test, out); } return out; }
  querySelector(sel) { return this.all((k) => k.tag === sel)[0] || null; }
  set textContent(t) { this.kids = [new Text(String(t))]; }
  get tagName() { return this.tag.toUpperCase(); }
  get classList() { const el = this; return { toggle(c, on) { const set = new Set(el.className.split(" ").filter(Boolean));
    (on ?? !set.has(c)) ? set.add(c) : set.delete(c); el.className = [...set].join(" "); } }; }
  focus() { focused = this; } }
class Text extends Node { constructor(t) { super("#text"); this.text = t; } }
let focused = null;
const document = { createElement: (t) => new Node(t), createTextNode: (t) => new Text(t) };
const icon = (name) => { const s = new Node("svg"); s.attrs.icon = name; return s; };
const text = (n) => n instanceof Text ? n.text : n.kids.map(text).join("");
const cls = (root, c) => root.all((k) => k.className.split(" ").includes(c));
const opened = [], toasts = [];
const call = async (name, ...a) => { opened.push([name, ...a]); return true; };
const toast = (m) => toasts.push(m);
"""
PIECES = ["h", "fmtTime", "fmtDay", "offText", "isClaimLine", "eventItems", "logFound", "logSource", "isOwnedLine", "logDot", "runSummary",
          "logTimeline", "runParts", "statusDot", "logLine", "gameRows", "runBody", "runCard", "lineRow", "timelineView",
          "attentionDetail", "attentionBox"]
CONSTS = ["pad", "nf", "DOT_SAYS"]


def page(script):
    src = jsrun.source()
    return jsrun.run("\n".join([FAKE_DOM, *[jsrun.const(c, src) for c in CONSTS], *[jsrun.function(n, src) for n in PIECES],
                                "const noon = new Date(2026, 11, 13, 12, 0, 0) / 1000;", script]))


def source(name, n):
    return {"ts": 0, "level": "info", "kind": "source", "tag": "scan", "message": f"檢查「{name}」：找到 {n} 款", "data": None}


def notify(rule, titles):
    return {"ts": 0, "level": "info", "kind": "notify", "tag": "notify", "message": f"「{rule}」通知了 {len(titles)} 款",
            "data": [{"key": f"steam:{i}", "title": t, "url": f"https://store.steampowered.com/app/{i}/", "discount_pct": 90 - i}
                     for i, t in enumerate(titles)]}


def claimed(title="Free"):
    return {"ts": 0, "level": "info", "kind": "claim", "tag": "claimed", "message": f"自動領取《{title}》（Steam）：成功，已加入 Steam 收藏庫",
            "data": [{"key": "steam:9", "title": title, "url": "https://store.steampowered.com/app/9/", "result": "claimed"}]}


def manual(title="Skull"):
    return {"ts": 0, "level": "warn", "kind": "claim", "tag": "manual",
            "message": f"自動領取《{title}》（Steam）：略過。需要先擁有主程式",
            "data": [{"key": "steam:1", "title": title, "url": "https://store.steampowered.com/app/1/", "result": "skipped",
                      "reason": "需要先擁有主程式"}]}


def owned(title="Had"):
    return {"ts": 0, "level": "info", "kind": "claim", "tag": "claimed", "message": f"自動領取《{title}》（Steam）：已經擁有，不用領取",
            "data": [{"key": "steam:8", "title": title, "url": "https://store.steampowered.com/app/8/", "result": "owned"}]}


LOGIN = {"ts": 0, "level": "info", "kind": "steam", "tag": "login", "message": "已登入 Steam：someone", "data": None, "group": None}
FIVE = [source("Epic 免費遊戲", 2), source("Steam 限時免費", 1), source("Steam 特價", 1000), source("Steam 願望清單", 312),
        source("Steam 指定遊戲", 9)]


def run_of(group, ts, lines):
    """The lines of one check as the database returns them: newest first, all with its group."""
    return [{**l, "group": group, "ts": ts} for l in reversed(lines)]


def summary(lines):
    got = page(f"const s = runSummary({json.dumps(lines, ensure_ascii=False)}); done([s.parts.map((p) => p[0]).join('・'), s.parts.filter((p) => p[1]).map((p) => p[0]), s.dot]);")
    return got


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class Summary(unittest.TestCase):
    """One check, one line."""

    def test_notified(self):
        text, strong, dot = summary(FIVE + [notify("好評大作大折扣", [f"G{i}" for i in range(10)])])
        self.assertEqual(text, "通知 10 款・找到 1,324 款")
        self.assertEqual(strong, ["通知 10 款"])         # what happened stands out, the count of deals does not
        self.assertEqual(dot, "good")

    def test_nothing_new(self):
        self.assertEqual(summary([source("Steam 特價", 1298)]), ["找到 1,298 款，沒有新的", [], ""])

    def test_claims_and_a_manual_one(self):
        text, strong, dot = summary(FIVE + [claimed(), manual(), notify("免費", ["A", "B"]), notify("大折扣", ["C"] * 13)])
        self.assertEqual(text, "通知 15 款・領取 1 款・1 款要手動・找到 1,324 款")
        self.assertEqual(strong, ["通知 15 款", "領取 1 款"])
        self.assertEqual(dot, "warn")

    def test_failures(self):
        failed = {"ts": 0, "level": "error", "kind": "source", "tag": "scan", "message": "檢查「Epic 免費遊戲」失敗：連不上", "data": {"detail": "x"}}
        bad_notify = {"ts": 0, "level": "error", "kind": "notify", "tag": "notify", "message": "用「discord」通知失敗：403", "data": None}
        self.assertEqual(summary([failed, source("Steam 特價", 1000), bad_notify]), ["2 項失敗・找到 1,000 款", [], "bad"])
        unsure = {"ts": 0, "level": "warn", "kind": "notify", "tag": "notify", "message": "「discord」沒有回應，可能已經送出", "data": {"detail": "x"}}
        self.assertEqual(summary([unsure]), ["1 項要注意", [], "warn"])

    def test_the_old_claim_line_counts_its_games(self):
        old = {"ts": 0, "level": "info", "kind": "claim", "tag": "claimed", "message": "已自動領取 2 款",
               "data": [{"key": "steam:1", "title": "A", "url": "u"}, {"key": "steam:2", "title": "B", "url": "u"}]}
        self.assertEqual(summary([old])[0], "領取 2 款")

    def test_a_check_with_nothing_countable_shows_its_line(self):
        odd = {"ts": 0, "level": "info", "kind": "source", "tag": "scan", "message": "壞掉的資料", "data": None}
        self.assertEqual(summary([odd]), ["壞掉的資料", [], ""])


    def test_already_owned_is_not_a_claim(self):
        # 「已經擁有，不用領取」: nothing was done, so no 「領取」 and no green dot
        self.assertEqual(summary(FIVE + [owned()]), ["1 款已擁有・找到 1,324 款", [], ""])
        self.assertEqual(summary([claimed(), owned()]), ["領取 1 款・1 款已擁有", ["領取 1 款"], "good"])

    def test_the_dot_of_an_owned_line(self):
        got = page(f"done([logDot({json.dumps(owned(), ensure_ascii=False)}), logDot({json.dumps(claimed(), ensure_ascii=False)}),"
                   f" logDot({{...{json.dumps(claimed(), ensure_ascii=False)}, data: [...{json.dumps(claimed()['data'], ensure_ascii=False)},"
                   f" ...{json.dumps(owned()['data'], ensure_ascii=False)}]}})]);")
        self.assertEqual(got, ["", "good", "good"])        # already had it: no dot; one claimed among them: still done

    def test_the_count_is_what_the_line_saved(self):
        # new lines keep the number in data; the text is only read for lines from before that
        saved = {**source("Steam 特價", 0), "message": "隨便一行字", "data": {"found": 1234, "source": "Steam 特價"}}
        self.assertEqual(summary([saved]), ["找到 1,234 款，沒有新的", [], ""])
        got = page(f"done(logSource({json.dumps(saved, ensure_ascii=False)}));")
        self.assertEqual(got, "Steam 特價 1,234 款")


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class Timeline(unittest.TestCase):
    def test_days_checks_and_single_lines(self):
        evs = (run_of("r2", "noon - 60", FIVE + [notify("好評", ["A", "B"])]) + [{**LOGIN, "ts": "noon - 3600"}]
               + run_of("t9", "noon - 86400", [source("Steam 特價", 998)]))
        script = json.dumps(evs, ensure_ascii=False).replace('"noon - 60"', "noon - 60").replace('"noon - 3600"', "noon - 3600").replace('"noon - 86400"', "noon - 86400")
        got = page(f"""const days = logTimeline({script}, noon);
            done(days.map((d) => [d.label, d.entries.map((x) => x.id ? [x.id, x.evs.length, x.sum.parts.map((p) => p[0]).join("・")] : [null, x.ev.message])]));""")
        self.assertEqual(got, [["今天", [["r2", 6, "通知 2 款・找到 1,324 款"], [None, "已登入 Steam：someone"]]],
                               ["12/12", [["t9", 1, "找到 998 款，沒有新的"]]]])

    def test_a_check_reads_the_same_under_every_filter(self):
        # with 「失敗或錯誤」 only the failed line is what was asked for (hit), but the card is summed up
        # from the whole check, so its colour and words are the ones 「全部」 shows
        failed = {"level": "error", "kind": "source", "tag": "scan", "message": "檢查「Epic 免費遊戲」失敗：連不上", "data": None}
        whole = run_of("r5", 0, [failed, source("Steam 特價", 1000), notify("好評", ["A"])])
        narrowed = [{**e, "hit": e["level"] == "error"} for e in whole]
        got = page(f"""const one = (evs) => {{ const r = logTimeline(evs, noon)[0].entries[0];
                return [r.sum.parts.map((p) => p[0]).join("・"), r.sum.dot, r.shown.map((e) => e.message)]; }};
            done([one({json.dumps(whole, ensure_ascii=False)}), one({json.dumps(narrowed, ensure_ascii=False)})]);""")
        everything, errors = got
        self.assertEqual(everything[:2], ["通知 1 款・1 項失敗・找到 1,000 款", "bad"])
        self.assertEqual(errors[:2], everything[:2])
        self.assertEqual(errors[2], ["檢查「Epic 免費遊戲」失敗：連不上"])     # inside the card: only what was looked for

    def test_a_filtered_card_says_the_whole_check_and_shows_what_was_found(self):
        failed = {"level": "error", "kind": "source", "tag": "scan", "message": "檢查「Epic 免費遊戲」失敗：連不上", "data": None}
        evs = [{**e, "hit": e["level"] == "error"} for e in run_of("r5", 0, [failed, source("Steam 特價", 1000), notify("好評", ["A"])])]
        script = json.dumps(evs, ensure_ascii=False).replace('"ts": 0', '"ts": noon')
        got = page(f"""const root = h("div", {{}}, timelineView({script}, noon, new Set(), true));
            const head = cls(root, "run-head")[0], body = cls(root, "run-body")[0];
            done([text(head), cls(body, "msg").map(text), cls(root, "tl-row")[0].children[0].className]);""")
        self.assertEqual(got[0], "12:00通知 1 款・1 項失敗・找到 1,000 款")        # r.evs: the whole check
        self.assertEqual(got[1], ["檢查「Epic 免費遊戲」失敗：連不上"])            # r.shown: what the filter found
        self.assertEqual(got[2], "st bad")

    def test_a_failure_the_filter_is_not_about_is_shown_faint(self):
        # searching 「好評」 finds the notification; the failure in the same check makes the dot red,
        # so it is in the card too, drawn faint; the source line (not about the search) is not
        failed = {"level": "error", "kind": "source", "tag": "scan", "message": "檢查「Epic 免費遊戲」失敗：連不上", "data": None}
        evs = [{**e, "hit": e["tag"] == "notify"} for e in run_of("r5", 0, [failed, source("Steam 特價", 1000), notify("好評", ["A"])])]
        script = json.dumps(evs, ensure_ascii=False).replace('"ts": 0', '"ts": noon')
        got = page(f"""const root = h("div", {{}}, timelineView({script}, noon, new Set(), true));
            const body = cls(root, "run-body")[0];
            done([cls(body, "rl").map((x) => [x.className, text(x)]), cls(body, "grp").map(text), cls(body, "srcs").length,
                  cls(root, "tl-row")[0].children[0].className]);""")
        self.assertEqual(got[0], [["rl aside", "檢查「Epic 免費遊戲」失敗：連不上"]])
        self.assertEqual(got[1], ["「好評」通知了 1 款"])
        self.assertEqual(got[2], 0)
        self.assertEqual(got[3], "st bad")

    def test_lines_of_a_check_need_not_be_next_to_each_other(self):
        # a sign-in written by another thread in the middle of a check: the check is still one card
        evs = [{**source("B", 2), "group": "r1", "ts": 0}, {**LOGIN, "ts": 0}, {**source("A", 1), "group": "r1", "ts": 0}]
        script = json.dumps(evs).replace('"ts": 0', '"ts": noon')
        got = page(f"done(logTimeline({script}, noon)[0].entries.map((x) => x.id ? x.evs.length : 'line'));")
        self.assertEqual(got, [2, "line"])

    def test_a_check_past_midnight_sits_where_its_newest_line_is(self):
        evs = [{**source("B", 2), "group": "r1", "ts": 1}, {**source("A", 1), "group": "r1", "ts": 0}]
        script = json.dumps(evs).replace('"ts": 1', '"ts": noon - 43100').replace('"ts": 0', '"ts": noon - 43300')
        got = page(f"done(logTimeline({script}, noon).map((d) => [d.label, d.entries.length]));")
        self.assertEqual(got, [["今天", 1]])

    def test_another_year_says_the_year(self):
        got = page("done(logTimeline([{ts: new Date(2020, 0, 5, 9, 0) / 1000, group: null, message: 'x'}], noon)[0].label);")
        self.assertEqual(got, "2020/1/5")

    def test_parts_of_a_card(self):
        lines = run_of("r1", 0, FIVE[:2] + [claimed(), manual(), notify("免費", ["A"])])
        got = page(f"""const p = runParts({json.dumps(lines, ensure_ascii=False)});
            done([p.lines.map((e) => e.tag), p.notices.map((e) => e.message), p.sources.map(logSource)]);""")
        self.assertEqual(got, [["claimed", "manual"], ["「免費」通知了 1 款"], ["Epic 免費遊戲 2 款", "Steam 限時免費 1 款"]])


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class TimelinePage(unittest.TestCase):
    """What is drawn, with a small fake document."""

    EVS = (run_of("r2", 0, FIVE + [claimed("Free A"), manual("Skull"), notify("好評", ["Dying Light", "INSIDE"])])
           + [LOGIN] + run_of("r1", 0, [source("Steam 特價", 998)]))

    def draw(self, script, narrowed="false", open_ids="[]"):
        evs = json.dumps(self.EVS, ensure_ascii=False).replace('"ts": 0', '"ts": noon')
        return page(f"""const open = new Set({open_ids});
            const root = h("div", {{}}, timelineView({evs}, noon, open, {narrowed}));
            const heads = cls(root, "run-head"), bodies = cls(root, "run-body");
            {script}""")

    def test_checks_are_collapsed_to_one_line(self):
        got = self.draw("""done({ day: cls(root, "day").map(text), heads: heads.map((x) => [x.tag, x.attrs["aria-expanded"], text(x)]),
            hidden: bodies.map((b) => [b.hidden, b.kids.length]), controls: heads.map((x, i) => x.attrs["aria-controls"] === bodies[i].attrs.id),
            lines: cls(root, "one").map(text), dots: cls(root, "tl-row").map((r) => r.children[0].className) });""")
        self.assertEqual(got["day"], ["今天"])
        self.assertEqual(got["heads"], [["button", "false", "12:00通知 2 款・領取 1 款・1 款要手動・找到 1,324 款"],
                                        ["button", "false", "12:00找到 998 款，沒有新的"]])
        self.assertEqual(got["hidden"], [[True, 0], [True, 0]])            # the games are not even built until opened
        self.assertEqual(got["controls"], [True, True])
        self.assertEqual(got["lines"], ["12:00已登入 Steam：someone"])       # a sign-in is one line, no card
        self.assertEqual(got["dots"], ["st warn", "st ", "st "])            # a dot says the state, no coloured text

    def test_opening_a_check_shows_its_games(self):
        got = self.draw("""heads[0].click();
            const b = bodies[0];
            const first = { expanded: heads[0].attrs["aria-expanded"], hidden: b.hidden, open: [...open],
              lines: cls(b, "rl").map((l) => [l.children[0].className, l.children[0].attrs["aria-label"] || "", text(cls(l, "msg")[0])]),
              links: cls(b, "linkish").map((x) => [text(x), x.attrs["aria-label"]]),
              grp: cls(b, "grp").map(text), games: cls(b, "games")[0].children.map(text),
              names: cls(b, "game").map((g) => [g.tag, g.className]), srcs: cls(b, "srcs").map(text) };
            cls(b, "game")[0].click();
            heads[0].click();
            done({ ...first, opened, after: [heads[0].attrs["aria-expanded"], b.hidden, [...open]] });""")
        self.assertEqual((got["expanded"], got["hidden"], got["open"]), ("true", False, ["r2"]))
        self.assertEqual(got["lines"], [
            ["st good", "完成", "自動領取《Free A》（Steam）：成功，已加入 Steam 收藏庫"],
            ["st warn", "需要注意", "自動領取《Skull》（Steam）：略過。需要先擁有主程式"]])
        self.assertEqual(got["links"], [["打開商店頁面", "打開《Free A》的商店頁面"], ["打開商店頁面", "打開《Skull》的商店頁面"]])
        self.assertEqual(got["grp"], ["「好評」通知了 2 款"])
        self.assertEqual(got["games"], ["Dying Light-90%", "INSIDE-89%"])
        self.assertEqual(got["names"], [["button", "game"], ["button", "game"]])   # names are plain text, not accent links
        self.assertEqual(got["srcs"], ["Epic 免費遊戲 2 款・Steam 限時免費 1 款・Steam 特價 1,000 款・Steam 願望清單 312 款・Steam 指定遊戲 9 款"])
        self.assertEqual(got["opened"], [["open_url", "https://store.steampowered.com/app/0/"]])
        self.assertEqual(got["after"], ["false", True, []])

    def test_opened_checks_stay_open_when_the_page_reloads(self):
        got = self.draw("done(heads.map((x) => x.attrs['aria-expanded']));", open_ids='["r1"]')
        self.assertEqual(got, ["false", "true"])

    def test_a_filter_or_search_opens_every_check(self):
        # what was looked for is inside the cards
        got = self.draw("done([heads.map((x) => x.attrs['aria-expanded']), bodies.map((b) => b.hidden), [...open]]);", narrowed="true")
        self.assertEqual(got, [["true", "true"], [False, False], []])


ITEMS = [{"id": "steam:lost", "title": "Steam 登入已失效", "detail": "憑證過期。重新登入前不會自動領取", "ends_at": None,
          "action": "steam_login", "action_label": "重新登入", "url": ""},
         {"id": "claim:epic:1", "title": "《Skull》要你自己領", "detail": "Epic 結帳頁可能改版了", "ends_at": "ENDS",
          "action": "open_url", "action_label": "打開領取頁面", "url": "https://store.epicgames.com/purchase"}]


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class AttentionBox(unittest.TestCase):
    def box(self, script, items=ITEMS, fail=""):
        data = json.dumps(items, ensure_ascii=False).replace('"ENDS"', "new Date(2026, 11, 17, 23, 0) / 1000")
        return page(f"""let items = {data}; const asked = [], logins = []; let refreshed = 0;
            const steamLogin = () => logins.push(1), refreshSteam = async () => {{ refreshed++; }};
            const search = new Node("input"); const $ = (sel) => sel === ".search input" ? search : null;
            const ask = async (name, id) => {{ asked.push([name, id].filter(Boolean));
              if (name === {json.dumps(fail)}) throw new Error("x");
              if (name === "attention_dismiss") items = items.filter((i) => i.id !== id);
              return {{ items, ok: true }}; }};
            const box = attentionBox(ask);
            const rows = () => cls(box, "attn-item").map((r) => [text(cls(r, "t")[0].children[0]), text(cls(r, "t")[0].children[1]),
              r.all((k) => k.tag === "button").map((b) => [text(b), b.attrs["aria-label"]])]);
            const buttons = (i) => cls(box, "attn-item")[i].all((k) => k.tag === "button");
            (async () => {{ {script} }})();""")

    def test_hidden_until_there_is_something_to_do(self):
        got = self.box("const before = box.hidden; await box.load(); done([before, box.hidden, box.attrs['aria-label'], rows()]);", items=[])
        self.assertEqual(got, [True, True, "需要你處理", []])

    def test_each_item_has_its_action_and_known(self):
        got = self.box("await box.load(); done([box.hidden, text(box.children[0]), rows()]);")
        self.assertEqual(got[:2], [False, "需要你處理"])
        self.assertEqual(got[2], [
            ["Steam 登入已失效", "憑證過期。重新登入前不會自動領取",
             [["重新登入", "重新登入：Steam 登入已失效"], ["知道了", "知道了，不再顯示：Steam 登入已失效"]]],
            ["《Skull》要你自己領", "Epic 結帳頁可能改版了・限免到 12/17",
             [["打開領取頁面", "打開領取頁面：《Skull》要你自己領"], ["知道了", "知道了，不再顯示：《Skull》要你自己領"]]]])

    def test_the_actions(self):
        got = self.box("await box.load(); buttons(0)[0].click(); buttons(1)[0].click(); done([logins.length, opened]);")
        self.assertEqual(got, [1, [["open_url", "https://store.epicgames.com/purchase"]]])

    def test_known_is_saved_and_the_item_goes(self):
        got = self.box("""await box.load(); await buttons(1)[1].click();
            const said = text(cls(box, "sr-only")[0]);
            done({ asked, rows: rows().map((r) => r[0]), said, role: cls(box, "sr-only")[0].attrs.role,
                   focus: focused === buttons(0)[0], refreshed });""")
        self.assertEqual(got["asked"], [["attention"], ["attention_dismiss", "claim:epic:1"], ["attention"]])
        self.assertEqual(got["rows"], ["Steam 登入已失效"])
        self.assertEqual((got["said"], got["role"]), ("已收起，還有 1 件要處理", "status"))   # read out
        self.assertTrue(got["focus"])                                    # the keyboard focus is not lost
        self.assertEqual(got["refreshed"], 0)

    def test_the_last_one_hides_the_box_and_the_focus_goes_to_the_search(self):
        got = self.box("""await box.load(); await buttons(0)[1].click();
            done([box.hidden, focused === search, text(cls(box, "sr-only")[0]), refreshed]);""", items=ITEMS[:1])
        self.assertEqual(got, [True, True, "已收起，沒有要處理的事了", 1])   # Steam's own state was cleared: the app reads it again

    def test_known_that_could_not_be_saved_stays(self):
        got = self.box("await box.load(); await buttons(1)[1].click(); done([rows().length, toasts]);", fail="attention_dismiss")
        self.assertEqual(got, [2, ["這次沒有記下來，請再按一次「知道了」。"]])

    def test_a_list_that_cannot_be_read_stays_away(self):
        got = self.box("await box.load(); done([box.hidden, toasts]);", fail="attention")
        self.assertEqual(got, [True, []])


def activity_page(script, log_filter="claimed"):
    """VIEWS.activity with its real helpers; window.pywebview is a fake that records what was asked."""
    import re
    src = jsrun.source()
    log_filters = re.search(r"^const LOG_FILTERS = \[.*?\]\];$", src, re.M | re.S).group(0)
    hints = re.search(r"^const LOG_HINTS = \{.*?^\};$", src, re.M | re.S).group(0)
    names = ["logFilter", "logWords", "logEmpty", "logOptionLabel", "logPaint", "fetchLog", "loadLog", "retryLog",
             "logRefocus", "pickLog", "refreshViewAfterScan"]
    return page("\n".join([log_filters, hints, jsrun.const("LOG_LIMIT", src), jsrun.const("logName", src),
                           *[jsrun.function(n, src) for n in names], f"""
        const VIEWS = {{}}; let reloadLog = null; const now = () => noon; const debounce = (f) => f;
        const saved = []; const saveUi = async (p) => {{ saved.push(p); }};
        const steamLogin = () => {{}}, refreshSteam = async () => {{}}, rerender = () => {{}};
        const $ = () => null;
        document.activeElement = null; document.body = new Node("body");
        Object.defineProperty(Node.prototype, "options", {{ get() {{ return this.children; }} }});   // a <select>'s choices
        const asked = [];
        const answers = {{ events: () => [{{ ts: noon, level: "info", kind: "source", tag: "scan", message: "檢查「A」：找到 1 款",
                                             data: {{ found: 1, source: "A" }}, group: "r1", hit: true }}],
                          event_counts: () => ({{ counts: {{ all: 1, scan: 1 }} }}),
                          attention: () => ({{ items: [] }}) }};
        const logAsk = async (name, ...a) => {{ asked.push(name); return answers[name](...a); }};
        let S = {{ ui: {{ log_filter: {json.dumps(log_filter)} }}, view: "activity" }};
        const settle = () => new Promise((r) => setTimeout(r, 0));
        """, jsrun.block("VIEWS.activity = () => {", src), script]))


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class ActivityPage(unittest.TestCase):
    """The page itself, put together from the pieces above."""

    def test_the_dropdown_shows_the_filter_in_use(self):
        got = activity_page("""const root = VIEWS.activity(); await settle();
            const filter = root.all((k) => k.tag === "select")[0];
            const first = filter.value;
            filter.on.change({ target: { value: "error" } }); await settle();
            done([first, filter.value, S.log.show, saved]);""")
        self.assertEqual(got, ["claimed", "error", "error", [{"log_filter": "error"}]])

    def test_a_saved_filter_that_no_longer_exists_shows_all(self):
        got = activity_page("""const root = VIEWS.activity(); await settle();
            done(root.all((k) => k.tag === "select")[0].value);""", log_filter="epic")
        self.assertEqual(got, "all")

    def test_a_finished_scan_reads_what_needs_you_again(self):
        got = activity_page("""VIEWS.activity(); await settle();
            const before = asked.filter((n) => n === "attention").length;
            refreshViewAfterScan(); await settle();
            done([before, asked.filter((n) => n === "attention").length, asked.filter((n) => n === "events").length]);""")
        self.assertEqual(got, [1, 2, 2])

    def test_a_card_is_filled_once(self):
        got = page(f"""const evs = {json.dumps(run_of("r1", 0, FIVE + [notify("好評", ["A", "B"])]), ensure_ascii=False)};
            let built = 0; const real = runBody; runBody = (e) => {{ built++; return real(e); }};
            const root = h("div", {{}}, timelineView(evs, noon, new Set(), false));
            const head = cls(root, "run-head")[0], body = cls(root, "run-body")[0];
            head.click(); const kids = body.kids.slice(); head.click(); head.click();
            done([built, body.kids.length === kids.length && body.kids.every((k, i) => k === kids[i]), body.hidden]);""")
        self.assertEqual(got, [1, True, False])   # opened, closed and opened again: built the first time only


@unittest.skipUnless(jsrun.NODE, "Node.js is not installed")
class PageWiring(unittest.TestCase):
    def test_the_page_uses_these_pieces(self):
        src = jsrun.source()
        view = src[src.index("VIEWS.activity = () => {"):src.index("// ------------------------------------------------------------------ settings")]
        for piece in ("const attn = attentionBox(logAsk);", "open: new Set()", 'const narrowed = f.show !== "all" || !!f.q.trim();',
                      "timelineView(p.evs, now(), f.open, narrowed)", "attn,"):
            self.assertIn(piece, view)
        self.assertNotIn("intro(", view)                 # the two-line explanation at the top is gone
        css = (jsrun.APP_JS.parent / "style.css").read_text(encoding="utf-8")
        self.assertNotIn(".ev.error .msg", css)          # no whole line in red or orange any more
        self.assertNotIn(".ev.warn .msg", css)
        for rule in (".st.good {", ".st.warn {", ".st.bad {", '.run-head[aria-expanded="true"] .chev {'):
            self.assertIn(rule, css)
        # after signing in again from 「需要你處理」 the page drops the notice
        self.assertIn('else if (S.view === "activity" && reloadLog) reloadLog();', jsrun.function("steamLogin"))


if __name__ == "__main__":
    unittest.main()
