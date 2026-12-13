"""「需要你處理」 on the 紀錄 page: the few things only the user can do.

Two kinds, both worked out from what is already saved (no list of its own to keep in step):
- a giveaway that could not be claimed automatically and is still free (the newest 紀錄 line about
  the game is a 「需要手動」 one, and the deal is still on);
- a Steam sign-in that stopped working (steam_account's LOST_KEY).

「知道了」 is remembered in the database (kv DISMISSED_KEY: {id: the ts of the line that was seen}), so
it survives a restart. A newer line about the same game (the next giveaway of it, or another try
that needs the user again) is newer than what was seen and shows again. The Steam notice has its
own saved state (the Settings page's 「知道了」 clears the same one)."""
from __future__ import annotations

import json
import time
from typing import Any

DISMISSED_KEY = "attention:dismissed"
STEAM_LOST = "steam:lost"
LOOK_BACK = 30 * 86400      # a giveaway never lasts longer than this
KEEP_DISMISSED = 60 * 86400  # as long as the 紀錄 lines themselves are kept


def _reason(message: str) -> str:
    """「自動領取《X》（Epic）：需要登入 Epic」 → 「需要登入 Epic」; anything else as it is."""
    head, sep, rest = str(message or "").partition("）：")
    for lead in ("略過。", "改成手動領取。", "結果不確定。"):
        rest = rest.removeprefix(lead)
    rest = rest.strip()
    return rest if sep and rest else str(message or "")


def _manual_claims(store, now: float) -> list[dict[str, Any]]:
    """The newest claim line of every game, when it says the user has to do it and the giveaway
    is still on. Reads the lines directly (not Store.events) so a long list of checks can't push
    a claim out of reach."""
    from .store import TAGGED
    with store.lock:
        rows = store.db.execute(
            f"SELECT ts, message, data, tag FROM {TAGGED} WHERE kind = 'claim' AND ts >= ? "
            "ORDER BY ts DESC, id DESC LIMIT 500", (int(now - LOOK_BACK),)).fetchall()
        newest: dict[str, tuple[Any, dict[str, Any]]] = {}
        for r in rows:
            try:
                data = json.loads(r["data"]) if r["data"] else None
            except (ValueError, RecursionError):
                continue
            item = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None
            key = item.get("key") if item else None
            if isinstance(key, str) and key not in newest:
                newest[key] = (r, item)
        out = []
        for key, (r, item) in newest.items():
            if r["tag"] != "manual":
                continue  # claimed since, or failed for good
            row = store.db.execute("SELECT data, active FROM deals WHERE key=?", (key,)).fetchone()
            if row is None or not row["active"]:
                continue  # the giveaway is over: nothing left to do
            try:
                deal = json.loads(row["data"])
            except ValueError:
                continue
            ends = deal.get("ends_at")
            if ends and ends <= now:
                continue
            title = str(item.get("title") or deal.get("title") or "")
            url = item.get("url") or deal.get("url") or ""
            url = url if isinstance(url, str) else ""
            unsure = item.get("result") == "unsure"
            out.append({"id": f"claim:{key}", "ts": r["ts"], "kind": "claim",
                        "title": f"《{title}》不確定有沒有領到" if unsure else f"《{title}》要你自己領",
                        "detail": _reason(r["message"]), "ends_at": ends,
                        "store": item.get("store") or deal.get("store") or "",
                        "action": "open_url" if url else "", "url": url,
                        # Epic's manual claims point at the checkout page, everything else at the store page
                        "action_label": "打開商店頁面" if not url or url == deal.get("url") else "打開領取頁面"})
    return out


def pending(store, steam=None, now: float | None = None) -> list[dict[str, Any]]:
    """What the user still has to do, the most urgent first (the sign-in, then the giveaway that
    ends soonest). steam: the SteamAccount, or None when there is none to ask."""
    now = time.time() if now is None else now
    seen = store.get(DISMISSED_KEY) or {}
    items = [i for i in _manual_claims(store, now) if not (isinstance(seen.get(i["id"]), (int, float))
                                                          and seen[i["id"]] >= i["ts"])]
    items.sort(key=lambda i: (i["ends_at"] or float("inf"), -i["ts"]))
    lost = steam.lost() if steam is not None and not steam.logged_in else None
    if lost:
        who = lost.get("account_name") or ""
        items.insert(0, {"id": STEAM_LOST, "ts": lost.get("ts") or 0, "kind": "steam",
                         "title": f"Steam 登入已失效{f'：{who}' if who else ''}",
                         "detail": f"{lost.get('reason') or 'Steam 沒有說明原因'}。重新登入前不會自動領取",
                         "ends_at": None, "store": "steam", "action": "steam_login", "url": "",
                         "action_label": "重新登入"})
    return items


def dismiss(store, steam, item_id: str, now: float | None = None) -> bool:
    """「知道了」: don't show this one again. False when there is no such thing to dismiss."""
    now = time.time() if now is None else now
    item_id = str(item_id or "")
    if item_id == STEAM_LOST:
        if steam is None:
            return False
        steam.dismiss_lost()
        return True
    if not item_id.startswith("claim:"):
        return False
    with store.lock:
        seen = {k: v for k, v in (store.get(DISMISSED_KEY) or {}).items()
                if isinstance(v, (int, float)) and now - v < KEEP_DISMISSED}
        seen[item_id[:300]] = int(now)
        store.put(DISMISSED_KEY, seen)
    return True
