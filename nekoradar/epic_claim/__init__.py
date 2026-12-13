"""Claiming Epic's free-to-keep giveaways: automatically when it can, by hand when it can't.

The core calls only EpicClaimer.run() (from a scan) and the few account methods the
settings page uses. Everything else (the browser, the profile, the checks) stays here.

Automatic (Playwright installed, the user agreed, the setting is on, the desktop app):
  open Epic's checkout page for the giveaway in a dedicated Edge profile, check
  1. the feed says 100% off, 2. the checkout page's address is for the same offer,
  3. the total is 0 (read again right before pressing), then press "Place order" and
  nothing else.
Falls back to the user ("semi-automatic": notify, and open the checkout page in the
default browser so they press the button themselves) on anything unexpected: no
Playwright or Edge, not signed in, a two-step code, a captcha, a page that changed,
any error inside the browser, or running out of time.
Aborts (notify only, no browser) when one of the three checks disagrees; tried again each
day until the giveaway ends, or at once when the giveaway's offer changed (it had been matched
to the wrong one, or to none): that try's outcome is then told again.
When "Place order" was pressed but no confirmation appeared, says so ("unsure") and
never presses again.
A giveaway whose feed entry is only a placeholder and that Epic's product content has no
offer for (sources/epic.py) has no checkout page to open: the user is sent to its store page
instead. While the lookup merely got no answer, nothing is done or said: the next scan asks again.

Each giveaway gets at most one automatic try per day, and each outcome is told once.
Nothing this module logs or sends contains cookies, tokens or page content. When the checkout
page isn't recognized, the driver keeps one screenshot and a short summary of it in the data
folder, on this computer only (playwright_driver.save_diagnostic).
"""
from __future__ import annotations

import importlib.util
import logging
import re
import threading
import time
import webbrowser
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from ..models import Deal
from ..sources import epic as feed
from ..store import CLAIM_RESULT_TAGS
from . import driver as drv
from . import profile
from .driver import DriverError, DriverUnavailable  # noqa: F401  (for the GUI)

log = logging.getLogger("nekoradar.epic")

SETTING = "auto_claim_epic"
CONSENT_KEY = "epic:consent"
CONSENT_VERSION = 1
LOGIN_KEY = "epic:login"
# Sign-in checks before version 2 took a stuck Cloudflare page for "signed in": not trusted.
LOGIN_CHECK_VERSION = 2
MARK = "epic_claim:"
# One run's automatic tries: after 3 minutes no new giveaway is started (the one in progress
# finishes); the rest go to the user as manual claims.
BUDGET = 180  # seconds
_ID = re.compile(r"[A-Za-z0-9]{1,64}")

# Only one browser on the profile at a time (a scan's claims, or the sign-in window).
BUSY = threading.Lock()

CLAIMED, OWNED, MANUAL, ABORTED, UNSURE = "claimed", "owned", "manual", "aborted", "unsure"
AUTO, SEMI = "auto", "semi"
CONSENT_TEXT = {
    AUTO: ("Epic 自動領取不是 Epic 官方提供的功能：NekoRadar 會用一個專用的 Edge 視窗，"
           "替你在 Epic 結帳頁按「下訂單」領取總價 0 元的限時免費遊戲。"
           "Epic 的服務條款不允許自動化操作，帳號有可能因此被 Epic 停權，風險由你自己承擔。"),
    SEMI: ("這個版本沒有自動領取元件，不會替你按任何按鈕："
           "有 Epic 限時免費時只會通知你，並用預設瀏覽器打開結帳頁，讓你自己按「下訂單」。"),
}
BROKEN = "自動領取元件發生錯誤"
UNKNOWN_HINT = "按「登入 Epic」打開視窗看看，已登入的話直接關掉就好"
UNSURE_REASON = "已按下「下訂單」但沒看到完成畫面，請到 Epic 收藏庫確認"
NO_OFFER = "Epic 這次的限免資料只是佔位項目，查不到真正能結帳的商品，請到商店頁手動領取"
NO_ANSWER_REASON = "這幾次都查不到 Epic 的商品資料，請到商店頁手動領取"
NO_BUTTON = "結帳頁沒有「下訂單」按鈕，這款可能不能直接結帳，請到商店頁手動領取"


def playwright_installed() -> bool:
    return importlib.util.find_spec("playwright") is not None


def checkout_url(deal: Deal) -> str:
    return drv.checkout_url(deal.extra.get("epic_namespace"), deal.extra.get("epic_offer_id"))


def offer_key(deal: Deal) -> str:
    """"<namespace>-<offer id>" as the checkout address writes it; "" without a real offer."""
    ex = deal.extra or {}
    ns, offer = str(ex.get("epic_namespace") or ""), str(ex.get("epic_offer_id") or "")
    return f"{ns}-{offer}" if _ID.fullmatch(ns) and _ID.fullmatch(offer) else ""


def _giveaway(deal: Deal) -> bool:
    return (deal.store == "epic" and deal.free_to_keep and not deal.upcoming and deal.price_final == 0
            and not (deal.extra or {}).get("mystery"))


def claimable(deal: Deal) -> bool:
    """A free-to-keep Epic giveaway that is live now and has a real offer to check out."""
    return _giveaway(deal) and bool(offer_key(deal))


def unresolved(deal: Deal) -> bool:
    """A live giveaway the feed lists only as a placeholder, and Epic has no offer for it:
    there is no checkout page, the user claims it on the store page. Not one whose lookup just
    got no answer this time (feed.UNKNOWN): that one is neither claimed nor told until a scan
    knows, or until the source gives up waiting (feed.NO_ANSWER), which is told like "no offer"."""
    ex = deal.extra or {}
    return (_giveaway(deal) and bool(ex.get("epic_placeholder")) and not offer_key(deal)
            and feed.lookup_state(deal) != feed.UNKNOWN)


def _recorded_offer(mark: dict[str, Any], deal: Deal) -> str:
    """The offer a giveaway's record was made against. Records from before offers were looked up
    have no "offer": theirs was the feed's own id, which for a looked-up giveaway was the
    placeholder's, not the one it has now."""
    return mark.get("offer", "" if (deal.extra or {}).get("epic_resolved") else offer_key(deal))


def retries_again(deal: Deal, now: float) -> bool:
    """Whether an aborted try gets another: the giveaway is still on when the next day starts."""
    t = time.localtime(now)
    tomorrow = time.mktime((t.tm_year, t.tm_mon, t.tm_mday + 1, 0, 0, 0, 0, 0, -1))
    return not deal.ends_at or deal.ends_at > tomorrow


@dataclass
class ClaimResult:
    deal: Deal
    outcome: str          # claimed | owned | manual | aborted | unsure
    reason: str = ""      # plain words, safe to show and send
    url: str = ""         # where the user goes: the checkout page (manual) or the store page
    tell: bool = True     # False: already told about this giveaway, don't notify again
    store_page: bool = False  # manual, and url is the store page: there is no checkout page to press on


def _day(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def _default_driver(diagnostics=None) -> drv.Driver:
    from .playwright_driver import PlaywrightDriver
    return PlaywrightDriver(profile.profile_dir(), diagnostics=diagnostics)


class EpicClaimer:
    def __init__(self, store, settings: dict[str, Any],
                 driver_factory: Callable[[], drv.Driver] | None = None,
                 open_url: Callable[[str], Any] = webbrowser.open,
                 installed: Callable[[], bool] = playwright_installed,
                 clock: Callable[[], float] = time.monotonic, data_dir=None):
        self.store = store
        self.settings = settings
        # data_dir: where the driver keeps its one diagnostic of an unrecognized checkout page
        self.driver_factory = driver_factory or (lambda: _default_driver(data_dir))
        self.open_url = open_url
        self.installed = installed
        self.clock = clock
        self.paused = False   # the last run found the sign-in window open and claimed nothing

    # ------------------------------------------------------------ consent and state
    def mode(self) -> str:
        return AUTO if self.installed() else SEMI

    def consent(self) -> dict[str, Any] | None:
        c = self.store.get(CONSENT_KEY) or {}
        return c if c.get("version") == CONSENT_VERSION else None

    def consented(self) -> bool:
        """Agreed to what this mode does: semi-automatic accepts either consent, automatic
        needs the one that warned about the risk (not one given while only semi was possible)."""
        c = self.consent()
        return bool(c) and (c.get("mode", AUTO) == AUTO or self.mode() == SEMI)

    def set_consent(self, agree: bool, now: float | None = None) -> None:
        self.store.put(CONSENT_KEY, {"version": CONSENT_VERSION, "mode": self.mode(),
                                     "ts": int(time.time() if now is None else now)} if agree else None)

    def enabled(self) -> bool:
        """On only when the setting is on *and* the user agreed in the app."""
        return bool(self.settings.get(SETTING)) and self.consented()

    def automatic(self) -> bool:
        return self.mode() == AUTO

    def needs_reconsent(self) -> bool:
        """Switched on and agreed while only semi-automatic was possible, and the automatic part
        is installed now: nothing happens until the user agrees again, to the risk this time."""
        return bool(self.settings.get(SETTING)) and bool(self.consent()) and not self.consented()

    def _login_record(self) -> dict[str, Any]:
        login = self.store.get(LOGIN_KEY) or {}
        return login if login.get("v") == LOGIN_CHECK_VERSION else {}

    def _remember_login(self, ok: bool | None, now: float | None = None) -> None:
        self.store.put(LOGIN_KEY, {"ok": ok, "ts": int(time.time() if now is None else now),
                                   "v": LOGIN_CHECK_VERSION})

    def status(self) -> dict[str, Any]:
        login = self._login_record()
        c = self.consent() if self.consented() else None
        return {"enabled": self.enabled(), "setting": bool(self.settings.get(SETTING)),
                "consented": self.consented(), "consented_at": (c or {}).get("ts"),
                "needs_reconsent": self.needs_reconsent(),
                "automatic": self.automatic(), "profile": profile.exists(),
                "logged_in": login.get("ok"), "login_checked": login.get("ts"),
                "consent_text": CONSENT_TEXT[self.mode()]}

    def login(self, now: float | None = None, on_check: Callable[[], Any] | None = None) -> bool | None:
        """Open the sign-in window, the system Edge as a normal browser (blocks until the user
        closes it), then check the sign-in (on_check() is called as the check starts: it opens a
        minimized Edge for a few seconds). True/False/None (couldn't tell)."""
        if not self.automatic():
            raise drv.DriverUnavailable("沒有安裝自動領取元件（Playwright），無法在 NekoRadar 裡登入 Epic")
        if not BUSY.acquire(blocking=False):
            raise drv.DriverError("Epic 視窗已經開著，或正在自動領取，請稍後再試")
        try:
            from .playwright_driver import login_window
            ok = login_window(profile.profile_dir(), on_check=on_check)
        finally:
            BUSY.release()
        self._remember_login(ok, now)
        self.store.log_event("info", "epic", {True: "已登入 Epic（自動領取用的專用視窗）",
                                              False: "Epic 登入視窗已關閉，但還沒有登入",
                                              None: "Epic 登入視窗已關閉，無法確認是否已登入。" + UNKNOWN_HINT}[ok], tag="login")
        return ok

    def logout(self) -> bool:
        """Sign out by deleting the dedicated profile, cookies and all."""
        if not BUSY.acquire(timeout=5):
            raise drv.DriverError("Epic 視窗還開著或正在自動領取，請關掉視窗或稍後再試")
        try:
            gone = profile.delete()
        finally:
            BUSY.release()
        self.store.put(LOGIN_KEY, None)
        self.store.log_event("info" if gone else "error", "epic",
                             "已登出 Epic，並刪除自動領取用的登入資料" if gone
                             else "Epic 登入資料沒有完全刪除，請關掉所有 Edge 視窗後再試一次", tag="login")
        return gone

    # ------------------------------------------------------------ claiming
    def pending(self, deals: Iterable[Deal], now: float, interactive: bool = True) -> list[tuple[Deal, dict[str, Any]]]:
        """The giveaways a run would handle now, each with its record: live, claimable (or a
        placeholder with no offer, which only gets told), not done, not tried today, not ended.
        interactive=False also leaves out the ones already told about.
        run() and the scan's "正在自動領取" progress both ask this, so they can't disagree.

        An aborted try is not final: it had no order placed, so it is tried again the next day.
        A try made against another offer than the giveaway has now (the feed entry was matched
        to the wrong offer, or to none, and that was corrected) doesn't count as today's try,
        and what was told about it is forgotten: this try's outcome is told anew."""
        today = _day(now)
        todo: list[tuple[Deal, dict[str, Any]]] = []
        seen: set[str] = set()
        for deal in deals:
            if not (claimable(deal) or unresolved(deal)) or deal.key in seen or (deal.ends_at and deal.ends_at < now):
                continue
            seen.add(deal.key)
            mark = self.store.get(MARK + deal.key) or {}
            if mark.get("ends_at") != deal.ends_at:  # a new giveaway of the same game
                mark = {}
            if mark.get("done") and mark.get("outcome") != ABORTED:  # dedupe; never press twice
                continue
            current = offer_key(deal)
            tried = _recorded_offer(mark, deal)
            if current and mark.get("day") == today and tried == current:  # one automatic try a day
                continue
            if current and tried != current and "told" in mark:
                mark = {k: v for k, v in mark.items() if k != "told"}
            # The command line only said "not claimed here": the desktop app's first real try
            # is news, so its outcome is told once more.
            if interactive and mark.get("cli"):
                mark = {k: v for k, v in mark.items() if k not in ("told", "cli")}
            if not interactive and mark.get("told"):
                continue
            todo.append((deal, mark))
        return todo

    def run(self, deals: Iterable[Deal], now: float | None = None, interactive: bool = True) -> list[ClaimResult]:
        """Claim the live Epic giveaways among deals; returns what happened, for the caller to announce.

        interactive=False (the command line): no Edge and no browser tab; each giveaway is
        told once with its checkout link, and the desktop app can still try it automatically
        later that day."""
        self.paused = False
        if not self.enabled():
            return []
        now = time.time() if now is None else now
        today = _day(now)
        todo = self.pending(deals, now, interactive)
        if not todo:
            return []
        if not interactive:
            # No try is made, so no "day"; but the offer told about is recorded, or the next run
            # would take it for a corrected offer and tell again. "cli": see pending.
            # A "day" recorded for another offer goes: it would pass for a try of this one, and
            # the desktop app would not try the corrected offer today.
            return [self._finish(self._no_offer(d), {**m, "ends_at": d.ends_at}, now, interactive=False)
                    if unresolved(d) else
                    self._finish(ClaimResult(d, MANUAL, "命令列模式不會自動領取"),
                                 {**{k: v for k, v in m.items() if k != "day" or _recorded_offer(m, d) == offer_key(d)},
                                  "ends_at": d.ends_at, "offer": offer_key(d), "cli": True}, now, interactive=False)
                    for d, m in todo]
        if not any(claimable(d) for d, _ in todo):   # nothing to open Edge for: no need for the profile
            return [self._finish(self._no_offer(d), {**m, "ends_at": d.ends_at}, now, interactive=True)
                    for d, m in todo]
        if not BUSY.acquire(blocking=False):
            log.info("Epic：專用視窗正在使用中，這次先不領取")
            self.paused = True
            return []
        try:
            return self._run(todo, now, today)
        finally:
            BUSY.release()

    def _run(self, todo, now: float, today: str) -> list[ClaimResult]:
        results: list[ClaimResult] = []
        session: drv.Driver | None = None
        why_not = "" if self.automatic() else "這個版本沒有自動領取元件（Playwright）"
        deadline = self.clock() + BUDGET
        try:
            for deal, mark in todo:
                if unresolved(deal):   # no try is made, so none is counted: the next scan asks again
                    results.append(self._finish(self._no_offer(deal), {**mark, "ends_at": deal.ends_at},
                                                now, interactive=True))
                    continue
                # Written before trying: a crash or power cut mid-try still counts as today's try.
                mark = {**mark, "day": today, "ends_at": deal.ends_at, "ts": int(now), "offer": offer_key(deal)}
                self.store.put(MARK + deal.key, mark)
                if not why_not and self.clock() > deadline:
                    why_not = "自動領取花太久，剩下的改成手動"
                if not why_not and session is None:
                    try:
                        session = self.driver_factory()
                    except drv.DriverError as e:
                        why_not = str(e)
                    except Exception as e:
                        log.warning("Epic：無法啟動自動領取（%s）", type(e).__name__)
                        why_not = BROKEN
                if why_not:
                    r = ClaimResult(deal, MANUAL, why_not)
                else:
                    try:
                        r = self._claim(session, deal)
                    except Exception as e:  # a bug or a browser that died: this one goes to the user
                        log.warning("Epic：領取 %s 時出錯（%s）", deal.key, type(e).__name__)
                        r = ClaimResult(deal, MANUAL, BROKEN)
                try:
                    results.append(self._finish(r, mark, now, interactive=True))
                except Exception as e:
                    log.warning("Epic：記錄 %s 的結果時出錯（%s）", deal.key, type(e).__name__)
                    results.append(r)
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    log.warning("Epic：關閉瀏覽器時出錯")
        return results

    def _claim(self, session: drv.Driver, deal: Deal) -> ClaimResult:
        ns, offer = deal.extra["epic_namespace"], deal.extra["epic_offer_id"]
        # Check 1 (the feed): 100% off, free to keep.
        if deal.discount_pct != 100 or not deal.free_to_keep or deal.price_final != 0:
            return ClaimResult(deal, ABORTED, "Epic 的資料顯示這款不是 100% 折扣")
        try:
            page = session.open_checkout(ns, offer)
        except drv.DriverError as e:
            return ClaimResult(deal, MANUAL, str(e))
        if page.kind == drv.LOGIN:
            self._remember_login(False)   # the settings page should not keep saying 「已登入」
            return ClaimResult(deal, MANUAL, "需要登入 Epic（或輸入二步驟驗證碼）")
        if page.kind == drv.CAPTCHA:
            return ClaimResult(deal, MANUAL, "Epic 要求人機驗證")
        if page.kind == drv.OWNED:
            return ClaimResult(deal, OWNED, "已經擁有，不用領取")
        if page.kind != drv.READY:
            # No "Place order" button: the checkout page is no place to send the user either,
            # whatever the reason, so the manual link is the store page.
            if page.missing == drv.MISSING_BUTTON and deal.extra.get("epic_resolved"):
                # The offer was looked up from the store page, not given by the feed: a checkout
                # page with no order summary more likely means it can't be bought this way.
                log.warning("Epic：%s 的結帳頁沒有%s", deal.key, page.missing)
                self.store.log_event("warn", "epic", f"《{deal.title}》{NO_BUTTON}{self._saved(page)}", tag="other")
                return ClaimResult(deal, MANUAL, NO_BUTTON, url=deal.url, store_page=True)
            if page.missing == drv.MISSING_BUTTON:
                r = self._redesign(deal, f"找不到{page.missing}", page)
                r.reason += "，請到商店頁手動領取"
                r.url, r.store_page = deal.url, True
                return r
            if page.missing:
                return self._redesign(deal, f"找不到{page.missing}", page)
            return ClaimResult(deal, MANUAL, "Epic 結帳頁出現預期外的畫面")
        # Check 2 (the checkout page's address): the same offer that was detected.
        if page.offer != f"{ns}-{offer}":
            return ClaimResult(deal, ABORTED, "結帳網址的商品和偵測到的限免不一致")
        # Check 3 (the page): nothing to pay. The driver reads it once more right before pressing.
        if page.total is None:
            return self._redesign(deal, "讀不出總價")
        if page.total != 0:
            return ClaimResult(deal, ABORTED, "結帳頁的總價不是 0")
        try:
            after = session.place_order()
        except drv.DriverError as e:  # the driver's promise: raised only before pressing
            return ClaimResult(deal, MANUAL, str(e))
        except Exception as e:  # anything else may have come after the press: never press again
            log.warning("Epic：按「下訂單」時出錯（%s）", type(e).__name__)
            return ClaimResult(deal, UNSURE, UNSURE_REASON)
        if after == drv.DONE:
            return ClaimResult(deal, CLAIMED, "成功，已加入 Epic 收藏庫")
        if after == drv.CAPTCHA:
            return ClaimResult(deal, MANUAL, "Epic 要求人機驗證")
        if after == drv.LOGIN:
            return ClaimResult(deal, MANUAL, "需要登入 Epic（或輸入二步驟驗證碼）")
        if after == drv.NOT_FREE:
            return ClaimResult(deal, ABORTED, "結帳頁的總價不是 0")
        if after == drv.NOT_PRESSED:
            return self._redesign(deal, "按「下訂單」前讀不出總價或按鈕")
        return ClaimResult(deal, UNSURE, UNSURE_REASON)

    @staticmethod
    def _no_offer(deal: Deal) -> ClaimResult:
        reason = NO_ANSWER_REASON if feed.lookup_state(deal) == feed.NO_ANSWER else NO_OFFER
        return ClaimResult(deal, MANUAL, reason, url=deal.url, store_page=True)

    @staticmethod
    def _saved(page: drv.PageState | None) -> str:
        if page is None or not page.diagnostic:
            return ""
        what = "畫面截圖和摘要" if ".png" in page.diagnostic else "畫面摘要"
        return f"。{what}存在 NekoRadar 資料夾的 {page.diagnostic}，只在這台電腦"

    def _redesign(self, deal: Deal, what: str, page: drv.PageState | None = None) -> ClaimResult:
        log.warning("Epic 結帳頁可能改版：%s（%s）", what, deal.key)
        self.store.log_event("error", "epic", f"Epic 結帳頁可能改版：{what}，改成手動領取{self._saved(page)}",
                             tag="other")
        return ClaimResult(deal, MANUAL, f"Epic 結帳頁可能改版了（{what}）")

    def _finish(self, r: ClaimResult, mark: dict[str, Any], now: float, interactive: bool) -> ClaimResult:
        deal = r.deal
        told = mark.get("told")
        if r.outcome in (CLAIMED, OWNED):
            mark = {**mark, "done": True, "outcome": r.outcome}
            r.url = deal.url
            r.tell = r.outcome == CLAIMED
        elif r.outcome == UNSURE:  # no more automatic tries; never press twice
            mark = {**mark, "done": True, "outcome": r.outcome, "told": True}
            r.url = deal.url
            r.tell = not told
        elif r.outcome == ABORTED:  # nothing was pressed: tell once, try again tomorrow (see pending)
            mark = {**mark, "outcome": r.outcome, "told": True}
            mark.pop("done", None)
            r.url = deal.url
            r.tell = not told
        else:  # MANUAL: tell once per giveaway; try automatically again tomorrow
            r.url = r.url or checkout_url(deal)
            r.tell = not told
            mark = {**mark, "outcome": r.outcome, "told": True}
            if r.tell and interactive:
                try:
                    self.open_url(r.url)
                except Exception:
                    log.warning("Epic：無法用預設瀏覽器打開%s", "商店頁" if r.store_page else "結帳頁")
        self.store.put(MARK + deal.key, mark)
        level = {CLAIMED: "info", OWNED: "info", MANUAL: "warn", ABORTED: "error", UNSURE: "warn"}[r.outcome]
        # a reason that already says to claim it by hand isn't introduced by the same words
        what = {CLAIMED: r.reason, OWNED: r.reason,
                MANUAL: r.reason if "手動領取" in r.reason else f"改成手動領取。{r.reason}",
                ABORTED: f"已中止。{r.reason}", UNSURE: f"結果不確定。{r.reason}"}[r.outcome]
        if r.tell or r.outcome == OWNED:
            self.store.log_event(level, "claim", f"自動領取《{deal.title}》（Epic）：{what}",
                                 [{"key": deal.key, "title": deal.title, "url": r.url, "store": "epic",
                                   "result": r.outcome, "how": "自動"}], tag=CLAIM_RESULT_TAGS[r.outcome])
        log.info("Epic %s: %s", deal.key, r.outcome)
        return r
