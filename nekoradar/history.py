"""Price history from outside this PC, merged with what NekoRadar recorded itself.

- Shared history: files written twice a day by tools/price_collector.py (GitHub
  Actions) into the project's `price-data` branch. Read-only, no key needed.
- IsThereAnyDeal: optional. The user pastes their own API key (stored with
  DPAPI). Gives years of past prices. Only shown on this PC, never re-published.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

from . import secret
from .net import Http, HttpError

log = logging.getLogger("nekoradar.history")

SHARED_URL = "https://raw.githubusercontent.com/Nekoweidayo/NekoRadar/price-data"
ITAD = "https://api.isthereanydeal.com"
ITAD_STEAM_SHOP = 61   # GET /service/shops/v1: {"id": 61, "title": "Steam"}
ITAD_KEY = "itad:key"
DAY = 86400


def _point(ts: float, final: float, original: float | None, pct: int | None, src: str) -> dict[str, Any]:
    return {"ts": int(ts), "price_final": final, "price_original": original,
            "discount_pct": int(pct or 0), "src": src}


class History:
    def __init__(self, http: Http, store, settings: dict[str, Any]):
        # Someone is waiting with the window open: one quick try, no retries.
        self.http = Http(min_interval=0.2, timeout=8, retries=0) if isinstance(http, Http) else http
        self.store, self.settings = store, settings
        self._offline_until = 0.0

    def _online(self) -> bool:
        return time.monotonic() >= self._offline_until

    def _went_offline(self) -> None:
        self._offline_until = time.monotonic() + 300  # don't make every chart wait for 8 s

    # ------------------------------------------------------------ shared (GitHub)
    def shared(self, appid: int, cc: str, currency: str) -> list[dict[str, Any]]:
        if not self.settings.get("shared_history", True):
            return []
        cache_key = f"hist:shared:{cc}:{appid}"
        data = self.store.get(cache_key, max_age=6 * 3600)
        if data is None:
            if not self._online():
                return []
            base = str(self.settings.get("shared_history_url") or SHARED_URL).rstrip("/")
            try:
                data = self.http.get_json(f"{base}/steam/{cc}/{int(appid)}.json")
            except HttpError as e:
                if e.status != 404 and e.kind != "bad_body":  # bad_body: a damaged file, like none
                    log.info("shared history unavailable: %s", e)
                    if e.status is None:
                        self._went_offline()
                    return []
                data = {}  # not recorded yet (or not readable)
            except ValueError:
                data = {}
            self.store.put(cache_key, data)
        if not data or (data.get("currency") and currency and data["currency"] != currency):
            return []
        num = (int, float)
        return [_point(p[0], p[1], p[2], p[3], "shared") for p in (data.get("points") or [])[-5000:]
                if isinstance(p, list) and len(p) >= 4 and all(isinstance(x, num) and x >= 0 for x in p[:4])]

    # ------------------------------------------------------------ IsThereAnyDeal
    def itad_key(self) -> str | None:
        blob = self.store.get(ITAD_KEY)
        if not blob:
            return None
        try:
            return secret.unprotect(blob)
        except OSError:
            return None

    def set_itad_key(self, key: str | None) -> None:
        key = (key or "").strip()
        self.store.put(ITAD_KEY, secret.protect(key) if key else None)
        for k in self.store.keys_like("hist:itad:%"):
            self.store.put(k, None)

    def itad(self, appid: int, cc: str) -> list[dict[str, Any]]:
        key = self.itad_key()
        if not key:
            return []
        cache_key = f"hist:itad:{cc}:{appid}"
        rows = self.store.get(cache_key, max_age=DAY)
        if rows is None:
            if not self._online():
                return []
            rows = self._itad_fetch(key, appid, cc)
            if rows is None:
                return []
            self.store.put(cache_key, rows)
        return [_point(*r, "itad") for r in rows]

    def _itad_fetch(self, key: str, appid: int, cc: str) -> list[list] | None:
        try:
            auth = {"ITAD-API-Key": key}  # header, so the key never appears in a URL or log
            found = self.http.get_json(f"{ITAD}/games/lookup/v1", {"appid": int(appid)}, headers=auth)
            game = (found or {}).get("game") or {}
            if not found.get("found") or not game.get("id"):
                return []
            hist = self.http.get_json(f"{ITAD}/games/history/v2", {
                "id": game["id"], "country": cc.upper(), "shops": ITAD_STEAM_SHOP,
                "since": "2000-01-01T00:00:00Z"}, headers=auth)  # without `since` only 3 months
        except (HttpError, ValueError) as e:
            log.warning("IsThereAnyDeal: %s", e)
            if isinstance(e, HttpError) and e.status is None:
                self._went_offline()
            return None
        rows = []
        for h in hist or []:
            deal = h.get("deal") or {}
            price, regular = deal.get("price") or {}, deal.get("regular") or {}
            try:
                ts = datetime.fromisoformat(str(h["timestamp"]).replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if price.get("amount") is None:
                continue
            rows.append([ts.timestamp(), float(price["amount"]), regular.get("amount"), deal.get("cut") or 0])
        rows.sort(key=lambda r: r[0])
        return rows

    def check_itad_key(self, key: str) -> None:
        """Raise ValueError with a readable message if the key does not work."""
        try:
            self.http.get_json(f"{ITAD}/games/lookup/v1", {"appid": 620}, headers={"ITAD-API-Key": key.strip()})
        except HttpError as e:
            if e.status in (401, 403):
                raise ValueError("IsThereAnyDeal 不接受這個金鑰，請確認有沒有複製完整") from None
            raise ValueError(f"連不上 IsThereAnyDeal：{e}") from None

    # ------------------------------------------------------------ merge
    def merged(self, deal, local: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Own records + shared + IsThereAnyDeal, oldest first, one point per price change."""
        points = [{**p, "src": p.get("src", "local")} for p in local]
        appid = deal.extra.get("steam_appid") if deal.store == "steam" else None
        if appid:
            cc = str(self.settings.get("history_cc") or "tw").lower()
            points += self.shared(int(appid), cc, deal.currency)
            points += self.itad(int(appid), cc)
        points.sort(key=lambda p: p["ts"])
        out: list[dict[str, Any]] = []
        for p in points:
            if out and abs(p["ts"] - out[-1]["ts"]) < 6 * 3600 and p["price_final"] == out[-1]["price_final"]:
                continue  # the same change seen by two sources
            if out and p["price_final"] == out[-1]["price_final"] and p["discount_pct"] == out[-1]["discount_pct"]:
                continue  # no change
            out.append(p)
        return out

