"""Which giveaways may be claimed automatically: the user's choice of kinds, store-independent.

A deal's "labels" are stable keys for its tags and categories ("epic-tag:1216",
"epic-cat:addons"...). The user picks some; a deal is claimed only when it has at least
one picked label. Nothing picked = claim everything. Deals that don't pass are still
notified by the rules as usual, just not claimed.

Each store registers a labeler (registry.claim_labels) with:
  labels(deal) -> set[str]      the deal's label keys
  name(key) -> str              how a key reads on the settings page
  known() -> list[Known]        the labels always offered, in order, with their group
Epic's is in epic_claim/labels.py. The setting is auto_claim_<store>_tags.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

from . import registry
from .models import Deal

CATEGORY, GENRE, MORE = "category", "genre", "more"


@dataclass(frozen=True)
class Known:
    key: str
    group: str        # CATEGORY or GENRE
    hint: str = ""    # longer explanation, shown as a tooltip


def setting_key(store: str) -> str:
    return f"auto_claim_{store}_tags"


def normalize(value: Any) -> list[str]:
    """The setting as a list of non-empty strings: a single string is one item."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


def problems(settings: dict[str, Any]) -> list[str]:
    """Check every auto_claim_*_tags setting; turns a single string into a list in place."""
    out = []
    for key in [k for k in settings if k.startswith("auto_claim_") and k.endswith("_tags")]:
        value = settings[key]
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            out.append(f"{key} 必須是文字清單，例如 [\"epic-tag:1216\"]")
            value = []
        settings[key] = normalize(value)
    return out


def labeler(store: str):
    return registry.CLAIM_LABELS.get(store)


def labels(deal: Deal) -> set[str]:
    lab = labeler(deal.store)
    return lab.labels(deal) if lab else set()


def name(store: str, key: str) -> str:
    lab = labeler(store)
    return (lab.name(key) if lab else "") or key


def allows(deal: Deal, selected: Any) -> bool:
    """True when deal may be claimed: nothing selected, or it has one of the selected labels."""
    chosen = set(normalize(selected))
    return not chosen or bool(labels(deal) & chosen)


def options(store: str, deals: Iterable[Deal], selected: Any = (),
            countable: Callable[[Deal], bool] = lambda d: True) -> list[dict[str, Any]]:
    """Choices for the settings page, in display order:
    the store's known labels (categories, then genres, in the labeler's order), then picked
    labels it doesn't know (as genres), then labels only seen on current deals (group MORE).
    count = how many of this store's deals that pass `countable` carry the label."""
    lab = labeler(store)
    if lab is None:
        return []
    counts: dict[str, int] = {}
    for d in deals:
        if d.store == store and countable(d):
            for key in lab.labels(d):
                counts[key] = counts.get(key, 0) + 1
    out, seen = [], set()

    def add(key: str, group: str, hint: str = "") -> None:
        if key not in seen:
            seen.add(key)
            out.append({"key": key, "label": name(store, key), "group": group, "hint": hint,
                        "count": counts.get(key, 0)})
    known = list(lab.known())
    for k in known:
        if k.group == CATEGORY:
            add(k.key, CATEGORY, k.hint)
    for k in known:
        if k.group == GENRE:
            add(k.key, GENRE, k.hint)
    for key in normalize(selected):
        add(key, GENRE)
    for key in sorted(counts, key=lambda k: (-counts[k], k)):
        add(key, MORE)
    return out
