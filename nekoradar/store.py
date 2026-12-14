"""SQLite storage: current deals, price history, notification log, small cache."""
from __future__ import annotations

import functools
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from .models import Deal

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
CREATE TABLE IF NOT EXISTS epic_owned_manual (ns TEXT, offer TEXT, title TEXT, ts INTEGER, PRIMARY KEY (ns, offer));
CREATE TABLE IF NOT EXISTS epic_owned_library (ns TEXT, item TEXT, PRIMARY KEY (ns, item));
CREATE TABLE IF NOT EXISTS epic_owned_meta (k TEXT PRIMARY KEY, v INTEGER);
"""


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
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=timeout)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        with self.db:  # databases from before deal_sources existed
            if self.db.execute("SELECT 1 FROM deal_sources LIMIT 1").fetchone() is None:
                self.db.execute("INSERT OR IGNORE INTO deal_sources SELECT key, source FROM deals WHERE active=1")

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

    @locked
    def log_event(self, level: str, kind: str, message: str, data: Any = None) -> None:
        with self.db:
            self.db.execute("INSERT INTO events VALUES (?,?,?,?,?)",
                            (int(time.time()), level, kind, message,
                             json.dumps(data, ensure_ascii=False, default=str) if data is not None else None))
            self.db.execute("DELETE FROM events WHERE ts < ?", (int(time.time()) - 60 * 86400,))

    @locked
    def events(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM events ORDER BY ts DESC, rowid DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "data": json.loads(r["data"]) if r["data"] else None} for r in rows]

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


def _load(data: str) -> Deal:
    """A saved deal, brought up to date with what newer versions store.
    0.1.0 saved Steam packages and bundles (they carry steam_included_appids) without the
    kind_rules_only flag, so until the next scan they would reach every rule: add it here."""
    from .rules import KIND_RULES_ONLY
    deal = Deal.from_dict(json.loads(data))
    if "steam_included_appids" in deal.extra and KIND_RULES_ONLY not in deal.extra:
        deal.extra[KIND_RULES_ONLY] = not deal.free_to_keep
    return deal
