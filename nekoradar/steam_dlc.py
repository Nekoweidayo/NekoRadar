"""A Steam DLC whose base game the account doesn't have yet.

The one place that knows how to look the base game up and what to tell the user
about it. Auto-claim, the claim button and the deal drawer all use these words,
so the notification and the app can't drift apart.
"""
from __future__ import annotations

from typing import Any

from .steam_account import NeedsBaseGame

STORE_APP = "https://store.steampowered.com/app/{}/"


def _item_info(http: Any, appid: int, region: str) -> dict[str, Any] | None:
    from .config import LANG
    from .sources.steam import item_info
    return item_info(http, appid, region, LANG.get(region, ("english",))[0])


def parent_appid(http: Any, appid: int, region: str) -> int | None:
    """The base game of a DLC saved before deals kept that (None when unknown)."""
    parent = (_item_info(http, appid, region) or {}).get("parent_appid")
    return int(parent) if parent else None


def message(name: str, free: bool | None, auto_claim: bool = False) -> str:
    """What to do about a DLC whose base game is missing. free=None: Steam couldn't be asked, or
    didn't know the base game. auto_claim: whether NekoRadar will look again by itself."""
    if free is None:
        return (f"這是 DLC，要先有主程式（{name}）才能領，但現在連不上 Steam 或查不到資料，不知道主程式是不是免費。"
                "可以按「查看主程式」打開它的商店頁面：免費的話，按「先加入主程式」讓 Steam 用戶端加入收藏庫；"
                "不是免費的話，買了之後就能領"
                + ("。NekoRadar 下次檢查時會再查一次" if auto_claim else ""))
    if free:
        return (f"這是《{name}》的 DLC，要先有主程式才能領。《{name}》是免費遊戲，但 Steam 只讓 Steam 用戶端加入："
                "按「先加入主程式」，到 Steam 視窗按「安裝」或「開始遊戲」。主程式進了收藏庫，再按一次領取"
                + ("；開著自動領取，NekoRadar 下次檢查時會自己領" if auto_claim else ""))
    return (f"這是《{name}》的 DLC，你的收藏庫裡沒有主程式，Steam 不讓你領。主程式要付費："
            "按「查看主程式」打開它的商店頁面，買了之後就能領")


def lookup(http: Any, parent: int, region: str, auto_claim: bool = False) -> dict[str, Any]:
    """{appid, name, free, url, message} of a base game. free is None when Steam couldn't be
    reached or doesn't know the item: neither means "it costs money"."""
    info = _item_info(http, parent, region)
    name = (info or {}).get("name") or f"AppID {parent}"
    free = bool(info.get("is_free")) if info else None
    return {"appid": int(parent), "name": name, "free": free, "url": STORE_APP.format(int(parent)),
            "message": message(name, free, auto_claim)}


def needs_base_error(http: Any, parent: int, region: str, auto_claim: bool = False) -> NeedsBaseGame:
    b = lookup(http, parent, region, auto_claim)
    return NeedsBaseGame(b["message"], b["appid"], b["name"], b["free"])
