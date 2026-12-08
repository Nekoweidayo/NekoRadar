"""Deal: the one shape every source produces and every rule reads."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Deal:
    store: str                      # "steam" | "epic" | anything a plugin adds
    id: str                         # store-specific id, unique within the store
    title: str
    url: str = ""
    image: str = ""
    kind: str = "game"              # game | dlc | software | bundle | other
    currency: str = ""
    price_final: float | None = None     # in currency units (e.g. 287.0)
    price_original: float | None = None
    discount_pct: int = 0           # 0..100, 100 = free
    free_to_keep: bool = False      # paid game temporarily free to claim
    upcoming: bool = False          # offer has not started yet
    starts_at: int | None = None    # unix seconds
    ends_at: int | None = None      # unix seconds
    review_pct: int | None = None   # 0..100 positive
    review_count: int | None = None
    review_label: str = ""
    tags: list[str] = field(default_factory=list)
    developers: list[str] = field(default_factory=list)
    publishers: list[str] = field(default_factory=list)
    source: str = ""                # name of the source instance that found it
    sources: list[str] = field(default_factory=list)  # every source that found it (same scan / stored)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.store}:{self.id}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Deal":
        names = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in d.items() if k in names})

    def fields(self, now: float | None = None) -> dict[str, Any]:
        """Flat values rules and templates can use, computed ones included."""
        now = time.time() if now is None else now
        d = self.to_dict()
        d["key"] = self.key
        d["is_free"] = self.price_final == 0
        d["hours_left"] = None if self.ends_at is None else round((self.ends_at - now) / 3600, 1)
        d["saving"] = (None if self.price_final is None or self.price_original is None
                       else round(self.price_original - self.price_final, 2))
        d["price_text"] = format_price(self.price_final, self.currency)
        d["original_text"] = format_price(self.price_original, self.currency)
        d["ends_text"] = format_time(self.ends_at)
        d["starts_text"] = format_time(self.starts_at)
        d["tags_text"] = ", ".join(self.tags)
        for k, v in self.extra.items():
            d.setdefault(k, v)
        return d


def format_price(value: float | None, currency: str) -> str:
    if value is None:
        return "?"
    if value == 0:
        return "免費"
    text = f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{currency} {text}".strip()


def format_time(ts: int | None) -> str:
    if not ts:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
