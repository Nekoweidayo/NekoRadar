"""SQLite storage: current deals, price history, notification log, small cache."""
from __future__ import annotations

import contextlib
import functools
import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from .models import Deal

log = logging.getLogger("nekoradar.store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS deals (
    key TEXT PRIMARY KEY, store TEXT, source TEXT, data TEXT,
    first_seen INTEGER, last_seen INTEGER, active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS prices (
    key TEXT, ts INTEGER, price_final REAL, price_original REAL, discount_pct INTEGER, currency TEXT
);
CREATE INDEX IF NOT EXISTS prices_key ON prices(key, ts);
CREATE TABLE IF NOT EXISTS notified (
    rule TEXT, key TEXT, ts INTEGER, price_final REAL, ends_at INTEGER, upcoming INTEGER,
    PRIMARY KEY (rule, key)
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS deal_sources (key TEXT, source TEXT, PRIMARY KEY (key, source));
CREATE TABLE IF NOT EXISTS events (ts INTEGER, level TEXT, kind TEXT, message TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
"""
# SCHEMA is what 0.1.1 made. Every table added since is made by Store._add_table, not in SCHEMA,
# so a database from before it that can't be written to (read-only, or another program holding the
# write lock) still opens.
# The marks of 「我已經有了」 (epic_owned.py). When they can't be made at the start there is no
# stand-in: until they exist they read as empty, and the first mark makes them (EpicOwned._write)
# or says it could not. A table only in memory would lose the user's marks when the program closes.
NEWER_TABLES = {"epic_owned_manual": "(ns TEXT, offer TEXT, title TEXT, ts INTEGER, PRIMARY KEY (ns, offer))",
                "epic_owned_library": "(ns TEXT, item TEXT, PRIMARY KEY (ns, item))",
                "epic_owned_meta": "(k TEXT PRIMARY KEY, v INTEGER)"}
# Tables beside events, keyed by a line's rowid and ts, so versions that only know events can still
# write to it: which filter a line belongs to (event_tags) and which check it was written in
# (event_runs). Made like NEWER_TABLES, but when the file can't have one a table that lives only in
# this connection stands in (losing it loses nothing: lines without an entry are worked out when
# read); when not even that can be made, the lines are read without it (tagged_sql).
SIDE_TABLES = {"event_tags": "(id INTEGER PRIMARY KEY, ts INTEGER, tag TEXT)",
               "event_runs": "(id INTEGER PRIMARY KEY, ts INTEGER, run INTEGER)"}
KEEP_EVENTS = 60 * 86400


def locked(fn):
    @functools.wraps(fn)
    def run(self, *a, **kw):
        with self.lock:
            return fn(self, *a, **kw)
    return run


class Store:
    def __init__(self, path: Path | str, timeout: float = 5.0):
        """timeout: how long to wait for another process that is writing (seconds)."""
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._local = threading.local()   # .run: the check this thread is in the middle of (check_run)
        self._last_run = 0
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=timeout)
        self._wait_ms = int(timeout * 1000)   # the usual wait, put back after _brief_wait
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.create_function("neko_event_tag", 4, _sql_event_tag, deterministic=True)
        self._add_deal_sources()
        try:   # the tables the file has, read once
            have = {r[0] for r in self.db.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
        except sqlite3.Error:
            have = set()
        for name, cols in NEWER_TABLES.items():
            self._add_table(name, cols, have, stand_in=False)
        # the side tables this connection can read and write (in the file, or only in this connection)
        self.side = {name for name, cols in SIDE_TABLES.items() if self._add_table(name, cols, have)}
        self.tagged = tagged_sql(self.side)
        self.by_run = tagged_sql(self.side, by_run=True)
        self.tags_only = tagged_sql(self.side - {"event_runs"})   # (for counting: which check is not needed)
        self._add_event_tags()

    def _add_deal_sources(self) -> None:
        """Databases from before deal_sources existed: every active deal gets the source it was
        saved with. Only writes when there is something to add (a new install has no deals), and
        never stops the database from opening: a read-only or busy file is filled in next time."""
        try:
            if (self.db.execute("SELECT 1 FROM deal_sources LIMIT 1").fetchone() is not None
                    or self.db.execute("SELECT 1 FROM deals d WHERE active=1 AND NOT EXISTS "
                                       "(SELECT 1 FROM deal_sources s WHERE s.key = d.key) LIMIT 1").fetchone() is None):
                return
            with self._brief_wait(), self.db:
                self.db.execute("INSERT OR IGNORE INTO deal_sources SELECT key, source FROM deals WHERE active=1")
        except sqlite3.Error as e:
            log.warning("特價的來源沒有補上，下次開啟再補：%s", e)

    @contextlib.contextmanager
    def _brief_wait(self):
        """While opening, don't hold up the start for a database someone else is writing to."""
        self.db.execute("PRAGMA busy_timeout = 300")
        try:
            yield
        finally:
            self.db.execute(f"PRAGMA busy_timeout = {self._wait_ms}")

    def _add_table(self, name: str, cols: str, have: set[str], stand_in: bool = True) -> bool:
        """Make a table of NEWER_TABLES or SIDE_TABLES when the database is from before it. False
        when there is no table of that name to use (for a side table: the lines are then read
        without it, see tagged_sql). Never stops the database from opening.

        stand_in: when the file can't be written to, a table of the same name that lives only in
        this connection stands in (what is written there is gone when the program closes); the
        next start makes the real one. Only for SIDE_TABLES. have: the tables the file has."""
        if name in have:
            return True  # already there: no write, so a read-only or busy database opens as it is
        try:
            with self._brief_wait(), self.db:
                self.db.execute(f"CREATE TABLE IF NOT EXISTS main.{name} {cols}")
            return True
        except sqlite3.Error as e:
            if not stand_in:
                log.warning("沒辦法在資料庫加上 %s，用到時再建：%s", name, e)
                return False
            log.warning("沒辦法在資料庫加上 %s，這次先在記憶體裡代替：%s", name, e)
        try:
            self.db.execute(f"CREATE TEMP TABLE IF NOT EXISTS {name} {cols}")
            return True
        except sqlite3.Error as e:
            log.warning("%s 這次不能用：%s", name, e)
            return False

    def _add_event_tags(self) -> None:
        """Lines without a tag (saved before filters, or written by a version from before them) get
        one now. Until then, and whenever this can't write (a read-only file, another program
        holding the write lock), tagged_sql works the tag out when read. Never stops the database
        from opening.

        An entry of event_tags / event_runs whose line is gone (an older version removed it) is
        left alone: it is keyed by the line's rowid and ts, so it never matches another line (a
        reused rowid gets its own tag here, INSERT OR REPLACE), and log_event drops it with the
        lines past KEEP_EVENTS. Looking for them would read both tables at every start.

        Lines are only looked for past the newest tagged one: an older version adds its lines at
        the end (it never deletes the newest). One it wrote while this version was running, in
        between, is still tagged when read, and stored here (every untagged line is) the next time
        one past it is found.

        Don't VACUUM this database: it may renumber the rowids event_tags and event_runs point at.
        If it ever has to be done, empty both afterwards (DELETE FROM event_tags; DELETE FROM
        event_runs): the tags are worked out again, and the lines are grouped by time instead."""
        if "event_tags" not in self.side:
            return
        untagged = ("FROM events e WHERE NOT EXISTS "
                    "(SELECT 1 FROM event_tags t WHERE t.id = e.rowid AND t.ts = e.ts)")
        past = "AND e.rowid > (SELECT COALESCE(MAX(id), 0) FROM event_tags)"
        try:
            if self.db.execute(f"SELECT 1 {untagged} {past} LIMIT 1").fetchone() is None:
                return  # nothing to do: no write, so a read-only or busy database opens as it is
            with self._brief_wait(), self.db:
                self.db.execute("INSERT OR REPLACE INTO event_tags SELECT e.rowid, e.ts, "
                                f"neko_event_tag(e.level, e.kind, e.message, e.data) {untagged}")
        except sqlite3.Error as e:
            log.warning("紀錄分類沒有存起來，先在讀取時判斷：%s", e)

    @locked
    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------ deals
    @locked
    def save_deals(self, source: str, deals: Iterable[Deal], now: int | None = None) -> None:
        now = int(time.time()) if now is None else now
        keys = []
        with self.db:
            for d in deals:
                keys.append(d.key)
                self._close_finished_sale(d, now)
                self.db.execute(
                    "INSERT INTO deals(key, store, source, data, first_seen, last_seen, active) "
                    "VALUES (?,?,?,?,?,?,1) ON CONFLICT(key) DO UPDATE SET "
                    "store=excluded.store, source=excluded.source, data=excluded.data, "
                    "last_seen=excluded.last_seen, active=1",
                    (d.key, d.store, source, json.dumps(d.to_dict(), ensure_ascii=False), now, now))
                last = self.db.execute(
                    "SELECT price_final, price_original, discount_pct FROM prices WHERE key=? "
                    "ORDER BY ts DESC LIMIT 1", (d.key,)).fetchone()
                if d.upcoming:
                    continue  # future prices are not history
                if last is None or (last["price_final"], last["price_original"], last["discount_pct"]) != (
                        d.price_final, d.price_original, d.discount_pct):
                    self.db.execute("INSERT INTO prices VALUES (?,?,?,?,?,?)",
                                    (d.key, now, d.price_final, d.price_original, d.discount_pct, d.currency))
            # a deal stays on sale while ANY source still lists it
            marks = ",".join("?" * len(keys))
            self.db.execute(
                f"DELETE FROM deal_sources WHERE source=? AND key NOT IN ({marks})" if keys
                else "DELETE FROM deal_sources WHERE source=?", (source, *keys))
            self.db.executemany("INSERT OR IGNORE INTO deal_sources VALUES (?,?)", [(k, source) for k in keys])
            self.db.execute("UPDATE deals SET active=0 WHERE active=1 AND key NOT IN (SELECT key FROM deal_sources)")

    def _close_finished_sale(self, d: Deal, now: int) -> None:
        """If the previous sale ended while the game was out of the list, record the return to
        the original price before the new price (otherwise two sales at the same price merge)."""
        prev = self.db.execute("SELECT data, active, last_seen FROM deals WHERE key=?", (d.key,)).fetchone()
        last = self.db.execute("SELECT ts, price_original, discount_pct FROM prices WHERE key=? "
                               "ORDER BY ts DESC LIMIT 1", (d.key,)).fetchone()
        if not prev or not last or not last["discount_pct"] or not last["price_original"]:
            return
        ends = json.loads(prev["data"]).get("ends_at")
        if ends and last["ts"] < ends <= now:
            at = int(ends)
        elif not prev["active"]:
            at = int(prev["last_seen"]) + 1
        else:
            return
        self.db.execute("INSERT INTO prices VALUES (?,?,?,?,?,?)",
                        (d.key, at, last["price_original"], last["price_original"], 0, d.currency))

    @locked
    def active_deals(self, sources: Iterable[str] | None = None) -> list[Deal]:
        """Deals still on sale. With sources, only those found by these sources
        (a removed or renamed source leaves its old rows behind)."""
        rows = self.db.execute(
            "SELECT d.source, d.data, (SELECT group_concat(s.source, char(31)) FROM deal_sources s "
            "WHERE s.key = d.key) AS srcs FROM deals d WHERE d.active=1").fetchall()
        keep = None if sources is None else set(sources)
        out = []
        for r in rows:
            found = r["srcs"].split(chr(31)) if r["srcs"] else [r["source"]]
            if keep is not None:
                found = [s for s in found if s in keep]
                if not found:
                    continue
            deal = _load(r["data"])
            deal.source, deal.sources = found[0], found
            out.append(deal)
        return out

    @locked
    def count_active(self, source: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM deal_sources s JOIN deals d ON d.key = s.key "
                               "WHERE d.active=1 AND s.source=?", (source,)).fetchone()[0]

    @locked
    def titles(self, keys: Iterable[str]) -> dict[str, str]:
        keys = list(keys)
        if not keys:
            return {}
        rows = self.db.execute(f"SELECT key, data FROM deals WHERE key IN ({','.join('?' * len(keys))})",
                               keys).fetchall()
        return {r["key"]: json.loads(r["data"]).get("title", "") for r in rows}

    @locked
    def price_history(self, key: str, now: int | None = None) -> list[dict[str, Any]]:
        """Recorded price changes, oldest first. A sale whose end time has passed gets a closing
        point back at the original price (a finished sale drops out of the store's sale list,
        so no scan ever sees the price go back up)."""
        now = int(time.time()) if now is None else now
        rows = [dict(r) for r in self.db.execute("SELECT * FROM prices WHERE key=? ORDER BY ts", (key,))]
        last = rows[-1] if rows else None
        if last and last["discount_pct"] and last["price_original"]:
            row = self.db.execute("SELECT data FROM deals WHERE key=?", (key,)).fetchone()
            ends = json.loads(row["data"]).get("ends_at") if row else None
            if ends and last["ts"] < ends <= now:
                rows.append({**last, "ts": int(ends), "price_final": last["price_original"],
                             "discount_pct": 0, "ended": True})
        return rows

    @locked
    def lowest_price(self, key: str) -> float | None:
        row = self.db.execute("SELECT MIN(price_final) m FROM prices WHERE key=? AND price_final IS NOT NULL",
                              (key,)).fetchone()
        return row["m"] if row else None

    # ------------------------------------------------------------ notifications
    @locked
    def should_notify(self, rule_name: str, renotify: str, cooldown_hours: float, deal: Deal,
                      now: int | None = None) -> bool:
        now = int(time.time()) if now is None else now
        rec = self.db.execute("SELECT * FROM notified WHERE rule=? AND key=?", (rule_name, deal.key)).fetchone()
        if rec is None:
            return True
        if renotify == "never":
            return False
        if renotify == "always":
            return now - rec["ts"] >= cooldown_hours * 3600
        # "better": cheaper now, a new offer window, or an upcoming offer that started
        if rec["upcoming"] and not deal.upcoming:
            return True
        if deal.price_final is not None and rec["price_final"] is not None and deal.price_final < rec["price_final"]:
            return True
        if rec["ends_at"] and rec["ends_at"] < now and deal.ends_at != rec["ends_at"]:
            return True
        return False

    @locked
    def mark_notified(self, rule_name: str, deal: Deal, now: int | None = None) -> None:
        now = int(time.time()) if now is None else now
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO notified VALUES (?,?,?,?,?,?)",
                            (rule_name, deal.key, now, deal.price_final, deal.ends_at, int(deal.upcoming)))

    @locked
    def forget(self, rule_name: str | None = None) -> int:
        with self.db:
            cur = (self.db.execute("DELETE FROM notified WHERE rule=?", (rule_name,)) if rule_name
                   else self.db.execute("DELETE FROM notified"))
        return cur.rowcount

    # ------------------------------------------------------------ activity log
    @locked
    def rename_rule(self, old: str, new: str) -> None:
        with self.db:
            self.db.execute("UPDATE OR REPLACE notified SET rule=? WHERE rule=?", (new, old))

    @contextlib.contextmanager
    def check_run(self):
        """One check (engine.scan): every line this thread writes inside belongs to it, so the 紀錄
        page can show the check as one card. Which check a line belongs to lives in its own table
        (event_runs, keyed like event_tags by the line's rowid and ts), so older versions can still
        write to events; their lines, and everything saved before checks were recorded, have no
        entry and are grouped by time when read (_group_events). Nothing is rewritten or removed."""
        outer = getattr(self._local, "run", None)
        if outer is None:
            with self.lock:   # a number no other check has: the time in ms, or one more than the last
                self._last_run = self._local.run = max(int(time.time() * 1000), self._last_run + 1)
        try:
            yield
        finally:
            self._local.run = outer

    @locked
    def log_event(self, level: str, kind: str, message: str, data: Any = None, tag: str | None = None) -> None:
        """One line on the 紀錄 page. tag: which filter it belongs to (EVENT_TAGS).
        Who decides: when kind alone tells (source, notify, steam), leave tag out and event_tag
        works it out. When it takes the message or the result (claim), the caller passes the tag
        it means; event_tag has to agree with it (it sorts the same line when read by an older
        database or a line written without a tag), which tests/test_activity_filter checks."""
        now = int(time.time())
        with self.db:
            cur = self.db.execute("INSERT INTO events(ts, level, kind, message, data) VALUES (?,?,?,?,?)",
                                  (now, level, kind, message,
                                   json.dumps(data, ensure_ascii=False, default=str) if data is not None else None))
            if "event_tags" in self.side:
                self.db.execute("INSERT OR REPLACE INTO event_tags VALUES (?,?,?)",
                                (cur.lastrowid, now, tag if tag in EVENT_TAGS else event_tag(level, kind, message, data)))
            run = getattr(self._local, "run", None)
            if "event_runs" in self.side:
                if run is not None:
                    self.db.execute("INSERT OR REPLACE INTO event_runs VALUES (?,?,?)", (cur.lastrowid, now, run))
                else:  # the rowid may be one an older version's line had: its check is not this line's
                    self.db.execute("DELETE FROM event_runs WHERE id=?", (cur.lastrowid,))
            # past KEEP_EVENTS: the lines and what the side tables say about them
            for table in ("events", *sorted(self.side)):
                self.db.execute(f"DELETE FROM {table} WHERE ts < ?", (now - KEEP_EVENTS,))

    @locked
    def events(self, limit: int = 200, show: str = "all", q: str = "", checks: bool = False) -> list[dict[str, Any]]:
        """The newest lines first. show: one of EVENT_FILTERS; q: words the message or a game
        name in it must contain (any case). Each line says which check it was part of: group is
        the same text for every line of one check, None for a line on its own (see _group_events).
        checks (the 紀錄 page): with a filter or a search, the other lines of the checks found come
        too (hit: False), so a check is summed up the same under every filter."""
        where, args = _event_where(show, q)
        if where and checks:
            return self._narrowed_events(limit, where, args)
        if where:
            rows = self.db.execute(f"SELECT ts, level, kind, message, data, tag, run FROM {self.tagged} {where} "
                                   "ORDER BY ts DESC, id DESC LIMIT ?", (*args, limit)).fetchall()
            return _with_data(_group_events([dict(r) for r in rows]))
        # Unfiltered, the list is a timeline of checks: read a little past the limit so the oldest
        # check is not cut in half (see _finish_last_check); a long one, up to FINISH_CHECK more.
        # The data of a line is read (JSON) only when it is sent.
        for extra in (self.FINISH_SOON, self.FINISH_CHECK):
            ask = limit + extra if limit > 0 else limit
            rows = self.db.execute(f"SELECT ts, level, kind, message, data, tag, run FROM {self.tagged} "
                                   "ORDER BY ts DESC, id DESC LIMIT ?", (ask,)).fetchall()
            evs = _group_events([dict(r) for r in rows])
            if not _check_goes_on(evs, limit, ask):
                break
        return _with_data(_finish_last_check(evs, limit, ask))

    FINISH_SOON = 20     # lines read past the limit to finish the oldest check (a check writes about 6)
    FINISH_CHECK = 200   # ... when that was not enough
    AROUND = 900         # seconds around an old line a filter found that are read to see the check it is in

    def _narrowed_events(self, limit: int, where: str, args: tuple) -> list[dict[str, Any]]:
        """events() with a filter or a search: the lines it finds (hit: True), and the other lines of
        the checks they are in (hit: False), so a check is grouped and summed up from all of it,
        the same as without the filter. Only those checks are read: a recorded one by its run, an
        old line's (no recorded run, grouped by time) from the lines around it, never from the
        filtered ones alone: AROUND seconds on either side, and further while lines of a check go
        on to the edge of what was read (a check that took longer than that is still read whole)."""
        hits = self.db.execute(f"SELECT id, ts, run FROM {self.tagged} {where} ORDER BY ts DESC, id DESC LIMIT ?",
                               (*args, limit)).fetchall()
        if not hits:
            return []
        found = {r["id"] for r in hits}
        cols = "id, ts, level, kind, message, data, tag, run"
        rows: dict[int, Any] = {}
        runs = sorted({r["run"] for r in hits if r["run"] is not None})
        for i in range(0, len(runs), 500):   # (SQLite takes a limited number of ? at once)
            part = runs[i:i + 500]
            for r in self.db.execute(f"SELECT {cols} FROM {self.by_run} WHERE run IN ({','.join('?' * len(part))})", part):
                rows[r["id"]] = r
        def read(lo: int, hi: int) -> list[Any]:
            got = self.db.execute(f"SELECT {cols} FROM {self.tagged} WHERE ts BETWEEN ? AND ?", (lo, hi)).fetchall()
            rows.update((r["id"], r) for r in got)
            return [r["ts"] for r in got if r["run"] is None and _of_a_check(dict(r))]
        for lo, hi in _spans([r["ts"] for r in hits if r["run"] is None], self.AROUND):
            old = more = read(lo, hi)
            while more and min(more) - lo <= GUESS_GAP:   # a check (guessed by time) may go on before lo
                more, lo = read(lo - self.AROUND, lo - 1), lo - self.AROUND
                old += more
            more = old
            while more and hi - max(more) <= GUESS_GAP:   # ... or after hi
                more, hi = read(hi + 1, hi + self.AROUND), hi + self.AROUND
        ordered = sorted(rows.values(), key=lambda r: (r["ts"], r["id"]), reverse=True)
        evs = _group_events([{**dict(r), "hit": r["id"] in found} for r in ordered])
        checks = {e["group"] for e in evs if e["hit"] and e["group"] is not None}
        return _with_data([e for e in evs if e["hit"] or e["group"] in checks])

    @locked
    def event_counts(self, q: str = "") -> dict[str, int]:
        """How many lines each filter shows, for the chips."""
        where, args = _event_where("all", q)
        out = dict.fromkeys(EVENT_FILTERS, 0)
        if where:
            return self._count_found(where, args, out)
        for r in self.db.execute(f"SELECT tag, (level = 'error' OR tag = 'failed') AS bad, COUNT(*) AS n FROM {self.tags_only} {where} "
                                 "GROUP BY tag, bad", args):
            out["all"] += r["n"]
            out["error"] += r["n"] if r["bad"] else 0  # same as EVENT_FILTERS["error"]
            if r["tag"] in out and r["tag"] not in ("all", "error", "scan"):
                out[r["tag"]] += r["n"]
        out["scan"] = self._count_checks(where, args)
        return out

    def _count_found(self, where: str, args: tuple, out: dict[str, int]) -> dict[str, int]:
        """event_counts for a search: the search (the slow part) runs once, over every line, and
        what it found is counted here, checks the way _count_checks does."""
        runs, last = set(), None
        for tag, bad, run, ts in self.db.execute(
                f"SELECT tag, (level = 'error' OR tag = 'failed'), run, ts FROM {self.tagged} {where} ORDER BY ts DESC", args):
            out["all"] += 1
            out["error"] += 1 if bad else 0
            if tag == "scan":
                if run is not None:
                    runs.add(run)
                else:
                    out["scan"] += 1 if last is None or last - ts > GUESS_GAP else 0
                    last = ts
            elif tag in out and tag not in ("all", "error"):
                out[tag] += 1
        out["scan"] += len(runs)
        return out

    def _count_checks(self, where: str, args: tuple) -> int:
        """How many checks the 「檢查」 filter shows (a check writes one line per source): the
        recorded ones (COUNT DISTINCT of their run), plus the older lines grouped by time the way
        _group_events does. 「tag = 'scan'」 comes first, so a search only looks at those lines."""
        cond = f"WHERE tag = 'scan' AND {where[len('WHERE '):]}" if where else "WHERE tag = 'scan'"
        n, old = 0, f"SELECT ts FROM {self.tags_only} {cond} ORDER BY ts DESC"
        if "event_runs" in self.side:
            n = self.db.execute(f"SELECT COUNT(DISTINCT r.run) FROM event_runs r JOIN {self.tags_only} e "
                                f"ON e.id = r.id AND e.ts = r.ts {cond}", args).fetchone()[0]
            old = (f"SELECT ts FROM {self.tags_only} e {cond} AND NOT EXISTS "
                   "(SELECT 1 FROM event_runs r WHERE r.id = e.id AND r.ts = e.ts) ORDER BY ts DESC")
        last = None
        for (ts,) in self.db.execute(old, args):
            if last is None or last - ts > GUESS_GAP:
                n += 1
            last = ts
        return n

    @locked
    def notified_keys(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for r in self.db.execute("SELECT rule, key FROM notified").fetchall():
            out.setdefault(r["key"], []).append(r["rule"])
        return out

    @locked
    def deal_meta(self) -> dict[str, dict[str, Any]]:
        rows = self.db.execute("SELECT key, first_seen, last_seen FROM deals WHERE active=1").fetchall()
        return {r["key"]: {"first_seen": r["first_seen"], "last_seen": r["last_seen"]} for r in rows}

    # ------------------------------------------------------------ kv cache
    @locked
    def get(self, k: str, max_age: float | None = None) -> Any:
        row = self.db.execute("SELECT v, ts FROM kv WHERE k=?", (k,)).fetchone()
        if row is None or (max_age is not None and time.time() - row["ts"] > max_age):
            return None
        return json.loads(row["v"])

    @locked
    def deal(self, key: str) -> Deal | None:
        row = self.db.execute("SELECT data FROM deals WHERE key=?", (key,)).fetchone()
        return _load(row["data"]) if row else None

    @locked
    def keys_like(self, pattern: str) -> list[str]:
        return [r["k"] for r in self.db.execute("SELECT k FROM kv WHERE k LIKE ?", (pattern,))]

    @locked
    def put(self, k: str, v: Any) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES (?,?,?)",
                            (k, json.dumps(v, ensure_ascii=False), int(time.time())))


# ------------------------------------------------------------ 紀錄 filters
# Every line has one tag; a filter is a tag, except 「失敗或錯誤」, which is every failed claim and
# every error line whatever it is about (a failed notification also shows under 通知).
EVENT_TAGS = ("claimed", "manual", "failed", "notify", "login", "scan", "other")
EVENT_FILTERS = {"all": ("", ()), "claimed": ("tag=?", ("claimed",)), "manual": ("tag=?", ("manual",)),
                 "error": ("(level=? OR tag=?)", ("error", "failed")), "notify": ("tag=?", ("notify",)),
                 "login": ("tag=?", ("login",)), "scan": ("tag=?", ("scan",))}


def tagged_sql(side: Iterable[str] = SIDE_TABLES, by_run: bool = False) -> str:
    """Every line with its tag (a line some other version wrote since the database was opened is
    sorted on the fly) and the check it was written in (run), when one was recorded for it.
    side: the side tables there are; without one, every tag is worked out / no line has a run.
    by_run: only the lines with a recorded check, read from event_runs (for WHERE run IN ...)."""
    side = set(side)
    tag = ("COALESCE(t.tag, neko_event_tag(e.level, e.kind, e.message, e.data))" if "event_tags" in side
           else "neko_event_tag(e.level, e.kind, e.message, e.data)")
    tags = " LEFT JOIN event_tags t ON t.id = e.rowid AND t.ts = e.ts" if "event_tags" in side else ""
    cols = f"SELECT e.rowid AS id, e.ts, e.level, e.kind, e.message, e.data, {tag} AS tag"
    if by_run:
        if "event_runs" not in side:
            return f"({cols}, NULL AS run FROM events e{tags} WHERE 0)"
        return f"({cols}, r.run AS run FROM event_runs r JOIN events e ON e.rowid = r.id AND e.ts = r.ts{tags})"
    run = "r.run" if "event_runs" in side else "NULL"
    return (f"({cols}, {run} AS run FROM events e{tags}"
            + (" LEFT JOIN event_runs r ON r.id = e.rowid AND r.ts = e.ts" if "event_runs" in side else "") + ")")


TAGGED = tagged_sql()   # with both side tables (Store.tagged is what one database has)
# manual / unsure / aborted, and the kind "epic" in event_tag: what Epic auto-claim and its sign-in
# wrote until they were removed. Nothing writes them now, but the lines stay for 60 days.
CLAIM_RESULT_TAGS = {"claimed": "claimed", "owned": "claimed", "skipped": "manual", "manual": "manual",
                     "unsure": "manual", "failed": "failed", "aborted": "failed"}


def event_tag(level: str, kind: str, message: str, data: Any = None) -> str:
    """Which 紀錄 filter a line belongs to, from what every version has written. Lines written
    now pass their tag; this also sorts the lines saved before tags existed."""
    if kind == "claim":
        results = [d.get("result") for d in data if isinstance(d, dict)] if isinstance(data, list) else []
        if results and results[0] is not None:
            if not isinstance(results[0], str):
                return "other"  # damaged: don't guess
            if results[0] in CLAIM_RESULT_TAGS:
                return CLAIM_RESULT_TAGS[results[0]]
        # 0.1.0's 「已自動領取 N 款」 has no result; 「自動領取：…」 errors have no data
        return {"info": "claimed", "warn": "manual"}.get(level, "failed")
    if kind == "notify":
        return "notify"
    if kind == "source":
        return "scan"
    if kind == "steam":
        return "login"  # signed in, or the sign-in stopped working
    if kind == "epic" and ("登入" in message or "登出" in message) and "結帳頁" not in message:
        return "login"
    return "other"


# ------------------------------------------------------------ 紀錄 timeline: one check, one card
GUESS_GAP = 120   # seconds: lines without a recorded check that follow each other this closely are one check


def _of_a_check(e: dict[str, Any]) -> bool:
    """A line without a recorded check: is it something a check writes (a source's result, a
    notification, an automatic claim, a rule's error) or something done by hand (signing in,
    a claim from the window, agreeing to Epic's notes)?"""
    kind, message = e.get("kind"), str(e.get("message") or "")
    return (kind in ("source", "notify", "rule") or (kind == "claim" and not message.startswith("手動領取"))
            or (kind == "epic" and e.get("tag") == "other" and ("結帳頁" in message or "下訂單" in message)))


def _group_events(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give every line (newest first) its group: "r<id>" for the check it was recorded in; for
    lines saved before checks were recorded (or written by an older version), "t<ts>" shared by
    lines of a check that are at most GUESS_GAP seconds apart, where ts is the newest of them;
    None for a line that stands on its own. Only adds the key: no line is dropped or reordered."""
    last_ts, group = None, None
    for e in rows:
        if e.get("run") is not None:
            e["group"] = f"r{e['run']}"
            continue
        if not _of_a_check(e):
            e["group"] = None
            continue
        if last_ts is None or last_ts - e["ts"] > GUESS_GAP:
            group = f"t{e['ts']}"
        last_ts = e["ts"]
        e["group"] = group
    return rows


def _with_data(evs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The lines to send, their data read from its JSON text (only theirs: the others are never parsed)."""
    for e in evs:
        e["data"] = _json(e["data"])
    return evs


def _spans(stamps: list[int], around: int) -> list[tuple[int, int]]:
    """The times within `around` seconds of any of these, as few spans as possible."""
    out: list[list[int]] = []
    for ts in sorted(stamps):
        if out and ts - around <= out[-1][1]:
            out[-1][1] = ts + around
        else:
            out.append([ts - around, ts + around])
    return [(a, b) for a, b in out]


def _cut_check(evs: list[dict[str, Any]], limit: int) -> tuple[Any, int, bool]:
    """The check the limit cuts: (its group, the index of its last line read, whether it may go on
    past what was read). That is the check of the last line within the limit that has one (lines on
    their own, like a sign-in during the check, don't end it); it may go on when nothing but lines
    on their own come after its last line. (None, -1, False) when no check is cut."""
    last = next((e.get("group") for e in reversed(evs[:limit]) if e.get("group") is not None), None)
    if last is None or len(evs) <= limit:
        return None, -1, False
    end = max(i for i, e in enumerate(evs) if e.get("group") == last)
    return last, end, all(e.get("group") is None for e in evs[end + 1:])


def _check_goes_on(evs: list[dict[str, Any]], limit: int, asked: int) -> bool:
    """The check the limit cuts may have more lines than were read."""
    return limit > 0 and len(evs) >= asked and _cut_check(evs, limit)[2]


def _finish_last_check(evs: list[dict[str, Any]], limit: int, asked: int) -> list[dict[str, Any]]:
    """The first `limit` lines (newest first), plus the rest of the check the limit cuts, so its
    card is whole. When the check may go on past what was read (`asked` lines were read and
    nothing but lines on their own come after it), it is left out instead: a card that says less
    than happened would be wrong. Lines on their own in between (a sign-in during the check) stay;
    nothing is reordered."""
    if len(evs) <= limit:
        return evs
    last, end, open_end = _cut_check(evs, limit)
    if last is None:
        return evs[:limit]
    if not open_end or len(evs) < asked:
        # lines on their own in between stay where they are; another check's would be a part of it
        return evs[:limit] + [e for e in evs[limit:end + 1] if e.get("group") in (last, None)]
    kept = [e for e in evs[:limit] if e.get("group") != last]
    return kept or evs[:limit]   # one check longer than everything read: show what there is


def _sql_event_tag(level: Any, kind: Any, message: Any, data: Any) -> str:
    """event_tag for SQL (neko_event_tag): whatever is in the row, an answer, never an error."""
    try:
        return event_tag(str(level or ""), str(kind or ""), str(message or ""), _json(data))
    except Exception:
        return "other"


def _event_where(show: str, q: str) -> tuple[str, tuple]:
    cond, args = EVENT_FILTERS.get(show, EVENT_FILTERS["all"])
    conds, args = ([cond] if cond else []), list(args)
    for word in (q or "").split()[:5]:
        like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        # the message, or a game listed under it: only the title of each item of the list, and only
        # when it is text; not urls, keys, technical details or anything nested deeper. A damaged
        # line reads as no games. (CASE, not AND: SQLite doesn't promise to test json_valid / the
        # type first, and json_type / json_extract fail on an item that is not an object.)
        conds.append("(message LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(data) "
                     "THEN CASE WHEN json_type(data) = 'array' THEN data ELSE '[]' END ELSE '[]' END) "
                     "WHERE (CASE WHEN type = 'object' THEN CASE WHEN json_type(value, '$.title') = 'text' "
                     "THEN json_extract(value, '$.title') END END) LIKE ? ESCAPE '\\'))")
        args += [like, like]
    return ("WHERE " + " AND ".join(conds) if conds else ""), tuple(args)


def _json(text: str | None) -> Any:
    try:
        return json.loads(text) if text else None
    except (ValueError, RecursionError):  # damaged, or nested too deep to read
        return None


def _load(data: str) -> Deal:
    """A saved deal, brought up to date with what newer versions store.
    0.1.0 saved Steam packages and bundles (they carry steam_included_appids) without the
    kind_rules_only flag, so until the next scan they would reach every rule: add it here."""
    from .rules import KIND_RULES_ONLY
    deal = Deal.from_dict(json.loads(data))
    if "steam_included_appids" in deal.extra and KIND_RULES_ONLY not in deal.extra:
        deal.extra[KIND_RULES_ONLY] = not deal.free_to_keep
    return deal
