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

CHECKOUT = "https://store.epicgames.com/purchase?offers=1-{namespace}-{offer}"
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
OWNED_TEXT = re.compile(r"already own|已擁有|已拥有|已經擁有", re.I)
DONE_TEXT = re.compile(r"thanks for your order|thank you for your order|感謝您的訂購|感谢您的订购|訂購完成|订购完成", re.I)
FREE_TEXT = re.compile(r"^\s*(free|免費|免费)\s*$", re.I)
CAPTCHA_HOSTS = ("hcaptcha.com", "arkoselabs.com", "talon")

LOAD_TIMEOUT = 45_000      # ms
FIND_TIMEOUT = 20_000      # ms, for the order summary to appear
RESULT_TIMEOUT = 40        # s, after pressing Place order


def parse_price(text: str) -> float | None:
    """'NT$0' / '$0.00' / '免費' -> 0.0; 'NT$268' -> 268.0; '' or no digits -> None."""
    text = (text or "").strip()
    if FREE_TEXT.match(text):
        return 0.0
    m = re.search(r"\d[\d,.\s]*", text)
    if not m:
        return None
    digits = re.sub(r"[^\d.,]", "", m.group(0))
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


def _plain(e: Exception) -> str:
    """Playwright's messages quote URLs and page call logs: keep only the kind of error."""
    return type(e).__name__


class PlaywrightDriver(d.Driver):
    def __init__(self, folder: Path | None = None, minimized: bool = True, headless: bool = False):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise d.DriverUnavailable("沒有安裝自動領取元件（Playwright）") from e
        self.folder = profile.ensure(folder)
        self._pw = sync_playwright().start()
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(self.folder), channel="msedge", headless=headless, no_viewport=True,
                args=["--start-minimized"] if minimized and not headless else [])
        except Exception as e:
            self._pw.stop()
            log.warning("Epic：無法啟動 Microsoft Edge（%s）", _plain(e))
            raise d.DriverUnavailable("無法啟動 Microsoft Edge（這台電腦可能沒有安裝 Edge）") from None
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()

    # ------------------------------------------------------------ helpers
    def _first(self, names: str):
        for css in SELECTORS[names]:
            loc = self._page.locator(css)
            try:
                if loc.count():
                    return loc.first
            except Exception:
                continue
        return None

    def _login_page(self) -> bool:
        parts = urllib.parse.urlsplit(self._page.url)
        return parts.netloc.endswith("epicgames.com") and parts.path.startswith("/id/")

    def _captcha(self) -> bool:
        if self._first("captcha") is not None:
            return True
        return any(any(h in (f.url or "") for h in CAPTCHA_HOSTS) for f in self._page.frames)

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
        """(total, found). Looks for the known total element, then for a 'Total' label's row."""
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
            self._page.goto(CHECKOUT.format(namespace=namespace, offer=offer_id),
                            wait_until="domcontentloaded", timeout=LOAD_TIMEOUT)
            deadline = time.monotonic() + FIND_TIMEOUT / 1000
            while True:
                if self._login_page():
                    return d.PageState(d.LOGIN)
                if self._captcha():
                    return d.PageState(d.CAPTCHA)
                if OWNED_TEXT.search(self._body_text()):
                    return d.PageState(d.OWNED, offer=offer_of(self._page.url))
                if self._place_order_button() is not None:
                    break
                if time.monotonic() > deadline:
                    return d.PageState(d.UNKNOWN, offer=offer_of(self._page.url), missing="「下訂單」按鈕")
                self._page.wait_for_timeout(1000)
            total, found = self._total()
            if not found:
                return d.PageState(d.UNKNOWN, offer=offer_of(self._page.url), missing="總價")
            return d.PageState(d.READY, offer=offer_of(self._page.url), total=total)
        except d.DriverError:
            raise
        except Exception as e:
            log.warning("Epic：打開結帳頁失敗（%s）", _plain(e))
            raise d.DriverError("打開 Epic 結帳頁失敗") from None

    def place_order(self) -> str:
        try:
            btn = self._place_order_button()
            if btn is None:
                return d.UNKNOWN
            btn.click(timeout=10_000)
            deadline = time.monotonic() + RESULT_TIMEOUT
            while time.monotonic() < deadline:
                self._page.wait_for_timeout(1000)
                if self._captcha():
                    return d.CAPTCHA
                if self._login_page():
                    return d.LOGIN
                if DONE_TEXT.search(self._body_text()):
                    return d.DONE
            return d.UNKNOWN
        except Exception as e:
            log.warning("Epic：按下訂單時出錯（%s）", _plain(e))
            raise d.DriverError("按「下訂單」時出錯") from None

    def close(self) -> None:
        for step in (self._ctx.close, self._pw.stop):
            try:
                step()
            except Exception:
                pass


def login_window(folder: Path | None = None) -> bool | None:
    """Open Edge on Epic's sign-in page in the dedicated profile and wait until the user
    closes the window. Then look (headless, same profile) whether the sign-in took:
    True / False, or None when that couldn't be told."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise d.DriverUnavailable("沒有安裝自動領取元件（Playwright）") from e
    folder = profile.ensure(folder)
    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(str(folder), channel="msedge", headless=False,
                                                       no_viewport=True)
        except Exception as e:
            log.warning("Epic：無法啟動 Microsoft Edge（%s）", _plain(e))
            raise d.DriverUnavailable("無法啟動 Microsoft Edge（這台電腦可能沒有安裝 Edge）") from None
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(LOGIN, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT)
            ctx.wait_for_event("close", timeout=0)  # the user closed the window
        except Exception as e:
            log.info("Epic 登入視窗結束（%s）", _plain(e))
        finally:
            try:
                ctx.close()
            except Exception:
                pass
        try:
            ctx = pw.chromium.launch_persistent_context(str(folder), channel="msedge", headless=True)
            try:
                page = ctx.new_page()
                page.goto(ACCOUNT, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT)
                page.wait_for_timeout(3000)
                parts = urllib.parse.urlsplit(page.url)
                return not parts.path.startswith("/id/")
            finally:
                ctx.close()
        except Exception as e:
            log.info("Epic：無法確認登入狀態（%s）", _plain(e))
            return None
