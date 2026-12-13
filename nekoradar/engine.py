"""One scan: fetch sources, store deals, match rules, send notifications."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from . import epic_claim, paths, registry, steam_dlc
from .config import Config, parse_quiet_hours
from .history import History
from .models import Deal
from . import net
from .net import Http, HttpError
from .notifiers import PartialSend, maybe_sent
from .rules import RuleError, sort_values
from .sources import PROGRESS, Context, Source
from .steam_account import NeedsBaseGame, SteamAccount, SteamError, SteamLoginLost
from .store import CLAIM_RESULT_TAGS, Store

log = logging.getLogger("nekoradar")


def friendly_error(e: Exception, notify: bool = False) -> str:
    """Plain words for the errors people actually see. notify: it failed sending a notification
    (a Discord webhook...), not asking a store. Status codes go to error_detail(), shown as a tooltip."""
    if isinstance(e, HttpError):
        # A notifier's address is the user's own (a webhook): its host name says nothing to them
        # and is not shown; only a service known by name (Discord) is named.
        who = (_known_service(e) or "接收端") if notify else _store_of(e)
        if notify and e.maybe_sent:
            return f"{unsure_reason(e, who)}，可能已經送到，為了不重複通知，這次不會再送"
        if e.status is None or e.status == 429 or e.status >= 500:
            return f"{http_reason(e, who, sending=notify)}，{'下次檢查時會再送一次' if notify else '稍後會自動再試'}"
        sp = " " if who[-1:].isascii() else ""
        if notify:
            return f"{who}{sp}拒絕了這則通知，請檢查這個通知管道的設定（例如 Webhook 網址是否正確）"
        return f"{who}{sp}拒絕了這次查詢，稍後會再試；一直這樣的話請回報"
    if isinstance(e, (KeyError, TypeError, AttributeError)):
        return f"商店回傳的資料格式和預期不同（{type(e).__name__}: {e}）"
    return str(e) or type(e).__name__


def unanswered_notice(name: str, e: Exception, rest_later: bool = False) -> str:
    """The 紀錄 line for a notification that may have arrived (notifiers.maybe_sent): not a plain
    failure, since sending it again could show it twice. rest_later: only one batch of several
    was unsure; the batches after it did not go out and are sent at the next check."""
    known = _known_service(e)   # "Discord"
    where = known or f"「{name}」的接收端"
    reason = unsure_reason(e, known or "接收端") if isinstance(e, HttpError) else str(e)
    what = ("這部分可能已經送到，為了不重複通知不會再送；其餘的下次檢查會補送" if rest_later
            else "可能已經送到，為了不重複通知，這次不會再送")
    pre, post = (" " if where[:1].isascii() else ""), (" " if where[-1:].isascii() else "")
    return f"用「{name}」通知時沒能確認有沒有送到：{reason}，{what}。可以到{pre}{where}{post}確認有沒有收到。"


def unsure_reason(e: HttpError, who: str) -> str:
    """Why a notification POST that may have arrived (e.maybe_sent) got no usable answer. Never
    "連不上": the connection was made and the request went out; what failed came after."""
    s = who + (" " if who[-1:].isascii() else "")
    if e.status is not None:
        return f"{s}伺服器暫時出錯"                      # only a 5xx is unsure
    if e.kind == "timeout":
        return f"超過 {e.after:g} 秒沒有回應" if e.after else "一直沒有回應"
    if e.kind == "bad_body":
        return f"{s}回傳的內容不完整或看不懂"
    return "連線在送出後中斷了"                          # reset, IncompleteRead, RemoteDisconnected, TLS cut off...


def error_detail(e: Exception) -> str:
    """The technical side of friendly_error, for a tooltip: "HTTP 403". Empty when there is none."""
    return http_detail(e) if isinstance(e, HttpError) else ""


def store_name(host: str) -> str:
    """"Steam" for store.steampowered.com: from what each source and notifier type declares it talks to."""
    hosts = {k: v for cls in [*registry.SOURCES.values(), *registry.NOTIFIERS.values()]
             for k, v in getattr(cls, "hosts", {}).items()}
    h = host.split(":")[0].lower()
    return next((v for k, v in hosts.items() if h == k or h.endswith("." + k)), host)


def _known_service(err: Exception) -> str:
    """"Discord" when the request went to a host some source or notifier type declares; else ""."""
    host = urllib.parse.urlsplit(getattr(err, "url", "") or "").hostname or ""
    name = store_name(host) if host else ""
    return name if name != host else ""


def _store_of(err: Exception, unknown: str = "商店") -> str:
    # hostname, not netloc: a webhook address may carry user:password@ (like net._short)
    host = urllib.parse.urlsplit(getattr(err, "url", "") or "").hostname or ""
    return (store_name(host) if host else "") or unknown


def http_reason(err: Exception, store: str = "", sending: bool = False) -> str:
    """Why a request failed, in everyday words: "Steam 伺服器忙線中". No status codes:
    those go to http_detail(), which the UI shows only as a tooltip. sending: the request sent a
    notification (a 429 limits how often one may send, not how often one may ask)."""
    store = store or _store_of(err)
    s = store + (" " if store[-1:].isascii() else "")      # 「Steam 伺服器」, 「商店伺服器」
    status = getattr(err, "status", None)
    if status is None:
        if getattr(err, "kind", "") == "bad_body":
            return f"{s}回傳的內容不完整或看不懂"
        if getattr(err, "kind", "") == "connect_timeout":
            return f"{s}一直沒有接受連線（可能是網路或防火牆問題）"
        if getattr(err, "kind", "") == "timeout":
            after = getattr(err, "after", None)
            return f"{s}回應很慢（超過 {after:g} 秒沒有回應）" if after else f"{s}回應很慢"
        return f"連不上{' ' if store[:1].isascii() else ''}{store}（可能是網路問題）"
    if status == 429:
        return f"{s}限制了短時間內的{'傳送' if sending else '查詢'}次數"
    if status == 503:
        return f"{s}伺服器忙線中"
    if status == 504:
        return f"{s}伺服器回應太慢"
    return f"{s}伺服器暫時出錯"


def http_detail(err: Exception) -> str:
    """The technical side of http_reason, for a tooltip: "HTTP 503", "連線逾時"."""
    status = getattr(err, "status", None)
    if status is not None:
        return f"HTTP {status}"
    kind = getattr(err, "kind", "")
    return ("連線逾時" if kind == "timeout" else "建立連線逾時" if kind == "connect_timeout"
            else "回應不是 JSON" if kind == "bad_body" else f"連線失敗：{err}")


def http_advice(err: Exception) -> str:
    """Does the user need to do anything while NekoRadar retries? Only when it may be their network."""
    if getattr(err, "status", None) is not None:
        return "不用做任何事"
    kind = getattr(err, "kind", "")
    if kind == "connect_timeout":
        return "如果一直這樣，請檢查這台電腦的網路"
    if kind not in ("timeout", "bad_body"):
        return "如果一直連不上，請檢查這台電腦的網路"
    return "不用做任何事"


def _detail(e: Exception) -> dict[str, str] | None:
    """An event's data for the 紀錄 page: the technical detail, shown as a tooltip."""
    return {"detail": error_detail(e)} if error_detail(e) else None


def _wait_reason(host: str, err: Exception) -> str:
    """Why a retry waits: "Steam 伺服器忙線中". The UI adds the countdown."""
    return http_reason(err, store_name(host))


@dataclass
class ScanReport:
    fetched: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    matched: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    sent: dict[str, int] = field(default_factory=dict)
    held: bool = False
    claimed: list[str] = field(default_factory=list)   # titles added to the Steam / Epic library
    steam_lost: str = ""   # set when this scan found the Steam sign-in no longer works
    notes: dict[str, str] = field(default_factory=dict)  # worth saying, but not errors (shown plainly)
    details: dict[str, str] = field(default_factory=dict)  # errors' technical side: "HTTP 403"

    def fail(self, key: str, e: Exception, notify: bool = False) -> str:
        """Record e under key (in plain words, and its technical detail); returns the plain words."""
        self.errors[key] = friendly_error(e, notify)
        if error_detail(e):
            self.details[key] = error_detail(e)
        return self.errors[key]


class App:
    def __init__(self, config: Config, http: Http | None = None, store: Store | None = None):
        self.config = config
        s = config.settings
        self.http = http or Http(min_interval=float(s["request_interval_seconds"]))
        self.store = store or Store(paths.db_file(config.resolve(s["data_dir"])))
        self.ctx = Context(self.http, self.store, s)
        self.sources: dict[str, Source] = {
            name: registry.SOURCES[c["type"]](name, c, self.ctx)
            for name, c in config.sources.items() if c.get("enabled", True)}
        self.notifiers = {name: registry.NOTIFIERS[c["type"]](name, c, self.http, config.base)
                          for name, c in config.notifiers.items() if c.get("enabled", True)}
        self.steam = SteamAccount(self.store)
        self.epic = epic_claim.EpicClaimer(self.store, s, data_dir=config.resolve(s["data_dir"]))
        # The desktop app sets this: only then may Edge start or a browser tab open (not from the CLI).
        self.interactive = False
        self.history = History(self.http, self.store, s)
        self._owned: tuple[float, set[int] | None] = (0.0, None)
        self._batch: dict[str, list] | None = None

    # ------------------------------------------------------------ helpers
    def due_at(self, name: str) -> float:
        """When this source should run next. After a failure: 5 min, 10, 20... up to its interval."""
        interval = self.sources[name].interval_minutes * 60
        last = self.store.get(f"last_run:{name}") or 0
        fail = self.store.get(f"fail:{name}") or {}
        if fail.get("ts", 0) > last:
            return fail["ts"] + min(interval, 300 * 2 ** min(int(fail.get("count", 1)) - 1, 10))
        return last + interval

    def due(self, name: str, now: float) -> bool:
        return now >= self.due_at(name)

    def next_due_in(self, now: float) -> float:
        waits = [max(0.0, self.due_at(n) - now) for n in self.sources]
        return min(waits) if waits else 3600

    def in_quiet_hours(self, now: float) -> bool:
        span = parse_quiet_hours(self.config.settings["quiet_hours"])
        if not span:
            return False
        t = datetime.fromtimestamp(now)
        m = t.hour * 60 + t.minute
        a, b = span
        return a <= m < b if a <= b else (m >= a or m < b)

    def ignored(self, deal: Deal) -> bool:
        s = self.config.settings
        if deal.key in s["ignore"]:
            return True
        rx = s["ignore_title_regex"]
        return bool(rx and re.search(rx, deal.title, re.IGNORECASE))

    def values(self, deal: Deal) -> dict[str, Any]:
        v = deal.fields()
        history = self.store.price_history(deal.key)
        prices = [h["price_final"] for h in history if h["price_final"] is not None]
        v["history_low"] = min(prices) if prices else None
        v["history_points"] = len(history)
        # Only meaningful once this PC has seen the price change at least once.
        v["at_history_low"] = (len(prices) > 1 and deal.price_final is not None
                               and deal.price_final <= min(prices))
        owned = self.owned_apps() if deal.store == "steam" else None
        appid = deal.extra.get("steam_appid")
        v["owned"] = None if owned is None or not appid else int(appid) in owned
        inside = deal.extra.get("steam_included_appids")
        if inside:  # a package or bundle: how many of its games are already in the library
            v["included_count"] = len(inside)
            v["owned_count"] = None if owned is None else sum(1 for a in inside if int(a) in owned)
            if owned is not None:
                v["owned"] = v["owned_count"] == len(inside)
        parent = deal.extra.get("steam_parent_appid")
        # A DLC whose base game the signed-in account lacks: the app offers "add the base game first".
        v["needs_base"] = int(parent) if parent and owned is not None and int(parent) not in owned else None
        return v

    def owned_apps(self) -> set[int] | None:
        """Steam apps in the signed-in library (cached; None when not signed in)."""
        ts, apps = self._owned
        if time.monotonic() - ts > 20:
            apps = self.steam.cached_owned_apps()
            self._owned = (time.monotonic(), apps)
        return apps

    # ------------------------------------------------------------ Steam auto-claim
    def claimable(self) -> list[Deal]:
        return [d for d in self.store.active_deals(self.sources)
                if d.store == "steam" and d.free_to_keep and not d.upcoming and d.price_final == 0
                and d.extra.get("steam_packageid") and not self.ignored(d)]

    def claim_one(self, deal: Deal) -> bool:
        if not (deal.store == "steam" and deal.free_to_keep and deal.price_final == 0
                and deal.extra.get("steam_packageid")):
            raise SteamError("只有 Steam 限時免費的遊戲可以領取")
        appid = deal.extra.get("steam_appid")
        parent = deal.extra.get("steam_parent_appid")
        if "steam_parent_appid" not in deal.extra and deal.kind == "dlc" and appid:
            parent = steam_dlc.parent_appid(self.http, int(appid), self._region())  # saved before this was kept
        if parent and int(parent) not in self.steam.owned()["apps"]:
            # The user may have just added it in the Steam client: look again before refusing.
            if int(parent) not in self.steam.owned(refresh=True)["apps"]:
                self._owned = (0.0, None)
                raise steam_dlc.needs_base_error(self.http, int(parent), self._region(), self._auto_claim())
        ok = self.steam.claim(int(deal.extra["steam_packageid"]), int(appid) if appid else None)
        self._owned = (0.0, None)
        return ok

    CLAIM_RESULTS = {"claimed": ("info", "成功，已加入 Steam 收藏庫"), "owned": ("info", "已經擁有，不用領取"),
                     "skipped": ("warn", "略過。"), "failed": ("error", "失敗。")}

    @staticmethod
    def claim_error(e: Exception) -> str:
        """Why a claim failed on something other than Steam's own refusal, in plain words, also when
        the exception says nothing (ConnectionError())."""
        if str(e) or isinstance(e, HttpError):
            return friendly_error(e)
        if isinstance(e, (ConnectionError, TimeoutError, OSError)):
            return "連不上 Steam（可能是網路問題），稍後會自動再試"
        return "Steam 沒有說明原因"

    def log_claim(self, deal: Deal, result: str, reason: str = "", manual: bool = False) -> None:
        """One line on the 紀錄 page per claim: 「自動領取《名稱》（Steam）：成功，已加入 Steam 收藏庫」.
        result: claimed / owned / skipped / failed; reason says why for the last two, in plain words.
        Names only the game and the store, never the Steam account. Never raises: a 紀錄 line that
        can't be written must not stop the claims after it."""
        try:
            self._log_claim(deal, result, reason, manual)
        except Exception:
            log.exception("could not log the claim of %s", deal.key)

    def _log_claim(self, deal: Deal, result: str, reason: str, manual: bool) -> None:
        level, said = self.CLAIM_RESULTS[result]
        store = {"steam": "Steam", "epic": "Epic"}.get(deal.store, deal.store)
        how = "手動" if manual else "自動"
        text = f"{how}領取《{deal.title}》（{store}）：{said}{reason if result in ('skipped', 'failed') else ''}"
        self.store.log_event(level, "claim", text, [{"key": deal.key, "title": deal.title, "url": deal.url,
                                                    "store": deal.store, "result": result, "how": how}],
                             tag=CLAIM_RESULT_TAGS[result])

    def _auto_claim(self) -> bool:
        return bool(self.config.settings.get("auto_claim_steam")) and self.steam.logged_in

    def _region(self) -> str:
        return str(self.config.settings.get("region") or "tw")

    def base_game(self, deal: Deal) -> dict[str, Any] | None:
        """The missing base game of a DLC, for the drawer: {appid, name, free, url, message};
        free is None when Steam couldn't be asked."""
        parent = deal.extra.get("steam_parent_appid")
        return steam_dlc.lookup(self.http, int(parent), self._region(), self._auto_claim()) if parent else None

    def auto_claim(self, report: ScanReport, held: bool, now: float | None = None) -> set[str]:
        """Add every free-to-keep Steam giveaway to the signed-in account."""
        if not self.config.settings.get("auto_claim_steam") or not self.steam.logged_in:
            return set()
        todo = self.claimable()
        if not todo:
            return set()
        try:
            own = self.steam.owned(refresh=True)
        except SteamLoginLost:
            self.check_steam_login(report, held, now)  # tell the user now, once
            return set()
        except SteamError as e:
            report.errors["steam"] = str(e)
            self.store.log_event("error", "claim", f"自動領取：{e}", tag="failed")
            return set()
        got, failed = [], []
        for d in todo:
            appid = d.extra.get("steam_appid")
            now = time.time() if now is None else now
            mark = self.store.get(f"claim:{d.key}") or {}
            if (appid and int(appid) in own["apps"]) or int(d.extra["steam_packageid"]) in own["packages"]:
                if not mark.get("done") or mark.get("ends_at") != d.ends_at:  # say so once per giveaway
                    self.store.put(f"claim:{d.key}", {"done": True, "owned": True, "ts": now, "ends_at": d.ends_at})
                    self.log_claim(d, "owned")
                continue
            if mark.get("ends_at") != d.ends_at or now - mark.get("ts", 0) > 12 * 3600:
                if mark.get("ends_at") != d.ends_at:
                    mark = {}
                elif not mark.get("done"):  # retry after 12 h, but keep "waiting for the base game"
                    mark = {k: mark[k] for k in ("wait_base", "told", "ends_at") if k in mark}
            if mark.get("done") or mark.get("tries", 0) >= 3:
                continue
            wait = mark.get("wait_base")
            # What the user was told about the base game: free / paid / unknown. A record from 0.1.0
            # has no "told", and 0.1.0 called the base game paid whenever Steam couldn't be reached:
            # ask once more ("legacy") and correct it if the base game turns out to be free. While
            # Steam can't be asked, such a record stays "legacy_unknown": still only "free" is news.
            told = mark.get("told") or ("legacy" if wait else None)
            legacy = told in ("legacy", "legacy_unknown")
            if wait and int(wait) not in own["apps"] and told not in ("unknown", "legacy", "legacy_unknown"):
                continue  # still waiting for the user to add the base game; nothing to ask Steam
            try:
                ok = self.claim_one(d)
                err = ""
            except SteamLoginLost:
                self.check_steam_login(report, held, now)  # not this giveaway's fault: stop, tell once
                break
            except NeedsBaseGame as e:
                # Not a failed try: it works as soon as the base game is in the library.
                answer = "unknown" if e.free is None else "free" if e.free else "paid"
                self.store.put(f"claim:{d.key}", {"done": False, "tries": mark.get("tries", 0),
                                                  "ts": mark.get("ts") or now, "ends_at": d.ends_at,
                                                  "wait_base": e.appid,
                                                  "told": "legacy_unknown" if legacy and answer == "unknown" else answer})
                report.errors[f"claim:{d.title}"] = str(e)
                # Say so once, then wait quietly. If Steam couldn't be asked the first time,
                # the real answer (free or paid) follows as soon as Steam answers.
                if not wait or (told == "unknown" and answer != "unknown") or (legacy and answer == "free"):
                    self.log_claim(d, "skipped", str(e))
                    failed.append({**self.values(d), "rule": "自動領取失敗", "claim_error": str(e)})
                continue
            except SteamError as e:
                ok, err = False, str(e)
            except Exception as e:  # e.g. a dropped connection: count it as a failed try, go on
                log.warning("claim %s: %s", d.key, e)
                ok, err = False, self.claim_error(e)
            if ok:
                got.append(d)
                self.store.put(f"claim:{d.key}", {"done": True, "tries": mark.get("tries", 0) + 1,
                                                  "ts": now, "ends_at": d.ends_at})
                self.log_claim(d, "claimed")
            else:
                self.store.put(f"claim:{d.key}", {"done": False, "tries": mark.get("tries", 0) + 1,
                                                  "ts": mark.get("ts") or now, "ends_at": d.ends_at})
                report.errors[f"claim:{d.title}"] = err
                self.log_claim(d, "failed", err or "Steam 沒有說明原因")
                if not mark.get("tries"):  # tell the user once per giveaway, not on every retry
                    failed.append({**self.values(d), "rule": "自動領取失敗", "claim_error": err})
        if got:
            items = [{**self.values(d), "rule": "自動領取"} for d in got]
            report.claimed = [d.title for d in got]
            self._announce("自動領取", items, "已加入你的 Steam 收藏庫", held)
        if failed:
            self._announce("自動領取失敗", failed, "{title}：沒有領到。{claim_error}", held)
        return {d.key for d in got}

    # ------------------------------------------------------------ Epic auto-claim
    # {url_text} is what to do with the checkout link: Discord and the other notifiers print it
    # with the link; a notifier that opens {url} when clicked (the Windows notification) shows
    # {url_hint} in its place instead.
    EPIC_NOTICES = {
        epic_claim.CLAIMED: ("自動領取", "已加入你的 Epic 收藏庫"),
        epic_claim.MANUAL: ("Epic 需要手動領取", "{title}：沒有自動領到，{claim_error}。{url_text}"),
        epic_claim.ABORTED: ("Epic 自動領取已中止", "{title}：{claim_error}，沒有下訂單。{retry_text}"),
        epic_claim.UNSURE: ("Epic 領取結果不確定", "{title}：已按下「下訂單」但沒看到完成畫面，請到 Epic 收藏庫確認。"),
    }
    EPIC_URL_TEXT = "請在結帳頁自己按「下訂單」：{url}"
    EPIC_URL_HINT = "點這則通知打開結帳頁，自己按「下訂單」。"
    # ...and when there is no checkout page to give (the reason already says to go to the store page)
    EPIC_STORE_TEXT = "商店頁：{url}"
    EPIC_STORE_HINT = "點這則通知打開商店頁。"
    # {retry_text}, after an aborted try: what happens next
    EPIC_RETRY = "限免結束前每天會再自動試一次（還是不符就一樣不下訂單），想領可以自己到 Epic 商店頁確認。"
    EPIC_NO_RETRY = "這次限免今天結束，不會再自動試，想領請到商店頁手動領取。"
    EPIC_PAUSED = "Epic 登入視窗還開著，這次先不自動領取"
    EPIC_RECONSENT = "Epic 自動領取停了：已換成可以全自動領取的版本，要到「設定」重新同意一次才會繼續"
    EPIC_RECONSENT_KEY = "epic:reconsent_told"   # the consent (its ts) this was said for
    EPIC_TAGS_GONE = "Epic 的類型篩選已拿掉，現在所有 0 元限免都會領"
    EPIC_TAGS_GONE_KEY = "epic:tags_removed_told"

    def epic_notes(self, report: ScanReport) -> None:
        """Say once what changed under the user without them visiting the settings page."""
        if self.epic.needs_reconsent():
            ts = (self.epic.consent() or {}).get("ts")
            if self.store.get(self.EPIC_RECONSENT_KEY) != ts:   # once per consent that went stale
                self.store.put(self.EPIC_RECONSENT_KEY, ts)
                report.notes["epic_reconsent"] = self.EPIC_RECONSENT
        old = self.config.removed.get("auto_claim_epic_tags")
        if isinstance(old, list) and old and not self.store.get(self.EPIC_TAGS_GONE_KEY):
            self.store.put(self.EPIC_TAGS_GONE_KEY, True)
            report.notes["epic_tags"] = self.EPIC_TAGS_GONE

    def auto_claim_epic(self, report: ScanReport, held: bool, now: float | None = None,
                        progress: Callable[[str, dict], None] | None = None) -> set[str]:
        """Claim the live Epic giveaways (epic_claim decides how); announce what happened.
        Returns the giveaways already told about, so the rules don't announce them again.
        Quiet hours: nothing at all (no Edge, no try recorded); the next scan after them tries."""
        if held or not self.epic.enabled():
            return set()
        deals = [d for d in self.store.active_deals(self.sources, store="epic") if not self.ignored(d)]
        say = progress or (lambda stage, info: None)
        when = time.time() if now is None else now
        busy = (self.interactive and self.epic.automatic() and not epic_claim.BUSY.locked()
                and any(epic_claim.claimable(d) for d, _ in self.epic.pending(deals, when)))
        if busy:
            say("finish", {"text": "正在自動領取 Epic 限免…"})
        results = self.epic.run(deals, when, interactive=self.interactive)
        if busy:
            say("finish", {"text": "正在比對提醒規則、送出通知"})
        if self.epic.paused:  # the user is signing in: not an error
            report.notes["epic"] = self.EPIC_PAUSED
        groups: dict[str, list[dict[str, Any]]] = {}
        for r in results:
            if r.tell and r.outcome in (epic_claim.MANUAL, epic_claim.ABORTED, epic_claim.UNSURE):
                report.errors[f"claim:{r.deal.title}"] = r.reason
            if r.tell and r.outcome in self.EPIC_NOTICES:
                label = self.EPIC_NOTICES[r.outcome][0]
                groups.setdefault(r.outcome, []).append(
                    {**self.values(r.deal), "url": r.url, "rule": label, "claim_error": r.reason,
                     "url_text": (self.EPIC_STORE_TEXT if r.store_page else self.EPIC_URL_TEXT).format(url=r.url),
                     "url_hint": self.EPIC_STORE_HINT if r.store_page else self.EPIC_URL_HINT,
                     "retry_text": self.EPIC_RETRY if epic_claim.retries_again(r.deal, when) else self.EPIC_NO_RETRY})
        for outcome, items in groups.items():
            label, template = self.EPIC_NOTICES[outcome]
            self._announce(label, items, template, held)
        got = [r.deal for r in results if r.outcome == epic_claim.CLAIMED]
        report.claimed += [d.title for d in got]
        return {r.deal.key for r in results if r.tell and r.outcome in self.EPIC_NOTICES}

    # ------------------------------------------------------------ Steam sign-in health
    LOGIN_CHECK_EVERY = 6 * 3600
    LOGIN_NOTICE = ("Steam 登入已失效，請打開 NekoRadar →「設定」→「Steam 帳號與自動領取」按「重新登入」，"
                    "用手機 Steam App 重新掃 QR Code。在那之前不會自動領取限時免費遊戲。（{reason}）")

    def check_steam_login(self, report: ScanReport | None = None, held: bool = False,
                          now: float | None = None) -> str:
        """Every few hours, ask Steam whether the saved sign-in still works; when it stopped
        (expired, password changed, signed out everywhere, other Windows account), say so once,
        right away, instead of when a giveaway fails to be claimed. Returns the reason, or ""."""
        now = time.time() if now is None else now
        if self.steam.logged_in and now - (self.store.get("steam:login_checked") or 0) >= self.LOGIN_CHECK_EVERY:
            self.store.put("steam:login_checked", now)
            self.steam.check_login()
        lost = self.steam.lost()
        if not lost or lost.get("told"):
            return ""
        reason = str(lost.get("reason") or "Steam 沒有說明原因")       # follows 「Steam 登入失效：」
        who = lost.get("account_name") or ""
        self.store.put("steam:lost", {**lost, "told": int(now)})
        self.store.log_event("error", "steam", f"Steam 登入失效{f'（{who}）' if who else ''}：{reason}，請重新掃 QR Code 登入")
        # Notifications can leave this PC (Discord, webhooks): no account name in them.
        # The name stays in the local activity log and the app's Settings page.
        item = {"key": "steam:login", "rule": "Steam 登入失效", "store": "steam", "title": "Steam 登入已失效",
                "url": "https://store.steampowered.com/", "reason": reason,
                "off_text": "", "price_text": "", "original_text": "", "ends_hint": ""}
        self._announce("Steam 登入失效", [item], self.LOGIN_NOTICE, held)
        if report is not None:
            report.steam_lost = reason
            report.errors["steam"] = f"Steam 登入失效：{reason}"
        return reason

    HELD_KEY = "held_notices"

    def _announce(self, label: str, items: list[dict[str, Any]], template: str, held: bool) -> None:
        """Send a notice to the default notifiers; during quiet hours keep it for later."""
        if held:
            pending = self.store.get(self.HELD_KEY) or []
            pending.append({"label": label, "items": json.loads(json.dumps(items, default=str)),
                            "template": template})
            self.store.put(self.HELD_KEY, pending[-20:])
            return
        for n in self.config.settings["default_notify"]:
            notifier = self.notifiers.get(n)
            if notifier is None:
                continue
            if notifier.batch and self._batch is not None:
                self._batch.setdefault(n, []).append((label, items, template))
                continue
            try:
                notifier.send(label, items, template)
            except Exception as e:
                log.warning("通知 %s 失敗：%s", n, e)

    def _flush_held_notices(self) -> None:
        pending = self.store.get(self.HELD_KEY) or []
        if pending:
            self.store.put(self.HELD_KEY, [])
            for p in pending:
                self._announce(p["label"], p["items"], p["template"], held=False)

    # ------------------------------------------------------------ scan
    def scan(self, only: list[str] | None = None, only_due: bool = False, dry_run: bool = False,
             now: float | None = None, progress: Callable[[str, dict], None] | None = None,
             stored_only: bool = False) -> ScanReport:
        """stored_only: don't fetch, just run the rules over the deals already saved
        (used when quiet hours end, so held notifications go out right away).
        Every 紀錄 line written along the way belongs to this one check (Store.check_run)."""
        with self.store.check_run():
            return self._scan(only, only_due, dry_run, now, progress, stored_only)

    def _scan(self, only: list[str] | None, only_due: bool, dry_run: bool, now: float | None,
              progress: Callable[[str, dict], None] | None, stored_only: bool) -> ScanReport:
        now = time.time() if now is None else now
        report = ScanReport()
        progress = progress or (lambda stage, info: None)
        fresh: list[Deal] = list(self.store.active_deals(self.sources)) if stored_only else []
        todo = []
        for name, src in ({} if stored_only else self.sources).items():
            if only and name not in only:
                continue
            if only_due and not self.due(name, now):
                report.skipped.append(name)
                continue
            todo.append((name, src))
        # How long these took last time: lets the UI guess the time left before any progress.
        took = [self.store.get(f"took:{n}") for n, _ in todo]
        estimate = sum(took) if todo and all(isinstance(t, (int, float)) for t in took) else None
        for index, (name, src) in enumerate(todo):
            where = {"name": name, "index": index, "count": len(todo), "estimate": estimate,
                     "store": next(iter(getattr(type(src), "hosts", {}).values()), "")}
            progress("source", {**where, "text": "", "fraction": 0.0})
            hooks = (PROGRESS.set(lambda text, frac, where=where: progress(
                         "step", {**where, "text": text, "fraction": frac})),
                     net.ON_WAIT.set(lambda host, secs, attempt, tries, err, where=where: progress(
                         "wait", {**where, "reason": _wait_reason(host, err), "detail": http_detail(err),
                                  "advice": http_advice(err), "secs": secs,
                                  "attempt": attempt, "tries": tries})))
            started = time.monotonic()
            try:
                deals = src.fetch()
                self.store.put(f"took:{name}", round(time.monotonic() - started, 1))
                for d in deals:
                    d.source, d.sources = name, [name]
                self.store.save_deals(name, deals, int(now))
                self.store.put(f"last_run:{name}", now)
                self.store.put(f"fail:{name}", None)
                report.fetched[name] = len(deals)
                fresh += deals
                log.info("來源 %s：%d 筆", name, len(deals))
                self.store.log_event("info", "source", f"檢查「{name}」：找到 {len(deals)} 款")
            except Exception as e:
                fail = self.store.get(f"fail:{name}") or {}
                self.store.put(f"fail:{name}", {"ts": now, "count": int(fail.get("count", 0)) + 1})
                why = report.fail(name, e)
                log.warning("來源 %s 失敗：%s", name, e)
                self.store.log_event("error", "source", f"檢查「{name}」失敗：{why}", _detail(e))
                log.debug("trace", exc_info=True)
            finally:
                PROGRESS.reset(hooks[0])
                net.ON_WAIT.reset(hooks[1])
        progress("finish", {"text": "正在比對提醒規則、送出通知"})

        merged: dict[str, Deal] = {}
        for d in fresh:  # the same game from two sources is one deal (and one notification)
            first = merged.setdefault(d.key, d)
            if first is not d and d.source not in first.sources:
                first.sources.append(d.source)
        fresh = [d for d in merged.values() if not self.ignored(d) and not (d.ends_at and d.ends_at < now)]
        held = not dry_run and self.in_quiet_hours(now)
        report.held = held
        auto: set[str] = set()
        self._batch: dict[str, list] | None = {}   # notifier -> [(rule, items, template)]
        if not held and not dry_run:
            self._flush_held_notices()
        deferred: list[tuple[Any, list, list, list[str]]] = []
        if not dry_run:
            try:
                self.check_steam_login(report, held, now)
            except Exception as e:  # never let Steam stop the notifications
                log.warning("Steam sign-in check: %s", e)
            try:
                auto = self.auto_claim(report, held, now)
            except Exception as e:  # never let Steam stop the notifications
                log.exception("auto claim")
                why = report.fail("steam", e)
                self.store.log_event("error", "claim", f"自動領取：{why}", _detail(e), tag="failed")
            try:
                self.epic_notes(report)
            except Exception as e:
                log.warning("Epic notes: %s", type(e).__name__)
            try:
                auto |= self.auto_claim_epic(report, held, now, progress)
            except Exception as e:  # never let Epic stop the notifications
                # Only the kind of error: a browser error's text can quote URLs from the page.
                log.error("Epic auto claim failed: %s", type(e).__name__)
                report.errors["epic"] = "Epic 自動領取發生錯誤，詳情見 log"
                self.store.log_event("error", "claim", "Epic 自動領取發生錯誤", tag="failed")
        claimed: set[str] = set()
        cache = {d.key: self.values(d) for d in fresh}
        for rule in self.config.rules:
            if not rule.enabled:
                continue
            hits, bad, first_err = [], 0, None
            for d in fresh:
                if d.key in claimed:
                    continue
                try:
                    if rule.matches(d, cache[d.key]):
                        hits.append(d)
                except Exception as e:  # skip this game, keep checking the others
                    bad += 1
                    first_err = first_err or e
            if bad:
                msg = f"{first_err}（{bad} 款因此略過）"
                report.errors[f"rule:{rule.name}"] = msg
                self.store.log_event("error", "rule", f"規則「{rule.name}」有錯誤：{msg}")
            if rule.stop:
                claimed.update(d.key for d in hits)
            for d in hits:
                if d.key in auto:  # already announced as "自動領取"
                    self.store.mark_notified(rule.name, d, int(now))
            new = [d for d in hits if d.key not in auto and (
                   dry_run or self.store.should_notify(rule.name, rule.renotify, rule.cooldown_hours, d, int(now)))]
            items = sort_values([{**cache[d.key], "rule": rule.name} for d in new], rule.sort)
            if rule.limit:
                items = items[:rule.limit]
            if not items:
                continue
            report.matched[rule.name] = items
            if dry_run or held:
                continue
            ok, partial, waiting = 0, 0, []
            unsure = False  # a notifier may have delivered it (a POST timed out): never send it again
            for n in rule.notify or self.config.settings["default_notify"]:
                notifier = self.notifiers.get(n)
                if notifier is None:
                    continue
                if notifier.batch:
                    self._batch.setdefault(n, []).append((rule.name, items, rule.template))
                    waiting.append(n)
                    continue
                try:
                    notifier.send(rule.name, items, rule.template)
                    ok += 1
                except PartialSend as e:
                    partial = max(partial, e.sent)
                    why = report.fail(f"notify:{n}", e.cause, notify=True)
                    if maybe_sent(e.cause):
                        self.store.log_event("warn", "notify", unanswered_notice(n, e.cause, e.sent < len(items)),
                                             _detail(e.cause))
                    else:
                        self.store.log_event("error", "notify", f"用「{n}」通知時中斷：{why}", _detail(e.cause))
                except Exception as e:
                    why = report.fail(f"notify:{n}", e, notify=True)
                    log.warning("通知 %s 失敗：%s", n, e)
                    if maybe_sent(e):
                        unsure = True
                        self.store.log_event("warn", "notify", unanswered_notice(n, e), _detail(e))
                    else:
                        self.store.log_event("error", "notify", f"用「{n}」通知失敗：{why}", _detail(e))
            if not ok and (partial or unsure):  # don't send the part that may have arrived again
                by_key = {d.key: d for d in new}
                for v in (items if unsure else items[:partial]):
                    self.store.mark_notified(rule.name, by_key[v["key"]], int(now))
            if not ok and waiting:  # decided after the batched notifiers have sent
                deferred.append((rule, items, new, waiting))
                continue
            if ok:
                by_key = {d.key: d for d in new}
                for v in items:
                    self.store.mark_notified(rule.name, by_key[v["key"]], int(now))
                report.sent[rule.name] = len(items)
                self.store.log_event("info", "notify", f"「{rule.name}」通知了 {len(items)} 款",
                                     [{"key": v["key"], "title": v["title"], "url": v["url"],
                                       "discount_pct": v["discount_pct"], "price_text": v["price_text"]}
                                      for v in items])
        progress("done", {})
        delivered: set[str] = set()
        for n, groups in (self._batch or {}).items():
            try:
                self.notifiers[n].send_batch(groups)
                delivered.add(n)
            except Exception as e:
                why = report.fail(f"notify:{n}", e, notify=True)
                log.warning("通知 %s 失敗：%s", n, e)
                self.store.log_event("error", "notify", f"用「{n}」通知失敗：{why}", _detail(e))
        self._batch = None
        for rule, items, new, waiting in deferred:
            if not delivered.intersection(waiting):
                continue
            by_key = {d.key: d for d in new}
            for v in items:
                self.store.mark_notified(rule.name, by_key[v["key"]], int(now))
            report.sent[rule.name] = len(items)
            self.store.log_event("info", "notify", f"「{rule.name}」通知了 {len(items)} 款",
                                 [{"key": v["key"], "title": v["title"], "url": v["url"],
                                   "discount_pct": v["discount_pct"], "price_text": v["price_text"]}
                                  for v in items])
        return report
