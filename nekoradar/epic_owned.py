"""Which Epic offers the user already has.

Epic gives third parties no official way to read a library, so the list is kept on this PC.
It has two sections, filled by different sources, and one lookup over both:

  manual   offers the user marked 「我已經有了」, keyed by the real (namespace, offer id)
  library  catalog items of the account's library, as (namespace, catalog item id) pairs.
           Nothing in this module fills it; set_library() is the way in for a source that can.

Saved in three tables of the app's database (store.py creates them):

  epic_owned_manual   one row per mark: ns, offer, title, ts      PRIMARY KEY (ns, offer)
  epic_owned_library  one row per catalog item: ns, item          PRIMARY KEY (ns, item)
  epic_owned_meta     "rev": bumped by every change; "library_ts": when the library section
                      was filled (no row = no library known)

One row per mark, because two processes write: the app, and the short-lived one a
notification's button starts (protocol.py). A mark is an INSERT OR IGNORE and taking it off a
DELETE, so neither can undo the other's work. Every change runs in a BEGIN IMMEDIATE
transaction, which also makes replacing the whole library section one step.

0.1.x test builds kept the list as one JSON value in the kv table ("epic:owned"); it is moved
into the tables the first time the list is opened.

A namespace is one product: the base game, its editions and its DLC share it, and a game
given away twice usually comes back as another offer in the same namespace. So the same
namespace with another offer is only "maybe": shown as 「可能已擁有」, still announced.

The feed's placeholder for an unannounced game (神秘遊戲) has ids of its own that go away when
the real game is published, so a placeholder can't be marked and is never owned or maybe.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterable, Iterator

from .models import Deal

log = logging.getLogger("nekoradar.epic_owned")

OLD_KV_KEY = "epic:owned"
OWNED, MAYBE = "owned", "maybe"
MANUAL, LIBRARY = "manual", "library"
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True)
class Owned:
    state: str = ""     # "owned" | "maybe" | "" (not owned, as far as this PC knows)
    source: str = ""    # "manual" | "library" | ""

    @property
    def owned(self) -> bool:
        return self.state == OWNED

    @property
    def maybe(self) -> bool:
        return self.state == MAYBE


def valid_id(text: Any) -> bool:
    """An Epic namespace, offer id or catalog item id (they are hex strings; a few old ones are words)."""
    return isinstance(text, str) and _ID.fullmatch(text) is not None


def ids(deal: Deal) -> tuple[str, str] | None:
    """(namespace, offer id) of an Epic deal that can be marked: a real offer, not the
    placeholder of an unannounced game. From what the source saved, not from the deal's key."""
    if deal.store != "epic" or deal.extra.get("mystery"):
        return None
    ns, offer = deal.extra.get("epic_namespace"), deal.extra.get("epic_offer_id")
    return (ns, offer) if valid_id(ns) and valid_id(offer) else None


def split_key(key: Any) -> tuple[str, str] | None:
    """"<namespace>:<offer id>" as manual() gives it, back into its two ids."""
    if not isinstance(key, str) or key.count(":") != 1:
        return None
    ns, offer = key.split(":")
    return (ns, offer) if valid_id(ns) and valid_id(offer) else None


def _items(deal: Deal) -> list[tuple[str, str]]:
    """The catalog items the offer contains, as the feed listed them: [(namespace, item id)]."""
    out = []
    for pair in deal.extra.get("epic_items") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and valid_id(pair[0]) and valid_id(pair[1]):
            out.append((pair[0], pair[1]))
    return out


class EpicOwned:
    """The list lives in the Store's database, so every App instance and the process a
    notification button starts share it."""

    def __init__(self, store):
        self.store = store
        self._tables = False   # the tables are in the database file (Store made them, or _write did)
        try:
            self._migrate()
        except (sqlite3.Error, ValueError) as e:
            # e.g. the database stayed locked past the Store's timeout, or can't be written to (so
            # the tables can't be made). The old list stays where it is and the next EpicOwned
            # (next start, next button press) moves it.
            log.warning("could not move the old Epic owned list yet: %s", type(e).__name__)

    # ------------------------------------------------ writing
    @contextmanager
    def _write(self) -> Iterator[Any]:
        """One write transaction. BEGIN IMMEDIATE takes the database's write lock up front, so
        another process waits (the Store's busy timeout) instead of failing halfway.

        The tables are made here when the Store could not make them at the start (the database
        was busy or read-only then), in the file itself: never a table that would be gone when the
        program closes. When that fails too, the mark is not saved and the caller is told."""
        from .store import NEWER_TABLES
        db = self.store.db
        with self.store.lock:
            db.execute("BEGIN IMMEDIATE")
            made = False
            try:
                if not self._tables:
                    try:
                        for name, cols in NEWER_TABLES.items():   # (all of them are this list's)
                            db.execute(f"CREATE TABLE IF NOT EXISTS main.{name} {cols}")
                    except sqlite3.Error as e:
                        raise ValueError(f"沒辦法把 Epic 已擁有的標記存進資料庫，請稍後再試（{type(e).__name__}）") from e
                    made = True
                yield db
            except BaseException:
                db.rollback()   # tables made in this step are gone again, so _tables stays as it was
                raise
            db.commit()
            if made:   # only now are they in the file
                self._tables = True

    @staticmethod
    def _bump(db) -> None:
        db.execute("INSERT INTO epic_owned_meta (k, v) VALUES ('rev', 1) "
                   "ON CONFLICT(k) DO UPDATE SET v = v + 1")

    def _ready(self) -> bool:
        """Are the tables there to read? Until they are, nothing is marked (see store.NEWER_TABLES)."""
        if not self._tables:
            with self.store.lock:
                n = self.store.db.execute("SELECT COUNT(*) FROM main.sqlite_master WHERE type='table' AND name IN "
                                          "('epic_owned_manual', 'epic_owned_library', 'epic_owned_meta')").fetchone()[0]
            self._tables = n == 3
        return self._tables

    def _migrate(self) -> None:
        """Move the list a 0.1.x test build kept as one kv value into the tables. The kv value is
        only removed in the same step that wrote the tables in the database file (_write)."""
        with self.store.lock:
            if self.store.db.execute("SELECT 1 FROM kv WHERE k=?", (OLD_KV_KEY,)).fetchone() is None:
                return
            with self._write() as db:
                row = db.execute("SELECT v FROM kv WHERE k=?", (OLD_KV_KEY,)).fetchone()
                if row is None:   # another process moved it meanwhile
                    return
                try:
                    st = json.loads(row["v"])
                except (TypeError, ValueError):
                    st = None
                st = st if isinstance(st, dict) else {}
                manual = st.get("manual") if isinstance(st.get("manual"), dict) else {}
                for key, v in manual.items():
                    pair = split_key(key)
                    if pair is None:
                        continue
                    v = v if isinstance(v, dict) else {}
                    db.execute("INSERT OR IGNORE INTO epic_owned_manual VALUES (?,?,?,?)",
                               (*pair, str(v.get("title") or key), _int(v.get("ts"))))
                lib = st.get("library") if isinstance(st.get("library"), dict) else None
                have_lib = db.execute("SELECT 1 FROM epic_owned_meta WHERE k='library_ts'").fetchone()
                if lib is not None and isinstance(lib.get("items"), dict) and have_lib is None:
                    for ns, group in lib["items"].items():
                        for item in group if isinstance(group, list) else []:
                            if valid_id(ns) and valid_id(item):
                                db.execute("INSERT OR IGNORE INTO epic_owned_library VALUES (?,?)", (ns, item))
                    db.execute("INSERT OR REPLACE INTO epic_owned_meta VALUES ('library_ts', ?)", (_int(lib.get("ts")),))
                db.execute("DELETE FROM kv WHERE k=?", (OLD_KV_KEY,))
                self._bump(db)
            log.info("moved the Epic owned list into its own tables")

    def rev(self) -> int:
        """Goes up with every change, so an open window knows to draw the deals again."""
        if not self._ready():
            return 0
        with self.store.lock:
            row = self.store.db.execute("SELECT v FROM epic_owned_meta WHERE k='rev'").fetchone()
        return int(row["v"]) if row else 0

    # ------------------------------------------------ manual marks
    def mark(self, deal: Deal, now: float | None = None) -> bool:
        """Remember that the user has this offer. False: it was marked already."""
        pair = ids(deal)
        if pair is None:
            raise ValueError("這個項目不能標記：它是還沒公布的神秘遊戲，或不是 Epic 的商品")
        with self._write() as db:
            cur = db.execute("INSERT OR IGNORE INTO epic_owned_manual VALUES (?,?,?,?)",
                             (*pair, deal.title, int(time.time() if now is None else now)))
            if cur.rowcount:
                self._bump(db)
        return bool(cur.rowcount)

    def unmark(self, deal: Deal) -> bool:
        pair = ids(deal)
        return False if pair is None else self.unmark_ids(*pair)

    def unmark_ids(self, ns: str, offer: str) -> bool:
        """Take one mark off by its ids (the 設定 page lists marks whose deal may be gone)."""
        if not (valid_id(ns) and valid_id(offer)):
            return False
        with self._write() as db:
            cur = db.execute("DELETE FROM epic_owned_manual WHERE ns=? AND offer=?", (ns, offer))
            if cur.rowcount:
                self._bump(db)
        return bool(cur.rowcount)

    def clear_manual(self) -> int:
        """Forget every manual mark; what a library source filled in stays. Returns how many."""
        with self._write() as db:
            n = db.execute("DELETE FROM epic_owned_manual").rowcount
            if n:
                self._bump(db)
        return n

    def manual(self) -> list[dict[str, Any]]:
        """The marks, newest first: [{key, title, ts}], key = "<namespace>:<offer id>"."""
        if not self._ready():
            return []
        with self.store.lock:
            rows = self.store.db.execute(
                "SELECT ns, offer, title, ts FROM epic_owned_manual ORDER BY ts DESC, title").fetchall()
        return [{"key": f"{r['ns']}:{r['offer']}", "title": r["title"] or f"{r['ns']}:{r['offer']}",
                 "ts": int(r["ts"] or 0)} for r in rows]

    # ------------------------------------------------ library (filled by a source that can read it)
    def set_library(self, items: Iterable[tuple[str, str]], now: float | None = None) -> int:
        """Replace the library section with these (namespace, catalog item id) pairs, in one step."""
        pairs = sorted({(ns, item) for ns, item in items if valid_id(ns) and valid_id(item)})
        with self._write() as db:
            db.execute("DELETE FROM epic_owned_library")
            db.executemany("INSERT INTO epic_owned_library VALUES (?,?)", pairs)
            db.execute("INSERT OR REPLACE INTO epic_owned_meta VALUES ('library_ts', ?)",
                       (int(time.time() if now is None else now),))
            self._bump(db)
        return len(pairs)

    def clear_library(self) -> None:
        with self._write() as db:
            db.execute("DELETE FROM epic_owned_library")
            if db.execute("DELETE FROM epic_owned_meta WHERE k='library_ts'").rowcount:
                self._bump(db)

    def has_library(self) -> bool:
        """Has a source filled the library section? (Then what it doesn't list is not owned.)"""
        if not self._ready():
            return False
        with self.store.lock:
            return self.store.db.execute("SELECT 1 FROM epic_owned_meta WHERE k='library_ts'").fetchone() is not None

    def library_info(self) -> dict[str, Any] | None:
        """{ts, count} of the library section, or None when no source filled it."""
        if not self._ready():
            return None
        with self.store.lock:
            row = self.store.db.execute("SELECT v FROM epic_owned_meta WHERE k='library_ts'").fetchone()
            if row is None:
                return None
            n = self.store.db.execute("SELECT COUNT(*) FROM epic_owned_library").fetchone()[0]
        return {"ts": int(row["v"] or 0), "count": int(n)}

    # ------------------------------------------------ lookup
    def lookup(self, deal: Deal) -> Owned:
        pair = ids(deal)
        if pair is None or not self._ready():
            return Owned()
        ns, offer = pair
        q = self.store.db.execute
        with self.store.lock:
            if q("SELECT 1 FROM epic_owned_manual WHERE ns=? AND offer=?", (ns, offer)).fetchone():
                return Owned(OWNED, MANUAL)
            if q("SELECT 1 FROM epic_owned_meta WHERE k='library_ts'").fetchone():
                inside = _items(deal)
                if inside:
                    # The library says exactly which items the account has, so it decides alone:
                    # all of the offer's items = owned, some (a bundle, a bigger edition) = maybe.
                    got = sum(1 for it in inside
                              if q("SELECT 1 FROM epic_owned_library WHERE ns=? AND item=?", it).fetchone())
                    if got == len(inside):
                        return Owned(OWNED, LIBRARY)
                    if got:
                        return Owned(MAYBE, LIBRARY)
                elif q("SELECT 1 FROM epic_owned_library WHERE ns=? LIMIT 1", (ns,)).fetchone():
                    return Owned(MAYBE, LIBRARY)   # saved before the items were kept: only the namespace is known
            if q("SELECT 1 FROM epic_owned_manual WHERE ns=? LIMIT 1", (ns,)).fetchone():
                return Owned(MAYBE, MANUAL)
        return Owned()


def book_title(title: Any) -> str:
    """《title》, unless the title brings its own 《》 (many Chinese Epic titles do)."""
    title = str(title or "")
    return title if "《" in title else f"《{title}》"


def _int(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def set_owned(store, deal: Deal, owned: bool = True, book: EpicOwned | None = None) -> bool:
    """The user says they have (or, owned=False, don't have) this Epic offer. Writes one line on
    the 紀錄 page when something changed. Raises ValueError for what can't be marked."""
    book = book or EpicOwned(store)
    changed = book.mark(deal) if owned else book.unmark(deal)
    if changed:
        said = "標記為已擁有，之後不再通知" if owned else "取消已擁有的標記"
        store.log_event("info", "epic", f"{book_title(deal.title)}（Epic）：{said}",
                        [{"key": deal.key, "title": deal.title, "url": deal.url, "store": "epic"}],
                        tag="other")   # a mark the user made: none of the 紀錄 filters (not a claim, not a sign-in)
    return changed
