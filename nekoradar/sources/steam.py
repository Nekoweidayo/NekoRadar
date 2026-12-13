"""Steam: store search, wishlist and a watch list of app ids.

Every Steam source only collects app ids; details (price, discount end,
reviews, tags, package id) come from one batched IStoreBrowseService/GetItems
call, so all three source types produce identical deals.
"""
from __future__ import annotations

import html
import json
import re
from typing import Any, Iterable

from .. import local_steam
from ..models import Deal
from ..net import HttpError
from ..registry import source
from ..rules import KIND_RULES_ONLY
from . import Context, Source

SEARCH = "https://store.steampowered.com/search/results/"
GET_ITEMS = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
TAG_LIST = "https://api.steampowered.com/IStoreService/GetTagList/v1/"
WISHLIST = "https://api.steampowered.com/IWishlistService/GetWishlist/v1/"
ASSETS = "https://shared.akamai.steamstatic.com/store_item_assets/"

APP_TYPES = {0: "game", 1: "demo", 2: "mod", 3: "video", 4: "dlc", 5: "guide", 6: "software",
             7: "video", 8: "series", 9: "episode", 10: "hardware", 11: "music", 12: "beta",
             13: "tool", 14: "advertising"}

STORE_URL = "https://store.steampowered.com/"
MAX_BUNDLES = 300  # bundles found through the games' purchase options, per scan

_ROW = re.compile(r'<a [^>]*?data-ds-appid="(\d+)"[^>]*>(.*?)</a>', re.S)
_OTHER_ROW = re.compile(r'<a [^>]*?data-ds-(package|bundle)id="(\d+)"', re.S)
_DISCOUNT = re.compile(r'data-discount="(\d+)"')
_FINAL = re.compile(r'data-price-final="(\d+)"')
_TITLE = re.compile(r'<span class="title">(.*?)</span>', re.S)


def _answer(data: Any, url: str) -> dict[str, Any]:
    """A Steam answer must be a JSON object. Valid JSON that is something else (null, a list: seen
    when Steam is busy) is as unusable as an empty answer, so it is the same HttpError ("bad_body"):
    the source fails like on any temporary error, or skips the request with skip_failed_pages."""
    if not isinstance(data, dict):
        raise HttpError(url, None, f"回應不是 JSON 物件（{type(data).__name__}）", kind="bad_body")
    return data


class SteamSource(Source):
    hosts = {"steampowered.com": "Steam", "steamcommunity.com": "Steam"}
    defaults = {"cc": "tw", "language": "tchinese", "review_scope": "all", "only_discounted": True,
                "bundles": True}
    schema = [
        {"key": "cc", "label": "地區", "type": "text", "help": "Steam 國家代碼，例如 tw、hk、us、jp"},
        {"key": "language", "label": "語言", "type": "select", "options": [
            ["tchinese", "繁體中文"], ["schinese", "簡體中文"], ["english", "英文"], ["japanese", "日文"], ["koreana", "韓文"]]},
        {"key": "review_scope", "label": "好評率怎麼算", "type": "select",
         "options": [["all", "所有語言的評價"], ["language", "只算上面這個語言的評價"]]},
        {"key": "only_discounted", "label": "只保留有打折的", "type": "bool"},
        {"key": "bundles", "label": "也找組合包特價", "type": "bool", "advanced": True,
         "help": "包含這些遊戲、而且正在特價的組合包"},
        {"key": "interval_minutes", "label": "檢查間隔（分鐘）", "type": "number", "help": "留空＝用「設定」裡的預設值"},
    ]

    # skip_failed_pages (not in the settings page; the price collector uses it): a request that
    # still fails after the retries (an HttpError) is skipped instead of failing the whole fetch:
    # a search page goes to failed_pages (SteamSearch.targets), a GetItems batch to failed_batches
    # (_details). After this many failures in a row Steam is down: the rest count as failed too,
    # without being asked for, and pages_stopped / batches_stopped says so (see stopped).
    # Any other exception is a bug and is raised as always.
    MAX_FAILED_IN_A_ROW = 5
    pages_stopped = False   # set by SteamSearch.targets; the other sources read no pages

    def __init__(self, name: str, cfg: dict[str, Any], ctx: Context):
        super().__init__(name, cfg, ctx)
        self._reset_batches()

    def _reset_batches(self) -> None:
        self.failed_batches: list[int] = []   # with skip_failed_pages: GetItems batches given up on
        self.batches_done = 0                 # batches read or given up on
        self.batches_stopped = False          # MAX_FAILED_IN_A_ROW batches in a row failed: the rest were not asked for

    @property
    def stopped(self) -> bool:
        """With skip_failed_pages: this fetch gave up early, on the search pages or the GetItems
        batches, because MAX_FAILED_IN_A_ROW requests in a row failed."""
        return self.pages_stopped or self.batches_stopped

    def app_ids(self) -> list[int]:
        raise NotImplementedError

    def targets(self) -> tuple[list[int], list[tuple[str, int]]]:
        """App ids, plus ("packageid" | "bundleid", id) rows found on the way (search pages list
        packages, e.g. a game + its DLC). Sources that only know app ids keep app_ids()."""
        return self.app_ids(), []

    def fetch(self) -> list[Deal]:
        # Progress: the search pages are the first 30 % of the work, game details most of the rest.
        self._reset_batches()
        self.step("搜尋特價", 0.0)
        ids, others = self.targets()
        bundles = self.cfg.get("bundles", True)
        deals, found = self._details(ids, find_bundles=bundles, label="讀取遊戲資料",
                                     span=(0.3, 0.85 if bundles else 1.0))
        if bundles:
            deals += self.details(others=others + found, label="讀取組合包", span=(0.85, 1.0))
        if self.cfg.get("only_discounted"):
            # A bundle's own fixed discount (always there) is not a sale; its games being on sale is.
            deals = [d for d in deals if d.discount_pct > 0 and d.extra.get("on_sale", True)]
        return deals

    # ---------------------------------------------------------------- helpers
    def tag_names(self) -> dict[int, str]:
        lang = self.cfg["language"]
        key = f"steam_tags:{lang}"
        cached = self.ctx.store.get(key, max_age=7 * 86400)
        if cached is None:
            try:
                data = self.ctx.http.get_json(TAG_LIST, {"language": lang})
                cached = {str(t["tagid"]): t["name"] for t in data["response"]["tags"]}
                self.ctx.store.put(key, cached)
            except Exception as e:  # tags are nice to have, never fatal
                self.log.warning("tag list unavailable: %s", e)
                cached = self.ctx.store.get(key) or {}
        return {int(k): v for k, v in cached.items()}

    def details(self, app_ids: Iterable[int] = (), others: Iterable[tuple[str, int]] = (),
                label: str = "", span: tuple[float, float] = (0.0, 1.0)) -> list[Deal]:
        """Deals for app ids, and for ("packageid" | "bundleid", id) pairs."""
        return self._details(app_ids, others, label=label, span=span)[0]

    def _details(self, app_ids: Iterable[int] = (), others: Iterable[tuple[str, int]] = (),
                 find_bundles: bool = False, label: str = "",
                 span: tuple[float, float] = (0.0, 1.0)) -> tuple[list[Deal], list[tuple[str, int]]]:
        """details(), and with find_bundles also the bundles on sale that contain these apps
        (from their purchase options), biggest discount first."""
        ids = [("appid", int(a)) for a in dict.fromkeys(app_ids)] \
            + list(dict.fromkeys((k, int(v)) for k, v in others))
        if not ids:
            return [], []
        tags = self.tag_names()
        deals: list[Deal] = []
        found: dict[int, int] = {}  # bundle id -> best combined discount seen
        batches = (len(ids) + 49) // 50
        in_a_row = 0
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            if label:
                n = i // 50
                self.step(f"{label}，第 {n + 1}/{batches} 批（共 {len(ids)} 款）", span[0] + (span[1] - span[0]) * n / batches)
            payload = {
                "ids": [{k: v} for k, v in chunk],
                "context": {"language": self.cfg["language"], "country_code": self.cfg["cc"].upper()},
                "data_request": {"include_basic_info": True, "include_tag_count": 20,
                                 "include_reviews": True, "include_assets": True,
                                 "include_all_purchase_options": True, "include_included_items": True},
            }
            try:
                data = _answer(self.ctx.http.get_json(GET_ITEMS, {"input_json": json.dumps(payload)}), GET_ITEMS)
                store_items = (data.get("response") or {}).get("store_items") or []
            except HttpError as e:
                if not self.cfg.get("skip_failed_pages"):
                    raise
                n = i // 50
                self.failed_batches.append(n)
                self.batches_done += 1
                in_a_row += 1
                self.log.warning("store item batch %d/%d (%d items) failed, skipped: %s", n + 1, batches, len(chunk), e)
                if in_a_row >= self.MAX_FAILED_IN_A_ROW:
                    self.failed_batches += range(n + 1, batches)
                    self.batches_done += batches - n - 1
                    self.batches_stopped = True
                    self.log.error("%d store item batches in a row failed; not trying the other %d",
                                   in_a_row, batches - n - 1)
                    break
                continue
            in_a_row = 0
            self.batches_done += 1
            for item in store_items:
                try:
                    deal = item_to_deal(item, tags, self.name, self.cfg["review_scope"])
                except (KeyError, TypeError, ValueError) as e:  # one odd item must not fail the whole scan
                    self.log.warning("skipped a store item Steam described oddly: %s", e)
                    continue
                if deal:
                    deals.append(deal)
                if not find_bundles:
                    continue
                for o in item.get("purchase_options") or []:
                    b = o.get("bundleid")
                    # discount_pct is the games' sale; bundle_discount_pct (always on) is not counted
                    if b and int(o.get("discount_pct") or 0) > 0:
                        pct = int(o.get("combined_discount_pct") or o.get("discount_pct") or 0)
                        found[int(b)] = max(found.get(int(b), 0), pct)
        # A hundred games on sale can be in 300+ bundles: keep the biggest discounts.
        best = sorted(found, key=lambda b: -found[b])[:MAX_BUNDLES]
        return deals, [("bundleid", b) for b in best]


def item_to_deal(item: dict[str, Any], tag_names: dict[int, str], source_name: str,
                 review_scope: str = "all") -> Deal | None:
    if item.get("success") != 1 or not item.get("visible", True):
        return None
    opt = item.get("best_purchase_option") or {}
    if not opt and not item.get("is_free"):
        return None  # not purchasable in this region
    group = {1: "sub", 2: "bundle"}.get(item.get("item_type") or 0)  # 0 = app
    if group and not str(item.get("id") or "").isdigit():
        return None  # a package or bundle without its id: nothing to link to or remember
    appid = None if group else item.get("appid") or item.get("id")
    final = int(opt.get("final_price_in_cents") or 0) / 100
    original = int(opt.get("price_before_bundle_discount") or opt.get("original_price_in_cents")
                   or opt.get("final_price_in_cents") or 0) / 100
    discount = int(opt.get("combined_discount_pct") or opt.get("discount_pct") or 0)
    if not discount and original > final > 0:
        discount = round(100 - final * 100 / original)
    if group:
        gid = int(item["id"])
        deal_id, url = f"{group}{gid}", STORE_URL + (item.get("store_url_path") or f"{group}/{gid}/")
    else:
        deal_id, url = str(appid), f"{STORE_URL}app/{appid}/"
    ends = [d.get("discount_end_date") for d in opt.get("active_discounts") or [] if d.get("discount_end_date")]
    reviews = item.get("reviews") or {}
    summary = (reviews.get("summary_language_specific") if review_scope == "language" else None) \
        or reviews.get("summary_filtered") or {}
    if not summary.get("review_count"):
        summary = {}  # "no reviews yet" is unknown, not 0 % positive
    assets = item.get("assets") or {}
    image = ""
    fmt = assets.get("asset_url_format")
    for k in ("header", "main_capsule", "small_capsule"):
        if fmt and assets.get(k):
            image = ASSETS + fmt.replace("${FILENAME}", assets[k])
            break
    if not image and group and item.get("included_appids"):
        # Some bundles have no art of their own (the store shows their games): use the first game's.
        image = f"{ASSETS}steam/apps/{int(item['included_appids'][0])}/header.jpg"
    basic = item.get("basic_info") or {}
    tag_ids = [t.get("tagid") for t in item.get("tags") or []] or item.get("tagids") or []
    currency = _currency(opt.get("formatted_final_price", ""))
    extra = {"steam_appid": appid, "steam_packageid": opt.get("packageid"),
             "steam_parent_appid": (item.get("related_items") or {}).get("parent_appid")}
    if group:
        extra["steam_included_appids"] = [int(a) for a in item.get("included_appids") or []]
        # Review counts of a bundle add up every game inside, so "top 10 by reviews" would be
        # all bundles: they only reach rules that ask for a type, unless they're a giveaway.
        extra[KIND_RULES_ONLY] = not (discount == 100 and original > 0)
    if group == "bundle":
        extra["steam_bundleid"] = gid
        extra["bundle_discount_pct"] = int(opt.get("bundle_discount_pct") or 0)
        extra["on_sale"] = int(opt.get("discount_pct") or 0) > 0  # the games in it are on sale
    return Deal(
        store="steam",
        id=deal_id,
        title=item.get("name") or f"App {appid}",
        url=url,
        image=image,
        kind="bundle" if group else APP_TYPES.get(item.get("type", 0), "other"),
        currency=currency,
        price_final=final,
        price_original=original,
        discount_pct=discount,
        free_to_keep=discount == 100 and original > 0,
        ends_at=min(ends) if ends else None,
        review_pct=summary.get("percent_positive"),
        review_count=summary.get("review_count"),
        review_label=summary.get("review_score_label", ""),
        tags=[tag_names[t] for t in tag_ids if t in tag_names],
        developers=[d["name"] for d in basic.get("developers") or [] if d.get("name")],
        publishers=[d["name"] for d in basic.get("publishers") or [] if d.get("name")],
        source=source_name,
        extra=extra,
    )


def item_info(http: Any, appid: int, cc: str = "tw", language: str = "tchinese") -> dict[str, Any] | None:
    """{"name", "parent_appid", "is_free"} of one store item; {} when Steam doesn't know it,
    None when Steam can't be reached (an outage must not read as "not free")."""
    payload = {"ids": [{"appid": int(appid)}], "context": {"language": language, "country_code": cc.upper()},
               "data_request": {"include_basic_info": True}}
    try:
        data = http.get_json(GET_ITEMS, {"input_json": json.dumps(payload)})
        items = (data.get("response") or {}).get("store_items") or []
    except Exception:
        return None
    if not items or items[0].get("success", 1) != 1:
        return {}
    return {"name": items[0].get("name") or "",
            "parent_appid": (items[0].get("related_items") or {}).get("parent_appid"),
            "is_free": bool(items[0].get("is_free"))}


def app_name(http: Any, appid: int, cc: str = "tw", language: str = "tchinese") -> str:
    """A game's store name, for messages. Falls back to the app id."""
    return (item_info(http, appid, cc, language) or {}).get("name") or f"AppID {appid}"


def _currency(formatted: str) -> str:
    m = re.match(r"\s*([^\d\s.,]+)", formatted or "")
    if not m:
        return ""
    sym = m.group(1)
    return {"NT$": "TWD", "$": "USD", "HK$": "HKD", "¥": "JPY", "€": "EUR", "£": "GBP",
            "₩": "KRW", "S$": "SGD", "RM": "MYR", "A$": "AUD", "CDN$": "CAD"}.get(sym, sym)


def parse_search_html(text: str) -> list[dict[str, Any]]:
    """App rows from a search results page (bundles/packages are skipped)."""
    rows = []
    for appid, body in _ROW.findall(text):
        disc = _DISCOUNT.search(body)
        final = _FINAL.search(body)
        title = _TITLE.search(body)
        rows.append({"appid": int(appid),
                     "discount_pct": int(disc.group(1)) if disc else 0,
                     "price_final": int(final.group(1)) / 100 if final else None,
                     "title": html.unescape(title.group(1).strip()) if title else ""})
    return rows


def parse_search_others(text: str) -> list[tuple[str, int]]:
    """Package and bundle rows of a search results page, as ("packageid" | "bundleid", id).
    A package of one single app is left out: that row is the app itself."""
    out = []
    for m in re.finditer(r'<a [^>]*?>', text):
        tag = m.group(0)
        hit = _OTHER_ROW.match(tag)
        if not hit:
            continue
        if re.search(r'data-ds-appid="\d+"', tag):
            continue
        out.append((f"{hit.group(1)}id", int(hit.group(2))))
    return out


@source("steam_search")
class SteamSearch(SteamSource):
    """Any Steam store search. `params` are passed to the search as-is, so
    everything the store search page can filter (specials, maxprice, tags,
    category1, os, supportedlang, term, sort_by...) works here."""
    label = "Steam 商店搜尋"
    description = "用 Steam 商店的搜尋條件找特價，例如特價中、免費、指定標籤。"
    defaults = {**SteamSource.defaults, "params": {"specials": 1}, "pages": 2, "page_size": 50}
    schema = [
        {"key": "params", "label": "搜尋條件", "type": "kv",
         "help": "會直接送給 Steam 商店搜尋。用上面的「常用」按鈕最簡單；進階用法：tags=標籤ID、term=關鍵字、maxprice=最高價格。"},
        {"key": "pages", "label": "抓幾頁（每頁 50 款）", "type": "number"},
    ] + SteamSource.schema

    def targets(self) -> tuple[list[int], list[tuple[str, int]]]:
        ids: list[int] = []
        others: list[tuple[str, int]] = []
        size = int(self.cfg["page_size"])
        pages = int(self.cfg["pages"])
        skip = bool(self.cfg.get("skip_failed_pages"))
        self.failed_pages: list[int] = []   # 0-based
        self.pages_done = 0                 # pages read or given up on
        self.pages_stopped = False          # MAX_FAILED_IN_A_ROW pages in a row failed: the rest were not asked for
        in_a_row = 0
        for page in range(pages):
            if page >= pages:  # shrunk to the real count below, and the last page was skipped
                break
            self.step(f"搜尋特價，第 {page + 1}/{pages} 頁", 0.3 * page / pages)
            params = {**self.cfg["params"], "cc": self.cfg["cc"], "l": self.cfg["language"],
                      "infinite": 1, "json": 1, "start": page * size, "count": size}
            try:
                data = _answer(self.ctx.http.get_json(SEARCH, params), SEARCH)
                rows = parse_search_html(data.get("results_html", ""))
            except HttpError as e:  # skip_failed_pages: see SteamSource.MAX_FAILED_IN_A_ROW
                if not skip:
                    raise
                self.failed_pages.append(page)
                self.pages_done += 1
                in_a_row += 1
                self.log.warning("search page %d/%d failed, skipped: %s", page + 1, pages, e)
                if in_a_row >= self.MAX_FAILED_IN_A_ROW:
                    self.failed_pages += range(page + 1, pages)
                    self.pages_done = pages
                    self.pages_stopped = True
                    self.log.error("%d search pages in a row failed; not trying the other %d",
                                   in_a_row, pages - page - 1)
                    break
                continue
            in_a_row = 0
            self.pages_done += 1
            ids += [r["appid"] for r in rows]
            others += parse_search_others(data.get("results_html", ""))
            if (page + 1) * size >= int(data.get("total_count") or 0) or not rows:
                break
            total = int(data.get("total_count") or 0)
            if total:  # fewer specials than asked for: the page count shown shrinks to the real one
                pages = min(pages, (total + size - 1) // size)
        return ids, others

    def app_ids(self) -> list[int]:
        return self.targets()[0]


@source("steam_terms")
class SteamTerms(SteamSource):
    """Searches Steam by name for each game a rule asks for, so a rule like
    "name contains Hollow Knight" works however far down the specials it is."""
    label = "Steam 指定遊戲"
    description = "用名稱搜尋 Steam 上正在特價的遊戲"
    defaults = {**SteamSource.defaults, "terms": [], "per_term": 25}
    schema = [{"key": "terms", "label": "名稱", "type": "list"}] + SteamSource.schema

    def targets(self) -> tuple[list[int], list[tuple[str, int]]]:
        ids: list[int] = []
        others: list[tuple[str, int]] = []
        terms = self.cfg.get("terms") or []
        for n, term in enumerate(terms):
            self.step(f"搜尋「{term}」（第 {n + 1}/{len(terms)} 個關鍵字）", 0.3 * n / len(terms))
            params = {"term": term, "specials": 1, "cc": self.cfg["cc"], "l": self.cfg["language"],
                      "infinite": 1, "json": 1, "start": 0, "count": int(self.cfg["per_term"])}
            data = _answer(self.ctx.http.get_json(SEARCH, params), SEARCH)
            ids += [r["appid"] for r in parse_search_html(data.get("results_html", ""))]
            others += parse_search_others(data.get("results_html", ""))
        return ids, others

    def app_ids(self) -> list[int]:
        return self.targets()[0]


def wishlist_account(steamid: Any, store: Any, detect: Any = None) -> dict[str, str] | None:
    """Whose wishlist a steam_wishlist source reads: {steamid, via, name}. via is "config" (a
    SteamID written in the settings), "signed_in" (the account signed in to NekoRadar) or "local"
    (the Steam client on this computer, for steamid = "auto" without a NekoRadar sign-in), or
    "invalid" (something in the settings that is neither "auto" nor a 17-digit SteamID64).
    None: "auto" and no account anywhere. The app shows the same answer the scan uses."""
    steamid = str(steamid or "").strip()
    if steamid != "auto":
        ok = len(steamid) == 17 and steamid.isdigit()
        return {"steamid": steamid, "via": "config" if ok else "invalid", "name": ""}
    st = store.get("steam:account") or {}
    if st.get("steamid"):
        return {"steamid": str(st["steamid"]), "via": "signed_in", "name": st.get("account_name") or ""}
    found = (detect or local_steam.detect)() or {}
    if found.get("steamid"):
        return {"steamid": str(found["steamid"]), "via": "local", "name": found.get("account_name") or ""}
    return None


@source("steam_wishlist")
class SteamWishlist(SteamSource):
    """A public wishlist (profile privacy: game details must be public)."""
    label = "Steam 願望清單"
    description = "公開的 Steam 願望清單（個人檔案的遊戲詳細資料需公開）"
    schema = [{"key": "steamid", "label": "SteamID64", "type": "text", "help": "17 位數字，個人檔案網址可查；填 auto 會用登入 NekoRadar 的帳號，沒登入就用這台電腦 Steam 用戶端的帳號"}] \
        + SteamSource.schema

    def app_ids(self) -> list[int]:
        who = wishlist_account(self.cfg.get("steamid", ""), self.ctx.store)
        if who is None:
            return []  # no account anywhere: nothing to do, not an error
        steamid = who["steamid"]
        if who["via"] == "invalid":
            raise ValueError("steam_wishlist 需要 17 位數的 steamid")
        data = _answer(self.ctx.http.get_json(WISHLIST, {"steamid": steamid}), WISHLIST)
        items = (data.get("response") or {}).get("items") or []
        if not items:
            self.log.warning("願望清單是空的，或個人檔案的遊戲詳細資料不是公開")
        return [i["appid"] for i in items if "appid" in i]


@source("steam_apps")
class SteamApps(SteamSource):
    """A fixed watch list of app ids."""
    label = "Steam 指定遊戲"
    description = "自己列出要追蹤的遊戲（AppID），可用來累積價格歷史"
    schema = [{"key": "appids", "label": "AppID 清單", "type": "numlist",
               "help": "商店網址 /app/ 後面的數字，用逗號分隔"}] + SteamSource.schema

    def app_ids(self) -> list[int]:
        return [int(a) for a in self.cfg.get("appids", [])]
