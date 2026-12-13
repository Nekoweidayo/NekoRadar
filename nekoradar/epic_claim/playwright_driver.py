"""The real browser: the system Microsoft Edge, driven by Playwright (optional package).

Only imported when Playwright is installed. Uses the dedicated persistent profile
(profile.py), so the user's sign-in stays inside Edge's own profile files and is
never read or copied by NekoRadar.

Epic's pages change. Everything this file looks for on them is in SELECTORS and
the *_TEXT patterns below; when a required part can't be found, the page is
reported as UNKNOWN with `missing` set, the claimer falls back to the user, and
the log says which part was missing. A screenshot and a short summary of that page
are kept in the data folder (save_diagnostic): the latest only, on this computer only.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import time
import urllib.parse
from pathlib import Path

from . import driver as d
from . import profile

log = logging.getLogger("nekoradar.epic")

LOGIN = "https://www.epicgames.com/id/login?redirectUrl=https%3A%2F%2Fstore.epicgames.com%2F"
ACCOUNT = "https://www.epicgames.com/account/personal"

SELECTORS = {
    "place_order": ["button.payment-order-confirm__btn", "[data-testid='purchase-cta-button']"],
    "total": [".payment-summaries__total .payment-price__value", ".payment-order-summary__total .payment-price__value",
              "[data-testid='order-summary-total']", ".order-summary-total"],
    "captcha": ["iframe[src*='hcaptcha']", "iframe[src*='arkoselabs']", "iframe[id^='talon_frame']",
                "[id^='h_captcha_challenge']"],
}
PLACE_ORDER_TEXT = re.compile(r"^\s*(place order|下訂單|下单|下單)\s*$", re.I)
TOTAL_LABEL = re.compile(r"^\s*(total|總計|总计|合計|總額)\s*$", re.I)
# "You already own this" — but not a DLC's "You must already own the base game".
OWNED_TEXT = re.compile(r"(?<!must )already own|已擁有此|已经拥有此|已經擁有", re.I)
NEEDS_BASE_TEXT = re.compile(r"must (already )?own|需要先擁有|必須擁有|需要拥有", re.I)
DONE_TEXT = re.compile(r"thanks for your order|thank you for your order|感謝您的訂購|感谢您的订购|訂購完成|订购完成", re.I)
FREE_TEXT = re.compile(r"^\s*(free|免費|免费)\s*$", re.I)
CAPTCHA_HOSTS = ("hcaptcha.com", "arkoselabs.com", "talon")
AMOUNT = re.compile(r"\d[\d.,]*")
CURRENCY_REST = re.compile(r"^[\s$€£¥₩₹]*[A-Za-z]{0,3}[\s$€£¥₩₹]*$")

LOAD_TIMEOUT = 45_000      # ms
# s the sign-in page must stay up before it counts: with a saved sign-in, Epic can pass through
# /id/ for a moment to renew the session and come back by itself.
LOGIN_SETTLE = 6.0
# Playwright's words for "the page went away under this call" (it is navigating): wait and look again.
# Only the message's first line counts: the call log under it can say "waiting for scheduled
# navigations to finish" about any call that timed out.
NAVIGATING = re.compile(r"most likely because of a navigation|frame was detached|execution context was destroyed", re.I)
FIND_TIMEOUT = 20_000      # ms, for the order summary to appear
# s a Cloudflare verification page ("請稍候…" / "Just a moment…") must stay up before it counts as
# a human-verification challenge: an ordinary browser is often let through after a moment. Nothing
# is done to get past it: when it stays, the giveaway goes to the user like any other captcha.
CHALLENGE_SETTLE = 8.0
RESULT_TIMEOUT = 40        # s, after pressing Place order


def parse_price(text: str) -> float | None:
    """The one amount in a total: 'NT$0' / '$0.00' / '0,00 €' / '免費' -> 0.0, 'NT$268' -> 268.0.
    None when it isn't clearly one amount: no digits, several numbers ('0 items · NT$268'),
    or words around the number ('0 items')."""
    text = (text or "").strip()
    if FREE_TEXT.match(text):
        return 0.0
    amounts = AMOUNT.findall(text)
    if len(amounts) != 1 or not CURRENCY_REST.match(AMOUNT.sub(" ", text)):
        return None
    digits = amounts[0].rstrip(".,")
    if "," in digits and "." in digits:
        digits = digits.replace(",", "")
    elif "," in digits:  # 1,234 or 0,00
        digits = digits.replace(",", "." if re.search(r",\d{1,2}$", digits) else "")
    try:
        return float(digits)
    except ValueError:
        return None


def offer_of(url: str) -> str:
    """'...purchase?offers=1-ns-id' -> 'ns-id'."""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    first = (q.get("offers") or [""])[0].split(",")[0]
    return first[2:] if first.startswith("1-") else ""


DIAGNOSTIC = "epic-checkout-diagnostic"   # .png and .txt in the data folder
DIAG_BUTTONS = 40      # at most this many button texts,
DIAG_TEXT = 80         # each cut to this many characters
SHOT_TIMEOUT = 10_000  # ms
DIAG_BUTTON = ":is(button, [role='button'], input[type='submit'])" + "".join(
    f":not({outside} *)" for outside in ("header", "nav", "[role='banner']", "[role='navigation']"))


def _host(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url or "").hostname or ""
    except ValueError:
        return ""


def describe_page(page, missing: str) -> list[str]:
    """What a person needs to see why the checkout page wasn't recognized, and nothing more:
    the address without its query string, the offer in it, the title, the texts of the buttons
    on show and the host of each frame. No cookies, no storage, no page HTML. Buttons in the
    page's header and navigation are left out: that is where the account's name is shown."""
    lines = [f"時間：{time.strftime('%Y-%m-%d %H:%M:%S')}", f"找不到：{missing}"]
    try:
        url = page.url
        parts = urllib.parse.urlsplit(url)
        lines += [f"網址：{parts.scheme}://{parts.hostname or ''}{parts.path}", f"結帳商品：{offer_of(url) or '（網址裡沒有）'}"]
    except Exception as e:
        lines.append(f"網址：讀不到（{_plain(e)}）")
    try:
        lines.append(f"頁面標題：{' '.join(page.title().split())[:200]}")
    except Exception as e:
        lines.append(f"頁面標題：讀不到（{_plain(e)}）")
    try:
        frames = list(page.frames)
    except Exception:
        frames = []
    lines.append("各 frame 的主機：" + ("、".join(_host(f.url) or "（空白）" for f in frames) or "讀不到"))
    buttons: list[str] = []
    for f in frames:
        try:
            loc = f.locator(DIAG_BUTTON)
            for i in range(min(loc.count(), DIAG_BUTTONS)):
                b = loc.nth(i)
                if len(buttons) < DIAG_BUTTONS and b.is_visible():
                    text = " ".join(b.inner_text(timeout=2_000).split())[:DIAG_TEXT]
                    buttons.append(f"- {text or '（沒有文字）'}（{_host(f.url) or '空白'}）")
        except Exception:
            continue
    lines.append("看得見的按鈕：" + ("" if buttons else "沒有"))
    return lines + buttons


def save_diagnostic(page, folder: Path, missing: str) -> str:
    """Keep one screenshot and one summary of an unrecognized checkout page in folder, replacing
    the ones from last time. Stays on this computer: nothing here sends them anywhere. Best
    effort; returns what was kept the way the log names it ("data 裡（epic-checkout-diagnostic.png
    和 .txt）", or just the .txt when the screenshot failed), "" when nothing could be written."""
    shot, note = folder / f"{DIAGNOSTIC}.png", folder / f"{DIAGNOSTIC}.txt"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for old in (shot, note):   # first, so a screenshot that fails doesn't leave last time's beside the new summary
            old.unlink(missing_ok=True)
        tmp = folder / f"{DIAGNOSTIC}.txt.tmp"
        tmp.write_text("\n".join(describe_page(page, missing)) + "\n", encoding="utf-8")
        os.replace(tmp, note)
    except Exception as e:
        log.warning("Epic：無法儲存結帳頁的診斷摘要（%s）", _plain(e))
        return ""
    try:
        tmp = folder / f"{DIAGNOSTIC}.tmp.png"
        page.screenshot(path=str(tmp), timeout=SHOT_TIMEOUT)
        os.replace(tmp, shot)
        kept = f"{folder.name} 裡（{DIAGNOSTIC}.png 和 .txt）"
    except Exception as e:   # a minimized window can refuse: the summary is still there
        log.info("Epic：無法儲存結帳頁的截圖（%s）", _plain(e))
        (folder / f"{DIAGNOSTIC}.tmp.png").unlink(missing_ok=True)
        kept = f"{folder.name} 裡（{note.name}）"
    log.warning("Epic：結帳頁看不懂，診斷資料存在 %s（只在這台電腦）", kept)
    return kept


def _plain(e: BaseException) -> str:
    """Playwright's messages quote URLs and page call logs: keep only the kind of error."""
    return type(e).__name__


EDGE_FAILED = "Edge 無法開啟專用設定檔（可能已經開著）"


def _launch(pw, folder: Path, headless: bool, minimized: bool):
    # chromium_sandbox=True: Playwright otherwise adds --no-sandbox, which turns Edge's sandbox off
    # and makes Edge warn about an unsupported command-line flag. Nothing here hides automation.
    # Edge ignores --start-minimized when Playwright starts it: _first_page minimizes the window.
    return pw.chromium.launch_persistent_context(
        str(folder), channel="msedge", headless=headless, no_viewport=True, chromium_sandbox=True)


def _first_page(ctx, minimized: bool):
    """The context's page; its window minimized (to the taskbar) when asked. Window management
    only (Browser.setWindowBounds): the page itself is not touched. Best effort."""
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    if minimized:
        try:
            cdp = ctx.new_cdp_session(page)
            window = cdp.send("Browser.getWindowForTarget")["windowId"]
            cdp.send("Browser.setWindowBounds", {"windowId": window, "bounds": {"windowState": "minimized"}})
        except Exception as e:
            log.info("Epic：無法縮小視窗（%s）", _plain(e))
    return page


class PlaywrightDriver(d.Driver):
    diagnostics: Path | None = None   # the data folder; None: keep no diagnostic

    def __init__(self, folder: Path | None = None, minimized: bool = True, headless: bool = False,
                 diagnostics: Path | None = None):
        self.diagnostics = diagnostics
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise d.DriverUnavailable("沒有安裝自動領取元件（Playwright）") from None
        self._pw = self._ctx = None
        try:
            self.folder = profile.ensure(folder)
            self._pw = sync_playwright().start()
            self._ctx = _launch(self._pw, self.folder, headless, minimized)
            self._page = _first_page(self._ctx, minimized and not headless)
        except profile.ProfileRefused:
            self.close()
            raise d.DriverUnavailable("Epic 專用設定檔的位置不是 NekoRadar 自己的資料夾") from None
        except BaseException as e:  # also stops Playwright's Node process when Edge won't start
            self.close()
            log.warning("Epic：無法啟動 Edge（%s）", _plain(e))
            if not isinstance(e, Exception):
                raise
            raise d.DriverUnavailable(EDGE_FAILED) from None

    # ------------------------------------------------------------ helpers
    def _all(self, names: str):
        for css in SELECTORS[names]:
            loc = self._page.locator(css)
            try:
                for i in range(loc.count()):
                    yield loc.nth(i)
            except Exception:
                continue

    def _first(self, names: str):
        return next(iter(self._all(names)), None)

    def _login_page(self) -> bool:
        parts = urllib.parse.urlsplit(self._page.url)
        return parts.netloc.endswith("epicgames.com") and parts.path.startswith("/id/")

    def _captcha(self) -> bool:
        """A challenge the user can see. Epic keeps hidden challenge frames on the page."""
        for el in self._all("captcha"):
            try:
                if el.is_visible():
                    return True
            except Exception:
                continue
        for f in self._page.frames:
            if f is self._page.main_frame or not any(h in (f.url or "") for h in CAPTCHA_HOSTS):
                continue
            try:
                el = f.frame_element()
                if el.is_visible():
                    return True
            except Exception:
                continue
        return False

    def _challenge(self) -> bool:
        """Cloudflare's verification page instead of the checkout page: its title, or a frame of
        its challenge on show (CHALLENGE_TITLE, CHALLENGE_HOSTS: the same signs check_login reads)."""
        if CHALLENGE_TITLE.search(self._page.title() or ""):
            return True
        for f in self._page.frames:
            if f is self._page.main_frame or not any(h in (f.url or "") for h in CHALLENGE_HOSTS):
                continue
            try:
                if f.frame_element().is_visible():
                    return True
            except Exception:
                continue
        return False

    def _body_text(self) -> str:
        try:
            return self._page.locator("body").inner_text(timeout=5_000)
        except Exception:
            return ""

    def _place_order_button(self):
        btn = self._first("place_order")
        if btn is not None:
            return btn
        loc = self._page.get_by_role("button", name=PLACE_ORDER_TEXT)
        return loc.first if loc.count() else None

    def _total(self) -> tuple[float | None, bool]:
        """(total, found). Looks for the known total element, then for a 'Total' label's row.
        Either way the text must hold exactly one amount (parse_price)."""
        el = self._first("total")
        if el is not None:
            return parse_price(el.inner_text(timeout=5_000)), True
        label = self._page.get_by_text(TOTAL_LABEL)
        if label.count():
            own = label.first.inner_text(timeout=5_000)
            row = label.first.locator("xpath=..").inner_text(timeout=5_000)
            return parse_price(row.replace(own, "", 1)), True
        return None, False

    def _unknown(self, missing: str) -> d.PageState:
        saved = save_diagnostic(self._page, self.diagnostics, missing) if self.diagnostics else ""
        return d.PageState(d.UNKNOWN, offer=offer_of(self._page.url), missing=missing, diagnostic=saved)

    # ------------------------------------------------------------ Driver
    def open_checkout(self, namespace: str, offer_id: str) -> d.PageState:
        try:
            self._page.goto(d.checkout_url(namespace, offer_id), wait_until="domcontentloaded",
                            timeout=LOAD_TIMEOUT)
            return self._look(None, None)
        except Exception as e:
            log.warning("Epic：打開結帳頁失敗（%s）", _plain(e))
            raise d.DriverError("打開 Epic 結帳頁失敗") from None

    def show(self) -> None:
        """Window management only (like _first_page): un-minimize the window and bring it forward."""
        try:
            cdp = self._ctx.new_cdp_session(self._page)
            window = cdp.send("Browser.getWindowForTarget")["windowId"]
            cdp.send("Browser.setWindowBounds", {"windowId": window, "bounds": {"windowState": "normal"}})
            self._page.bring_to_front()
        except Exception as e:
            log.warning("Epic：無法把視窗帶到前面（%s）", _plain(e))
            raise d.DriverError("無法打開 Epic 驗證視窗") from None

    def wait_checkout(self, seconds: float, stop=None) -> d.PageState:
        try:
            if _closed(self._page):
                raise RuntimeError("the window was closed")
            return self._look(time.monotonic() + seconds, stop)
        except Exception as e:
            log.warning("Epic：等人機驗證時出錯（%s）", _plain(e))
            raise d.DriverError("Epic 驗證視窗已經關掉，或讀不到畫面") from None

    def _look(self, patient_until: float | None, stop) -> d.PageState:
        """What the open page shows. patient_until None (open_checkout): a challenge that stays
        is reported at once (a captcha) or after CHALLENGE_SETTLE (Cloudflare's page). With a
        time (wait_checkout): a challenge is waited on until then; once none shows, the checkout
        page gets FIND_TIMEOUT to appear, as after opening it."""
        deadline = time.monotonic() + FIND_TIMEOUT / 1000
        on_login = None   # since when the sign-in page has been showing
        challenged = None  # since when Cloudflare's verification page has been showing
        while True:
            try:
                if self._login_page():
                    on_login = on_login or time.monotonic()
                    if time.monotonic() - on_login >= LOGIN_SETTLE or time.monotonic() > deadline:
                        return d.PageState(d.LOGIN)
                    _pause(self._page, 500)
                    continue
                on_login = None
                captcha = self._captcha()
                if captcha or self._challenge():
                    if patient_until is not None:   # the user is answering it: wait, press nothing
                        if time.monotonic() > patient_until or (stop is not None and stop()):
                            return d.PageState(d.CAPTCHA)
                        deadline = time.monotonic() + FIND_TIMEOUT / 1000
                        _pause(self._page, 1000)
                        continue
                    challenged = challenged or time.monotonic()
                    if captcha or time.monotonic() - challenged >= CHALLENGE_SETTLE or time.monotonic() > deadline:
                        return d.PageState(d.CAPTCHA)
                    _pause(self._page, 500)
                    continue
                challenged = None
                if self._place_order_button() is not None:
                    break
                text = self._body_text()
            except Exception as e:
                if not _navigating(e):
                    raise
                # Coming back from /id/ (or another hop): still navigating, look again. Only the
                # look at the checkout page gets here (the /id/ check reads the URL, which can't
                # fail), so the sign-in timer is already off.
                log.debug("Epic 結帳頁：頁面正在跳轉（%s）", _plain(e))
                text = ""
            if OWNED_TEXT.search(text) and not NEEDS_BASE_TEXT.search(text):
                return d.PageState(d.OWNED, offer=offer_of(self._page.url))
            if time.monotonic() > deadline:
                return self._unknown(d.MISSING_BUTTON)
            _pause(self._page, 1000)
        total, found = self._total()
        if not found:
            return self._unknown(d.MISSING_TOTAL)
        return d.PageState(d.READY, offer=offer_of(self._page.url), total=total)

    def place_order(self) -> str:
        try:
            if self._captcha() or self._challenge():
                return d.NOT_PRESSED_CAPTCHA
            btn = self._place_order_button()
            total, found = self._total()
            if btn is None or not found or total is None:
                return d.NOT_PRESSED
            if total != 0:
                return d.NOT_FREE
        except Exception as e:
            log.warning("Epic：按下訂單前出錯（%s）", _plain(e))
            raise d.DriverError("準備按「下訂單」時出錯") from None
        try:
            btn.click(timeout=10_000)
        except Exception as e:  # the click may have gone through before the error: not known
            log.warning("Epic：按下訂單時出錯（%s）", _plain(e))
            return d.NO_CONFIRMATION
        return self._outcome(None, None)

    def wait_order(self, seconds: float, stop=None) -> str:
        return self._outcome(time.monotonic() + seconds, stop)

    def _outcome(self, patient_until: float | None, stop) -> str:
        """What came of the press. patient_until None (place_order): a challenge is reported at
        once. With a time (wait_order): it is waited on until then, and once none shows the
        confirmation gets RESULT_TIMEOUT to appear. Never presses; never raises."""
        try:
            deadline = time.monotonic() + RESULT_TIMEOUT
            while time.monotonic() < deadline:
                self._page.wait_for_timeout(1000)
                if self._captcha():
                    if patient_until is None or time.monotonic() > patient_until or (stop is not None and stop()):
                        return d.CAPTCHA
                    deadline = time.monotonic() + RESULT_TIMEOUT
                    continue
                if self._login_page():
                    return d.LOGIN
                if DONE_TEXT.search(self._body_text()):
                    return d.DONE
        except Exception as e:  # pressed already: whatever happened, it's not known whether it worked
            log.warning("Epic：按下訂單後讀取結果時出錯（%s）", _plain(e))
        return d.NO_CONFIRMATION

    def close(self) -> None:
        for step in (getattr(self._ctx, "close", None), getattr(self._pw, "stop", None)):
            if step is None:
                continue
            try:
                step()
            except Exception:
                pass


# The sign-in window is the system Edge itself, started like any other program: no Playwright,
# so nothing in it looks automated (Epic's and Cloudflare's checks kept failing in a Playwright
# window, which reports navigator.webdriver). Only the check afterwards uses Playwright.
EDGE_PATHS = (r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
              r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
              r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe")
HANDED_OFF = 3.0   # s: Edge returning this fast (exit code 0) passed the address to a window already open
LOGIN_WAIT = 15 * 60   # s: stop waiting for the sign-in window after this (the BUSY lock is released)
LOGIN_WAIT_TEXT = "登入視窗開太久，已停止等待。還要登入的話，在那個 Edge 視窗登入後關掉它，再按一次「登入 Epic」確認。"
CHECK_TIMEOUT = 25.0   # s, for the account page to settle
SETTLE = 6.0           # s on the account page (not a verification page) before it counts as signed in
CHALLENGE_TITLE = re.compile(r"just a moment|attention required|請稍候|请稍候|稍候|checking your browser", re.I)
CHALLENGE_HOSTS = ("challenges.cloudflare.com",)


def find_edge() -> Path | None:
    """msedge.exe: where Windows registered it (App Paths), else its usual places."""
    import os
    try:
        import winreg
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, r"Software\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as k:
                    p = Path(winreg.QueryValueEx(k, "")[0])
                    if p.is_file():
                        return p
            except OSError:
                continue
    except ImportError:
        pass
    for raw in EDGE_PATHS:
        p = Path(os.path.expandvars(raw))
        if p.is_file():
            return p
    return None


def edge_command(edge: Path, folder: Path) -> list[str]:
    """Edge, the dedicated profile, the sign-in page. --no-first-run only skips the first-run
    wizard (which offers to import the main Edge profile's data); nothing else is added."""
    return [str(edge), f"--user-data-dir={folder}", "--no-first-run", LOGIN]


def login_window(folder: Path | None = None, popen=None, check=None, clock=time.monotonic,
                 on_check=None, wait=LOGIN_WAIT) -> bool | None:
    """Open Epic's sign-in page in the system Edge on the dedicated profile, as a normal browser,
    and wait (at most `wait` seconds) until the user closes that window. Then call on_check() and
    check (check_login) whether the sign-in took: True / False, or None when that couldn't be told."""
    popen = popen or subprocess.Popen
    check = check or check_login
    try:
        folder = profile.ensure(folder)
    except profile.ProfileRefused:
        raise d.DriverUnavailable("Epic 專用設定檔的位置不是 NekoRadar 自己的資料夾") from None
    except OSError as e:
        log.warning("Epic：無法建立專用設定檔（%s）", _plain(e))
        raise d.DriverUnavailable(EDGE_FAILED) from None
    edge = find_edge()
    if edge is None:
        raise d.DriverUnavailable("找不到 Microsoft Edge，無法打開 Epic 登入視窗")
    started = clock()
    try:
        proc = popen(edge_command(edge, folder))
    except Exception as e:
        log.warning("Epic：無法啟動 Edge 登入視窗（%s）", _plain(e))
        raise d.DriverUnavailable(EDGE_FAILED) from None
    try:
        code = proc.wait(timeout=wait)
    except subprocess.TimeoutExpired:
        log.info("Epic 登入視窗開了超過 %d 分鐘，不再等待", wait // 60)
        raise d.DriverError(LOGIN_WAIT_TEXT) from None
    if clock() - started < HANDED_OFF:
        log.info("Epic 登入視窗：Edge 馬上結束（代碼 %s）", code)
        if code != 0:   # Edge itself failed
            raise d.DriverUnavailable(EDGE_FAILED)
        # Edge gave the address to a window of this profile that was already open:
        # the user hasn't signed in yet, so don't check now.
        raise d.DriverError("Epic 專用的 Edge 視窗好像已經開著：請在那個視窗登入，關掉後再按一次「登入 Epic」")
    if on_check is not None:
        on_check()
    return check(folder)


def _navigating(e: Exception) -> bool:
    return bool(NAVIGATING.search(str(e).partition("\n")[0]))


def _closed(page) -> bool:
    try:
        return bool(page.is_closed())
    except Exception:
        return True


def _pause(page, ms: int) -> None:
    """Wait on the page; a page in the middle of navigating can refuse, then just sleep. A page
    the user closed raises on: waiting it out would read the last page seen as the answer."""
    try:
        page.wait_for_timeout(ms)
    except Exception as e:
        if not _navigating(e) and _closed(page):
            raise
        time.sleep(ms / 1000)


def judge_login(path: str, title: str, challenge: bool, on_account_for: float, on_login_for: float = 0.0) -> bool | None:
    """One look at the account page: False = the sign-in page stayed up (LOGIN_SETTLE), True =
    the account page itself stayed up (SETTLE), None = can't tell yet (a verification page, an
    error, loading, or passing through /id/ to renew the session)."""
    if path.startswith("/id/"):
        return False if on_login_for >= LOGIN_SETTLE else None
    if challenge or CHALLENGE_TITLE.search(title or ""):
        return None
    if path.startswith("/account/") and on_account_for >= SETTLE:
        return True
    return None


def check_login(folder: Path | None = None, headless: bool = False, route=None) -> bool | None:
    """Whether the dedicated profile is signed in to Epic: open the account page in a minimized
    window (headless Edge gets stuck on Cloudflare's verification page, which used to read as
    "signed in") and look where it settles. True only on positive evidence; None when it can't
    be told. Logs the pages it passed through (paths only, never query strings)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    trail: list[str] = []
    result: bool | None = None
    try:
        with sync_playwright() as pw:
            ctx = _launch(pw, profile.ensure(folder), headless=headless, minimized=True)
            try:
                if route is not None:
                    ctx.route("**/*", route)
                page = _first_page(ctx, minimized=not headless)
                page.goto(ACCOUNT, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT)
                start = time.monotonic()
                calm_since = login_since = None
                while time.monotonic() - start < CHECK_TIMEOUT:
                    try:
                        parts = urllib.parse.urlsplit(page.url)
                        if not trail or trail[-1] != parts.path:
                            trail.append(parts.path)
                        challenge = any(h in (f.url or "") for f in page.frames for h in CHALLENGE_HOSTS)
                        title = page.title()
                    except Exception as e:
                        # The page is navigating (e.g. Cloudflare just let it through): "Execution
                        # context was destroyed". Start the settling over and look again.
                        log.debug("Epic 登入檢查：頁面正在跳轉（%s）", _plain(e))
                        calm_since = login_since = None
                        _pause(page, 1000)
                        continue
                    now = time.monotonic()
                    calm = parts.path.startswith("/account/") and not challenge and not CHALLENGE_TITLE.search(title)
                    calm_since = (calm_since or now) if calm else None
                    login_since = (login_since or now) if parts.path.startswith("/id/") else None
                    result = judge_login(parts.path, title, challenge, now - calm_since if calm_since else 0.0,
                                         now - login_since if login_since else 0.0)
                    if result is not None:
                        break
                    _pause(page, 1000)
            finally:
                ctx.close()
    except Exception as e:
        log.info("Epic：無法確認登入狀態（%s）", _plain(e))
        result = None
    log.info("Epic 登入檢查：%s（經過 %s）", {True: "已登入", False: "沒登入", None: "無法確認"}[result],
             " → ".join(trail) or "沒有打開頁面")
    return result
