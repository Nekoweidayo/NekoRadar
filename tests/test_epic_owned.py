"""Epic 「我已經有了」: a list on this PC of the Epic offers the user already has. Marked offers
fill the same "owned" field Steam fills, so the same rules leave them out; the same product in
another offer is only 「可能已擁有」 and is still announced."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, FakeHttp, fixture

from nekoradar import epic_owned, protocol
from nekoradar.config import load
from nekoradar.engine import App
from nekoradar.epic_owned import EpicOwned
from nekoradar.gui.api import Api
from nekoradar.models import Deal
from nekoradar.sources.epic import parse_feed
from nekoradar.store import Store

CONFIG = """
[settings]
default_notify = ["log"]
sources_off = ["Epic 免費遊戲", "Steam 限時免費", "Steam 特價", "Steam 願望清單", "Steam 指定遊戲"]

[sources.epic]
type = "epic_promotions"

[notifiers.log]
type = "file"
path = "out.jsonl"
format = "jsonl"

[[rules]]
name = "free"
conditions = [{ field = "free_to_keep", op = "==", value = true },
              { field = "owned", op = "!=", value = true }]
"""


def offer(ns="ns1", oid="offer1", title="Game", **kw):
    extra = {"epic_namespace": ns, "epic_offer_id": oid, "epic_slug": "game", "mystery": False,
             "epic_items": kw.pop("items", [[ns, f"item-{oid}"]])}
    extra.update(kw.pop("extra", {}))
    return Deal(store="epic", id=f"{ns}:{oid}", title=title, url="https://store.epicgames.com/zh-Hant/p/game",
                price_final=0, price_original=300, discount_pct=100, free_to_keep=True, extra=extra, **kw)


FEED_URL = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
WINDOW = {"startDate": "2026-12-10T16:00:00.000Z", "endDate": "2099-12-17T16:00:00.000Z",
          "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}


def giveaway_feed():
    """The fixture, with its first two real offers turned into running giveaways and the third
    into an announced one that has not started (the fixture itself only has discounts)."""
    feed = fixture("epic_promotions.json")
    real = [e for e in feed["data"]["Catalog"]["searchStore"]["elements"]
            if e.get("promotions") and (e.get("catalogNs") or {}).get("mappings")]
    for i, e in enumerate(real[:3]):
        now, later = ([{"promotionalOffers": [WINDOW]}], []) if i < 2 else ([], [{"promotionalOffers": [WINDOW]}])
        e["promotions"] = {"promotionalOffers": now, "upcomingPromotionalOffers": later}
    return feed


class ListTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.book = EpicOwned(self.store)

    def tearDown(self):
        self.store.close()

    def test_mark_and_unmark(self):
        d = offer()
        self.assertEqual(self.book.lookup(d), epic_owned.Owned())
        self.assertTrue(self.book.mark(d, now=100))
        self.assertFalse(self.book.mark(d))                       # already marked
        self.assertEqual(self.book.lookup(d), epic_owned.Owned("owned", "manual"))
        self.assertEqual(self.book.manual(), [{"key": "ns1:offer1", "title": "Game", "ts": 100}])
        self.assertTrue(self.book.unmark(d))
        self.assertFalse(self.book.unmark(d))
        self.assertEqual(self.book.lookup(d).state, "")

    def test_the_key_is_the_real_namespace_and_offer_not_the_deal_key(self):
        d = offer()
        d.id = "something-else"
        self.book.mark(d)
        rows = self.store.db.execute("SELECT ns, offer FROM epic_owned_manual").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("ns1", "offer1")])
        self.assertEqual(self.book.manual()[0]["key"], "ns1:offer1")

    def test_same_namespace_other_offer_is_only_maybe(self):
        self.book.mark(offer(oid="offer1"))
        other = self.book.lookup(offer(oid="offer2"))
        self.assertEqual((other.state, other.source, other.owned, other.maybe), ("maybe", "manual", False, True))
        self.assertEqual(self.book.lookup(offer(ns="ns2", oid="offer1")).state, "")   # same offer id, other product

    def test_a_placeholder_of_an_unannounced_game_cannot_be_marked(self):
        mystery = offer(ns="placeholder", oid="p1", extra={"mystery": True, "epic_slug": ""})
        with self.assertRaises(ValueError):
            self.book.mark(mystery)
        self.assertFalse(self.book.unmark(mystery))
        # ...and even when its namespace is on the list, it is neither owned nor maybe
        self.book.mark(offer(ns="placeholder", oid="p0"))
        self.assertEqual(self.book.lookup(mystery).state, "")
        self.assertIsNone(epic_owned.ids(mystery))

    def test_only_epic_offers_with_plain_ids(self):
        for bad in (Deal(store="steam", id="1", title="S", extra={"epic_namespace": "a", "epic_offer_id": "b"}),
                    offer(ns="a/b"), offer(oid="x y"), offer(ns=""), offer(oid=None), offer(ns="n" * 65)):
            self.assertIsNone(epic_owned.ids(bad))
            with self.assertRaises(ValueError):
                self.book.mark(bad)

    def test_clearing_the_marks_keeps_what_a_library_source_filled_in(self):
        self.book.mark(offer(oid="a"))
        self.book.mark(offer(ns="ns2", oid="b"))
        self.book.set_library([("ns9", "item9")], now=50)
        self.assertEqual(self.book.clear_manual(), 2)
        self.assertEqual(self.book.clear_manual(), 0)
        self.assertEqual(self.book.manual(), [])
        self.assertEqual(self.book.library_info(), {"ts": 50, "count": 1})

    def test_library_section_decides_by_the_offers_catalog_items(self):
        self.assertIsNone(self.book.library_info())
        self.assertEqual(self.book.set_library([("ns1", "base"), ("ns1", "base"), ("bad ns", "x"), ("ns3", "i3")]), 2)
        have = offer(items=[["ns1", "base"]])
        self.assertEqual(self.book.lookup(have), epic_owned.Owned("owned", "library"))
        dlc = offer(oid="dlc", items=[["ns1", "dlc-item"]])            # same product, an item the account lacks
        self.assertEqual(self.book.lookup(dlc).state, "")
        bundle = offer(oid="bundle", items=[["ns1", "base"], ["ns1", "dlc-item"]])
        self.assertEqual(self.book.lookup(bundle), epic_owned.Owned("maybe", "library"))
        old = offer(oid="old", items=[])                                # saved before the items were kept
        self.assertEqual(self.book.lookup(old), epic_owned.Owned("maybe", "library"))
        self.book.clear_library()
        self.assertEqual(self.book.lookup(have).state, "")
        self.assertIsNone(self.book.library_info())

    def test_a_manual_mark_wins_over_the_library(self):
        self.book.set_library([("ns1", "other")])
        d = offer()
        self.book.mark(d)
        self.assertEqual(self.book.lookup(d), epic_owned.Owned("owned", "manual"))

    def test_the_old_kv_list_is_moved_into_the_tables(self):
        self.store.put(epic_owned.OLD_KV_KEY, {
            "v": 1, "manual": {"ns1:offer1": {"title": "Old", "ts": 5}, "bad key": {}, "ns2:o2": "junk"},
            "library": {"ts": 9, "items": {"ns3": ["i3", "bad id!"], "x": 4}}})
        book = EpicOwned(self.store)
        self.assertIsNone(self.store.get(epic_owned.OLD_KV_KEY))
        self.assertEqual(book.manual(), [{"key": "ns1:offer1", "title": "Old", "ts": 5},
                                         {"key": "ns2:o2", "title": "ns2:o2", "ts": 0}])
        self.assertEqual(book.library_info(), {"ts": 9, "count": 1})
        self.assertEqual(book.lookup(offer()).state, "owned")
        self.assertGreater(book.rev(), 0)
        EpicOwned(self.store)                                            # nothing left to move
        self.assertEqual(len(book.manual()), 2)

    def test_damaged_old_kv_list_is_dropped(self):
        for junk in ("text", [1, 2], {"manual": [1], "library": "x"}, {"manual": {}, "library": {"items": 3}}):
            self.store.put(epic_owned.OLD_KV_KEY, junk)
            book = EpicOwned(self.store)
            self.assertIsNone(self.store.get(epic_owned.OLD_KV_KEY))
            self.assertEqual(book.manual(), [])
            self.assertIsNone(book.library_info())
            self.assertTrue(book.mark(offer()))
            book.clear_manual()

    def test_rev_is_a_counter_that_moves_with_every_change(self):
        """A timestamp would not move when one mark comes off and another goes on in the same second."""
        revs = [self.book.rev()]
        for step in (lambda: self.book.mark(offer(oid="a"), now=100), lambda: self.book.unmark(offer(oid="a")),
                     lambda: self.book.mark(offer(oid="b"), now=100), lambda: self.book.set_library([("n", "i")], now=100),
                     lambda: self.book.unmark_ids("ns1", "b"), lambda: self.book.clear_library()):
            step()
            revs.append(self.book.rev())
        self.assertEqual(revs, [0, 1, 2, 3, 4, 5, 6])
        self.book.mark(offer(oid="c"))
        before = self.book.rev()
        self.assertFalse(self.book.mark(offer(oid="c")))                 # no change, no new revision
        self.assertFalse(self.book.unmark_ids("ns1", "nope"))
        self.assertFalse(self.book.unmark_ids("bad id", "x"))
        self.assertEqual(self.book.rev(), before)

    def test_a_change_that_fails_inside_its_transaction_is_rolled_back(self):
        self.book.set_library([("ns1", "a")], now=1)
        self.book.mark(offer(oid="kept"), now=1)
        rev = self.book.rev()

        class Boom(Exception):
            pass
        # _bump runs last, after the DELETE and the INSERTs of the same transaction
        with mock.patch.object(EpicOwned, "_bump", side_effect=Boom):
            with self.assertRaises(Boom):
                self.book.set_library([("ns2", "b"), ("ns3", "c")], now=2)
            with self.assertRaises(Boom):
                self.book.clear_manual()
        self.assertEqual(self.book.library_info(), {"ts": 1, "count": 1})
        self.assertEqual(self.book.lookup(offer(items=[["ns1", "a"]], oid="x")).source, "library")
        self.assertEqual(len(self.book.manual()), 1)
        self.assertEqual(self.book.rev(), rev)
        self.assertFalse(self.store.db.in_transaction)
        self.assertTrue(self.book.mark(offer()))                         # and the next write works

    def test_has_library(self):
        self.assertFalse(self.book.has_library())
        self.book.set_library([], now=1)
        self.assertTrue(self.book.has_library())
        self.book.clear_library()
        self.assertFalse(self.book.has_library())

    def test_book_title_does_not_wrap_a_title_that_has_its_own_brackets(self):
        self.assertEqual(epic_owned.book_title("Fun"), "《Fun》")
        self.assertEqual(epic_owned.book_title("《魔物獵人》豪華版"), "《魔物獵人》豪華版")
        self.assertEqual(epic_owned.book_title(None), "《》")
        epic_owned.set_owned(self.store, offer(title="《魔物獵人》豪華版"))
        self.assertEqual(self.store.events()[0]["message"], "《魔物獵人》豪華版（Epic）：標記為已擁有，之後不再通知")

    def test_a_locked_database_while_moving_the_old_list_is_not_fatal(self):
        self.store.put(epic_owned.OLD_KV_KEY, {"manual": {"ns1:offer1": {"title": "Old", "ts": 5}}})
        with mock.patch.object(EpicOwned, "_write", side_effect=sqlite3.OperationalError("database is locked")):
            book = EpicOwned(self.store)                                 # no exception
        self.assertIsNotNone(self.store.get(epic_owned.OLD_KV_KEY))      # left for the next time
        self.assertEqual(len(EpicOwned(self.store).manual()), 1)         # ...which moves it
        self.assertEqual(book.rev(), 1)

    def test_split_key(self):
        self.assertEqual(epic_owned.split_key("ns:o"), ("ns", "o"))
        for bad in ("ns", "a:b:c", "a b:c", ":c", None, 3):
            self.assertIsNone(epic_owned.split_key(bad))

    def test_set_owned_writes_one_record_line_per_change(self):
        d = offer(title="Fun")
        self.assertTrue(epic_owned.set_owned(self.store, d))
        self.assertFalse(epic_owned.set_owned(self.store, d))
        self.assertTrue(epic_owned.set_owned(self.store, d, False))
        lines = [e["message"] for e in self.store.events()]
        self.assertEqual(lines, ["《Fun》（Epic）：取消已擁有的標記", "《Fun》（Epic）：標記為已擁有，之後不再通知"])
        self.assertEqual(self.store.events()[0]["data"][0]["key"], "epic:ns1:offer1")


CHILD = r"""
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from nekoradar.epic_owned import EpicOwned
from nekoradar.models import Deal
from nekoradar.store import Store
db, who, go = sys.argv[2], sys.argv[3], Path(sys.argv[4])
while not go.exists():
    time.sleep(0.005)
store = Store(db, timeout=30)
book = EpicOwned(store)
for i in range(20):
    if who == "library":
        book.set_library([("lib", f"item{j}") for j in range(i + 1)])
    else:
        book.mark(Deal(store="epic", id=f"{who}:o{i}", title=f"{who} {i}",
                       extra={"epic_namespace": who, "epic_offer_id": f"o{i}"}))
store.close()
"""


class SeveralProcessesTest(unittest.TestCase):
    """The app and the processes notification buttons start write the same list at once."""

    def test_marks_from_four_processes_at_once_all_stay(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, go = Path(tmp) / "nekoradar.db", Path(tmp) / "go"
            Store(db).close()
            EpicOwned(Store(db)).store.close()
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            kids = [subprocess.Popen([sys.executable, "-c", CHILD, str(ROOT), str(db), who, str(go)], env=env)
                    for who in ("p1", "p2", "p3", "p4", "library")]
            go.touch()
            for k in kids:
                self.assertEqual(k.wait(timeout=120), 0)
            store = Store(db)
            try:
                book = EpicOwned(store)
                self.assertEqual(len(book.manual()), 80)
                self.assertEqual(book.library_info()["count"], 20)
                self.assertEqual(book.rev(), 100)                        # every change counted once
            finally:
                store.close()


class RealLockTest(unittest.TestCase):
    """Another connection really holds the write lock, the way the app does during a scan."""

    def test_the_link_process_waits_for_the_lock_instead_of_failing(self):
        import threading
        import time
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "nekoradar.db"
            first = Store(db)
            first.save_deals("epic", [offer()])        # (an empty database makes Store() write once)
            first.close()
            holder = sqlite3.connect(str(db), isolation_level=None, check_same_thread=False)
            holder.execute("BEGIN IMMEDIATE")
            released = threading.Timer(0.8, lambda: holder.execute("COMMIT"))
            released.start()
            try:
                impatient = Store(db, timeout=0.1)
                with self.assertRaises(sqlite3.OperationalError):
                    EpicOwned(impatient).mark(offer(oid="early"))
                impatient.close()
                patient = Store(db, timeout=protocol.LOCK_WAIT)
                start = time.monotonic()
                self.assertTrue(EpicOwned(patient).mark(offer()))
                self.assertGreater(time.monotonic() - start, 0.3)       # it did wait for the lock
                self.assertEqual([m["key"] for m in EpicOwned(patient).manual()], ["ns1:offer1"])
                patient.close()
            finally:
                released.join()
                holder.close()


class TablesMadeLaterTest(unittest.TestCase):
    """A database from before these tables (0.1.1) that is busy or read-only when the app starts:
    the marks are never kept in a table that would be gone when the program closes."""

    V0_1_1 = ("CREATE TABLE deals (key TEXT PRIMARY KEY, store TEXT, source TEXT, data TEXT, first_seen INTEGER, "
              "last_seen INTEGER, active INTEGER DEFAULT 1); CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT, ts INTEGER);"
              "CREATE TABLE prices (key TEXT, ts INTEGER, price_final REAL, price_original REAL, discount_pct INTEGER, currency TEXT);"
              "CREATE INDEX prices_key ON prices(key, ts); CREATE TABLE notified (rule TEXT, key TEXT, ts INTEGER, "
              "price_final REAL, ends_at INTEGER, upcoming INTEGER, PRIMARY KEY (rule, key));"
              "CREATE TABLE deal_sources (key TEXT, source TEXT, PRIMARY KEY (key, source));"
              "CREATE TABLE events (ts INTEGER, level TEXT, kind TEXT, message TEXT, data TEXT);"
              "CREATE INDEX events_ts ON events(ts);")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "nekoradar.db"
        con = sqlite3.connect(self.db)
        con.executescript(self.V0_1_1)
        con.execute("INSERT INTO kv VALUES (?, ?, 0)", (epic_owned.OLD_KV_KEY, json.dumps({"manual": {"ns9:o9": {"title": "Old", "ts": 5}}})))
        con.commit()
        con.close()

    def tables(self, store):
        return sorted(r[0] for r in store.db.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'epic_owned%' UNION ALL "
            "SELECT name FROM sqlite_temp_master WHERE name LIKE 'epic_owned%'"))

    def test_busy_at_the_start_then_marked_and_still_there_after_a_restart(self):
        holder = sqlite3.connect(str(self.db), isolation_level=None)
        holder.execute("BEGIN IMMEDIATE")
        with self.assertLogs("nekoradar", "WARNING"):
            s = Store(self.db, timeout=0.1)
            book = EpicOwned(s)                                    # can't move the old list yet: it stays
        self.assertEqual(self.tables(s), [])                       # no stand-in in memory
        self.assertEqual((book.manual(), book.rev(), book.has_library(), book.lookup(offer()).owned), ([], 0, False, False))
        holder.execute("ROLLBACK")
        holder.close()
        self.assertTrue(book.mark(offer()))                        # the first mark makes the tables, in the file
        self.assertEqual(self.tables(s), ["epic_owned_library", "epic_owned_manual", "epic_owned_meta"])
        s.close()
        s = Store(self.db)
        again = EpicOwned(s)                                       # the old list moves now, next to the mark
        self.assertEqual(sorted(m["key"] for m in again.manual()), ["ns1:offer1", "ns9:o9"])
        self.assertIsNone(s.get(epic_owned.OLD_KV_KEY))
        s.close()

    def test_a_mark_that_fails_after_making_the_tables_leaves_none_and_the_next_one_makes_them(self):
        holder = sqlite3.connect(str(self.db), isolation_level=None)
        holder.execute("BEGIN IMMEDIATE")
        with self.assertLogs("nekoradar", "WARNING"):
            s = Store(self.db, timeout=0.1)
            book = EpicOwned(s)
        self.addCleanup(s.close)
        holder.execute("ROLLBACK")
        holder.close()
        # the tables are made in the step, then the step fails: the rollback takes them away too
        with mock.patch.object(EpicOwned, "_bump", side_effect=sqlite3.OperationalError("disk I/O error")):
            with self.assertRaises(sqlite3.OperationalError):
                book.mark(offer())
        self.assertEqual(self.tables(s), [])
        self.assertEqual(book.manual(), [])                        # read as not there yet, no error
        self.assertTrue(book.mark(offer()))                        # the next mark makes them again
        self.assertEqual([m["key"] for m in book.manual()], ["ns1:offer1"])

    def test_read_only_the_mark_says_it_was_not_saved(self):
        os.chmod(self.db, 0o444)
        self.addCleanup(os.chmod, self.db, 0o666)
        with self.assertLogs("nekoradar", "WARNING"):
            s = Store(self.db)
            book = EpicOwned(s)
        self.addCleanup(s.close)
        with self.assertRaises(ValueError) as e:
            book.mark(offer())
        self.assertIn("沒辦法把 Epic 已擁有的標記存進資料庫", str(e.exception))
        self.assertEqual(self.tables(s), [])
        self.assertIsNotNone(s.get(epic_owned.OLD_KV_KEY))         # the old list is not lost either
        self.assertEqual(book.manual(), [])


class FakeWinreg:
    """Just enough of winreg for protocol.py, kept in a dict: tests never touch the real registry."""
    HKEY_CURRENT_USER, REG_SZ = "HKCU", 1

    def __init__(self, keys=None):
        self.keys = {k: dict(v) for k, v in (keys or {}).items()}
        self.writes = 0

    class Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def Close(self):
            pass

    def OpenKey(self, root, path):
        if path not in self.keys:
            raise FileNotFoundError(path)
        return self.Key(path)

    def CreateKey(self, root, path):
        self.keys.setdefault(path, {})
        return self.Key(path)

    def QueryValueEx(self, key, name):
        if name not in self.keys[key.path]:
            raise FileNotFoundError(name)
        return self.keys[key.path][name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        self.writes += 1
        self.keys[key.path][name] = value


class RegisterTest(unittest.TestCase):
    CMD = protocol.CLASS_KEY + protocol.COMMAND_KEY

    def setUp(self):
        frozen = mock.patch.object(protocol.paths, "FROZEN", True)
        frozen.start()
        self.addCleanup(frozen.stop)
        self.addCleanup(setattr, protocol, "_registered", None)

    def test_the_installed_app_registers_and_is_then_registered(self):
        reg = FakeWinreg()
        self.assertTrue(protocol.register(reg))
        self.assertEqual(reg.keys[self.CMD][""], protocol.command())
        self.assertEqual(reg.keys[protocol.CLASS_KEY][protocol.OWNER_VALUE], protocol.OWNER)
        self.assertEqual(reg.keys[protocol.CLASS_KEY]["URL Protocol"], "")
        self.assertTrue(protocol.registered(reg))
        writes = reg.writes
        self.assertTrue(protocol.register(reg))                           # already right: nothing written
        self.assertEqual(reg.writes, writes)

    def test_running_from_source_registers_nothing(self):
        reg = FakeWinreg()
        with mock.patch.object(protocol.paths, "FROZEN", False):
            self.assertFalse(protocol.register(reg))
            self.assertFalse(protocol.registered(reg))
        self.assertEqual(reg.keys, {})

    def test_another_programs_link_type_is_left_alone(self):
        theirs = {protocol.CLASS_KEY: {"": "URL:Something else", "URL Protocol": ""},
                  self.CMD: {"": '"C:\\Other\\other.exe" "%1"'}}
        reg = FakeWinreg(theirs)
        self.assertFalse(protocol.register(reg))
        self.assertEqual(reg.keys, theirs)
        self.assertEqual(reg.writes, 0)
        self.assertFalse(protocol.registered(reg))

    def test_who_owns_the_key(self):
        C, CMD = protocol.CLASS_KEY, self.CMD
        cases = [({}, None),                                                       # nobody
                 ({C: {protocol.OWNER_VALUE: protocol.OWNER}}, True),             # NekoRadar's mark
                 ({C: {"": "URL:NekoRadar"}}, True),                              # an early test build
                 ({C: {protocol.OWNER_VALUE: "Someone"}}, False),
                 ({C: {protocol.OWNER_VALUE: "nekoradar"}}, False),               # exact, not "close enough"
                 ({C: {"": "URL:NekoRadar2"}}, False),
                 ({C: {"": "URL:Other", "URL Protocol": ""}, CMD: {"": protocol.command()}}, False),
                 ({C: {}}, False)]                                                # there, but no sign of us
        for keys, want in cases:
            self.assertIs(protocol._ours(FakeWinreg(keys)), want, keys)

    def test_a_moved_copy_takes_its_own_link_type_back(self):
        for ours in ({protocol.OWNER_VALUE: protocol.OWNER, "": "URL:NekoRadar"},
                     {"": "URL:NekoRadar", "URL Protocol": ""}):           # a test build before the owner mark
            reg = FakeWinreg({protocol.CLASS_KEY: ours, self.CMD: {"": '"D:\\old\\NekoRadar.exe" "%1"'}})
            self.assertFalse(protocol.registered(reg))                    # something is there, but not this copy
            self.assertTrue(protocol.register(reg))
            self.assertEqual(reg.keys[self.CMD][""], protocol.command())
            self.assertTrue(protocol.registered(reg))

    def test_registered_compares_the_whole_command(self):
        for cmd in ("", "x", protocol.command() + " --extra", None):
            keys = {protocol.CLASS_KEY: {protocol.OWNER_VALUE: protocol.OWNER}}
            if cmd is not None:
                keys[self.CMD] = {"": cmd}
            self.assertFalse(protocol.registered(FakeWinreg(keys)), cmd)

    def test_a_registry_error_means_not_registered(self):
        reg = FakeWinreg()
        reg.SetValueEx = mock.Mock(side_effect=PermissionError("denied"))
        self.assertFalse(protocol.register(reg))
        self.assertFalse(protocol._registered)

    def test_the_app_registers_at_start_and_unregistering_is_left_to_the_uninstaller(self):
        self.assertFalse(hasattr(protocol, "unregister"))
        app_py = (ROOT / "nekoradar" / "gui" / "app.py").read_text(encoding="utf-8")
        self.assertIn("protocol.register()", app_py)
        self.assertIn("reg delete HKCU\\Software\\Classes\\nekoradar", (ROOT / "README.md").read_text(encoding="utf-8"))


class OpenStoreTest(unittest.TestCase):
    """The process a link starts finds the app's database through the settings, like the app."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.cfg = self.dir / "config.toml"
        self.cfg.write_text(CONFIG.replace("[settings]", '[settings]\ndata_dir = "mydata"'), encoding="utf-8")
        env = mock.patch.dict(os.environ, {"NEKORADAR_CONFIG": str(self.cfg)})
        env.start()
        self.addCleanup(env.stop)

    def test_opens_the_database_the_settings_point_to_and_waits_for_a_busy_app(self):
        from nekoradar.config import db_path
        path = db_path(load(self.cfg))
        # the same file however Windows spells the folder (the temp folder may come as RUNNER~1)
        self.assertEqual(path.resolve(), (self.dir / "mydata" / "nekoradar.db").resolve())
        Store(path).close()
        with mock.patch("nekoradar.store.Store") as opened:
            protocol.open_store()
        opened.assert_called_once_with(path, timeout=protocol.LOCK_WAIT)
        self.assertGreaterEqual(protocol.LOCK_WAIT, 30)
        store = protocol.open_store()
        store.close()

    def test_no_database_yet_is_a_failure_not_a_new_empty_one(self):
        with self.assertRaises(FileNotFoundError):
            protocol.open_store()
        self.assertFalse((self.dir / "mydata").exists())

    def test_unreadable_settings_are_a_failure_not_a_database_somewhere_else(self):
        self.cfg.write_text("this is = = not toml", encoding="utf-8")
        with mock.patch("nekoradar.store.Store") as opened:
            with self.assertRaises(Exception):
                protocol.open_store()
        opened.assert_not_called()

    def test_the_app_the_scanner_and_the_link_share_one_way_to_the_database(self):
        for f in ("engine.py", "gui/app.py", "protocol.py"):
            text = (ROOT / "nekoradar" / f).read_text(encoding="utf-8")
            self.assertIn("db_path(", text, f)
            self.assertNotIn('settings["data_dir"]', text, f)


class SourceTest(unittest.TestCase):
    def test_the_feed_keeps_each_offers_catalog_items_and_flags_the_placeholder(self):
        deals = parse_feed(fixture("epic_promotions.json"), "epic", "zh-Hant", True)
        real = [d for d in deals if not d.extra["mystery"]]
        mystery = [d for d in deals if d.extra["mystery"]]
        self.assertTrue(real and mystery)
        for d in real:
            self.assertEqual(epic_owned.ids(d), (d.extra["epic_namespace"], d.extra["epic_offer_id"]))
            self.assertTrue(d.extra["epic_items"])
            self.assertTrue(all(len(p) == 2 and all(p) for p in d.extra["epic_items"]))
        for d in mystery:
            self.assertIsNone(epic_owned.ids(d))
        json.dumps([d.to_dict() for d in deals])   # still plain JSON for the database


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.app = App(load(self.dir / "config.toml"), http=FakeHttp(), store=Store(":memory:"))
        self.app.http.routes[FEED_URL] = giveaway_feed()
        protocol._registered = False

    def tearDown(self):
        protocol._registered = None
        self.app.store.close()
        self.tmp.cleanup()

    def sent(self):
        p = self.dir / "out.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def free(self):
        return [d for d in parse_feed(giveaway_feed(), "epic", "zh-Hant", True) if d.free_to_keep]

    def test_values_fill_the_same_owned_field_steam_fills(self):
        d = offer()
        v = self.app.values(d)
        # nothing marked and no library known: "don't know", like Steam signed out
        self.assertEqual((v["owned"], v["owned_maybe"], v["owned_source"], v["epic_markable"]), (None, False, "", True))
        self.assertEqual((v["epic_namespace"], v["epic_offer_id"]), ("ns1", "offer1"))
        self.assertNotIn("mark_owned_url", v)
        self.app.epic_owned.mark(d)
        v = self.app.values(d)
        self.assertEqual((v["owned"], v["owned_maybe"], v["owned_source"]), (True, False, "manual"))
        v = self.app.values(offer(oid="offer2"))
        self.assertEqual((v["owned"], v["owned_maybe"], v["owned_source"]), (None, True, "manual"))
        self.app.epic_owned.set_library([("other", "x")])                # a library known: the rest is "not owned"
        self.assertEqual(self.app.values(offer(ns="ns9"))["owned"], False)
        mystery = self.app.values(offer(extra={"mystery": True}))
        self.assertEqual((mystery["owned"], mystery["epic_markable"]), (None, False))
        self.assertNotIn("epic_markable", self.app.values(Deal(store="steam", id="1", title="S")))

    def test_a_marked_giveaway_is_not_announced_the_others_are(self):
        frees = [d for d in self.free() if epic_owned.ids(d) and not d.upcoming]
        self.assertEqual(len(frees), 2)
        self.app.epic_owned.mark(frees[0])
        self.app.scan()
        keys = {x["key"] for x in self.sent()}
        self.assertNotIn(frees[0].key, keys)
        self.assertIn(frees[1].key, keys)

    def test_maybe_owned_is_still_announced_and_says_so(self):
        target = next(d for d in self.free() if epic_owned.ids(d))
        ns = target.extra["epic_namespace"]
        self.app.epic_owned.mark(offer(ns=ns, oid="an-earlier-giveaway"))
        self.app.scan()
        hit = next(x for x in self.sent() if x["key"] == target.key)
        self.assertEqual((hit["owned"], hit["owned_maybe"]), (None, True))

    def test_marking_an_upcoming_giveaway_keeps_it_quiet_when_it_starts(self):
        upcoming = next(d for d in self.free() if d.upcoming and epic_owned.ids(d))
        self.app.scan()
        self.assertIn(upcoming.key, {x["key"] for x in self.sent()})     # announced as 「即將免費」
        before = len(self.sent())

        def started():
            feed = giveaway_feed()
            for e in feed["data"]["Catalog"]["searchStore"]["elements"]:
                if e.get("id") == upcoming.extra["epic_offer_id"]:
                    e["promotions"] = {"promotionalOffers": [{"promotionalOffers": [WINDOW]}],
                                       "upcomingPromotionalOffers": []}
            return feed

        self.app.epic_owned.mark(upcoming)
        self.app.http.routes[FEED_URL] = started()
        self.app.scan()
        self.assertFalse([x for x in self.sent()[before:] if x["key"] == upcoming.key])
        self.app.epic_owned.unmark(upcoming)                              # without the mark it would be news
        self.app.scan()
        self.assertTrue([x for x in self.sent()[before:] if x["key"] == upcoming.key])

    def test_a_marked_giveaway_stays_quiet_even_when_the_rule_does_not_ask_about_owned(self):
        """The user's 「我已經有了」 means "don't tell me about this one", whatever the rules say."""
        text = CONFIG.replace(""",
              { field = "owned", op = "!=", value = true }]""", "]")
        (self.dir / "config.toml").write_text(text, encoding="utf-8")
        app = App(load(self.dir / "config.toml"), http=self.app.http, store=self.app.store)
        frees = [d for d in self.free() if epic_owned.ids(d) and not d.upcoming]
        app.epic_owned.mark(frees[0])
        app.epic_owned.set_library([tuple(frees[1].extra["epic_items"][0])])   # owned per the library too
        rep = app.scan(dry_run=True)
        keys = {v["key"] for items in rep.matched.values() for v in items}
        self.assertFalse(keys & {frees[0].key, frees[1].key})
        app.scan()
        self.assertFalse({x["key"] for x in self.sent()} & {frees[0].key, frees[1].key})

    def test_the_engine_leaves_the_button_to_the_notifier(self):
        import nekoradar.engine as engine
        self.assertFalse(hasattr(engine, "protocol"))
        protocol._registered = True
        self.assertNotIn("mark_owned_url", self.app.values(offer()))


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.app = App(load(self.dir / "config.toml"), http=FakeHttp(), store=Store(":memory:"))
        self.app.scan(dry_run=True)
        ctl = mock.Mock(require_app=lambda: self.app, app=self.app, raw={}, scanning=False, progress={},
                        last_scan=None, config_error=None, store=self.app.store)
        self.api = Api(ctl)
        self.deal = next(d for d in self.app.store.active_deals() if epic_owned.ids(d))
        # state() looks for a Steam account on this PC: never read the real registry or loginusers.vdf
        from nekoradar import local_steam
        detect = mock.patch.object(local_steam, "detect", return_value=None)
        detect.start()
        self.addCleanup(detect.stop)

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def test_mark_unmark_status_and_clear(self):
        self.assertEqual(self.api.epic_set_owned(self.deal.key), {"ok": True, "owned": True, "rev": 1})
        st = self.api.epic_owned_status()
        self.assertEqual([m["title"] for m in st["manual"]], [self.deal.title])
        self.assertIsNone(st["library"])
        row = next(r for r in self.api.deals()["deals"] if r["key"] == self.deal.key)
        self.assertTrue(row["owned"])
        self.assertEqual(self.api.epic_set_owned(self.deal.key, False), {"ok": True, "owned": False, "rev": 2})
        self.api.epic_set_owned(self.deal.key)
        self.assertEqual(self.api.epic_owned_clear(), {"removed": 1, "rev": 4})
        self.assertEqual(self.api.epic_owned_status()["manual"], [])
        self.assertIn("清除了 1 款 Epic 遊戲的已擁有標記", [e["message"] for e in self.app.store.events()])

    def test_a_marked_offer_matches_no_rule_on_the_deals_page_or_in_the_preview(self):
        from nekoradar.rules import Rule
        rule = {"name": "epic", "conditions": [{"field": "store", "op": "==", "value": "epic"}]}
        rules = mock.patch.object(self.app.config, "rules", [Rule.from_config({**rule, "enabled": True})])
        rules.start()
        self.addCleanup(rules.stop)
        row = lambda: next(r for r in self.api.deals()["deals"] if r["key"] == self.deal.key)  # noqa: E731
        titles = lambda: [x["title"] for x in self.api.preview_rule(rule)["sample"]]  # noqa: E731
        before = self.api.preview_rule(rule)["count"]
        self.assertEqual(row()["matched_rules"], ["epic"])
        self.assertIn(self.deal.title, titles())
        self.api.epic_set_owned(self.deal.key)
        self.assertEqual(row()["matched_rules"], [])
        self.assertNotIn(self.deal.title, titles())
        self.assertEqual(self.api.preview_rule(rule)["count"], before - 1)

    def test_one_mark_comes_off_from_the_settings_list(self):
        self.api.epic_set_owned(self.deal.key)
        self.app.epic_owned.mark(offer(ns="gone", oid="deal"), now=1)   # its deal is no longer in the list
        keys = [m["key"] for m in self.api.epic_owned_status()["manual"]]
        self.assertEqual(len(keys), 2)
        self.assertEqual(self.api.epic_owned_remove("gone:deal"), {"ok": True, "rev": 3})
        self.assertEqual([m["key"] for m in self.api.epic_owned_status()["manual"]], [keys[0]])
        self.assertIn("《Game》（Epic）：取消已擁有的標記", [e["message"] for e in self.app.store.events()])
        self.assertEqual(self.api.epic_owned_remove("gone:deal"), {"ok": True, "rev": 3})   # already off
        for bad in ("nope", "a:b:c", None, "x y:z"):
            self.assertIn("error", self.api.epic_owned_remove(bad))

    def test_refuses_what_is_not_a_saved_epic_offer(self):
        self.app.store.save_deals("x", [Deal(store="steam", id="5", title="S")])
        mystery = next(d for d in self.app.store.active_deals() if d.extra.get("mystery"))
        for key in ("epic:nope:nope", "steam:5", "", None, mystery.key):
            self.assertIn("error", self.api.epic_set_owned(key), key)
        self.assertEqual(self.app.epic_owned.manual(), [])

    def test_state_carries_the_list_revision(self):
        before = self.api.state()["epic_owned_rev"]
        r = self.api.epic_set_owned(self.deal.key)
        self.assertEqual(self.api.state()["epic_owned_rev"], r["rev"])
        self.assertNotEqual(r["rev"], before)


class LinkTest(unittest.TestCase):
    """The nekoradar: link behind a notification's button."""

    def setUp(self):
        self.store = Store(":memory:")
        self.deal = offer(ns="abc123", oid="def456", title="Linked")
        self.store.save_deals("epic", [self.deal, offer(ns="mys", oid="tery", extra={"mystery": True})])
        self.told = []

    def tearDown(self):
        self.store.close()

    def test_parse_accepts_only_the_one_action(self):
        self.assertEqual(protocol.parse("nekoradar://epic-owned/abc123/def456"), ("abc123", "def456"))
        self.assertEqual(protocol.parse("NekoRadar://epic-owned/abc123/def456/"), ("abc123", "def456"))
        self.assertEqual(protocol.parse(protocol.mark_url("a-b_c", "D9")), ("a-b_c", "D9"))
        for bad in ("nekoradar://epic-owned/abc", "nekoradar://epic-owned/a/b/c", "nekoradar://quit",
                    "nekoradar://epic-owned/a b/c", "nekoradar://epic-owned/a/b?x=1", "nekoradar://epic-owned/../b",
                    "nekoradar://epic-owned/a/b\" --debug", "nekoradar://epic-owned/a%2Fb/c", "https://x/a/b",
                    "nekoradar://epic-owned/" + "a" * 65 + "/b", "", "nekoradar:", None, 5):
            self.assertIsNone(protocol.parse(bad), bad)
        self.assertTrue(protocol.is_link("nekoradar://anything"))
        self.assertFalse(protocol.is_link("--minimized"))

    def test_the_link_marks_a_saved_offer_and_says_so(self):
        code = protocol.handle("nekoradar://epic-owned/abc123/def456", self.store, lambda *a: self.told.append(a))
        self.assertEqual(code, 0)
        self.assertEqual(EpicOwned(self.store).lookup(self.deal).state, "owned")
        self.assertIn("Linked", self.told[0][0])
        protocol.handle("nekoradar://epic-owned/abc123/def456", self.store, lambda *a: self.told.append(a))
        self.assertIn("之前就標記過了", self.told[1][0])
        self.assertEqual(len(EpicOwned(self.store).manual()), 1)

    def test_unknown_offers_placeholders_and_junk_change_nothing(self):
        tell = lambda *a: self.told.append(a)  # noqa: E731
        self.assertEqual(protocol.handle("nekoradar://epic-owned/not/saved", self.store, tell), 3)
        self.assertEqual(protocol.handle("nekoradar://epic-owned/mys/tery", self.store, tell), 3)
        self.assertEqual(protocol.handle("nekoradar://quit", self.store, tell), 2)
        self.assertEqual(protocol.handle("nekoradar://epic-owned/abc123/def456;calc", self.store, tell), 2)
        self.assertEqual(EpicOwned(self.store).manual(), [])
        self.assertEqual(self.store.events(), [])

    def test_a_failure_is_told_not_only_logged(self):
        tell = lambda *a: self.told.append(a)  # noqa: E731
        broken = mock.Mock(deal=mock.Mock(side_effect=sqlite3.OperationalError("database is locked")))
        self.assertEqual(protocol.handle("nekoradar://epic-owned/abc123/def456", broken, tell), 1)
        self.assertEqual(self.told, [("沒有標記成功", protocol.FAILED)])
        self.assertIn("請稍後再按", protocol.FAILED)
        self.assertIn("「特價」頁", protocol.FAILED)
        with mock.patch.object(protocol, "open_store", side_effect=FileNotFoundError("no database yet")):
            self.assertEqual(protocol.handle("nekoradar://epic-owned/abc123/def456", None, tell), 1)
        self.assertEqual(self.told[-1], ("沒有標記成功", protocol.FAILED))

    def test_the_confirmation_says_where_to_take_it_off(self):
        protocol.handle("nekoradar://epic-owned/abc123/def456", self.store, lambda *a: self.told.append(a))
        self.assertIn("之後不再通知", self.told[0][1])
        self.assertIn("「特價」頁或「設定」→「Epic 已擁有紀錄」取消", self.told[0][1])

    def test_tell_shows_a_plain_notification_and_never_raises(self):
        from nekoradar.notifiers import toast
        with mock.patch.object(toast.WindowsToast, "show_plain") as show:
            protocol._tell("T", "B")
        show.assert_called_once_with("T", "B")
        with mock.patch.object(toast.WindowsToast, "show_plain", side_effect=OSError("no powershell")):
            protocol._tell("T", "B")                                      # no exception

    def test_the_registered_command_passes_the_link_as_one_quoted_argument(self):
        self.assertTrue(protocol.command().endswith(' "%1"'))
        self.assertNotIn("--minimized", protocol.command())
        self.assertIn(sys.executable, protocol.command())

    def test_starting_the_app_with_a_link_marks_and_leaves_without_a_window(self):
        from nekoradar.gui import app as gui
        with mock.patch.object(protocol, "handle", return_value=0) as handle, \
                mock.patch.object(gui, "_setup_logging"), \
                mock.patch.object(gui, "_single_instance", side_effect=AssertionError("must not start the app")):
            self.assertEqual(gui.main(["nekoradar://epic-owned/abc123/def456"]), 0)
        handle.assert_called_once_with("nekoradar://epic-owned/abc123/def456")

    def test_the_link_process_logs_without_rotating_the_apps_log(self):
        import logging
        from nekoradar.gui import app as gui
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            gui._setup_link_logging(home)                                 # no data folder: no log file
            (home / "data").mkdir()
            root = logging.getLogger()
            before = list(root.handlers)
            try:
                gui._setup_link_logging(home)
                added = [h for h in root.handlers if h not in before]
                self.assertEqual([type(h) for h in added], [logging.FileHandler])
                self.assertFalse((home / "data" / "nekoradar.log").exists())   # opened only when written to
            finally:
                for h in root.handlers[:]:
                    if h not in before:
                        root.removeHandler(h)
                        h.close()

    def test_the_uninstaller_removes_the_link_type(self):
        self.assertIn(r"Software\Classes\nekoradar", (ROOT / "installer.iss").read_text(encoding="utf-8"))


class NotificationTest(unittest.TestCase):
    URL = "nekoradar://epic-owned/ns1/offer1"

    def toast(self):
        from nekoradar.notifiers.toast import WindowsToast
        return WindowsToast("w", {"type": "windows_toast"}, None)

    def setUp(self):
        protocol._registered = True

    def tearDown(self):
        protocol._registered = None

    @staticmethod
    def epic(i=1, **kw):
        return {"key": f"epic:ns:o{i}", "title": f"A very long game title number {i}", "url": "u",
                "epic_markable": True, "free_to_keep": True, "owned": None,
                "epic_namespace": "ns", "epic_offer_id": f"o{i}", **kw}

    def test_one_giveaway_gets_the_plain_button(self):
        one = self.toast().build_batch([("free", [self.epic()], "")])
        self.assertEqual(one[0]["actions"], [{"label": "我已經有了", "url": "nekoradar://epic-owned/ns/o1"}])
        self.assertNotIn("其他的", one[0]["body"])

    def test_several_giveaways_get_a_named_button_each_up_to_three_and_the_rest_are_pointed_to_the_app(self):
        items = [self.epic(i) for i in range(5)]
        items.insert(1, {"key": "steam:1", "title": "Steam game", "url": "u"})
        many = self.toast().build_batch([("free", items, "")])
        self.assertEqual([a["url"] for a in many[0]["actions"]], [f"nekoradar://epic-owned/ns/o{i}" for i in range(3)])
        self.assertTrue(all(a["label"].startswith("已有：A very long") and len(a["label"]) <= 17
                            and a["label"].endswith("…") for a in many[0]["actions"]))
        from nekoradar.notifiers.toast import _short
        self.assertEqual(_short("Short name"), "Short name")
        self.assertEqual(_short("x" * 14), "x" * 14)                    # fits: nothing cut, no 「…」
        self.assertEqual(_short("x" * 15), "x" * 13 + "…")
        self.assertTrue(many[0]["body"].endswith("\n其他的請在程式裡標記"))
        three = self.toast().build_batch([("free", [self.epic(i) for i in range(3)], "")])
        self.assertNotIn("其他的", three[0]["body"])

    def test_no_button_unless_the_notifier_can_build_a_proper_link(self):
        for v in ({"key": "a", "title": "A", "url": "u"},
                  self.epic(epic_markable=False),                         # e.g. the unannounced placeholder
                  self.epic(free_to_keep=False),
                  self.epic(owned=True),
                  self.epic(epic_namespace="a/b"),
                  self.epic(epic_offer_id=None),
                  {**self.epic(), "mark_owned_url": "nekoradar://epic-owned/x/y", "epic_markable": False}):
            self.assertNotIn("actions", self.toast().build_batch([("free", [v], "")])[0], v)
        protocol._registered = False                                      # the link would not reach this copy
        self.assertNotIn("actions", self.toast().build_batch([("free", [self.epic()], "")])[0])

    def test_maybe_owned_is_said_in_the_toast_and_on_discord(self):
        v = {"key": "a", "title": "A", "url": "u", "owned_maybe": True, "price_text": "免費"}
        self.assertIn("可能已擁有", self.toast().build_batch([("free", [v], "")])[0]["body"])
        from nekoradar.notifiers.discord import DiscordWebhook
        d = DiscordWebhook("d", {"type": "discord_webhook", "url": "https://discord.com/api/webhooks/1/x"}, None)
        fields = {f["name"]: f["value"] for f in d.embed("free", {**v, "store": "epic", "price_final": 0})["fields"]}
        self.assertEqual(fields["收藏庫"], "可能已擁有")
        fields = {f["name"]: f["value"] for f in d.embed("free", {**v, "owned": True, "store": "epic"})["fields"]}
        self.assertEqual(fields["收藏庫"], "已擁有")

    def test_the_script_escapes_button_text_and_links(self):
        from nekoradar.notifiers.toast import PS_SCRIPT
        self.assertIn("(& $e $a.label)", PS_SCRIPT)
        self.assertIn("(& $e $a.url)", PS_SCRIPT)

    def test_a_plain_notification_has_no_link(self):
        t = self.toast()
        with mock.patch.object(t, "_show") as show:
            t.show_plain("T", "B")
        show.assert_called_once_with([{"title": "T", "body": "B", "url": "", "image": ""}])


class WindowTest(unittest.TestCase):
    def test_the_badge_says_where_owned_comes_from(self):
        import jsrun
        if not jsrun.NODE:
            self.skipTest("Node.js is not installed")
        out = jsrun.call([jsrun.function("ownedText")], "ownedText", [
            [{"store": "steam", "owned": True}],
            [{"store": "epic", "owned": True, "owned_source": "manual"}],
            [{"store": "epic", "owned": True, "owned_source": "library"}]])
        self.assertEqual(out, ["✓ 已在收藏庫", "✓ 你標記了已擁有", "✓ 已在 Epic 收藏庫"])

    def test_quoted_does_not_wrap_a_title_that_has_its_own_brackets(self):
        import jsrun
        if not jsrun.NODE:
            self.skipTest("Node.js is not installed")
        out = jsrun.call([jsrun.function("quoted")], "quoted", [["Fun"], ["《魔物獵人》豪華版"], [None]])
        self.assertEqual(out, ["《Fun》", "《魔物獵人》豪華版", "《》"])

    def test_mark_unmark_remove_and_reload_behave(self):
        """The window's Epic pieces run in Node against a tiny fake page and a fake backend."""
        import jsrun
        if not jsrun.NODE:
            self.skipTest("Node.js is not installed")
        src = jsrun.source()
        # dataEndpoint = false: no data server here, so getData asks the fake bridge through caller():
        # a quiet poll and a normal one go to the same fake backend
        pieces = [WINDOW_HARNESS, "const callQuiet = (...a) => call(...a);", "let dataEndpoint = false, dataFellBack = true;"] + [
            jsrun.function(n, src) for n in
            ("h", "quoted", "keepEpicRev", "epicOwnedBox", "epicOwnedGroup", "caller", "dataServer", "dataFetch", "getData", "refreshState")]
        code = "\n".join([*pieces, "main().then((o) => process.stdout.write(JSON.stringify(o)));"])
        run = subprocess.run([jsrun.NODE, "-e", code], capture_output=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace")[-800:])
        out = json.loads(run.stdout)
        # 特價 drawer: 我已經有了 → one call, the new rev kept, drawer closed, deals reloaded once
        self.assertEqual(out["mark"]["calls"], [["epic_set_owned", "epic:ns:o", True]])
        self.assertEqual(out["mark"]["rev"], 7)
        self.assertEqual((out["mark"]["closed"], out["mark"]["reloads"]), (1, 1))
        self.assertEqual(out["mark"]["toast"], "已標記《魔物獵人》豪華版為已擁有，之後不再通知")
        # the next state poll sees the same rev: no second reload
        self.assertEqual(out["afterMark"]["reloads"], 0)
        # marked: the drawer offers 取消標記, which calls with false
        self.assertEqual(out["unmark"]["label"], "取消標記")
        self.assertEqual(out["unmark"]["calls"], [["epic_set_owned", "epic:ns:o", False]])
        self.assertEqual(out["unmark"]["toast"], "已取消《魔物獵人》豪華版的已擁有標記")
        # a failed call leaves the button usable again and reloads nothing
        self.assertEqual((out["failed"]["disabled"], out["failed"]["reloads"]), (False, 0))
        # the placeholder of an unannounced game and other stores get no box
        self.assertEqual(out["none"], [True, True])
        # 設定: every mark listed with 取消標記; taking one off removes its line in place, no redraw
        self.assertEqual(out["group"]["before"], {"lines": ["A game", "《B》 game"], "buttons": ["取消標記", "取消標記"],
                                                  "sub": "你標記了 2 款，之後不再通知。只存在這台電腦。", "clearDisabled": False})
        self.assertEqual(out["group"]["removeCalls"], [["epic_owned_remove", "ns:a"]])
        self.assertEqual(out["group"]["after"]["lines"], ["《B》 game"])
        self.assertEqual(out["group"]["after"]["sub"], "你標記了 1 款，之後不再通知。只存在這台電腦。")
        self.assertEqual((out["group"]["rerenders"], out["group"]["reloads"], out["group"]["rev"]), (0, 1, 9))
        self.assertEqual(out["group"]["toast"], "已取消《A game》的已擁有標記")
        # a notification's button changed the list: the next poll reloads the deals once
        self.assertEqual((out["elsewhere"]["reloads"], out["elsewhere"]["again"]), (1, 0))


WINDOW_HARNESS = r"""
class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.style = {};
    this.className = ""; this._text = ""; this.disabled = false; this.hidden = false; this.parent = null; }
  get textContent() { return this.tag === "#text" ? this._text : this._text + this.kids.map((k) => k.textContent).join(""); }
  set textContent(t) { this._text = String(t); this.kids = []; }
  append(...k) { for (const x of k) { x.parent = this; this.kids.push(x); } }
  replaceChildren(...k) { this.kids = []; this.append(...k); }
  remove() { if (this.parent) this.parent.kids = this.parent.kids.filter((x) => x !== this); this.parent = null; }
  setAttribute(k, v) { this.attrs[k] = v; } addEventListener(k, f) { this.on[k] = f; }
  find(fn) { if (fn(this)) return this; for (const k of this.kids) { const f = k.find?.(fn); if (f) return f; } return null; }
  all(fn, out = []) { if (fn(this)) out.push(this); for (const k of this.kids) k.all?.(fn, out); return out; }
  async click() { if (!this.disabled) await this.on.click?.({ currentTarget: this }); }
}
const document = { createElement: (t) => new Node(t), createTextNode: (t) => { const n = new Node("#text"); n._text = t; return n; } };
const tick = () => new Promise((r) => setTimeout(r, 5));
let calls = [], answers = {}, toasts = [], reloads = 0, closed = 0, rerenders = 0;
async function call(name, ...args) {
  calls.push([name, ...args]);
  const a = answers[name];
  if (a instanceof Error) throw a;
  return typeof a === "function" ? a(...args) : a;
}
const toast = (t) => toasts.push(t);
const closeDrawer = () => { closed++; };
async function reloadDeals() { reloads++; }
const rerender = () => { rerenders++; };
const confirmBox = async () => true;
const showProgress = () => {}; const setBusy = () => {}; const statusText = () => "";
const banner = new Node("div"); const $ = () => banner; const editRawConfig = () => {};
const S = { state: { epic_owned_rev: 6 } };
const reset = () => { calls = []; toasts = []; reloads = 0; closed = 0; rerenders = 0; };
const button = (el) => el.find((n) => n.tag === "button");

async function main() {
  const out = {};
  const deal = { key: "epic:ns:o", store: "epic", title: "《魔物獵人》豪華版", epic_markable: true, owned: null };

  answers.epic_set_owned = (key, owned) => ({ ok: true, owned, rev: 7 });
  let box = epicOwnedBox(deal);
  await button(box).click();
  out.mark = { calls, rev: S.state.epic_owned_rev, closed, reloads, toast: toasts[0] };

  reset(); answers.state = { epic_owned_rev: 7 };
  await refreshState();
  out.afterMark = { reloads };

  reset(); answers.epic_set_owned = (key, owned) => ({ ok: true, owned, rev: 8 });
  box = epicOwnedBox({ ...deal, owned: true, owned_source: "manual" });
  await button(box).click();
  out.unmark = { label: button(box).textContent, calls, toast: toasts[0] };

  reset(); answers.epic_set_owned = new Error("找不到");
  box = epicOwnedBox(deal);
  await button(box).click();
  out.failed = { disabled: button(box).disabled, reloads };

  out.none = [epicOwnedBox({ ...deal, epic_markable: false }) === null, epicOwnedBox({ ...deal, store: "steam" }) === null];

  reset(); S.state.epic_owned_rev = 8;
  answers.epic_owned_status = { manual: [{ key: "ns:a", title: "A game", ts: 2 }, { key: "ns:b", title: "《B》 game", ts: 1 }] };
  answers.epic_owned_remove = () => ({ ok: true, rev: 9 });
  const group = (title, ...kids) => h("section", {}, title, ...kids);
  const el = epicOwnedGroup(group, null);
  await tick();
  const list = el.find((n) => n.className === "ignore-list");
  const look = () => ({ lines: list.kids.map((l) => l.kids[0].textContent), buttons: list.kids.map((l) => l.kids[1].textContent),
                        sub: el.find((n) => n.tag === "small").textContent,
                        clearDisabled: el.all((n) => n.tag === "button").pop().disabled });
  const before = look();
  reset();
  await list.kids[0].kids[1].click();
  out.group = { before, after: look(), removeCalls: calls, rerenders, reloads, rev: S.state.epic_owned_rev, toast: toasts[0] };

  reset(); answers.state = { epic_owned_rev: 12 };
  await refreshState();
  const first = reloads;
  reloads = 0;
  await refreshState();
  out.elsewhere = { reloads: first, again: reloads };
  return out;
}
"""


if __name__ == "__main__":
    unittest.main()
