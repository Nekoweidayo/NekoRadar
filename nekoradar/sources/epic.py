"""Epic Games Store: the public free-games promotions feed.

The feed lists the current and next free games plus some discounted titles
of the same storefront section. Epic's full catalogue search (GraphQL) sits
behind Cloudflare and refuses plain clients, so it is not used.
"""
from __future__ import annotations

import logging
import re
import urllib.parse
from datetime import datetime
from typing import Any

from ..models import Deal
from ..net import HttpError
from ..registry import source
from . import Source

FEED = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
FREE_PAGE = "https://store.epicgames.com/{locale}/free-games"
# The public page content of one product (no sign-in): its pages, each with the offer it sells.
CONTENT = "https://store-content.ak.epicgames.com/api/{locale}/content/products/{product}"
CONTENT_FALLBACK_LOCALE = "en-US"
TEST_SELLER = "Epic Dev Test Account"
VAULTED = "freegames/vaulted"
OFFER_KINDS = {"BASE_GAME": "game", "EDITION": "game", "DLC": "dlc", "ADD_ON": "dlc",
               "BUNDLE": "bundle", "OTHERS": "other", None: "game"}
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_ID = re.compile(r"[A-Za-z0-9]{1,64}")

log = logging.getLogger("nekoradar.source.epic")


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
        deals = parse_feed(data, self.name, c["locale"], bool(c["include_upcoming"]))
        for deal in deals:
            ex = deal.extra
            if ex.get("epic_placeholder") and ex.get("epic_product") and deal.free_to_keep and not deal.upcoming:
                found = resolve_offer(self.ctx.http, c["locale"], ex["epic_product"], ex.get("epic_page") or "")
                if found:
                    ex["epic_namespace"], ex["epic_offer_id"] = found
                    ex["epic_resolved"] = True
        return deals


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


def is_placeholder(e: dict[str, Any]) -> bool:
    """A stand-in entry (the holiday "mystery game" slots): it shows the giveaway's title and
    dates, but its namespace and id are not an offer anyone can check out. No single field says
    so, so at least two of these signs must agree: redeemable by code only, sold by Epic's test
    account, mapped to no store page, filed under the free-games vault."""
    signs = (e.get("isCodeRedemptionOnly") is True,
             (e.get("seller") or {}).get("name") == TEST_SELLER,
             not ((e.get("catalogNs") or {}).get("mappings") or e.get("offerMappings")),
             VAULTED in category_paths(e.get("categories")))
    return sum(signs) >= 2


def split_slug(product_slug) -> tuple[str, str]:
    """A feed productSlug -> (product, page): "skull-and-bones--deluxe-edition" ->
    ("skull-and-bones", "deluxe-edition"), "game/home" or "game" -> ("game", "").
    ("", "") when it isn't a slug (the unrevealed mystery games say "[]")."""
    text = product_slug if isinstance(product_slug, str) else ""
    product, sep, page = text.partition("--")
    if not sep:
        product, _, page = text.partition("/")
    if not _SLUG.fullmatch(product) or (page and not _SLUG.fullmatch(page)) or "--" in page:
        return "", ""
    return product, "" if page == "home" else page


def find_offer(content, page: str) -> tuple[str, str] | None:
    """(namespace, offer id) of one page in a product's public content; page "" = the product's
    home page. None when the page isn't there, sells no offer, or the answer has another shape."""
    if not isinstance(content, dict):
        return None
    pages = content.get("pages")
    for p in pages if isinstance(pages, list) else [content]:
        if not isinstance(p, dict):
            continue
        if page:
            hit = p.get("_slug") == page or str(p.get("_urlPattern") or "").endswith("/" + page)
        else:
            hit = p.get("type") == "productHome" or p.get("_slug") == "home"
        if not hit:
            continue
        offer = p.get("offer")
        if not isinstance(offer, dict) or offer.get("hasOffer") is False:
            return None
        ns, oid = offer.get("namespace"), offer.get("id")
        if isinstance(ns, str) and isinstance(oid, str) and _ID.fullmatch(ns) and _ID.fullmatch(oid):
            return ns, oid
        return None
    return None


def resolve_offer(http, locale: str, product: str, page: str) -> tuple[str, str] | None:
    """Ask Epic's public product content which offer a store page sells. None when it can't be
    told (not found, another shape, the network): the giveaway then goes to the user by hand."""
    if not _SLUG.fullmatch(product or ""):
        return None
    for loc in dict.fromkeys((locale, CONTENT_FALLBACK_LOCALE)):
        url = CONTENT.format(locale=urllib.parse.quote(str(loc), safe=""), product=product)
        try:
            content = http.get_json(url)
        except HttpError as e:
            if e.status == 404:   # no such product in this language: try the other one
                continue
            log.warning("Epic：查不到 %s 的商品內容（%s）", product, e.status or e.kind)
            return None
        except ValueError:        # not JSON
            log.warning("Epic：%s 的商品內容格式不對", product)
            return None
        found = find_offer(content, page)
        if found is None:
            log.warning("Epic：%s 的商品內容裡找不到可結帳的商品（頁面 %s）", product, page or "home")
        return found
    log.warning("Epic：沒有 %s 這個商品的內容頁", product)
    return None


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
        placeholder = is_placeholder(e)
        product, page = split_slug(e.get("productSlug")) if placeholder else ("", "")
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
            # A placeholder's namespace and id are not a real offer: they are left out, and
            # EpicPromotions.fetch looks the real ones up from the store page it points at.
            extra={"epic_slug": slug,
                   "epic_namespace": None if placeholder else e.get("namespace"),
                   "epic_offer_id": None if placeholder else e.get("id"),
                   "epic_placeholder": placeholder, "epic_product": product, "epic_page": page,
                   "mystery": not slug and original == 0,
                   # genre tag ids and category paths, kept for reference (nothing filters on them now)
                   "epic_tag_ids": tag_ids(e.get("tags")),
                   "epic_categories": category_paths(e.get("categories"))},
        ))
    return deals
