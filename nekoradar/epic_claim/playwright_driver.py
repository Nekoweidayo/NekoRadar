"""The real browser: the system Microsoft Edge, driven by Playwright (optional package).

Only imported when Playwright is installed. Uses the dedicated persistent profile
(profile.py), so the user's sign-in stays inside Edge's own profile files and is
never read or copied by NekoRadar.

Epic's pages change. Everything this file looks for on them is in SELECTORS and
the *_TEXT patterns below; when a required part can't be found, the page is
reported as UNKNOWN with `missing` set, the claimer falls back to the user, and
the log says which part was missing.
"""
from __future__ import annotations

import logging
import re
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
FIND_TIMEOUT = 20_000      # ms, for the order summary to appear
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


def _plain(e: BaseException) -> str:
    """Playwright's messages quote URLs and page call logs: keep only the kind of error."""
    return type(e).__name__


EDGE_FAILED = "Edge 無法開啟專用設定檔（可能已經開著）"


def _launch(pw, folder: Path, headless: bool, minimized: bool):
    # chromium_sandbox=True: Playwright otherwise adds --no-sandbox, which turns Edge's sandbox off
    # and makes Edge warn about an unsupported command-line flag. Nothing here hides automation.
    return pw.chromium.launch_persistent_context(
        str(folder), channel="msedge", headless=headless, no_viewport=True, chromium_sandbox=True,
        args=["--start-minimized"] if minimized and not headless else [])


class PlaywrightDriver(d.Driver):
    def __init__(self, folder: Path | None = None, minimized: bool = True, headless: bool = False):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise d.DriverUnavailable("沒有安裝自動領取元件（Playwright）") from None
        self._pw = self._ctx = None
        try:
            self.folder = profile.ensure(folder)
            self._pw = sync_playwright().start()
            self._ctx = _launch(self._pw, self.folder, headless, minimized)
            self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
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

    # ------------------------------------------------------------ Driver
    def open_checkout(self, namespace: str, offer_id: str) -> d.PageState:
        try:
            self._page.goto(d.checkout_url(namespace, offer_id), wait_until="domcontentloaded",
                            timeout=LOAD_TIMEOUT)
            deadline = time.monotonic() + FIND_TIMEOUT / 1000
            while True:
                if self._login_page():
                    return d.PageState(d.LOGIN)
                if self._captcha():
                    return d.PageState(d.CAPTCHA)
                if self._place_order_button() is not None:
                    break
                text = self._body_text()
                if OWNED_TEXT.search(text) and not NEEDS_BASE_TEXT.search(text):
                    return d.PageState(d.OWNED, offer=offer_of(self._page.url))
                if time.monotonic() > deadline:
                    return d.PageState(d.UNKNOWN, offer=offer_of(self._page.url), missing="「下訂單」按鈕")
                self._page.wait_for_timeout(1000)
            total, found = self._total()
            if not found:
                return d.PageState(d.UNKNOWN, offer=offer_of(self._page.url), missing="總價")
            return d.PageState(d.READY, offer=offer_of(self._page.url), total=total)
        except Exception as e:
            log.warning("Epic：打開結帳頁失敗（%s）", _plain(e))
            raise d.DriverError("打開 Epic 結帳頁失敗") from None

    def place_order(self) -> str:
        try:
            if self._captcha():
                return d.CAPTCHA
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
        try:
            deadline = time.monotonic() + RESULT_TIMEOUT
            while time.monotonic() < deadline:
                self._page.wait_for_timeout(1000)
                if self._captcha():
                    return d.CAPTCHA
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
HANDED_OFF = 3.0   # s: Edge returning this fast passed the address to a window already open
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
    """Edge, the dedicated profile, the sign-in page: no other flag (the window is a normal browser)."""
    return [str(edge), f"--user-data-dir={folder}", LOGIN]


def login_window(folder: Path | None = None, popen=None, check=None, clock=time.monotonic) -> bool | None:
    """Open Epic's sign-in page in the system Edge on the dedicated profile, as a normal browser,
    and wait until the user closes that window. Then check (check_login) whether the sign-in took:
    True / False, or None when that couldn't be told."""
    import subprocess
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
        code = proc.wait()
    except Exception as e:
        log.warning("Epic：無法啟動 Edge 登入視窗（%s）", _plain(e))
        raise d.DriverUnavailable(EDGE_FAILED) from None
    if clock() - started < HANDED_OFF:
        # Edge gave the address to a window of this profile that was already open (or failed):
        # the user hasn't signed in yet, so don't check now.
        log.info("Epic 登入視窗：Edge 馬上結束（代碼 %s）", code)
        raise d.DriverError("Epic 專用的 Edge 視窗好像已經開著：請在那個視窗登入，關掉後再按一次「登入 Epic」")
    return check(folder)


def judge_login(path: str, title: str, challenge: bool, on_account_for: float) -> bool | None:
    """One look at the account page: False = sent to sign in, True = the account page itself
    stayed up long enough, None = can't tell yet (a verification page, an error, loading)."""
    if path.startswith("/id/"):
        return False
    if challenge or CHALLENGE_TITLE.search(title or ""):
        return None
    if path.startswith("/account/") and on_account_for >= SETTLE:
        return True
    return None


def check_login(folder: Path | None = None, headless: bool = False, route=None) -> bool | None:
    """Whether the dedicated profile is signed in to Epic: open the account page (minimized;
    headless Edge gets stuck on Cloudflare's verification page, which used to read as "signed
    in") and look where it lands. True only on positive evidence; None when it can't be told."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    try:
        with sync_playwright() as pw:
            ctx = _launch(pw, profile.ensure(folder), headless=headless, minimized=True)
            try:
                if route is not None:
                    ctx.route("**/*", route)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(ACCOUNT, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT)
                start = time.monotonic()
                since = None   # when the account page (not a verification page) was first seen
                while time.monotonic() - start < CHECK_TIMEOUT:
                    parts = urllib.parse.urlsplit(page.url)
                    challenge = any(h in (f.url or "") for f in page.frames for h in CHALLENGE_HOSTS)
                    title = page.title()
                    calm = parts.path.startswith("/account/") and not challenge and not CHALLENGE_TITLE.search(title)
                    since = (since or time.monotonic()) if calm else None
                    seen = judge_login(parts.path, title, challenge, time.monotonic() - since if since else 0.0)
                    if seen is not None:
                        return seen
                    page.wait_for_timeout(1000)
                return None
            finally:
                ctx.close()
    except Exception as e:
        log.info("Epic：無法確認登入狀態（%s）", _plain(e))
        return None
