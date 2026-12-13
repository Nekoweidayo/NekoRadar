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
Playwright or Edge, not signed in, a two-step code, a page that changed,
any error inside the browser, or running out of time.
A human verification (a captcha, Cloudflare's page) is never answered or worked around. The
user is asked first (verify.py): only when they say yes is the Edge window, minimized until
then, put in front of them, and they answer it themselves. Once it is gone the claim goes on
with the same three checks. No answer, no luck, or the window closed: semi-automatic.
The whole run is on its own thread (the browser can only be used from the thread that opened
it), and run() returns as soon as the run ends or starts waiting for the user, so a scan is
never held up; what happens after that is handed to on_late.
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
from . import driver as drv
from . import profile
from . import verify
from .driver import DriverError, DriverUnavailable  # noqa: F401  (for the GUI)

log = logging.getLogger("nekoradar.epic")

SETTING = "auto_claim_epic"
CONSENT_KEY = "epic:consent"
# Version 2: after a human verification the user answered themselves, the claim goes on and
# presses "Place order" (version 1 said a verification always ends in a manual claim).
CONSENT_VERSION = 2
LOGIN_KEY = "epic:login"
# Sign-in checks before version 2 took a stuck Cloudflare page for "signed in": not trusted.
LOGIN_CHECK_VERSION = 2
MARK = "epic_claim:"
# One run's automatic tries: after 3 minutes no new giveaway is started (the one in progress
# finishes); the rest go to the user as manual claims.
BUDGET = 180  # seconds
ASK_SECONDS = 600     # how long a human verification waits for the user to say "show me"
VERIFY_SECONDS = 300  # how long the user then has to answer it
_ID = re.compile(r"[A-Za-z0-9]{1,64}")

# Only one browser on the profile at a time (a scan's claims, or the sign-in window).
BUSY = threading.Lock()
STOP = threading.Event()   # the app is closing: no new try, and a wait for the user ends now
_worker: threading.Thread | None = None   # the run in progress (it holds BUSY)

CLAIMED, OWNED, MANUAL, ABORTED, UNSURE = "claimed", "owned", "manual", "aborted", "unsure"
VERIFY = "verify"   # not an end: the claim waits for the user to answer a human verification
AUTO, SEMI = "auto", "semi"
# The oldest consent each mode still accepts: the semi-automatic text didn't change with version 2.
CONSENT_NEEDED = {AUTO: 2, SEMI: 1}
CONSENT_TEXT = {
    AUTO: ("Epic 自動領取不是 Epic 官方提供的功能：NekoRadar 會用一個專用的 Edge 視窗，"
           "替你在 Epic 結帳頁按「下訂單」領取總價 0 元的限時免費遊戲。"
           "遇到人機驗證時會先問你，你同意後才打開那個視窗讓你自己完成驗證，完成後程式會接著幫你領。"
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
CAPTCHA_REASON = "Epic 要求人機驗證"
LOGIN_REASON = "需要登入 Epic（或輸入二步驟驗證碼）"
WITHDRAWN = "等你完成人機驗證的時候，Epic 自動領取的同意已經撤回"


def waiting() -> dict[str, Any] | None:
    """The human verification a claim is waiting on, for the app's page: its giveaway's key and
    title, "state" (asking: waiting for the user's yes; open: the window is in front of them)
    and "until". None when there is none."""
    return verify.NOW.status()


def agree() -> bool:
    """The user asked to be shown the verification window (the button in the app; a clicked
    notification says the same through verify.Link)."""
    return verify.NOW.agree()


def decline() -> bool:
    """The user would rather claim it by hand: the wait ends now, semi-automatic."""
    return verify.NOW.decline()


def shutdown(timeout: float = 15.0) -> None:
    """The app is closing: end a wait for the user and let the run close its Edge."""
    STOP.set()
    worker = _worker
    if worker is not None and worker.is_alive() and worker is not threading.current_thread():
        worker.join(timeout)


class _Stopped(Exception):
    """The app is closing in the middle of a try that pressed nothing."""


class _Job:
    """One run's results. The scan that started the run gets the ones there are when the run
    ends or first waits for the user (hand); the rest are late (EpicClaimer.on_late)."""

    def __init__(self, deadline: float):
        self.lock = threading.Lock()
        self.results: list[ClaimResult] = []
        self.handed = threading.Event()
        self.error: BaseException | None = None
        self.deadline = deadline   # no new giveaway is started after this
        self.why_not = ""          # why the rest of the run's giveaways go to the user
        self.retell = False        # the user answered a question about this giveaway: its outcome is told

    def add(self, r: ClaimResult) -> bool:
        """True when the scan already has its results: this one is late."""
        with self.lock:
            if self.handed.is_set():
                return True
            self.results.append(r)
            return False

    def hand(self) -> None:
        with self.lock:
            self.handed.set()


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
    outcome: str          # claimed | owned | manual | aborted | unsure | verify (still going)
    reason: str = ""      # plain words, safe to show and send
    # where the user goes: the checkout page (manual) or the store page. verify: the link that
    # says "show me the window" (verify.Link; only works on this computer, "" if there is none)
    url: str = ""
    tell: bool = True     # False: already told about this giveaway, don't notify again
    store_page: bool = False  # manual, and url is the store page: there is no checkout page to press on


def _minutes(seconds: float) -> str:
    return f"{round(seconds / 60)} 分鐘" if seconds >= 60 else f"{round(seconds)} 秒"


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
                 clock: Callable[[], float] = time.monotonic, data_dir=None,
                 ask_seconds: float = ASK_SECONDS, verify_seconds: float = VERIFY_SECONDS):
        self.store = store
        self.settings = settings
        # data_dir: where the driver keeps its one diagnostic of an unrecognized checkout page
        self.driver_factory = driver_factory or (lambda: _default_driver(data_dir))
        self.open_url = open_url
        self.installed = installed
        self.clock = clock
        # The last run claimed nothing because the profile was in use: "login" (the sign-in
        # window is open) or "claim" (an earlier run is still going, or waiting for the user).
        self.paused = ""
        # A human verification: how long to wait for the user's yes (0: don't ask, go straight
        # to semi-automatic), then how long they have; poll: the pause between looks meanwhile.
        self.ask_seconds = ask_seconds
        self.verify_seconds = verify_seconds
        self.poll = 0.5
        # Results that came after run() returned (it returned when the run began waiting for
        # the user). Called on the run's thread.
        self.on_late: Callable[[list[ClaimResult]], Any] | None = None

    # ------------------------------------------------------------ consent and state
    def mode(self) -> str:
        return AUTO if self.installed() else SEMI

    def consent(self) -> dict[str, Any] | None:
        """The stored consent, of any wording still known (consented() says whether it covers
        what this version does)."""
        c = self.store.get(CONSENT_KEY) or {}
        v = c.get("version")
        return c if type(v) is int and 1 <= v <= CONSENT_VERSION else None

    def consented(self) -> bool:
        """Agreed to what this mode does: semi-automatic accepts either consent, automatic
        needs the one that warned about the risk (not one given while only semi was possible),
        in the wording that describes what is done now (CONSENT_NEEDED)."""
        c = self.consent()
        if not c or c["version"] < CONSENT_NEEDED[self.mode()]:
            return False
        return c.get("mode", AUTO) == AUTO or self.mode() == SEMI

    def reconsent_why(self) -> str:
        """Why needs_reconsent: "mode" (agreed while only semi-automatic was possible) or
        "version" (agreed to automatic claiming as an older version described it). "" if not."""
        if not self.needs_reconsent():
            return ""
        return "mode" if (self.consent() or {}).get("mode", AUTO) != AUTO else "version"

    def set_consent(self, agree: bool, now: float | None = None) -> None:
        self.store.put(CONSENT_KEY, {"version": CONSENT_VERSION, "mode": self.mode(),
                                     "ts": int(time.time() if now is None else now)} if agree else None)

    def enabled(self) -> bool:
        """On only when the setting is on *and* the user agreed in the app."""
        return bool(self.settings.get(SETTING)) and self.consented()

    def automatic(self) -> bool:
        return self.mode() == AUTO

    def needs_reconsent(self) -> bool:
        """Switched on and agreed, but not to what would be done now: while only semi-automatic
        was possible and the automatic part is installed now, or to an older description of
        automatic claiming. Nothing happens until the user agrees again."""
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
                "needs_reconsent": self.needs_reconsent(), "reconsent_why": self.reconsent_why(),
                "verify": waiting(),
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
                                              None: "Epic 登入視窗已關閉，無法確認是否已登入。" + UNKNOWN_HINT}[ok])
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
                             else "Epic 登入資料沒有完全刪除，請關掉所有 Edge 視窗後再試一次")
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
        self.paused = ""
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
        global _worker
        if not BUSY.acquire(blocking=False):
            working = _worker is not None and _worker.is_alive()
            log.info("Epic：專用視窗正在使用中，這次先不領取")
            self.paused = "claim" if working else "login"
            return []
        # The run gets a thread of its own: the browser can only be used from the thread that
        # opened it, and the run may wait a long time for the user while this scan goes on.
        job = _Job(self.clock() + BUDGET)
        worker = threading.Thread(target=self._work, args=(job, todo, now, today), name="epic-claim", daemon=True)
        try:
            worker.start()
        except BaseException:
            BUSY.release()
            raise
        _worker = worker
        job.handed.wait()
        with job.lock:
            if job.error is not None:
                raise job.error
            return list(job.results)

    def _work(self, job: _Job, todo, now: float, today: str) -> None:
        try:
            self._run(job, todo, now, today)
        except BaseException as e:
            if job.handed.is_set():   # nobody is waiting for it any more
                log.warning("Epic：自動領取出錯（%s）", type(e).__name__)
            else:
                job.error = e
        finally:
            BUSY.release()
            job.hand()

    def _deliver(self, job: _Job, r: ClaimResult) -> None:
        if job.add(r) and self.on_late is not None:
            try:
                self.on_late([r])
            except Exception as e:
                log.warning("Epic：通知 %s 的結果時出錯（%s）", r.deal.key, type(e).__name__)

    def _run(self, job: _Job, todo, now: float, today: str) -> None:
        session: drv.Driver | None = None
        job.why_not = "" if self.automatic() else "這個版本沒有自動領取元件（Playwright）"
        try:
            for deal, mark in todo:
                if STOP.is_set():   # closing: the rest is for the next start
                    break
                if unresolved(deal):   # no try is made, so none is counted: the next scan asks again
                    self._deliver(job, self._finish(self._no_offer(deal), {**mark, "ends_at": deal.ends_at},
                                                    now, interactive=True))
                    continue
                before = mark
                # Written before trying: a crash or power cut mid-try still counts as today's try.
                mark = {**mark, "day": today, "ends_at": deal.ends_at, "ts": int(now), "offer": offer_key(deal)}
                self.store.put(MARK + deal.key, mark)
                if not job.why_not and self.clock() > job.deadline:
                    job.why_not = "自動領取花太久，剩下的改成手動"
                if not job.why_not and session is None:
                    try:
                        session = self.driver_factory()
                    except drv.DriverError as e:
                        job.why_not = str(e)
                    except Exception as e:
                        log.warning("Epic：無法啟動自動領取（%s）", type(e).__name__)
                        job.why_not = BROKEN
                if job.why_not:
                    r = ClaimResult(deal, MANUAL, job.why_not)
                else:
                    try:
                        r = self._claim(session, deal, job)
                    except _Stopped:   # nothing was pressed and nobody was told: as if not tried
                        self.store.put(MARK + deal.key, before or None)
                        break
                    except Exception as e:  # a bug or a browser that died: this one goes to the user
                        log.warning("Epic：領取 %s 時出錯（%s）", deal.key, type(e).__name__)
                        r = ClaimResult(deal, MANUAL, BROKEN)
                if job.retell:   # the user took part in this try: what came of it is always told
                    mark = {k: v for k, v in mark.items() if k != "told"}
                    job.retell = False
                try:
                    r = self._finish(r, mark, now, interactive=True)
                except Exception as e:
                    log.warning("Epic：記錄 %s 的結果時出錯（%s）", deal.key, type(e).__name__)
                self._deliver(job, r)
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    log.warning("Epic：關閉瀏覽器時出錯")

    def _ask(self, session: drv.Driver, deal: Deal, job: _Job, look, blocked, value, pressed: bool = False):
        """A human verification is in the way. Ask the user; when they say yes, put the window in
        front of them and wait while they answer it. Nothing on the page is touched meanwhile.

        look(seconds, stop) looks at the page again (driver.wait_checkout or wait_order) and
        blocked(what it said) tells whether the verification is still there. Returns what the
        page says once it is gone (the caller carries on from there), or the ClaimResult when
        that didn't happen: no answer in ask_seconds, the user said no, not answered in
        verify_seconds, or the window was closed.
        pressed: "Place order" was pressed before the verification came up."""
        if self.ask_seconds <= 0:
            return value
        started = self.clock()
        link = verify.NOW.begin(deal.key, deal.title, self.ask_seconds)
        try:
            self.store.log_event("warn", "claim", f"自動領取《{deal.title}》（Epic）：Epic 要求人機驗證，等你同意後打開驗證視窗",
                                 [{"key": deal.key, "title": deal.title, "url": deal.url, "store": "epic",
                                   "result": VERIFY, "how": "自動"}])
            # The scan gets its results now and goes on; everything after this is late.
            self._deliver(job, ClaimResult(deal, VERIFY, CAPTCHA_REASON, url=link))
            job.hand()
            end = started + self.ask_seconds
            while not verify.NOW.agreed.is_set():
                if STOP.is_set():
                    return self._stopped(deal, pressed)
                if verify.NOW.declined.is_set():
                    job.retell = True
                    return self._gave_up(deal, job, f"{CAPTCHA_REASON}，你選擇自己領取")
                if self.clock() > end:
                    return self._gave_up(deal, job, f"{CAPTCHA_REASON}，等了 {_minutes(self.ask_seconds)}沒有等到你同意打開驗證視窗")
                value = look(1.0, STOP.is_set)
                if not blocked(value):   # it let the browser through by itself
                    return value
                verify.NOW.agreed.wait(self.poll)
            job.retell = True
            session.show()   # the user asked for it: only now does a window come forward
            verify.NOW.opened(self.verify_seconds)
            value = look(self.verify_seconds, STOP.is_set)
            if not blocked(value):
                return value
            if STOP.is_set():
                return self._stopped(deal, pressed)
            return self._gave_up(deal, job, f"Epic 的人機驗證過了 {_minutes(self.verify_seconds)}還沒有通過")
        except drv.DriverError as e:   # the window was closed, or couldn't be shown
            return self._gave_up(deal, job, str(e))
        finally:
            verify.NOW.end()
            job.deadline += self.clock() - started   # the wait is not the run's time

    @staticmethod
    def _gave_up(deal: Deal, job: _Job, reason: str) -> ClaimResult:
        job.why_not = CAPTCHA_REASON   # the run's other giveaways would only meet it again
        return ClaimResult(deal, MANUAL, reason)

    @staticmethod
    def _stopped(deal: Deal, pressed: bool) -> ClaimResult:
        if pressed:   # never pressed again: the user checks their library
            return ClaimResult(deal, UNSURE, UNSURE_REASON)
        raise _Stopped()

    def _claim(self, session: drv.Driver, deal: Deal, job: _Job) -> ClaimResult:
        ns, offer = deal.extra["epic_namespace"], deal.extra["epic_offer_id"]
        # Check 1 (the feed): 100% off, free to keep.
        if deal.discount_pct != 100 or not deal.free_to_keep or deal.price_final != 0:
            return ClaimResult(deal, ABORTED, "Epic 的資料顯示這款不是 100% 折扣")
        try:
            page = session.open_checkout(ns, offer)
        except drv.DriverError as e:
            return ClaimResult(deal, MANUAL, str(e))
        asked = False
        while True:
            if page.kind == drv.CAPTCHA and not asked:
                asked = True
                page = self._ask(session, deal, job, session.wait_checkout, lambda p: p.kind == drv.CAPTCHA, page)
                if isinstance(page, ClaimResult):
                    return page
                if not self.consented():   # withdrawn while it waited: nothing is pressed for the user
                    return ClaimResult(deal, MANUAL, WITHDRAWN)
            # After a verification the user answered, the page is checked exactly as before one.
            stop = self._checks(deal, page, ns, offer)
            if stop is not None:
                return stop
            try:
                after = session.place_order()
            except drv.DriverError as e:  # the driver's promise: raised only before pressing
                return ClaimResult(deal, MANUAL, str(e))
            except Exception as e:  # anything else may have come after the press: never press again
                log.warning("Epic：按「下訂單」時出錯（%s）", type(e).__name__)
                return ClaimResult(deal, UNSURE, UNSURE_REASON)
            if after != drv.NOT_PRESSED_CAPTCHA or asked:
                break
            page = drv.PageState(drv.CAPTCHA)   # it came up between the look and the press: nothing was pressed
        if after == drv.CAPTCHA:   # pressed, then asked to verify: the order goes through once answered
            after = self._ask(session, deal, job, session.wait_order, lambda a: a == drv.CAPTCHA, after, pressed=True)
            if isinstance(after, ClaimResult):
                return after
        if after == drv.DONE:
            return ClaimResult(deal, CLAIMED, "成功，已加入 Epic 收藏庫")
        if after in (drv.CAPTCHA, drv.NOT_PRESSED_CAPTCHA):
            return ClaimResult(deal, MANUAL, CAPTCHA_REASON)
        if after == drv.LOGIN:
            return ClaimResult(deal, MANUAL, LOGIN_REASON)
        if after == drv.NOT_FREE:
            return ClaimResult(deal, ABORTED, "結帳頁的總價不是 0")
        if after == drv.NOT_PRESSED:
            return self._redesign(deal, "按「下訂單」前讀不出總價或按鈕")
        return ClaimResult(deal, UNSURE, UNSURE_REASON)

    def _checks(self, deal: Deal, page: drv.PageState, ns: str, offer: str) -> ClaimResult | None:
        """What the checkout page says about pressing "Place order": None when everything agrees,
        otherwise how this try ends (nothing is pressed)."""
        if page.kind == drv.LOGIN:
            self._remember_login(False)   # the settings page should not keep saying 「已登入」
            return ClaimResult(deal, MANUAL, LOGIN_REASON)
        if page.kind == drv.CAPTCHA:
            return ClaimResult(deal, MANUAL, CAPTCHA_REASON)
        if page.kind == drv.OWNED:
            return ClaimResult(deal, OWNED, "已經擁有，不用領取")
        if page.kind != drv.READY:
            # No "Place order" button: the checkout page is no place to send the user either,
            # whatever the reason, so the manual link is the store page.
            if page.missing == drv.MISSING_BUTTON and deal.extra.get("epic_resolved"):
                # The offer was looked up from the store page, not given by the feed: a checkout
                # page with no order summary more likely means it can't be bought this way.
                log.warning("Epic：%s 的結帳頁沒有%s", deal.key, page.missing)
                self.store.log_event("warn", "epic", f"《{deal.title}》{NO_BUTTON}{self._saved(page)}")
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
        return None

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
        self.store.log_event("error", "epic", f"Epic 結帳頁可能改版：{what}，改成手動領取{self._saved(page)}")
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
                                   "result": r.outcome, "how": "自動"}])
        log.info("Epic %s: %s", deal.key, r.outcome)
        return r
