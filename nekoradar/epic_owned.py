"""Which Epic offers the user already has.

Epic gives third parties no way to read a library, so the list is kept on this PC. It has
two sections, filled by different sources, and one lookup over both:

  manual   offers the user marked 「我已經有了」, keyed by the real "<namespace>:<offer id>"
  library  catalog items of the account's library, as (namespace, catalog item id) pairs.
           Nothing in this module fills it; set_library() is the way in for a source that can.

Saved in the kv table under "epic:owned":
  {"v": 1,
   "manual":  {"<ns>:<offer>": {"title": str, "ts": int}},
   "library": {"ts": int, "items": {"<ns>": ["<catalog item id>", ...]}} | None}

A namespace is one product: the base game, its editions and its DLC share it, and a game
given away twice usually comes back as another offer in the same namespace. So the same
namespace with another offer is only "maybe": shown as 「可能已擁有」, still announced.

The feed's placeholder for an unannounced game (神秘遊戲) has ids of its own that go away when
the real game is published, so a placeholder can't be marked and is never owned or maybe.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Iterable

from .models import Deal

KV_KEY = "epic:owned"
VERSION = 1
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


def _items(deal: Deal) -> list[tuple[str, str]]:
    """The catalog items the offer contains, as the feed listed them: [(namespace, item id)]."""
    out = []
    for pair in deal.extra.get("epic_items") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and valid_id(pair[0]) and valid_id(pair[1]):
            out.append((pair[0], pair[1]))
    return out


class EpicOwned:
    """State lives in the Store's kv table, so every App instance (and the process a
    notification button starts) shares it."""

    def __init__(self, store):
        self.store = store

    # ------------------------------------------------ saved state
    def _state(self) -> dict[str, Any]:
        st = self.store.get(KV_KEY)
        if not isinstance(st, dict):
            st = {}
        manual = st.get("manual") if isinstance(st.get("manual"), dict) else {}
        lib = st.get("library") if isinstance(st.get("library"), dict) else None
        if lib is not None and not isinstance(lib.get("items"), dict):
            lib = None
        return {"v": VERSION, "manual": manual, "library": lib}

    def rev(self) -> str:
        """Changes whenever the list changes, so an open window knows to draw the deals again."""
        with self.store.lock:
            row = self.store.db.execute("SELECT ts FROM kv WHERE k=?", (KV_KEY,)).fetchone()
        st = self._state()
        return f'{row["ts"] if row else 0}:{len(st["manual"])}:{(st["library"] or {}).get("ts") or 0}'

    # ------------------------------------------------ manual marks
    def mark(self, deal: Deal, now: float | None = None) -> bool:
        """Remember that the user has this offer. False: it was marked already."""
        pair = ids(deal)
        if pair is None:
            raise ValueError("這個項目不能標記：它是還沒公布的神秘遊戲，或不是 Epic 的商品")
        key = f"{pair[0]}:{pair[1]}"
        with self.store.lock:  # read-merge-write in one go
            st = self._state()
            if key in st["manual"]:
                return False
            st["manual"][key] = {"title": deal.title, "ts": int(time.time() if now is None else now)}
            self.store.put(KV_KEY, st)
        return True

    def unmark(self, deal: Deal) -> bool:
        pair = ids(deal)
        if pair is None:
            return False
        with self.store.lock:
            st = self._state()
            if st["manual"].pop(f"{pair[0]}:{pair[1]}", None) is None:
                return False
            self.store.put(KV_KEY, st)
        return True

    def clear_manual(self) -> int:
        """Forget every manual mark; what a library source filled in stays. Returns how many."""
        with self.store.lock:
            st = self._state()
            n = len(st["manual"])
            if n:
                self.store.put(KV_KEY, {**st, "manual": {}})
        return n

    def manual(self) -> list[dict[str, Any]]:
        """The marks, newest first: [{key, title, ts}]."""
        rows = [{"key": k, "title": str((v or {}).get("title") or k), "ts": int((v or {}).get("ts") or 0)}
                for k, v in self._state()["manual"].items() if isinstance(v, dict)]
        return sorted(rows, key=lambda r: -r["ts"])

    # ------------------------------------------------ library (filled by a source that can read it)
    def set_library(self, items: Iterable[tuple[str, str]], now: float | None = None) -> int:
        """Replace the library section with these (namespace, catalog item id) pairs."""
        by_ns: dict[str, list[str]] = {}
        for ns, item in items:
            if valid_id(ns) and valid_id(item) and item not in by_ns.setdefault(ns, []):
                by_ns[ns].append(item)
        with self.store.lock:
            st = self._state()
            self.store.put(KV_KEY, {**st, "library": {"ts": int(time.time() if now is None else now),
                                                      "items": by_ns}})
        return sum(len(v) for v in by_ns.values())

    def clear_library(self) -> None:
        with self.store.lock:
            st = self._state()
            if st["library"] is not None:
                self.store.put(KV_KEY, {**st, "library": None})

    def library_info(self) -> dict[str, Any] | None:
        """{ts, count} of the library section, or None when no source filled it."""
        lib = self._state()["library"]
        if lib is None:
            return None
        return {"ts": int(lib.get("ts") or 0), "count": sum(len(v) for v in lib["items"].values() if isinstance(v, list))}

    # ------------------------------------------------ lookup
    def lookup(self, deal: Deal) -> Owned:
        pair = ids(deal)
        if pair is None:
            return Owned()
        ns, offer = pair
        st = self._state()
        if f"{ns}:{offer}" in st["manual"]:
            return Owned(OWNED, MANUAL)
        lib = st["library"]
        if lib is not None:
            have = {(n, i) for n, group in lib["items"].items() if isinstance(group, list) for i in group}
            inside = _items(deal)
            if inside:
                # The library says exactly which items the account has, so it decides alone:
                # all of the offer's items = owned, some (a bundle, a bigger edition) = maybe.
                got = sum(1 for it in inside if it in have)
                if got == len(inside):
                    return Owned(OWNED, LIBRARY)
                if got:
                    return Owned(MAYBE, LIBRARY)
            elif ns in lib["items"]:
                return Owned(MAYBE, LIBRARY)   # saved before the items were kept: only the namespace is known
        if any(k.split(":", 1)[0] == ns for k in st["manual"]):
            return Owned(MAYBE, MANUAL)
        return Owned()


def set_owned(store, deal: Deal, owned: bool = True) -> bool:
    """The user says they have (or, owned=False, don't have) this Epic offer. Writes one line on
    the 紀錄 page when something changed. Raises ValueError for what can't be marked."""
    book = EpicOwned(store)
    changed = book.mark(deal) if owned else book.unmark(deal)
    if changed:
        said = "標記為已擁有，之後不再通知" if owned else "取消已擁有的標記"
        store.log_event("info", "epic", f"《{deal.title}》（Epic）：{said}",
                        [{"key": deal.key, "title": deal.title, "url": deal.url, "store": "epic"}])
    return changed
