"""Epic's labels for the auto-claim kind choice (claim_filter): genre tags and categories.

The free-games feed gives tag ids only. The names below are the storefront's genre
filters (ids as listed by the third-party epicstore_api package, not an Epic document);
other ids still work and read as 「Epic 標籤 #id」.
"""
from __future__ import annotations

from ..claim_filter import CATEGORY, GENRE, Known
from ..models import Deal
from ..registry import claim_labels

CATEGORIES = {  # key: (short name, tooltip), in display order
    "games": ("遊戲", "所有遊戲（選了幾乎等於全部都領）"),
    "games/edition/base": ("主程式", "遊戲主程式，不含其他版本和 DLC"),
    "addons": ("DLC", "追加內容（DLC、擴充）"),
    "bundles": ("組合包", "多款遊戲或內容的組合包"),
}
TAGS = {  # display order: genres first, 單人／多人 last
    "1216": "動作", "1117": "冒險", "1367": "角色扮演", "1210": "射擊", "1115": "策略",
    "1298": "解謎", "1212": "競速", "1080": "生存", "1370": "單人", "1203": "多人",
}
SKIP_TAGS = {"9547", "9548", "9549"}  # Windows, macOS: say nothing about the kind of game


@claim_labels("epic")
class EpicLabels:
    def labels(self, deal: Deal) -> set[str]:
        ex = deal.extra or {}
        tags = ex.get("epic_tag_ids") if isinstance(ex.get("epic_tag_ids"), list) else []
        cats = ex.get("epic_categories") if isinstance(ex.get("epic_categories"), list) else []
        out = {f"epic-tag:{t}" for t in tags
               if isinstance(t, (str, int)) and not isinstance(t, bool) and str(t) and str(t) not in SKIP_TAGS}
        out |= {f"epic-cat:{c}" for c in cats if isinstance(c, str) and c in CATEGORIES}
        return out

    def name(self, key: str) -> str:
        kind, sep, value = key.partition(":")
        if not sep or not value:
            return key
        if kind == "epic-tag":
            return TAGS.get(value, f"Epic 標籤 #{value}")
        if kind == "epic-cat":
            return CATEGORIES[value][0] if value in CATEGORIES else value
        return key

    def known(self) -> list[Known]:
        return ([Known(f"epic-cat:{k}", CATEGORY, hint) for k, (_, hint) in CATEGORIES.items()]
                + [Known(f"epic-tag:{k}", GENRE) for k in TAGS])
