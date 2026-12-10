"""Epic Games Store: the public free-games promotions feed.

The feed lists the current and next free games plus some discounted titles
of the same storefront section. Epic's full catalogue search (GraphQL) sits
behind Cloudflare and refuses plain clients, so it is not used.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from ..models import Deal
from ..registry import source
from . import Source

FEED = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
FREE_PAGE = "https://store.epicgames.com/{locale}/free-games"
OFFER_KINDS = {"BASE_GAME": "game", "EDITION": "game", "DLC": "dlc", "ADD_ON": "dlc",
               "BUNDLE": "bundle", "OTHERS": "other", None: "game"}
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _ts(text: str | None) -> int | None:
    if not text:
        return None
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def _offer(block: dict[str, Any] | None) -> dict[str, Any] | None:
    for group in (block or []):
        for offer in group.get("promotionalOffers") or []:
            return offer
    return None


@source("epic_promotions")
class EpicPromotions(Source):
    label = "Epic 免費／促銷"
    description = "Epic 每週免費遊戲、下週預告，以及同頁的折扣遊戲"
    hosts = {"epicgames.com": "Epic"}
    defaults = {"country": "TW", "locale": "zh-Hant", "include_upcoming": True}
    schema = [
        {"key": "country", "label": "國家", "type": "text", "help": "例如 TW、HK、US"},
        {"key": "locale", "label": "語系", "type": "text", "help": "例如 zh-Hant、en-US"},
        {"key": "include_upcoming", "label": "也抓下週的免費遊戲預告", "type": "bool"},
        {"key": "interval_minutes", "label": "檢查間隔（分鐘）", "type": "number", "help": "留空＝用「設定」裡的預設值"},
    ]

    def fetch(self) -> list[Deal]:
        c = self.cfg
        data = self.ctx.http.get_json(FEED, {"locale": c["locale"], "country": c["country"],
                                             "allowCountries": c["country"]})
        return parse_feed(data, self.name, c["locale"], bool(c["include_upcoming"]))


def _slug(e: dict[str, Any]) -> str:
    for m in (e.get("catalogNs") or {}).get("mappings") or []:
        if m.get("pageType") == "productHome" and m.get("pageSlug"):
            return m["pageSlug"]
    for m in e.get("offerMappings") or []:
        if m.get("pageSlug"):
            return m["pageSlug"]
    slug = str(e.get("productSlug") or "").split("/")[0]
    return slug if _SLUG.fullmatch(slug) else ""


def _image(e: dict[str, Any]) -> str:
    imgs = {i.get("type"): i.get("url") for i in e.get("keyImages") or []}
    for t in ("OfferImageWide", "DieselStoreFrontWide", "featuredMedia", "Thumbnail", "OfferImageTall"):
        if imgs.get(t):
            return imgs[t]
    return ""


def tag_ids(raw) -> list[str]:
    """Feed tags [{"id": "1216"}, ...] -> ["1216", ...]; ids must be text or whole numbers."""
    out = []
    for t in raw if isinstance(raw, list) else []:
        tid = t.get("id") if isinstance(t, dict) else None
        if isinstance(tid, bool):
            continue
        if isinstance(tid, int) or (isinstance(tid, str) and tid.strip()):
            out.append(str(tid).strip())
    return out


def category_paths(raw) -> list[str]:
    """Feed categories [{"path": "games"}, ...] -> ["games", ...]; paths must be text."""
    return [c["path"] for c in (raw if isinstance(raw, list) else [])
            if isinstance(c, dict) and isinstance(c.get("path"), str) and c["path"]]


def parse_feed(data: dict[str, Any], source_name: str, locale: str, include_upcoming: bool) -> list[Deal]:
    elements = (((data.get("data") or {}).get("Catalog") or {}).get("searchStore") or {}).get("elements") or []
    deals = []
    for e in elements:
        promos = e.get("promotions") or {}
        active = _offer(promos.get("promotionalOffers"))
        upcoming = _offer(promos.get("upcomingPromotionalOffers"))
        offer, is_upcoming = (active, False) if active else (upcoming, True)
        if offer is None or (is_upcoming and not include_upcoming):
            continue
        setting = offer.get("discountSetting") or {}
        if setting.get("discountType", "PERCENTAGE") != "PERCENTAGE":
            continue
        # Epic's "discountPercentage" is the share of the price you still pay.
        pay_pct = int(setting.get("discountPercentage") if setting.get("discountPercentage") is not None else 100)
        total = (e.get("price") or {}).get("totalPrice") or {}
        dec = (total.get("currencyInfo") or {}).get("decimals")
        decimals = 2 if dec is None else int(dec)  # JPY / KRW have 0
        scale = 10 ** decimals
        original = (total.get("originalPrice") or 0) / scale
        final = (total.get("discountPrice") or 0) / scale
        if is_upcoming or final == original:
            final = round(original * pay_pct / 100, decimals)
        slug = _slug(e)
        url = f"https://store.epicgames.com/{locale}/p/{slug}" if slug else FREE_PAGE.format(locale=locale)
        seller = (e.get("seller") or {}).get("name")
        deals.append(Deal(
            store="epic",
            id=f"{e.get('namespace')}:{e.get('id')}",
            title=e.get("title") or "?",
            url=url,
            image=_image(e),
            kind=OFFER_KINDS.get(e.get("offerType"), "other"),
            currency=total.get("currencyCode", ""),
            price_final=final,
            price_original=original,
            discount_pct=100 - pay_pct,
            free_to_keep=pay_pct == 0,
            upcoming=is_upcoming,
            starts_at=_ts(offer.get("startDate")),
            ends_at=_ts(offer.get("endDate")),
            publishers=[seller] if seller else [],
            source=source_name,
            extra={"epic_slug": slug, "epic_namespace": e.get("namespace"), "epic_offer_id": e.get("id"),
                   "mystery": not slug and original == 0,
                   # genre tag ids and category paths, kept for reference (nothing filters on them now)
                   "epic_tag_ids": tag_ids(e.get("tags")),
                   "epic_categories": category_paths(e.get("categories"))},
        ))
    return deals
