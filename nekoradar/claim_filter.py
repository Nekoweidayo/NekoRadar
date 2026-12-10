"""Which giveaways may be claimed automatically: the user's tag choice, store-independent.

A deal's "labels" are stable keys for its tags and categories ("epic-tag:1216",
"epic-cat:addons", "steam-tag:Action"...). The user picks some of them; a deal is
claimed only when it has at least one picked label. Nothing picked = claim everything.
Deals that don't pass are still notified by the rules as usual, just not claimed.

Each store says how its deals map to labels (LABELERS) and what the labels are called
(label_name). Epic uses it now; Steam can register its own labeler later.
"""
from __future__ import annotations

from typing import Callable, Iterable

from .models import Deal

# Epic's genre tags as the storefront shows them. The free-games feed only gives the ids;
# ids not listed here still work, they are just shown as 「Epic 標籤 #id」.
EPIC_TAGS = {
    "1216": "動作", "1117": "冒險", "1298": "解謎", "1212": "競速", "1367": "角色扮演",
    "1210": "射擊", "1115": "策略", "1080": "生存", "1370": "單人", "1203": "多人",
}
# Platform tags say nothing about the kind of game: not offered as a choice.
EPIC_SKIP_TAGS = {"9547", "9548", "9549"}  # Windows, macOS
EPIC_CATEGORIES = {"games": "遊戲", "games/edition/base": "主程式（不含版本、DLC）",
                   "addons": "追加內容（DLC）", "bundles": "組合包"}


def epic_labels(deal: Deal) -> set[str]:
    ex = deal.extra or {}
    tags = {f"epic-tag:{t}" for t in ex.get("epic_tag_ids") or [] if str(t) not in EPIC_SKIP_TAGS}
    cats = {f"epic-cat:{c}" for c in ex.get("epic_categories") or [] if c in EPIC_CATEGORIES}
    return tags | cats


def steam_labels(deal: Deal) -> set[str]:
    return {f"steam-tag:{t}" for t in deal.tags}


LABELERS: dict[str, Callable[[Deal], set[str]]] = {"epic": epic_labels, "steam": steam_labels}


def labels(deal: Deal) -> set[str]:
    fn = LABELERS.get(deal.store)
    return fn(deal) if fn else set()


def label_name(key: str) -> str:
    kind, _, value = key.partition(":")
    if kind == "epic-tag":
        return EPIC_TAGS.get(value, f"Epic 標籤 #{value}")
    if kind == "epic-cat":
        return EPIC_CATEGORIES.get(value, value)
    return value


def allows(deal: Deal, selected: Iterable[str] | None) -> bool:
    """True when deal may be claimed: nothing selected, or it has one of the selected labels."""
    chosen = {str(s) for s in selected or [] if s}
    return not chosen or bool(labels(deal) & chosen)


def options(store: str, deals: Iterable[Deal], selected: Iterable[str] | None = ()) -> list[dict]:
    """Choices for the settings page: the store's known labels, every label seen on its current
    deals, and whatever is already selected; with how many current deals carry each.
    Categories first, then named tags, then tags known only by id."""
    counts: dict[str, int] = {}
    if store == "epic":
        counts.update({f"epic-cat:{c}": 0 for c in EPIC_CATEGORIES})
        counts.update({f"epic-tag:{t}": 0 for t in EPIC_TAGS})
    for d in deals:
        if d.store == store:
            for key in labels(d):
                counts[key] = counts.get(key, 0) + 1
    for key in selected or []:
        counts.setdefault(str(key), 0)

    def order(k: str) -> tuple:
        return (not k.startswith("epic-cat:"), "#" in label_name(k), label_name(k))

    return [{"key": k, "label": label_name(k), "count": counts[k]} for k in sorted(counts, key=order)]
