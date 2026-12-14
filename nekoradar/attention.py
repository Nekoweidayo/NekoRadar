"""「需要你處理」 on the 紀錄 page: the few things only the user can do.

Three kinds, all worked out from what is already saved (no list of its own to keep in step):
- a giveaway that could not be claimed automatically and is still free (the newest 紀錄 line about
  the game is a 「需要手動」 one, and the deal is still on);
- a Steam giveaway that is still free after automatic claiming tried as often as it will (the
  newest line about it is a failed one, and engine.auto_claim's record says it is out of tries);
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


def _reason(item: dict[str, Any], message: str) -> str:
    """Why: what the line saved as its reason (engine.log_claim). Lines from before that was saved
    only have it in the text: 「自動領取《X》（Steam）：略過。需要先擁有主程式」 → 「需要先擁有主程式」."""
    if isinstance(item.get("reason"), str) and item["reason"].strip():
        return item["reason"].strip()
    head, sep, rest = str(message or "").partition("）：")
    for lead in ("略過。", "改成手動領取。", "結果不確定。", "失敗。"):
        rest = rest.removeprefix(lead)
    rest = rest.strip()
    return rest if sep and rest else str(message or "")


def _manual_claims(store, now: float) -> list[dict[str, Any]]:
    """The newest claim line of every game, when it says the user has to do it and the giveaway
    is still on. Reads the lines directly (not Store.events) so a long list of checks can't push
    a claim out of reach."""
    with store.lock:
        rows = store.db.execute(
            f"SELECT ts, message, data, tag FROM {store.tagged} WHERE kind = 'claim' AND ts >= ? "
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
            out_of_tries = r["tag"] == "failed" and _out_of_tries(store, key)
            if r["tag"] != "manual" and not out_of_tries:
                continue  # claimed since, or another try is still to come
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
            if out_of_tries and (store.get(f"claim:{key}") or {}).get("ends_at") != ends:
                continue  # the tries were for an earlier giveaway of the game: this one starts over
            title = str(item.get("title") or deal.get("title") or "")
            url = item.get("url") or deal.get("url") or ""
            url = url if isinstance(url, str) else ""
            unsure = item.get("result") == "unsure"
            if out_of_tries:
                url = deal.get("url") or url   # the store page, to claim it there
            out.append({"id": f"claim:{key}", "ts": r["ts"], "kind": "claim",
                        "title": (f"《{title}》沒有自動領到" if out_of_tries else f"《{title}》不確定有沒有領到"
                                  if unsure else f"《{title}》要你自己領"),
                        "detail": _reason(item, r["message"]), "ends_at": ends,
                        "store": item.get("store") or deal.get("store") or "",
                        "action": "open_url" if url else "", "url": url,
                        # Epic's manual claims point at the checkout page, everything else at the store page
                        "action_label": "打開商店頁面" if not url or url == deal.get("url") else "打開領取頁面"})
    return out


def _out_of_tries(store, key: str) -> bool:
    """engine.auto_claim gave up on this giveaway for now: it is not claimed and every try is used."""
    from .engine import App
    mark = store.get(f"claim:{key}")
    return (isinstance(mark, dict) and not mark.get("done")
            and isinstance(mark.get("tries"), int) and mark["tries"] >= App.CLAIM_TRIES)


def _seen(store) -> dict[str, Any]:
    """What 「知道了」 was pressed on; anything else saved there (damaged) counts as nothing."""
    seen = store.get(DISMISSED_KEY)
    return seen if isinstance(seen, dict) else {}


def pending(store, steam=None, now: float | None = None) -> list[dict[str, Any]]:
    """What the user still has to do, the most urgent first (the sign-in, then the giveaway that
    ends soonest). steam: the SteamAccount, or None when there is none to ask."""
    now = time.time() if now is None else now
    seen = _seen(store)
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
        seen = {k: v for k, v in _seen(store).items()
                if isinstance(v, (int, float)) and now - v < KEEP_DISMISSED}
        seen[item_id[:300]] = int(now)
        store.put(DISMISSED_KEY, seen)
    return True
