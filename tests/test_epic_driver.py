"""The real Playwright driver against fake Epic pages.

Every request the browser makes is answered by context.route() from the pages below,
so nothing reaches the network or Epic. Skipped when Playwright isn't installed
(requirements-epic.txt) or Microsoft Edge can't start."""
import logging
import os
import tempfile
import time
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the repo on sys.path)

from nekoradar.epic_claim import driver as d
from nekoradar.epic_claim import playwright_driver as pwd  # imports Playwright only when used

try:
    import playwright  # noqa: F401
    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False

NS, OFFER = "a" * 32, "b" * 32
OTHER = "c" * 32
DONE_JS = "document.body.innerHTML='<h1>Thanks for your order!</h1>'"
LOGIN_JS = "location.href='https://www.epicgames.com/id/login?redirectUrl=x'"
CAPTCHA_JS = ("var f=document.createElement('iframe');f.id='talon_frame_checkout';f.src='about:blank';"
              "f.style.width='300px';f.style.height='300px';document.body.appendChild(f)")


def total(text):
    return f'<div class="payment-summaries__total"><span class="payment-price__value">{text}</span></div>'


def button(js=""):
    return f'<button class="payment-order-confirm__btn" onclick="{js}">Place Order</button>'


PAGES = {
    "ok": total("NT$0") + button(DONE_JS),
    "free_word": total("免費") + button(DONE_JS),
    "zh_label": '<div><span>總計</span><span>免費</span></div><button onclick="' + DONE_JS + '">下訂單</button>',
    "two_amounts": total("0 items · NT$268") + button(DONE_JS),
    "count_first": '<div><span>總計</span><span>1 件 NT$268</span></div>' + button(DONE_JS),
    "paid": total("NT$268") + button(DONE_JS),
    "captcha_before": '<iframe id="talon_frame_checkout" src="about:blank" style="width:300px;height:300px"></iframe>'
                      + total("NT$0") + button(DONE_JS),
    "captcha_after": total("$0.00") + button(CAPTCHA_JS),
    "hidden_talon": '<iframe id="talon_frame_checkout" src="about:blank" style="display:none"></iframe>'
                    + total("NT$0") + button(DONE_JS),
    "owned": "<p>You already own this product.</p>",
    "dlc_note": "<p>You must already own the base game to play this.</p>" + total("NT$0") + button(DONE_JS),
    "dlc_no_button": "<p>You must already own the base game to play this.</p>",
    "no_button": "<p>Something new</p>" + total("NT$0"),
    "diag": "<title>Checkout changed</title><script>document.cookie='sid=COOKIE_VALUE_NEVER_SAVED'</script>"
            "<header><button>ACCOUNT_NAME_IN_HEADER</button></header><nav><div><a role='button'>NAME_IN_NAV</a></div></nav>"
            "<div role='banner'><button>NAME_IN_BANNER</button></div>"
            "<p>PAGE_TEXT_NEVER_SAVED</p><button>Continue</button><button style='display:none'>Hidden</button>"
            "<div role='button'>Apply</div>"
            + total("NT$0"),
    "no_total": button(DONE_JS),
    "no_confirmation": total("NT$0") + button(""),
    "login_after": total("NT$0") + button(LOGIN_JS),
    "price_flips": total("NT$0") + '<button class="payment-order-confirm__btn">Place Order</button>'
                   "<script>setTimeout(function(){document.querySelector('.payment-price__value').textContent='NT$268'},300)</script>",
}


@unittest.skipUnless(HAVE_PLAYWRIGHT, "Playwright is not installed (requirements-epic.txt)")
class RealDriverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.saved = (pwd.FIND_TIMEOUT, pwd.RESULT_TIMEOUT, pwd.LOGIN_SETTLE)
        pwd.FIND_TIMEOUT, pwd.RESULT_TIMEOUT, pwd.LOGIN_SETTLE = 6000, 3, 1.5
        try:
            cls.drv = pwd.PlaywrightDriver(Path(cls.tmp.name) / "epic-profile", headless=True)
        except d.DriverUnavailable as e:
            pwd.FIND_TIMEOUT, pwd.RESULT_TIMEOUT, pwd.LOGIN_SETTLE = cls.saved
            cls.tmp.cleanup()
            raise unittest.SkipTest(f"Edge can't start here: {e}")
        cls.page = "ok"
        cls.requests = []
        cls.drv._ctx.route("**/*", cls.answer)

    @classmethod
    def tearDownClass(cls):
        cls.drv.close()
        pwd.FIND_TIMEOUT, pwd.RESULT_TIMEOUT, pwd.LOGIN_SETTLE = cls.saved
        cls.tmp.cleanup()

    @classmethod
    def answer(cls, route):
        url = route.request.url
        cls.requests.append(url)
        if "/id/login" in url and "bounce=1" in url:   # a saved sign-in: Epic sends the browser back
            back = f"https://store.epicgames.com/purchase?offers=1-{NS}-{OFFER}"
            return route.fulfill(status=200, content_type="text/html",
                                 body=f"<script>setTimeout(function(){{location.replace('{back}')}},300)</script>")
        if "/id/login" in url:
            return route.fulfill(status=200, content_type="text/html", body="<p>Sign in</p>")
        if "/purchase" in url:
            return route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                 body=f"<html><body>{PAGES[cls.page]}</body></html>")
        return route.fulfill(status=404, body="")

    def open(self, page):
        type(self).page = page
        return self.drv.open_checkout(NS, OFFER)

    def test_never_leaves_the_fake_pages(self):
        self.open("ok")
        # Every request is answered by answer() and listed here; none reaches the network. The
        # Cloudflare address is only the fake challenge frame of the verification-page tests.
        self.assertTrue(all(u.startswith(("https://store.epicgames.com/", "https://www.epicgames.com/",
                                          "https://challenges.cloudflare.com/"))
                            for u in self.requests), self.requests)

    def test_order_placed(self):
        st = self.open("ok")
        self.assertEqual((st.kind, st.offer, st.total), (d.READY, f"{NS}-{OFFER}", 0.0))
        self.assertEqual(self.drv.place_order(), d.DONE)

    def test_free_words_and_total_label(self):
        for page in ("free_word", "zh_label"):
            st = self.open(page)
            self.assertEqual((st.kind, st.total), (d.READY, 0.0), page)
            self.assertEqual(self.drv.place_order(), d.DONE, page)

    def test_totals_that_are_not_clearly_zero(self):
        for page in ("two_amounts", "count_first"):
            st = self.open(page)
            self.assertEqual((st.kind, st.total), (d.READY, None), page)
            self.assertEqual(self.drv.place_order(), d.NOT_PRESSED, page)
        st = self.open("paid")
        self.assertEqual(st.total, 268.0)
        self.assertEqual(self.drv.place_order(), d.NOT_FREE)

    def test_total_read_again_before_pressing(self):
        st = self.open("price_flips")
        self.assertEqual(st.total, 0.0)
        self.drv._page.wait_for_timeout(600)
        self.assertEqual(self.drv.place_order(), d.NOT_FREE)

    def test_captcha_before_and_after_ordering(self):
        self.assertEqual(self.open("captcha_before").kind, d.CAPTCHA)
        self.assertEqual(self.open("captcha_after").kind, d.READY)
        self.assertEqual(self.drv.place_order(), d.CAPTCHA)

    # ---- a verification the user answers themselves (the test plays the user) ----
    CF_GATE = ("<title>Just a moment...</title><div id='c'><p>Verify you are human</p></div><script>"
               "window.pressed=0;window.userVerified=function(){document.title='Epic Games Store';"
               "document.getElementById('c').outerHTML=%s}</script>")

    def test_waits_while_the_user_verifies_then_reads_the_checkout_page(self):
        self.cloudflare()
        PAGES["cf_gate"] = self.CF_GATE % repr(total("NT$0") + button(DONE_JS))
        self.assertEqual(self.open("cf_gate").kind, d.CAPTCHA)
        before = list(self.requests)
        st = self.drv.wait_checkout(1.0)                    # nobody answered it yet
        self.assertEqual(st.kind, d.CAPTCHA)
        self.assertEqual(self.requests, before)             # only looked: no navigation, nothing loaded
        self.assertIn("Verify you are human", self.drv._page.inner_text("body"))   # ...and nothing clicked
        # The user answers it a moment later, while the driver waits.
        self.drv._page.evaluate("setTimeout(window.userVerified, 1500)")
        t = time.monotonic()
        st = self.drv.wait_checkout(30.0)
        self.assertLess(time.monotonic() - t, 15)
        self.assertEqual((st.kind, st.offer, st.total), (d.READY, f"{NS}-{OFFER}", 0.0))
        self.assertEqual(self.drv.place_order(), d.DONE)

    def test_the_page_after_verifying_is_read_like_any_other(self):
        self.cloudflare()
        PAGES["cf_paid"] = self.CF_GATE % repr(total("NT$268") + button(DONE_JS))
        self.open("cf_paid")
        self.drv._page.evaluate("window.userVerified()")
        st = self.drv.wait_checkout(10.0)
        self.assertEqual((st.kind, st.total), (d.READY, 268.0))     # the claimer stops here: not 0
        self.assertEqual(self.drv.place_order(), d.NOT_FREE)
        PAGES["cf_owned"] = self.CF_GATE % repr("<p>You already own this product.</p>")
        self.open("cf_owned")
        self.drv._page.evaluate("window.userVerified()")
        self.assertEqual(self.drv.wait_checkout(10.0).kind, d.OWNED)

    def test_waiting_stops_when_told_to(self):
        self.cloudflare()
        PAGES["cf_gate"] = self.CF_GATE % repr(total("NT$0") + button(DONE_JS))
        self.open("cf_gate")
        t = time.monotonic()
        self.assertEqual(self.drv.wait_checkout(60.0, stop=lambda: True).kind, d.CAPTCHA)
        self.assertLess(time.monotonic() - t, 10)

    def test_verification_after_pressing_is_waited_for_without_pressing_again(self):
        solve = "document.getElementById('talon_frame_checkout').remove();" + DONE_JS
        PAGES["captcha_then_done"] = total("$0.00") + (
            '<button class="payment-order-confirm__btn" onclick="window.pressed=(window.pressed||0)+1;'
            + CAPTCHA_JS + '">Place Order</button>')
        self.assertEqual(self.open("captcha_then_done").kind, d.READY)
        self.assertEqual(self.drv.place_order(), d.CAPTCHA)
        self.assertEqual(self.drv.wait_order(1.0), d.CAPTCHA)        # still there
        self.drv._page.evaluate("setTimeout(function(){%s}, 1500)" % solve)   # the user answers it
        self.assertEqual(self.drv.wait_order(30.0), d.DONE)
        self.assertEqual(self.drv._page.evaluate("window.pressed"), 1)

    def test_waiting_on_a_closed_window_is_an_error(self):
        from unittest import mock
        with mock.patch.object(pwd, "_closed", return_value=True), self.assertLogs("nekoradar.epic", logging.WARNING):
            with self.assertRaises(d.DriverError):
                self.drv.wait_checkout(5.0)
        with mock.patch.object(self.drv, "_captcha", side_effect=RuntimeError("Target closed")), \
                self.assertLogs("nekoradar.epic", logging.WARNING):
            self.assertEqual(self.drv.wait_order(5.0), d.NO_CONFIRMATION)   # pressed already: never raises

    def test_show_only_restores_the_window(self):
        from unittest import mock
        sent = []
        cdp = mock.Mock()
        cdp.send = lambda method, params=None: (sent.append((method, params)), {"windowId": 7})[1]
        with mock.patch.object(self.drv._ctx, "new_cdp_session", return_value=cdp), \
                mock.patch.object(self.drv._page, "bring_to_front") as front:
            self.drv.show()
        self.assertEqual(sent, [("Browser.getWindowForTarget", None),
                                ("Browser.setWindowBounds", {"windowId": 7, "bounds": {"windowState": "normal"}})])
        front.assert_called_once_with()
        with mock.patch.object(self.drv._ctx, "new_cdp_session", side_effect=RuntimeError("gone")), \
                self.assertLogs("nekoradar.epic", logging.WARNING):
            with self.assertRaises(d.DriverError):
                self.drv.show()

    def cloudflare(self, settle=1.0):
        self.addCleanup(setattr, pwd, "CHALLENGE_SETTLE", pwd.CHALLENGE_SETTLE)
        pwd.CHALLENGE_SETTLE = settle
        self.drv.diagnostics = Path(self.tmp.name) / "cf-data"
        self.addCleanup(setattr, self.drv, "diagnostics", None)

    def test_cloudflare_verification_page_is_a_captcha(self):
        # What the checkout address showed on 2026-12-13: Cloudflare's page, no button at all.
        self.cloudflare()
        frame = '<iframe src="https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x" style="width:300px;height:65px"></iframe>'
        PAGES["cf_frame"] = "<title>Epic Games Store</title><p>Verify you are human</p>" + frame
        PAGES["cf_title_zh"] = "<title>請稍候...</title><p>正在驗證</p>"
        PAGES["cf_title_en"] = "<title>Just a moment...</title>"
        for page in ("cf_frame", "cf_title_zh", "cf_title_en"):
            st = self.open(page)
            self.assertEqual((st.kind, st.missing, st.diagnostic), (d.CAPTCHA, "", ""), page)
        self.assertFalse(self.drv.diagnostics.exists())    # not "an unrecognized page": nothing is kept
        self.assertEqual(self.drv.place_order(), d.NOT_PRESSED_CAPTCHA)   # and nothing is pressed on it

    def test_cloudflare_page_that_lets_the_browser_through_is_not_a_captcha(self):
        self.cloudflare(settle=3.0)
        PAGES["cf_passes"] = ("<title>Just a moment...</title><div id='c'>checking</div><script>setTimeout(function(){"
                              "document.title='Epic Games Store';document.getElementById('c').outerHTML="
                              + repr(total("NT$0") + button(DONE_JS)) + "},800)</script>")
        st = self.open("cf_passes")
        self.assertEqual((st.kind, st.total), (d.READY, 0.0))
        self.assertEqual(self.drv.place_order(), d.DONE)

    def test_hidden_cloudflare_frame_is_not_a_captcha(self):
        self.cloudflare()
        PAGES["cf_hidden"] = ('<iframe src="https://challenges.cloudflare.com/x" style="display:none"></iframe>'
                              + total("NT$0") + button(DONE_JS))
        self.assertEqual(self.open("cf_hidden").kind, d.READY)

    def test_hidden_talon_frame_is_not_a_captcha(self):
        self.assertEqual(self.open("hidden_talon").kind, d.READY)

    def test_login_needed(self):
        PAGES["to_login"] = "<script>location.replace('https://www.epicgames.com/id/login?redirectUrl=x')</script>"
        self.assertEqual(self.open("to_login").kind, d.LOGIN)

    def test_passing_through_sign_in_is_not_login(self):
        PAGES["bounce"] = ("<script>if(!sessionStorage.bounced){sessionStorage.bounced='1';"
                           "location.replace('https://www.epicgames.com/id/login?bounce=1')}</script>"
                           + total("NT$0") + button(DONE_JS))
        del self.requests[:]
        st = self.open("bounce")
        self.assertEqual(st.kind, d.READY, f"missing={st.missing!r}, requests={self.requests}")

    def test_owned(self):
        self.assertEqual(self.open("owned").kind, d.OWNED)

    def test_dlc_note_is_not_owned(self):
        self.assertEqual(self.open("dlc_note").kind, d.READY)
        st = self.open("dlc_no_button")
        self.assertEqual((st.kind, st.missing), (d.UNKNOWN, "「下訂單」按鈕"))

    def test_redesign_missing_parts(self):
        self.assertEqual(self.open("no_button").missing, "「下訂單」按鈕")
        self.assertEqual(self.open("no_total").missing, "總價")

    def test_unknown_page_keeps_one_local_diagnostic(self):
        folder = Path(self.tmp.name) / "data"
        self.drv.diagnostics = folder
        self.addCleanup(setattr, self.drv, "diagnostics", None)
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            st = self.open("diag")
        kept = "data 裡（epic-checkout-diagnostic.png 和 .txt）"
        self.assertEqual((st.kind, st.missing, st.diagnostic), (d.UNKNOWN, d.MISSING_BUTTON, kept))
        names = ["epic-checkout-diagnostic.png", "epic-checkout-diagnostic.txt"]
        self.assertEqual(sorted(p.name for p in folder.iterdir()), names)
        self.assertEqual((folder / names[0]).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        text = (folder / names[1]).read_text(encoding="utf-8")
        for part in ("網址：https://store.epicgames.com/purchase\n", f"結帳商品：{NS}-{OFFER}", "頁面標題：Checkout changed",
                     "各 frame 的主機：store.epicgames.com", "- Continue（store.epicgames.com）",
                     "- Apply（store.epicgames.com）"):
            self.assertIn(part, text)
        for never in ("COOKIE_VALUE_NEVER_SAVED", "PAGE_TEXT_NEVER_SAVED", "Hidden", "sid=", "<",
                      "ACCOUNT_NAME_IN_HEADER", "NAME_IN_NAV", "NAME_IN_BANNER"):   # header and navigation are left out
            self.assertNotIn(never, text)
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            st = self.open("no_total")                       # the next one replaces it
        self.assertEqual(st.diagnostic, kept)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), names)
        text = (folder / names[1]).read_text(encoding="utf-8")
        self.assertIn("找不到：總價", text)
        self.assertNotIn("Checkout changed", text)

    def test_no_diagnostic_without_a_folder(self):
        self.assertIsNone(self.drv.diagnostics)
        self.assertEqual(self.open("no_button").diagnostic, "")

    def test_sent_to_sign_in_after_pressing(self):
        self.assertEqual(self.open("login_after").kind, d.READY)
        self.assertEqual(self.drv.place_order(), d.LOGIN)

    def test_no_confirmation_after_pressing(self):
        self.open("no_confirmation")
        self.assertEqual(self.drv.place_order(), d.NO_CONFIRMATION)

    def test_checkout_address_for_another_offer(self):
        # The store's own script sends the browser to another offer's checkout.
        other = f"https://store.epicgames.com/purchase?offers=1-{OTHER}-{OTHER}"
        PAGES["moves_away"] = f"<script>if(location.search.indexOf('{OTHER}')<0)location.replace('{other}')</script>" \
            + total("NT$0") + button(DONE_JS)
        st = self.open("moves_away")
        self.assertEqual((st.kind, st.offer), (d.READY, f"{OTHER}-{OTHER}"))


ACCOUNT_PAGES = {
    "signed_out": "<html><head><title>Epic Games</title></head><body>"
                  "<script>location.replace('https://www.epicgames.com/id/login?redirectUrl=x')</script></body></html>",
    "signed_in": "<html><head><title>個人資料 | Epic Games</title></head><body><h1>Account</h1></body></html>",
    "cloudflare": "<html><head><title>請稍候...</title></head><body>Checking</body></html>",
    "renewing": "<html><head><title>個人資料 | Epic Games</title></head><body><script>"
                "if(!sessionStorage.renewed){sessionStorage.renewed='1';"
                "location.replace('https://www.epicgames.com/id/login?bounce=1')}</script><h1>Account</h1></body></html>",
}


@unittest.skipUnless(HAVE_PLAYWRIGHT, "Playwright is not installed (requirements-epic.txt)")
class CheckLoginTest(unittest.TestCase):
    """check_login against fake account pages (route), in its own temporary profile."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name) / "epic-profile"
        saved = (pwd.SETTLE, pwd.CHECK_TIMEOUT, pwd.LOGIN_SETTLE)
        pwd.SETTLE, pwd.CHECK_TIMEOUT, pwd.LOGIN_SETTLE = 2.0, 8.0, 2.0
        self.addCleanup(lambda: (setattr(pwd, "SETTLE", saved[0]), setattr(pwd, "CHECK_TIMEOUT", saved[1]),
                                 setattr(pwd, "LOGIN_SETTLE", saved[2])))

    def check(self, page):
        def answer(route):
            url = route.request.url
            if "/id/login" in url and "bounce=1" in url:   # a saved sign-in renewing the session
                return route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                     body="<script>setTimeout(function(){location.replace("
                                          "'https://www.epicgames.com/account/personal')},300)</script>")
            if "/id/login" in url:
                return route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                     body="<html><head><title>登入</title></head><body>Sign in</body></html>")
            if "/account/" in url:
                return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=ACCOUNT_PAGES[page])
            return route.fulfill(status=404, body="")
        result = pwd.check_login(self.folder, headless=True, route=answer)
        if result is None and page != "cloudflare" and not self.folder.exists():
            self.skipTest("Edge can't start here")
        return result

    def test_signed_out(self):
        self.assertIs(self.check("signed_out"), False)

    def test_signed_in(self):
        self.assertIs(self.check("signed_in"), True)

    def test_passing_through_sign_in_to_renew_is_signed_in(self):
        with self.assertLogs("nekoradar.epic", logging.INFO) as logs:
            result = self.check("renewing")
        self.assertIs(result, True, "\n".join(logs.output))   # on failure: the pages it passed through
        self.assertIn("/id/login → /account/personal", "\n".join(logs.output))
        self.assertNotIn("bounce", "\n".join(logs.output))   # paths only, never query strings

    def test_stuck_on_a_verification_page_is_unknown_not_signed_in(self):
        self.assertIsNone(self.check("cloudflare"))


class ParsePriceTest(unittest.TestCase):
    """The same rules without a browser (parse_price is pure)."""

    def test_formats(self):
        for text, want in [("NT$0", 0.0), ("$0.00", 0.0), ("0,00 €", 0.0), ("免費", 0.0), ("Free", 0.0),
                           ("NT$268", 268.0), ("US$1,299.00", 1299.0), ("0 items · NT$268", None),
                           ("1 件 NT$268", None), ("0 items", None), ("", None), ("—", None),
                           ("$0.00 $19.99", None)]:
            self.assertEqual(pwd.parse_price(text), want, text)


if __name__ == "__main__":
    unittest.main()
