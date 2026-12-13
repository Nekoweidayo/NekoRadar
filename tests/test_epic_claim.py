"""Epic auto-claim: consent, the three checks, falling back to the user, once a day, dedupe,
and nothing secret in logs or notifications. A fake browser stands in for Edge: nothing
here talks to Epic."""
import logging
import tempfile
import time
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the repo on sys.path)
from helpers import FakeHttp, fixture

from nekoradar import epic_claim
from nekoradar.config import load
from nekoradar.engine import App
from nekoradar.epic_claim import driver as drv
from nekoradar.epic_claim import playwright_driver as pwd
from nekoradar.epic_claim import profile
from nekoradar.models import Deal
from nekoradar.sources.epic import parse_feed
from nekoradar.store import Store

NS, OFFER = "a" * 32, "b" * 32
NOW = 1_800_000_000
SECRET = "EPIC_SSO_TOKEN_SHOULD_NEVER_LEAK"


def giveaway(**kw):
    d = Deal(store="epic", id=f"{NS}:{OFFER}", title="Free Game", url="https://store.epicgames.com/zh-Hant/p/free-game",
             kind="game", currency="TWD", price_final=0, price_original=268, discount_pct=100, free_to_keep=True,
             ends_at=NOW + 86400 * 5, extra={"epic_namespace": NS, "epic_offer_id": OFFER, "epic_slug": "free-game"})
    for k, v in kw.items():
        setattr(d, k, v)
    return d


class FakeDriver(drv.Driver):
    def __init__(self, page=None, after=drv.DONE, open_error=None, order_error=None):
        self.page = page or drv.PageState(drv.READY, offer=f"{NS}-{OFFER}", total=0.0)
        self.after = after
        self.open_error = open_error
        self.order_error = order_error
        self.opened, self.ordered, self.closed = [], 0, False

    def open_checkout(self, namespace, offer_id):
        self.opened.append((namespace, offer_id))
        if self.open_error:
            raise self.open_error
        return self.page

    def place_order(self):
        self.ordered += 1
        if self.order_error:
            raise self.order_error
        return self.after

    def close(self):
        self.closed = True


class Harness:
    def __init__(self, test, setting=True, consent=True, installed=True, driver=None, factory_error=None, ask=0):
        self.store = Store(":memory:")
        test.addCleanup(self.store.close)
        self.settings = {"auto_claim_epic": setting}
        self.driver = driver or FakeDriver()
        self.factory_error = factory_error
        self.made = 0
        self.opened_urls = []
        self.claimer = epic_claim.EpicClaimer(self.store, self.settings, driver_factory=self.factory,
                                              open_url=self.opened_urls.append, installed=lambda: installed,
                                              ask_seconds=ask)   # 0: a human verification isn't asked about
        if consent:
            self.claimer.set_consent(True, NOW)

    def factory(self):
        self.made += 1
        if self.factory_error:
            raise self.factory_error
        return self.driver


class ConsentTest(unittest.TestCase):
    def test_nothing_happens_without_consent(self):
        h = Harness(self, setting=True, consent=False)
        self.assertFalse(h.claimer.enabled())
        self.assertEqual(h.claimer.run([giveaway()], NOW), [])
        self.assertEqual(h.made, 0)
        self.assertEqual(h.opened_urls, [])
        self.assertEqual(h.store.events(), [])

    def test_nothing_happens_when_the_setting_is_off(self):
        h = Harness(self, setting=False, consent=True)
        self.assertEqual(h.claimer.run([giveaway()], NOW), [])
        self.assertEqual(h.made, 0)

    def test_setting_on_in_config_alone_is_not_enough(self):
        h = Harness(self, setting=True, consent=True)
        h.claimer.set_consent(False)
        self.assertFalse(h.claimer.consented())
        self.assertEqual(h.claimer.run([giveaway()], NOW), [])

    def test_consent_of_an_older_wording_does_not_count(self):
        h = Harness(self, consent=False)
        h.store.put(epic_claim.CONSENT_KEY, {"version": 0, "ts": NOW})
        self.assertFalse(h.claimer.enabled())

    def test_off_by_default(self):
        from nekoradar.config import DEFAULT_SETTINGS
        self.assertIs(DEFAULT_SETTINGS["auto_claim_epic"], False)


class AutomaticTest(unittest.TestCase):
    def test_claims_when_all_three_checks_pass(self):
        h = Harness(self)
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.CLAIMED)
        self.assertEqual(h.driver.opened, [(NS, OFFER)])
        self.assertEqual(h.driver.ordered, 1)
        self.assertTrue(h.driver.closed)
        self.assertEqual(h.opened_urls, [])

    def test_only_live_free_giveaways_with_real_ids(self):
        h = Harness(self)
        deals = [giveaway(upcoming=True), giveaway(store="steam"), giveaway(free_to_keep=False),
                 giveaway(extra={"epic_namespace": NS, "epic_offer_id": "x/../y"}),
                 giveaway(extra={"epic_namespace": NS, "epic_offer_id": OFFER, "mystery": True}),
                 giveaway(price_final=1), giveaway(ends_at=NOW - 60)]
        self.assertEqual(h.claimer.run(deals, NOW), [])
        self.assertEqual(h.made, 0)

    def test_owned_is_done_quietly(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.OWNED)))
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.OWNED)
        self.assertFalse(r.tell)
        self.assertEqual(h.driver.ordered, 0)
        [line] = [e for e in h.store.events() if e["kind"] == "claim"]   # quiet, but on the 紀錄 page
        self.assertIn("已經擁有", line["message"])
        self.assertEqual(line["data"][0]["result"], epic_claim.OWNED)
        self.assertEqual(h.claimer.run([giveaway()], NOW + 86400 * 2), [])


class ChecksTest(unittest.TestCase):
    """Any of the three checks disagreeing: stop before ordering, tell the user, no browser.
    Nothing was ordered, so the next day gets one more try (told once, see test_epic_placeholder)."""

    def assert_aborted(self, h, deal=None):
        [r] = h.claimer.run([deal or giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.ABORTED)
        self.assertTrue(r.tell)
        self.assertEqual(h.driver.ordered, 0)
        self.assertEqual(h.opened_urls, [])
        # no second try the same day; tomorrow's is quiet and still orders nothing
        self.assertEqual(h.claimer.run([deal or giveaway()], NOW + 3600), [])
        [again] = h.claimer.run([deal or giveaway()], NOW + 86400)
        self.assertEqual((again.outcome, again.tell), (epic_claim.ABORTED, False))
        self.assertEqual(h.driver.ordered, 0)
        self.assertEqual(h.opened_urls, [])
        return r

    def test_total_not_zero(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.READY, offer=f"{NS}-{OFFER}", total=268.0)))
        self.assertIn("總價不是 0", self.assert_aborted(h).reason)

    def test_feed_discount_not_100(self):
        h = Harness(self)
        r = self.assert_aborted(h, giveaway(discount_pct=90))
        self.assertIn("100%", r.reason)
        self.assertEqual(h.driver.opened, [])  # stopped before even opening the page

    def test_offer_on_page_differs(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.READY, offer=f"{NS}-{'c' * 32}", total=0.0)))
        self.assertIn("不一致", self.assert_aborted(h).reason)

    def test_offer_on_page_unknown(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.READY, offer="", total=0.0)))
        self.assert_aborted(h)


class FallbackTest(unittest.TestCase):
    """Semi-automatic: tell the user and open the checkout page in the default browser."""

    def assert_manual(self, h, word):
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.MANUAL)
        self.assertIn(word, r.reason)
        url = f"https://store.epicgames.com/purchase?offers=1-{NS}-{OFFER}"
        self.assertEqual(r.url, url)
        self.assertEqual(h.opened_urls, [url])
        return r

    def test_without_playwright(self):
        h = Harness(self, installed=False)
        self.assert_manual(h, "Playwright")
        self.assertEqual(h.made, 0)

    def test_edge_cannot_start(self):
        h = Harness(self, factory_error=drv.DriverUnavailable("無法啟動 Microsoft Edge"))
        self.assert_manual(h, "Edge")

    def test_captcha_on_checkout(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.CAPTCHA)))
        self.assert_manual(h, "人機驗證")
        self.assertEqual(h.driver.ordered, 0)

    def test_captcha_after_place_order(self):
        h = Harness(self, driver=FakeDriver(after=drv.CAPTCHA))
        self.assert_manual(h, "人機驗證")
        self.assertEqual(h.driver.ordered, 1)  # pressed once, never again

    def test_login_or_two_step_code(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.LOGIN)))
        self.assert_manual(h, "登入")

    def test_redesign_is_detected_and_logged(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.UNKNOWN, missing="「下訂單」按鈕")))
        with self.assertLogs("nekoradar.epic", logging.WARNING) as logs:
            [r] = h.claimer.run([giveaway()], NOW)
        # no button to press on the checkout page either: the user is sent to the store page
        self.assertEqual((r.outcome, r.url, r.store_page), (epic_claim.MANUAL, giveaway().url, True))
        self.assertIn("改版", r.reason)
        self.assertEqual(h.opened_urls, [giveaway().url])
        self.assertIn("改版", "\n".join(logs.output))
        self.assertTrue(any("改版" in e["message"] for e in h.store.events()))

    def test_total_unreadable_is_a_redesign(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.READY, offer=f"{NS}-{OFFER}", total=None)))
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            self.assert_manual(h, "改版")
        self.assertEqual(h.driver.ordered, 0)

    def test_no_confirmation_after_ordering_is_unsure_not_retried(self):
        h = Harness(self, driver=FakeDriver(after=drv.NO_CONFIRMATION))
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.UNSURE)
        self.assertTrue(r.tell)
        self.assertIn("收藏庫確認", r.reason)
        self.assertEqual(h.opened_urls, [])  # don't send the user to press it again
        self.assertEqual(h.claimer.run([giveaway()], NOW + 86400), [])
        self.assertEqual(h.driver.ordered, 1)

    def test_an_error_while_pressing_is_unsure_not_manual(self):
        # Anything but DriverError out of place_order may have come after the press.
        h = Harness(self, driver=FakeDriver(order_error=RuntimeError("click timed out")))
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.UNSURE)
        self.assertEqual(h.opened_urls, [])
        self.assertEqual(h.claimer.run([giveaway()], NOW + 86400), [])   # never pressed again
        self.assertEqual(h.driver.ordered, 1)

    def test_driver_error_before_pressing_is_manual(self):
        h = Harness(self, driver=FakeDriver(order_error=drv.DriverError("準備按「下訂單」時出錯")))
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.MANUAL)

    def test_sent_to_sign_in_after_pressing_is_manual(self):
        h = Harness(self, driver=FakeDriver(after=drv.LOGIN))
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.MANUAL)
        self.assertIn("登入", r.reason)

    def test_total_changed_right_before_pressing(self):
        h = Harness(self, driver=FakeDriver(after=drv.NOT_FREE))
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.ABORTED)

    def test_total_unreadable_right_before_pressing(self):
        h = Harness(self, driver=FakeDriver(after=drv.NOT_PRESSED))
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            self.assert_manual(h, "改版")

    def test_quiet_hours_do_not_open_the_browser(self):
        h = Harness(self, installed=False)
        [r] = h.claimer.run([giveaway()], NOW, interactive=False)
        self.assertEqual(r.outcome, epic_claim.MANUAL)
        self.assertTrue(r.tell)
        self.assertEqual(h.opened_urls, [])


class OncePerDayTest(unittest.TestCase):
    def test_one_automatic_try_per_game_per_day(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.CAPTCHA)))
        self.assertEqual(len(h.claimer.run([giveaway()], NOW)), 1)
        self.assertEqual(h.claimer.run([giveaway()], NOW + 60), [])
        self.assertEqual(h.claimer.run([giveaway()], NOW + 3600), [])
        self.assertEqual(len(h.driver.opened), 1)
        # tomorrow: one more automatic try, but no second notification or browser tab
        [r] = h.claimer.run([giveaway()], NOW + 86400)
        self.assertEqual(len(h.driver.opened), 2)
        self.assertFalse(r.tell)
        self.assertEqual(len(h.opened_urls), 1)

    def test_a_try_that_crashed_falls_back_and_counts(self):
        h = Harness(self, driver=FakeDriver(open_error=RuntimeError(f"boom {SECRET}")))
        with self.assertLogs("nekoradar.epic", logging.WARNING) as logs:
            [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.MANUAL)
        self.assertEqual(r.reason, epic_claim.BROKEN)
        self.assertEqual(len(h.opened_urls), 1)
        self.assertNotIn(SECRET, "\n".join(logs.output))
        self.assertIn("RuntimeError", "\n".join(logs.output))
        self.assertTrue(h.driver.closed)
        self.assertEqual(h.claimer.run([giveaway()], NOW + 60), [])
        [again] = h.claimer.run([giveaway()], NOW + 86400)  # tomorrow: tried, but not told again
        self.assertFalse(again.tell)
        self.assertEqual(len(h.opened_urls), 1)

    def test_errors_starting_the_browser_fall_back(self):
        for err in (OSError("x"), FileNotFoundError("x"), __import__("subprocess").TimeoutExpired("icacls", 1)):
            h = Harness(self, factory_error=err)
            with self.assertLogs("nekoradar.epic", logging.WARNING):
                [r] = h.claimer.run([giveaway()], NOW)
            self.assertEqual((r.outcome, r.reason), (epic_claim.MANUAL, epic_claim.BROKEN))
            self.assertEqual(len(h.opened_urls), 1)

    def test_one_broken_game_keeps_the_others(self):
        other = giveaway(id="c" * 32 + ":" + "d" * 32, title="Other")
        other.extra = {**other.extra, "epic_namespace": "c" * 32, "epic_offer_id": "d" * 32}

        class Flaky(FakeDriver):
            def open_checkout(self, namespace, offer_id):
                if namespace == NS:
                    raise ValueError("bug")
                return drv.PageState(drv.READY, offer=f"{namespace}-{offer_id}", total=0.0)
        h = Harness(self, driver=Flaky())
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            results = h.claimer.run([giveaway(), other], NOW)
        self.assertEqual([r.outcome for r in results], [epic_claim.MANUAL, epic_claim.CLAIMED])

    def test_time_limit_sends_the_rest_to_the_user(self):
        ticks = iter([0, 0, 200, 200, 200])
        h = Harness(self)
        h.claimer.clock = lambda: next(ticks)
        other = giveaway(id="c" * 32 + ":" + "d" * 32, title="Other")
        other.extra = {**other.extra, "epic_namespace": "c" * 32, "epic_offer_id": "d" * 32}
        results = h.claimer.run([giveaway(), other], NOW)
        self.assertEqual([r.outcome for r in results], [epic_claim.CLAIMED, epic_claim.MANUAL])
        self.assertIn("太久", results[1].reason)

    def test_success_the_next_day_is_announced(self):
        fake = FakeDriver(page=drv.PageState(drv.CAPTCHA))
        h = Harness(self, driver=fake)
        h.claimer.run([giveaway()], NOW)
        fake.page = drv.PageState(drv.READY, offer=f"{NS}-{OFFER}", total=0.0)
        [r] = h.claimer.run([giveaway()], NOW + 86400)
        self.assertEqual(r.outcome, epic_claim.CLAIMED)
        self.assertTrue(r.tell)


class DedupeTest(unittest.TestCase):
    def test_claimed_once_never_again(self):
        h = Harness(self)
        h.claimer.run([giveaway()], NOW)
        self.assertEqual(h.claimer.run([giveaway()], NOW + 86400 * 3), [])
        self.assertEqual(h.driver.ordered, 1)

    def test_same_deal_twice_in_one_list(self):
        h = Harness(self)
        results = h.claimer.run([giveaway(), giveaway()], NOW)
        self.assertEqual(len(results), 1)
        self.assertEqual(h.driver.ordered, 1)

    def test_the_same_game_free_again_later_is_a_new_giveaway(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.OWNED)))
        h.claimer.run([giveaway()], NOW)
        [r] = h.claimer.run([giveaway(ends_at=NOW + 86400 * 400)], NOW + 86400 * 300)
        self.assertEqual(r.outcome, epic_claim.OWNED)

    def test_busy_profile_skips_this_round(self):
        h = Harness(self)
        with epic_claim.BUSY:
            self.assertEqual(h.claimer.run([giveaway()], NOW), [])
        self.assertEqual(h.made, 0)
        self.assertEqual(len(h.claimer.run([giveaway()], NOW)), 1)  # not marked as tried


class SecretsTest(unittest.TestCase):
    """Logs, the activity page and notifications never carry cookies, tokens or page content."""

    def test_driver_errors_from_playwright_are_reduced_to_their_kind(self):
        class Boom(Exception):
            pass
        err = Boom(f"page.goto: net::ERR at https://www.epicgames.com/id/login?code={SECRET}\nCookie: EPIC_SSO={SECRET}")
        self.assertNotIn(SECRET, pwd._plain(err))

    def test_nothing_secret_reaches_logs_events_or_notices(self):
        class Leaky(FakeDriver):
            def open_checkout(self, namespace, offer_id):
                raise drv.DriverError("打開 Epic 結帳頁失敗")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name, driver=Leaky())
        with self.assertLogs("nekoradar", logging.DEBUG) as logs:
            logging.getLogger("nekoradar").debug("start")
            app.scan(now=EngineTest.now_for_feed())
        sent = repr(app.notifiers["out"].sent)
        everything = "\n".join(logs.output) + repr(app.store.events()) + sent
        self.assertIn("手動", sent)
        self.assertNotIn(SECRET, everything)
        self.assertNotIn("Cookie", everything)

    def test_real_driver_never_logs_exception_text(self):
        src = Path(pwd.__file__).read_text(encoding="utf-8")
        self.assertNotIn("page.content", src)
        self.assertNotIn(".cookies(", src)
        self.assertNotIn("storage_state", src)
        self.assertNotRegex(src, r"log\.\w+\([^)]*%s[^)]*, e\)")


class RealDriverHelpersTest(unittest.TestCase):
    def test_parse_price_two_amounts_is_none(self):
        self.assertIsNone(pwd.parse_price("$0.00 $19.99"))
        self.assertIsNone(pwd.parse_price("NT$0 NT$268"))

    def test_click_that_raises_is_no_confirmation(self):
        from unittest import mock
        real = pwd.PlaywrightDriver.__new__(pwd.PlaywrightDriver)
        btn = mock.Mock()
        btn.click.side_effect = RuntimeError("Timeout 10000ms exceeded")
        with mock.patch.object(real, "_captcha", return_value=False, create=True), \
                mock.patch.object(real, "_challenge", return_value=False, create=True), \
                mock.patch.object(real, "_place_order_button", return_value=btn, create=True), \
                mock.patch.object(real, "_total", return_value=(0.0, True), create=True), \
                self.assertLogs("nekoradar.epic", logging.WARNING):
            self.assertEqual(real.place_order(), drv.NO_CONFIRMATION)
        btn.click.assert_called_once()

    def test_parse_price(self):
        for text, want in [("NT$0", 0.0), ("$0.00", 0.0), ("免費", 0.0), ("Free", 0.0), ("NT$268", 268.0),
                           ("$1,299.00", 1299.0), ("0,00 €", 0.0), ("", None), ("—", None)]:
            self.assertEqual(pwd.parse_price(text), want, text)

    def test_offer_of(self):
        self.assertEqual(pwd.offer_of(f"https://store.epicgames.com/purchase?offers=1-{NS}-{OFFER}#/x"), f"{NS}-{OFFER}")
        self.assertEqual(pwd.offer_of("https://store.epicgames.com/purchase"), "")
        self.assertEqual(epic_claim.checkout_url(giveaway()), f"https://store.epicgames.com/purchase?offers=1-{NS}-{OFFER}")


class ProfileTest(unittest.TestCase):
    def test_acl_root_first_then_reset_children(self):
        first, rest = profile.acl_commands(Path("C:/x/epic-profile"), "S-1-5-21-1")
        self.assertEqual(first[2:5], ["/inheritance:r", "/grant:r", "*S-1-5-21-1:(OI)(CI)F"])
        self.assertNotIn("/t", first)
        self.assertIn("/reset", rest)
        self.assertIn("/t", rest)
        self.assertTrue(rest[1].endswith("*"))

    def test_sid_from_whoami(self):
        class R:
            stdout = '"pc\\user","S-1-5-21-111-222-333-1001"\n'
        self.assertEqual(profile.current_user_sid(lambda args: R()), "S-1-5-21-111-222-333-1001")

    def test_logout_deletes_the_profile(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "epic-profile"
        (folder / "Default").mkdir(parents=True)
        (folder / "Default" / "Cookies").write_bytes(b"x")
        import os
        old = os.environ.get("NEKORADAR_EPIC_PROFILE")
        os.environ["NEKORADAR_EPIC_PROFILE"] = str(folder)
        self.addCleanup(lambda: os.environ.pop("NEKORADAR_EPIC_PROFILE") if old is None
                        else os.environ.__setitem__("NEKORADAR_EPIC_PROFILE", old))
        h = Harness(self)
        h.store.put(epic_claim.LOGIN_KEY, {"ok": True, "ts": NOW})
        self.assertTrue(h.claimer.logout())
        self.assertFalse(folder.exists())
        self.assertIsNone(h.claimer.status()["logged_in"])


class Out:
    batch = False

    def __init__(self):
        self.sent = []

    def send(self, label, items, template=""):
        self.sent.append((label, [dict(i) for i in items], template))


FEED_START, FEED_END = "2026-12-10T16:00:00.000Z", "2026-12-17T16:00:00.000Z"


def live_feed():
    """The fixture with two of its games free to keep right now (the fixture itself has none)."""
    import copy
    data = copy.deepcopy(fixture("epic_promotions.json"))
    free = {"promotionalOffers": [{"promotionalOffers": [{"startDate": FEED_START, "endDate": FEED_END,
            "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0}}]}],
            "upcomingPromotionalOffers": []}
    elements = data["data"]["Catalog"]["searchStore"]["elements"]
    for e in elements:
        if e["id"].startswith(("c76046", "1f723b")):
            e["promotions"] = copy.deepcopy(free)
            e["price"]["totalPrice"]["discountPrice"] = 0
    return data


def make_app(test, home, driver=None, installed=True, consent=True, interactive=True, extra=""):
    cfg = Path(home) / "config.toml"
    cfg.write_text('[settings]\ndefault_notify = ["out"]\nauto_claim_epic = true\nsources_off = '
                   '["Steam 限時免費", "Steam 特價", "Steam 指定遊戲", "Steam 願望清單"]\n'
                   + extra + '[notifiers.out]\ntype = "console"\n', encoding="utf-8")
    config = load(cfg)
    store = Store(":memory:")
    test.addCleanup(store.close)
    http = FakeHttp()
    http.routes["https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"] = live_feed()
    app = App(config, http=http, store=store)
    app.notifiers["out"] = Out()
    app.interactive = interactive
    opened = []
    app.epic = epic_claim.EpicClaimer(app.store, config.settings, driver_factory=lambda: driver or FakeDriver(),
                                      open_url=opened.append, installed=lambda: installed, ask_seconds=0)
    app.opened = opened
    if consent:
        app.epic.set_consent(True, NOW)
    return app


class EngineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.live = [d for d in parse_feed(live_feed(), "x", "zh-Hant", False)
                     if epic_claim.claimable(d)]
        self.assertTrue(self.live)
        self.now = max(d.starts_at for d in self.live) + 60

    @staticmethod
    def now_for_feed():
        return max(d.starts_at for d in parse_feed(live_feed(), "x", "zh-Hant", False) if epic_claim.claimable(d)) + 60

    def scan_at(self, app):
        return app.scan(now=self.now)

    def test_scan_claims_and_announces_once(self):
        fake = FakeDriver()
        fake.open_checkout = lambda ns, offer: drv.PageState(drv.READY, offer=f"{ns}-{offer}", total=0.0)
        app = make_app(self, self.home, driver=fake)
        report = self.scan_at(app)
        self.assertEqual(sorted(report.claimed), sorted(d.title for d in self.live))
        labels = [s[0] for s in app.notifiers["out"].sent]
        self.assertEqual(labels.count("自動領取"), 1)
        again = self.scan_at(app)
        self.assertEqual(again.claimed, [])

    def test_scan_without_consent_touches_nothing(self):
        app = make_app(self, self.home, consent=False)
        report = self.scan_at(app)
        self.assertEqual(report.claimed, [])
        self.assertEqual(app.opened, [])
        self.assertFalse(any(s[0].startswith("Epic") for s in app.notifiers["out"].sent))

    def test_scan_without_playwright_falls_back(self):
        app = make_app(self, self.home, installed=False)
        self.scan_at(app)
        manual = [s for s in app.notifiers["out"].sent if s[0] == "Epic 需要手動領取"]
        self.assertEqual(len(manual), 1)
        self.assertEqual(len(app.opened), len(self.live))
        self.assertTrue(all(i["url"].startswith("https://store.epicgames.com/purchase?offers=1-") for i in manual[0][1]))

    def test_dry_run_does_nothing(self):
        app = make_app(self, self.home)
        app.scan(now=self.now, dry_run=True)
        self.assertEqual(app.opened, [])
        self.assertEqual([s for s in app.notifiers["out"].sent if "Epic" in s[0] or s[0] == "自動領取"], [])


class EngineWiringTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.now = EngineTest.now_for_feed()

    def epic_notices(self, app):
        return [s for s in app.notifiers["out"].sent if s[0].startswith("Epic") or s[0] == "自動領取"]

    def test_quiet_hours_start_nothing_and_record_no_try(self):
        made = []
        app = make_app(self, self.home, installed=True)
        app.epic.driver_factory = lambda: made.append(1) or FakeDriver()
        hour = time.localtime(self.now).tm_hour
        app.config.settings["quiet_hours"] = f"{hour:02d}:00-{(hour + 2) % 24:02d}:00"
        app.scan(now=self.now)
        self.assertEqual((made, app.opened), ([], []))
        self.assertEqual(app.store.keys_like(epic_claim.MARK + "%"), [])
        app.config.settings["quiet_hours"] = ""
        app.scan(now=self.now + 60)
        self.assertEqual(len(made), 1)  # tried once quiet hours are over

    def test_ignored_giveaways_are_not_claimed(self):
        app = make_app(self, self.home, installed=False)
        live = [d for d in parse_feed(live_feed(), "x", "zh-Hant", False) if epic_claim.claimable(d)]
        app.config.settings["ignore"] = [d.key for d in live]
        app.scan(now=self.now)
        self.assertEqual((app.opened, self.epic_notices(app)), ([], []))

    def test_an_unexpected_error_is_logged_by_kind_only(self):
        app = make_app(self, self.home)

        def boom(*a, **kw):
            raise RuntimeError(f"token={SECRET}")
        app.epic.run = boom
        with self.assertLogs("nekoradar", logging.WARNING) as logs:
            report = app.scan(now=self.now)
        text = "\n".join(logs.output) + repr(app.store.events()) + repr(report.errors)
        self.assertIn("RuntimeError", text)
        self.assertNotIn(SECRET, text)

    def test_command_line_opens_neither_edge_nor_a_browser(self):
        made = []
        app = make_app(self, self.home, interactive=False)
        app.epic.driver_factory = lambda: made.append(1) or FakeDriver()
        app.scan(now=self.now)
        self.assertEqual((made, app.opened), ([], []))
        [notice] = [s for s in app.notifiers["out"].sent if s[0] == "Epic 需要手動領取"]
        self.assertTrue(all("purchase?offers=1-" in i["url_text"] for i in notice[1]))
        app.scan(now=self.now + 60)  # told once
        self.assertEqual(len([s for s in app.notifiers["out"].sent if s[0] == "Epic 需要手動領取"]), 1)

    def test_told_giveaways_are_not_announced_again_by_the_rules(self):
        from nekoradar.rules import Rule
        app = make_app(self, self.home, installed=False)
        app.config.rules = [Rule.from_config({"name": "Epic 免費", "conditions": [
            {"field": "store", "op": "==", "value": "epic"}, {"field": "free_to_keep", "op": "==", "value": True}]})]
        app.scan(now=self.now)
        live = {d.title for d in parse_feed(live_feed(), "x", "zh-Hant", False) if epic_claim.claimable(d)}
        ruled = {i["title"] for s in app.notifiers["out"].sent if s[0] == "Epic 免費" for i in s[1]}
        self.assertFalse(live & ruled)

    def test_sign_in_window_open_pauses_and_says_so_plainly(self):
        app = make_app(self, self.home)
        with epic_claim.BUSY:
            report = app.scan(now=self.now)
        self.assertEqual(report.notes.get("epic"), "Epic 登入視窗還開著，這次先不自動領取")
        self.assertNotIn("epic", report.errors)   # not shown as a red error

    def test_progress_says_epic_is_being_claimed(self):
        app = make_app(self, self.home)
        seen = []
        app.scan(now=self.now, progress=lambda stage, info: seen.append(info.get("text")))
        self.assertIn("正在自動領取 Epic 限免…", seen)

    def test_progress_quiet_when_nothing_is_left_to_try(self):
        # Done, tried today or ended: the same judgment as run() (EpicClaimer.pending).
        live = [d for d in parse_feed(live_feed(), "Epic 免費遊戲", "zh-Hant", False) if epic_claim.claimable(d)]
        for case in ("done", "today", "ended"):
            with self.subTest(case):
                app = make_app(self, self.home)
                for d in live:
                    mark = {"ends_at": d.ends_at, "day": epic_claim._day(self.now)} if case == "today" \
                        else {"ends_at": d.ends_at, "done": True}
                    app.store.put(epic_claim.MARK + d.key, mark)
                now = self.now if case != "ended" else max(d.ends_at for d in live) + 60
                if case == "ended":
                    for d in live:
                        app.store.put(epic_claim.MARK + d.key, None)
                made, seen = [], []
                app.epic.driver_factory = lambda: made.append(1) or FakeDriver()
                app.scan(now=now, progress=lambda stage, info: seen.append(info.get("text")))
                self.assertNotIn("正在自動領取 Epic 限免…", seen)
                self.assertEqual(made, [])

    def test_manual_notice_wording_reaches_each_notifier(self):
        from nekoradar.notifiers import render
        from nekoradar.notifiers.toast import WindowsToast
        app = make_app(self, self.home)
        app.epic.driver_factory = lambda: Matching(after=drv.CAPTCHA)
        app.scan(now=self.now)
        [(label, items, template)] = [s for s in app.notifiers["out"].sent if s[0] == "Epic 需要手動領取"]
        for v in items:
            self.assertIn("請在結帳頁自己按「下訂單」：https://store.epicgames.com/purchase?offers=1-", render(template, v))
        t = WindowsToast("w", {"type": "windows_toast", "max_each": 99}, None, Path("."))
        for shown in t.build(label, items, template):
            self.assertNotIn("https://", shown["body"])
            self.assertTrue(shown["body"].endswith("點這則通知打開結帳頁，自己按「下訂單」。"), shown["body"])

    def test_no_progress_line_while_the_sign_in_window_holds_the_profile(self):
        app = make_app(self, self.home)
        seen = []
        with epic_claim.BUSY:
            app.scan(now=self.now, progress=lambda stage, info: seen.append(info.get("text")))
        self.assertNotIn("正在自動領取 Epic 限免…", seen)

    def test_needing_reconsent_is_said_once(self):
        flag = {"v": False}
        app = make_app(self, self.home, consent=False)
        app.epic.installed = lambda: flag["v"]
        app.epic.set_consent(True, NOW)   # agreed while only semi-automatic was possible
        flag["v"] = True
        first = app.scan(now=self.now)
        self.assertIn("重新同意", first.notes.get("epic_reconsent", ""))
        self.assertNotIn("epic_reconsent", app.scan(now=self.now + 60).notes)
        app.epic.set_consent(True, NOW + 5)   # agreed again: nothing to say
        self.assertNotIn("epic_reconsent", app.scan(now=self.now + 120).notes)

    def test_removed_kind_filter_is_said_once(self):
        with self.assertLogs("nekoradar.config", logging.INFO) as logs:
            app = make_app(self, self.home, extra='auto_claim_epic_tags = ["epic-tag:1216"]\n')
        self.assertIn("auto_claim_epic_tags", "\n".join(logs.output))
        self.assertEqual(app.scan(now=self.now).notes.get("epic_tags"), "Epic 的類型篩選已拿掉，現在所有 0 元限免都會領")
        self.assertNotIn("epic_tags", app.scan(now=self.now + 60).notes)

    def test_empty_old_kind_filter_says_nothing(self):
        app = make_app(self, self.home, extra="auto_claim_epic_tags = []\n")
        self.assertNotIn("epic_tags", app.scan(now=self.now).notes)

    def test_pending_is_what_run_tries(self):
        h = Harness(self)
        g = giveaway()
        self.assertEqual([d.key for d, _ in h.claimer.pending([g, g], NOW)], [g.key])
        h.claimer.run([g], NOW)
        self.assertEqual(h.claimer.pending([g], NOW), [])                  # done
        self.assertEqual(h.claimer.pending([giveaway(ends_at=NOW - 1)], NOW), [])  # ended

    def test_aborted_notice_says_when_it_tries_again(self):
        tmpl = App.EPIC_NOTICES[epic_claim.ABORTED][1]
        self.assertTrue(tmpl.endswith("沒有下訂單。{retry_text}"))
        self.assertIn("每天會再自動試一次", App.EPIC_RETRY)
        self.assertIn("不會再自動試", App.EPIC_NO_RETRY)

    def test_unsure_has_its_own_notice(self):
        app = make_app(self, self.home, driver=FakeDriver(after=drv.NO_CONFIRMATION))
        app.epic.driver_factory = lambda: Matching(after=drv.NO_CONFIRMATION)
        report = app.scan(now=self.now)
        [notice] = [s for s in app.notifiers["out"].sent if s[0] == "Epic 領取結果不確定"]
        self.assertIn("收藏庫確認", notice[2])
        self.assertEqual(app.opened, [])
        unsure = {k: v for k, v in report.errors.items() if k.startswith("claim:")}
        self.assertTrue(unsure and all("收藏庫確認" in v for v in unsure.values()))


class Matching(FakeDriver):
    def open_checkout(self, namespace, offer_id):
        self.opened.append((namespace, offer_id))
        return drv.PageState(drv.READY, offer=f"{namespace}-{offer_id}", total=0.0)


class ToastTextTest(unittest.TestCase):
    def test_windows_notification_does_not_print_the_checkout_link(self):
        from nekoradar.notifiers.toast import WindowsToast
        from nekoradar.engine import App as A
        url = f"https://store.epicgames.com/purchase?offers=1-{NS}-{OFFER}"
        v = {**giveaway().fields(), "url": url, "url_text": A.EPIC_URL_TEXT.format(url=url),
             "url_hint": A.EPIC_URL_HINT, "claim_error": "Epic 要求人機驗證"}
        t = WindowsToast("w", {"type": "windows_toast"}, None, Path("."))
        [shown] = t.build("Epic 需要手動領取", [v], A.EPIC_NOTICES[epic_claim.MANUAL][1])
        self.assertNotIn("purchase?offers", shown["body"])
        self.assertTrue(shown["body"].endswith("點這則通知打開結帳頁，自己按「下訂單」。"))
        self.assertEqual(shown["url"], url)

    def test_other_notifiers_print_the_link(self):
        from nekoradar.engine import App as A
        from nekoradar.notifiers import render as Notifier_render
        url = f"https://store.epicgames.com/purchase?offers=1-{NS}-{OFFER}"
        v = {**giveaway().fields(), "url": url, "url_text": A.EPIC_URL_TEXT.format(url=url),
             "url_hint": A.EPIC_URL_HINT, "claim_error": "Epic 要求人機驗證"}
        text = Notifier_render(A.EPIC_NOTICES[epic_claim.MANUAL][1], v)
        self.assertIn(f"請在結帳頁自己按「下訂單」：{url}", text)

    def test_toast_does_not_word_the_hint_itself(self):
        from nekoradar.notifiers.toast import WindowsToast
        self.assertEqual(WindowsToast._short({"url_text": "x"}), {"url_text": "x"})
        self.assertEqual(WindowsToast._short({"url_text": "x", "url_hint": "y"})["url_text"], "y")


class ConsentModeTest(unittest.TestCase):
    def test_semi_consent_text_does_not_talk_about_bans(self):
        h = Harness(self, installed=False, consent=False)
        self.assertNotIn("停權", h.claimer.status()["consent_text"])
        self.assertIn("停權", Harness(self, consent=False).claimer.status()["consent_text"])

    def test_semi_consent_is_not_enough_once_automatic_is_possible(self):
        store_installed = {"v": False}
        h = Harness(self, consent=False)
        h.claimer.installed = lambda: store_installed["v"]
        h.claimer.set_consent(True, NOW)
        self.assertTrue(h.claimer.enabled())
        store_installed["v"] = True   # Playwright installed later: ask again, with the risk
        self.assertFalse(h.claimer.enabled())
        self.assertEqual(h.claimer.run([giveaway()], NOW), [])

    def test_upgrading_to_automatic_asks_again_and_says_so(self):
        flag = {"v": False}
        h = Harness(self, consent=False)
        h.claimer.installed = lambda: flag["v"]
        h.claimer.set_consent(True, NOW)
        self.assertFalse(h.claimer.status()["needs_reconsent"])
        flag["v"] = True
        st = h.claimer.status()
        self.assertTrue(st["needs_reconsent"])
        self.assertFalse(st["enabled"])
        h.claimer.set_consent(True, NOW)   # agreed again, to the risk this time
        self.assertFalse(h.claimer.status()["needs_reconsent"])
        self.assertTrue(h.claimer.enabled())

    def test_no_reconsent_hint_when_switched_off_or_never_agreed(self):
        flag = {"v": False}
        h = Harness(self, setting=False, consent=False)
        h.claimer.installed = lambda: flag["v"]
        h.claimer.set_consent(True, NOW)
        flag["v"] = True
        self.assertFalse(h.claimer.status()["needs_reconsent"])   # the setting is off
        self.assertFalse(Harness(self, consent=False).claimer.status()["needs_reconsent"])

    def test_status_carries_the_consent_date(self):
        h = Harness(self)
        self.assertEqual(h.claimer.status()["consented_at"], NOW)


class ProfileGuardTest(unittest.TestCase):
    def tmp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return Path(t.name)

    def test_never_deletes_a_folder_that_is_not_ours(self):
        folder = self.tmp() / "Documents"
        folder.mkdir()
        (folder / "keep.txt").write_text("x")
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            self.assertFalse(profile.delete(folder))
        self.assertTrue((folder / "keep.txt").exists())
        with self.assertRaises(profile.ProfileRefused):
            profile.ensure(folder, run=lambda a: self.fail("icacls on someone else's folder"))

    def test_a_new_folder_with_another_name_gets_the_marker(self):
        folder = self.tmp() / "portable-epic"
        calls = []

        class R:
            returncode, stdout = 0, '"pc\\u","S-1-5-21-1"\n'
        profile.ensure(folder, run=lambda a: calls.append(a) or R())
        self.assertTrue(profile.ours(folder))
        self.assertTrue(profile.delete(folder))

    def test_marker_is_written_before_tightening(self):
        # Tightening fails: the custom-named folder is still recognized as ours.
        folder = self.tmp() / "portable-epic"

        class R:
            returncode, stdout = 1, '"pc\\u","S-1-5-21-1"\n'
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            profile.ensure(folder, run=lambda a: R())
        self.assertTrue(profile.ours(folder))
        self.assertEqual((folder / profile.MARKER).read_text(encoding="utf-8"), "")  # no ACL text yet
        calls = []
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            profile.ensure(folder, run=lambda a: calls.append(a) or R())   # not refused on the next start
        if __import__("os").name == "nt":
            self.assertTrue(any("/inheritance:r" in a for a in calls))   # the empty marker: tighten again
        self.assertTrue(profile.delete(folder))

    def test_icacls_itself_timing_out(self):
        import subprocess
        if __import__("os").name != "nt":
            self.skipTest("Windows permissions")
        folder = self.tmp() / "epic-profile"

        def run(args):
            if args[0] == "whoami":
                class R:
                    returncode, stdout = 0, '"pc\\u","S-1-5-21-1"'
                return R()
            raise subprocess.TimeoutExpired("icacls", 120)
        with self.assertLogs("nekoradar.epic", logging.WARNING) as logs:
            self.assertEqual(profile.ensure(folder, run=run), folder)
        self.assertIn("TimeoutExpired", "\n".join(logs.output))
        self.assertEqual((folder / profile.MARKER).read_text(encoding="utf-8"), "")  # not marked as tightened

    def test_existing_profile_without_marker_is_tightened_and_marked(self):
        if __import__("os").name != "nt":
            self.skipTest("Windows permissions")
        folder = self.tmp() / "epic-profile"
        (folder / "Default").mkdir(parents=True)   # made by an older version: no marker
        acl = "pc\\u:(OI)(CI)(F)"
        calls = []

        def run(args):
            calls.append(args)

            class R:
                returncode = 0
                stdout = ('"pc\\u","S-1-5-21-1"' if args[0] == "whoami"
                          else f"{folder} {acl}\n\nSuccessfully processed 1 files")
            return R()
        profile.ensure(folder, run=run)
        self.assertTrue(any("/inheritance:r" in a for a in calls))
        self.assertEqual((folder / profile.MARKER).read_text(encoding="utf-8"), acl)

    def test_full_tightening_only_when_new_or_changed(self):
        folder = self.tmp() / "epic-profile"
        acl = {"now": "pc\\u:(OI)(CI)(F)"}
        calls = []

        def run(args):
            calls.append(args)

            class R:
                returncode = 0
                stdout = ('"pc\\u","S-1-5-21-1"' if args[0] == "whoami"
                          else f"{folder} {acl['now']}\n\nSuccessfully processed 1 files")
            return R()
        if __import__("os").name != "nt":
            self.skipTest("Windows permissions")
        profile.ensure(folder, run=run)
        self.assertTrue(any("/inheritance:r" in a for a in calls))
        (folder / "Default").mkdir()
        calls.clear()
        profile.ensure(folder, run=run)
        self.assertEqual(calls, [["icacls", str(folder)]])  # just a look at the root
        acl["now"] = "pc\\u:(OI)(CI)(F)\n BUILTIN\\Users:(I)(RX)"
        calls.clear()
        profile.ensure(folder, run=run)
        self.assertTrue(any("/reset" in a for a in calls))

    def test_icacls_failures_do_not_raise(self):
        import subprocess
        folder = self.tmp() / "epic-profile"

        def run(args):
            raise subprocess.TimeoutExpired("icacls", 1)
        with self.assertLogs("nekoradar.epic", logging.WARNING):
            self.assertEqual(profile.ensure(folder, run=run), folder)


class LoginWindowTest(unittest.TestCase):
    """The sign-in window is the plain system Edge (no Playwright, nothing automated in it)."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name) / "epic-profile"
        self.ok_run = lambda a: type("R", (), {"returncode": 0, "stdout": '"pc\\u","S-1-5-21-1"'})()

    def open(self, seconds, check=lambda folder: True, popen_error=None, code=0, wait_error=None, on_check=None):
        from unittest import mock
        started, ticks, waits = [], iter([0.0, seconds]), []

        class Proc:
            def __init__(self, args):
                if popen_error:
                    raise popen_error
                started.append(args)

            def wait(self, timeout=None):
                waits.append(timeout)
                if wait_error:
                    raise wait_error
                return code
        with mock.patch.object(pwd, "find_edge", return_value=Path("C:/Edge/msedge.exe")), \
                mock.patch.object(profile, "_run", self.ok_run):
            result = pwd.login_window(self.folder, popen=Proc, check=check, clock=lambda: next(ticks),
                                      on_check=on_check)
        self.waits = waits
        return result, started

    def test_plain_edge_on_the_dedicated_profile_then_check(self):
        checked = []
        result, [args] = self.open(60, check=lambda folder: checked.append(folder) or False)
        self.assertIs(result, False)
        self.assertEqual(checked, [self.folder])
        self.assertEqual(args, [str(Path("C:/Edge/msedge.exe")), f"--user-data-dir={self.folder}", "--no-first-run",
                                pwd.LOGIN])
        self.assertEqual(self.waits, [pwd.LOGIN_WAIT])   # never waits forever

    def test_says_when_the_check_starts(self):
        order = []
        self.open(60, check=lambda folder: order.append("check") or True, on_check=lambda: order.append("tell"))
        self.assertEqual(order, ["tell", "check"])

    def test_a_window_left_open_too_long_stops_the_wait(self):
        import subprocess
        with self.assertRaises(drv.DriverError) as e, self.assertLogs("nekoradar.epic", logging.INFO):
            self.open(60, wait_error=subprocess.TimeoutExpired("msedge", 900),
                      check=lambda folder: self.fail("checked after giving up"))
        self.assertNotIsInstance(e.exception, drv.DriverUnavailable)
        self.assertEqual(str(e.exception), pwd.LOGIN_WAIT_TEXT)
        self.assertEqual(pwd.LOGIN_WAIT, 15 * 60)

    def test_timeout_releases_the_busy_lock(self):
        import subprocess
        from unittest import mock
        h = Harness(self)
        with mock.patch.object(pwd, "login_window", side_effect=drv.DriverError("等太久")):
            with self.assertRaises(drv.DriverError):
                h.claimer.login()
        self.assertTrue(epic_claim.BUSY.acquire(blocking=False))
        epic_claim.BUSY.release()

    def test_edge_failing_at_once_is_not_called_already_open(self):
        with self.assertRaises(drv.DriverUnavailable), self.assertLogs("nekoradar.epic", logging.INFO):
            self.open(0.5, code=1, check=lambda folder: self.fail("checked"))

    def test_claim_browser_keeps_edges_sandbox(self):
        from unittest import mock
        pw = mock.Mock()
        pwd._launch(pw, self.folder, headless=False, minimized=True)
        kw = pw.chromium.launch_persistent_context.call_args.kwargs
        self.assertIs(kw["chromium_sandbox"], True)   # else Playwright adds --no-sandbox

    def test_edge_returning_at_once_is_not_checked(self):
        with self.assertRaises(drv.DriverError):
            self.open(0.5, check=lambda folder: self.fail("checked a sign-in nobody did"))

    def test_edge_that_cannot_start(self):
        with self.assertRaises(drv.DriverUnavailable), self.assertLogs("nekoradar.epic", logging.WARNING):
            self.open(60, popen_error=OSError("no"))

    def test_no_edge(self):
        from unittest import mock
        with mock.patch.object(pwd, "find_edge", return_value=None), mock.patch.object(profile, "_run", self.ok_run):
            with self.assertRaises(drv.DriverUnavailable):
                pwd.login_window(self.folder, popen=lambda a: self.fail("started something"))


class JudgeLoginTest(unittest.TestCase):
    def test_rules(self):
        j = pwd.judge_login
        self.assertIsNone(j("/id/login", "登入您的 Epic Games 帳號 | Epic Games", False, 0, 1.0))   # maybe passing through
        self.assertIs(j("/id/login", "登入您的 Epic Games 帳號 | Epic Games", False, 0, pwd.LOGIN_SETTLE), False)
        self.assertIsNone(j("/account/personal", "請稍候...", False, 60))      # Cloudflare: not "signed in"
        self.assertIsNone(j("/account/personal", "Just a moment...", False, 60))
        self.assertIsNone(j("/account/personal", "Epic Games", True, 60))       # a challenge frame
        self.assertIsNone(j("/account/personal", "Epic Games", False, 1))       # not settled yet
        self.assertIs(j("/account/personal", "Epic Games", False, pwd.SETTLE), True)
        self.assertIsNone(j("/", "Epic Games", False, 60))


class MinimizedWindowTest(unittest.TestCase):
    def test_window_is_minimized_through_the_browser(self):
        from unittest import mock
        ctx = mock.Mock(pages=[mock.Mock()])
        cdp = ctx.new_cdp_session.return_value
        cdp.send.side_effect = lambda method, params=None: {"windowId": 7} if method == "Browser.getWindowForTarget" else {}
        self.assertIs(pwd._first_page(ctx, minimized=True), ctx.pages[0])
        cdp.send.assert_any_call("Browser.setWindowBounds", {"windowId": 7, "bounds": {"windowState": "minimized"}})

    def test_not_minimizing_is_not_fatal(self):
        from unittest import mock
        ctx = mock.Mock(pages=[mock.Mock()])
        ctx.new_cdp_session.side_effect = RuntimeError("no cdp")
        with self.assertLogs("nekoradar.epic", logging.INFO):
            self.assertIs(pwd._first_page(ctx, minimized=True), ctx.pages[0])
        self.assertIs(pwd._first_page(mock.Mock(pages=[ctx.pages[0]]), minimized=False), ctx.pages[0])

    def test_no_start_minimized_flag(self):
        from unittest import mock
        pw = mock.Mock()
        pwd._launch(pw, Path("x"), headless=False, minimized=True)
        self.assertNotIn("args", pw.chromium.launch_persistent_context.call_args.kwargs)


class FakeTime:
    """A clock that only moves when the code under test waits: timing tests without real waits.
    Gives up (raises) when it is asked too often without moving, so a busy loop fails, not hangs."""

    def __init__(self):
        self.now, self.idle, self.slept = 0.0, 0, []

    def monotonic(self):
        self.idle += 1
        if self.idle > 10_000:
            raise AssertionError("the loop spins without waiting")
        return self.now

    def advance(self, seconds):
        self.now += seconds
        self.idle = 0

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.advance(seconds)

    def time(self):
        return NOW + self.now


ACCOUNT_URL = "https://www.epicgames.com/account/personal"
LOGIN_URL = "https://www.epicgames.com/id/login"
NAV_ERROR = RuntimeError("Execution context was destroyed, most likely because of a navigation")


class CheckLoginNavigatingTest(unittest.TestCase):
    """check_login against a scripted page on a fake clock. Each look at the page takes one step
    of the script: a URL (title 個人資料), or an exception raised while reading the page."""

    def run_check(self, script, headless=False, settle=2.5, login_settle=2.5, timeout=25.0, page_waits=True):
        import contextlib
        import sys
        from unittest import mock
        clock, looks, minimized = FakeTime(), [], []

        class Page:
            frames = []

            def goto(self, *a, **k):
                pass

            def _step(self):
                return script[min(len(looks), len(script) - 1)]

            @property
            def url(self):
                step = self._step()
                return ACCOUNT_URL if isinstance(step, Exception) else step

            def title(self):
                step = self._step()
                looks.append(step)
                if isinstance(step, Exception):
                    raise step
                return "個人資料 | Epic Games"

            def wait_for_timeout(self, ms):
                if not page_waits:
                    raise NAV_ERROR
                clock.advance(ms / 1000)

        def minimized_seen(c, flag):
            minimized.append(flag)
            return c.pages[0]

        ctx = mock.Mock(pages=[Page()])
        fake_api = mock.Mock(sync_playwright=lambda: contextlib.nullcontext(mock.Mock()))
        saved = (pwd.SETTLE, pwd.CHECK_TIMEOUT, pwd.LOGIN_SETTLE)
        pwd.SETTLE, pwd.CHECK_TIMEOUT, pwd.LOGIN_SETTLE = settle, timeout, login_settle
        self.addCleanup(lambda: (setattr(pwd, "SETTLE", saved[0]), setattr(pwd, "CHECK_TIMEOUT", saved[1]),
                                 setattr(pwd, "LOGIN_SETTLE", saved[2])))
        with mock.patch.dict(sys.modules, {"playwright.sync_api": fake_api}), \
                mock.patch.object(pwd, "time", clock), \
                mock.patch.object(pwd, "_launch", return_value=ctx), \
                mock.patch.object(pwd, "_first_page", side_effect=lambda c, minimized: minimized_seen(c, minimized)), \
                mock.patch.object(profile, "ensure", side_effect=lambda f=None: f):
            result = pwd.check_login(Path("x"), headless=headless)
        self.clock, self.looks, self.minimized = clock, looks, minimized
        return result

    def test_the_check_window_is_minimized(self):
        self.assertIs(self.run_check([ACCOUNT_URL]), True)
        self.assertEqual(self.minimized, [True])          # what the owner saw: a full-size window
        self.run_check([ACCOUNT_URL], headless=True)
        self.assertEqual(self.minimized, [False])

    def test_navigation_errors_are_waited_out(self):
        self.assertIs(self.run_check([NAV_ERROR] * 3 + [ACCOUNT_URL]), True)
        self.assertGreater(len(self.looks), 3)

    def test_still_navigating_at_the_deadline_is_unknown(self):
        self.assertIsNone(self.run_check([NAV_ERROR], timeout=5.0))

    def test_an_error_after_the_account_page_starts_settling_over(self):
        # 1 s per look; SETTLE 2.5 s. Without the reset the third account look (t=3) would count from t=0.
        self.assertIs(self.run_check([ACCOUNT_URL, ACCOUNT_URL, NAV_ERROR, ACCOUNT_URL]), True)
        self.assertGreaterEqual(self.clock.now, 6.0)   # settled from t=3: t=3 + 2.5 -> decided at t=6

    def test_leaving_the_sign_in_page_starts_its_timer_over(self):
        # /id/ 2 s, /account/ once, /id/ 2 s: never 2.5 s in a row on /id/, so not "signed out".
        script = [LOGIN_URL, LOGIN_URL, ACCOUNT_URL, LOGIN_URL, LOGIN_URL, ACCOUNT_URL]
        self.assertIs(self.run_check(script, settle=1.5, login_settle=2.5), True)
        self.assertIs(self.run_check([LOGIN_URL]), False)   # but staying there is

    def test_pause_falls_back_to_sleeping(self):
        # wait_for_timeout itself refuses (the page is navigating): the loop must still wait.
        self.assertIsNone(self.run_check([NAV_ERROR], timeout=5.0, page_waits=False))
        self.assertTrue(self.clock.slept)
        self.assertTrue(all(s == 1.0 for s in self.clock.slept))
        self.assertLessEqual(len(self.looks), 6)   # about one look a second, not a busy loop


class CheckoutNavigatingTest(unittest.TestCase):
    """open_checkout's wait for the order summary, on a fake clock: a sign-in page that is left and
    comes back starts its timer over, and Playwright's "context destroyed" while coming back from
    /id/ means "still navigating", not "the checkout page failed"."""

    def driver(self, script):
        from unittest import mock
        clock = FakeTime()
        real = pwd.PlaywrightDriver.__new__(pwd.PlaywrightDriver)
        looks = []
        page = mock.Mock()
        page.wait_for_timeout.side_effect = lambda ms: clock.advance(ms / 1000)
        page.url = f"https://store.epicgames.com/purchase?offers=1-{NS}-{OFFER}"
        real._page = page

        def step():
            return script[min(len(looks), len(script) - 1)]

        def login_page():
            looks.append(step())
            s = looks[-1]
            if isinstance(s, Exception):
                return False
            return s == "login"

        def button():
            self.buttons = getattr(self, "buttons", 0) + 1
            if self.buttons > 1000:
                raise AssertionError("open_checkout keeps looking without waiting")
            s = step() if not looks else looks[-1]
            if isinstance(s, Exception):
                raise s
            return object() if s == "ready" else None
        real._login_page = login_page
        real._captcha = lambda: False
        real._challenge = lambda: False
        real._place_order_button = button
        real._body_text = lambda: ""
        real._total = lambda: (0.0, True)
        saved = (pwd.LOGIN_SETTLE, pwd.FIND_TIMEOUT)
        pwd.LOGIN_SETTLE, pwd.FIND_TIMEOUT = 2.0, 20_000
        self.addCleanup(lambda: (setattr(pwd, "LOGIN_SETTLE", saved[0]), setattr(pwd, "FIND_TIMEOUT", saved[1])))
        self.clock = clock
        return mock.patch.object(pwd, "time", clock), real

    def test_coming_back_from_sign_in_while_navigating(self):
        patch, real = self.driver(["login", NAV_ERROR, "wait", "ready"])
        with patch:
            st = real.open_checkout(NS, OFFER)
        self.assertEqual(st.kind, drv.READY)

    def test_other_errors_still_fail_the_page(self):
        patch, real = self.driver([RuntimeError("Target page, context or browser has been closed")])
        with patch, self.assertRaises(drv.DriverError), self.assertLogs("nekoradar.epic", logging.WARNING):
            real.open_checkout(NS, OFFER)

    def test_leaving_the_sign_in_page_starts_its_timer_over(self):
        # 0.5 s per look on /id/, 1 s elsewhere; LOGIN_SETTLE 2 s: 1.5 s, away, 1.5 s -> not LOGIN.
        patch, real = self.driver(["login"] * 3 + ["wait"] + ["login"] * 3 + ["ready"])
        with patch:
            self.assertEqual(real.open_checkout(NS, OFFER).kind, drv.READY)
        patch, real = self.driver(["login"])
        with patch:
            self.assertEqual(real.open_checkout(NS, OFFER).kind, drv.LOGIN)

    def test_still_navigating_at_the_deadline_is_unknown(self):
        patch, real = self.driver([NAV_ERROR])
        with patch:
            st = real.open_checkout(NS, OFFER)
        self.assertEqual(st.kind, drv.UNKNOWN)
        self.assertGreater(self.clock.now, 20.0)   # it waited for FIND_TIMEOUT, not a busy loop
        self.assertLessEqual(self.buttons, 25)     # about one look a second

    def test_its_waits_fall_back_to_sleeping(self):
        # The checkout wait goes through _pause too: wait_for_timeout refusing mid-navigation sleeps.
        patch, real = self.driver(["wait", "wait", "ready"])
        real._page.wait_for_timeout.side_effect = NAV_ERROR
        with patch:
            self.assertEqual(real.open_checkout(NS, OFFER).kind, drv.READY)
        self.assertEqual(self.clock.slept, [1.0, 1.0])

    def test_a_navigation_between_two_sign_in_stretches_restarts_the_timer(self):
        # LOGIN_SETTLE 2 s, 0.5 s per look on /id/: 1.5 s, a navigation, 1.5 s, then the order page.
        patch, real = self.driver(["login"] * 3 + [NAV_ERROR] + ["login"] * 3 + ["ready"])
        with patch:
            self.assertEqual(real.open_checkout(NS, OFFER).kind, drv.READY)

    def test_closing_the_window_on_the_sign_in_page_fails_not_signed_out(self):
        patch, real = self.driver(["login"])
        real._page.wait_for_timeout.side_effect = RuntimeError("Target page, context or browser has been closed")
        real._page.is_closed.return_value = True
        with patch, self.assertRaises(drv.DriverError), self.assertLogs("nekoradar.epic", logging.WARNING):
            real.open_checkout(NS, OFFER)
        # And what the claimer makes of that failure leaves the sign-in status alone.
        h = Harness(self, driver=FakeDriver(open_error=drv.DriverError("打開 Epic 結帳頁失敗")))
        h.claimer._remember_login(True, NOW)
        with self.assertLogs("nekoradar.epic", logging.INFO):
            h.claimer.run([giveaway()], NOW)
        self.assertIs(h.claimer.status()["logged_in"], True)


class PauseTest(unittest.TestCase):
    def pause(self, error, closed):
        from unittest import mock
        clock, page = FakeTime(), mock.Mock()
        page.wait_for_timeout.side_effect = error
        if isinstance(closed, Exception):
            page.is_closed.side_effect = closed
        else:
            page.is_closed.return_value = closed
        with mock.patch.object(pwd, "time", clock):
            pwd._pause(page, 500)
        return clock.slept

    def test_navigating_or_still_open_sleeps(self):
        self.assertEqual(self.pause(NAV_ERROR, closed=True), [0.5])
        self.assertEqual(self.pause(RuntimeError("Timeout"), closed=False), [0.5])

    def test_a_closed_page_raises(self):
        closed = RuntimeError("Target page, context or browser has been closed")
        with self.assertRaises(RuntimeError):
            self.pause(closed, closed=True)
        with self.assertRaises(RuntimeError):
            self.pause(closed, closed=RuntimeError("gone"))   # can't even ask: treat as closed

    def test_only_the_first_line_says_navigating(self):
        timeout = RuntimeError("Timeout 5000ms exceeded.\nCall log:\n  - waiting for scheduled navigations to finish")
        self.assertFalse(pwd._navigating(timeout))
        # A call log line about an earlier hop doesn't make this error a navigation either.
        self.assertFalse(pwd._navigating(RuntimeError("Timeout 5000ms exceeded.\nCall log:\n  - retrying: frame was detached")))
        self.assertTrue(pwd._navigating(NAV_ERROR))
        self.assertTrue(pwd._navigating(RuntimeError("Frame was detached\nCall log:\n  - ...")))

    def test_each_navigation_phrase(self):
        for msg in ("Execution context was destroyed, most likely because of a navigation",
                    "page.title: Execution context was destroyed",
                    "locator.count: Frame was detached",
                    "Protocol error: most likely because of a navigation"):
            with self.subTest(msg):
                self.assertTrue(pwd._navigating(RuntimeError(msg)))
        for phrase in ("most likely because of a navigation", "frame was detached", "execution context was destroyed"):
            with self.subTest(phrase):
                self.assertRegex(phrase, pwd.NAVIGATING)
                self.assertTrue(pwd._navigating(RuntimeError(phrase.capitalize())))


class DriverWindowTest(unittest.TestCase):
    def make(self, headless):
        import sys
        from unittest import mock
        seen = []
        fake_api = mock.Mock()
        with mock.patch.dict(sys.modules, {"playwright.sync_api": fake_api}), \
                mock.patch.object(pwd, "_launch", return_value=mock.Mock()), \
                mock.patch.object(pwd, "_first_page", side_effect=lambda ctx, minimized: seen.append(minimized)), \
                mock.patch.object(profile, "ensure", side_effect=lambda f=None: f):
            pwd.PlaywrightDriver(Path("x"), headless=headless)
        return seen

    def test_claim_window_is_minimized_unless_headless(self):
        self.assertEqual(self.make(headless=False), [True])
        self.assertEqual(self.make(headless=True), [False])

    def test_profile_already_open_in_edge_is_unavailable_not_stuck(self):
        # A sign-in window left open past LOGIN_WAIT: Edge hands the launch to that window and
        # Playwright reports the target closed (seen with a real Edge): the claim goes manual.
        import sys
        from unittest import mock

        class TargetClosedError(Exception):
            pass
        with mock.patch.dict(sys.modules, {"playwright.sync_api": mock.Mock()}), \
                mock.patch.object(pwd, "_launch", side_effect=TargetClosedError("Target page, context or browser has been closed")), \
                mock.patch.object(profile, "ensure", side_effect=lambda f=None: f), \
                self.assertLogs("nekoradar.epic", logging.WARNING):
            with self.assertRaises(drv.DriverUnavailable) as e:
                pwd.PlaywrightDriver(Path("x"))
        self.assertIn("可能已經開著", str(e.exception))
        h = Harness(self, factory_error=drv.DriverUnavailable(str(e.exception)))
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.MANUAL)
        self.assertIn("可能已經開著", r.reason)
        self.assertEqual(len(h.opened_urls), 1)   # the checkout page, for the user to press


class ClaimerLoginTest(unittest.TestCase):
    def test_on_check_is_passed_through(self):
        from unittest import mock
        h = Harness(self)
        got = {}

        def tell():
            pass

        def window(folder, on_check=None):
            got["on_check"] = on_check
            return True
        with mock.patch.object(pwd, "login_window", side_effect=window):
            self.assertIs(h.claimer.login(on_check=tell), True)
        self.assertIs(got["on_check"], tell)

    def test_waiting_too_long_says_what_to_do(self):
        # The window is still open: close it first, or the next press only hands off to it.
        self.assertEqual(pwd.LOGIN_WAIT_TEXT, "登入視窗開太久，已停止等待。還要登入的話，在那個 Edge 視窗登入後關掉它，再按一次「登入 Epic」確認。")


class LoginStatusTest(unittest.TestCase):
    def test_checks_from_before_the_fix_are_not_trusted(self):
        h = Harness(self)
        h.store.put(epic_claim.LOGIN_KEY, {"ok": True, "ts": NOW})   # the old check said so
        self.assertIsNone(h.claimer.status()["logged_in"])
        h.claimer._remember_login(True, NOW)
        self.assertIs(h.claimer.status()["logged_in"], True)

    def test_a_claim_sent_to_sign_in_updates_the_status(self):
        h = Harness(self, driver=FakeDriver(page=drv.PageState(drv.LOGIN)))
        h.claimer._remember_login(True, NOW)
        h.claimer.run([giveaway()], NOW)
        self.assertIs(h.claimer.status()["logged_in"], False)


class GuiInteractiveTest(unittest.TestCase):
    def test_the_desktop_app_is_interactive(self):
        import os
        from unittest import mock
        from nekoradar.gui.app import Controller
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.dict(os.environ, {"NEKORADAR_HOME": tmp.name}):
            os.environ.pop("NEKORADAR_CONFIG", None)
            ctl = Controller()
        self.addCleanup(lambda: ctl.store and ctl.store.close())
        self.assertIsNone(ctl.config_error)
        self.assertIs(ctl.app.interactive, True)


class NotesReachTheWindowTest(unittest.TestCase):
    def test_last_scan_carries_the_notes(self):
        import os
        from unittest import mock
        from nekoradar.gui.app import Controller
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.dict(os.environ, {"NEKORADAR_HOME": tmp.name}):
            os.environ.pop("NEKORADAR_CONFIG", None)
            ctl = Controller()
        self.addCleanup(lambda: ctl.store and ctl.store.close())
        ctl.push = mock.Mock()
        app = make_app(self, tmp.name)
        now = EngineTest.now_for_feed()
        scan = app.scan
        app.scan = lambda **kw: scan(now=now, **kw)
        with epic_claim.BUSY:
            ctl.run_scan(app, only=None, only_due=False)
        self.assertEqual(ctl.last_scan["notes"]["epic"], "Epic 登入視窗還開著，這次先不自動領取")
        self.assertEqual(ctl.push.call_args.args[0], "scan_done")

    @unittest.skipUnless(__import__("jsrun").NODE, "Node.js is not installed")
    def test_scan_done_with_notes_makes_an_info_toast(self):
        import jsrun
        run = lambda data: jsrun.call([jsrun.function("scanToasts")], "scanToasts", [[data]])[0]
        note = {"epic": "Epic 登入視窗還開著，這次先不自動領取"}
        [alone] = run({"fetched": {}, "errors": {}, "notes": note})
        self.assertEqual(alone[:2], [note["epic"], "info"])
        [merged] = run({"fetched": {"Epic 免費遊戲": 7}, "errors": {}, "notes": note})   # one toast, not two
        self.assertEqual(merged[1], "info")
        self.assertTrue(merged[0].startswith("檢查完成：找到 7 款") and merged[0].endswith(note["epic"]))
        [err] = run({"fetched": {"x": 1}, "errors": {"scan": "壞了"}, "notes": note})
        self.assertEqual(err[1], "error")
        self.assertTrue(err[0].endswith("\n\n另外：" + note["epic"]))
        [lost] = run({"fetched": {"x": 1}, "errors": {}, "steam_lost": "過期", "notes": note})
        self.assertTrue(lost[0].endswith(note["epic"]))
        [plain] = run({"fetched": {"x": 1}, "errors": {}})
        self.assertEqual(plain[1], "ok")


class CheckingToastTest(unittest.TestCase):
    @unittest.skipUnless(__import__("jsrun").NODE, "Node.js is not installed")
    def test_checking_event_makes_an_info_toast(self):
        import jsrun
        src = jsrun.source()
        i = src.index("window.nd = {")
        depth, j = 0, src.index("{", i)
        for j in range(j, len(src)):
            depth += {"{": 1, "}": -1}.get(src[j], 0)
            if depth == 0:
                break
        nd = src[i:j + 1] + ";"
        stubs = ("const window = {}; const toasts = []; const S = { view: 'x' };"
                 "function toast(msg, kind) { toasts.push([msg, kind]); }"
                 "function refreshEpic() { return Promise.resolve(); } function rerender() {}")
        run = "function run(kind, data) { toasts.length = 0; window.nd.onEvent(kind, data); return toasts.slice(); }"
        pieces = [stubs, jsrun.const("EPIC_CHECKING"), jsrun.const("EPIC_UNKNOWN_HINT"), nd, run]
        toasts, unknown = jsrun.call(pieces, "run", [["epic_login_checking", {}], ["epic_login", {"ok": None}]])
        self.assertEqual(len(unknown), 1)
        self.assertEqual(unknown[0][1], "info")
        self.assertIn("無法確認是否已登入", unknown[0][0])
        self.assertIn("打開視窗看看", unknown[0][0])
        self.assertEqual(len(toasts), 1)
        self.assertEqual(toasts[0][1], "info")
        self.assertIn("請不要關掉", toasts[0][0])
        self.assertIn('class: `toast ${kind}`', jsrun.function("toast"))   # info -> .toast.info

    def test_logout_is_off_while_signing_in_or_checking(self):
        import jsrun
        self.assertIn("disabled: !!(st.login_running || st.login_checking)", jsrun.function("epicGroup"))


class BetaTest(unittest.TestCase):
    """Epic auto-claim is marked Beta: a tag by the settings group's title, a sentence in the
    group, and one in the consent dialog. Drawn by app.js itself in Node, on a fake DOM."""
    FAKE_DOM = """
class Node { constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.style = {}; }
  append(...k) { this.kids.push(...k); } setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener() {} }
class Text extends Node { constructor(t) { super("#text"); this.text = t; } }
const document = { createElement: (t) => new Node(t), createTextNode: (t) => new Text(t) };
const dump = (n) => n.tag === "#text" ? n.text : { tag: n.tag, cls: n.className || "", kids: n.kids.map(dump) };
function switchEl() { return new Node("label"); }
function fmtTime() { return "12/10 10:00"; }
const row = (...kids) => h("div", { class: "row" }, ...kids);
"""

    def draw(self, automatic, **status):
        import jsrun
        group = jsrun.source().split("\n")
        group = next(line for line in group if "const group = (title, ...rows) =>" in line).strip()
        consts = [jsrun.const(n) for n in ("EPIC_BETA", "EPIC_BETA_CONSENT",
                                           "EPIC_CHECKING", "EPIC_UNKNOWN_HINT")]
        run = f"""function run(st) {{ {group} S.epic = st; return dump(epicGroup(group, row, {{settings: {{}}}}, null)); }}
let modal = null; function openModal(title, body) {{ modal = body; return () => {{}}; }}
function consent(st) {{ epicConsentBox(st); return dump(modal); }}"""
        st = {"automatic": automatic, "consented": False, "consent_text": "說明", "profile": False, **status}
        pieces = [self.FAKE_DOM, "const S = {};", *consts, jsrun.function("h"), jsrun.function("epicGroup"),
                  jsrun.function("epicConsentBox"), run, "const setTimeout = () => 0;"]
        return (jsrun.call(pieces, "run", [[st]])[0], jsrun.call(pieces, "consent", [[st]])[0])

    @staticmethod
    def text(tree):
        return tree if isinstance(tree, str) else "".join(BetaTest.text(k) for k in tree["kids"])

    @staticmethod
    def find(tree, tag):
        if isinstance(tree, str):
            return []
        return ([tree] if tree["tag"] == tag else []) + [f for k in tree["kids"] for f in BetaTest.find(k, tag)]

    @unittest.skipUnless(__import__("jsrun").NODE, "Node.js is not installed")
    def test_beta_tag_and_sentence_are_on_the_screen(self):
        for automatic in (True, False):
            tree, dialog = self.draw(automatic)
            [title] = self.find(tree, "h3")
            self.assertEqual(self.text(title), "Epic 自動領取Beta")
            [tag] = [k for k in title["kids"][0]["kids"] if not isinstance(k, str)]
            # The existing tag, in grey: orange is for states the user has to act on.
            self.assertEqual((tag["cls"], self.text(tag)), ("mode-tag neutral", "Beta"))
            body = self.text(tree)
            self.assertIn("試驗性功能：Epic 改版時可能會失效。", body)
            self.assertNotIn("失效時會改成", body)   # the line above already says what happens
            self.assertIn("這是試驗性（Beta）功能，Epic 改版時可能會失效。", self.text(dialog))

    @unittest.skipUnless(__import__("jsrun").NODE, "Node.js is not installed")
    def test_the_account_row_while_checking(self):
        tree, _ = self.draw(True, profile=True, logged_in=True, login_checking=True)
        body = self.text(tree)
        self.assertIn("正在確認是否已登入", body)
        self.assertIn("這段時間自動領取暫停", body)
        self.assertNotIn("已登入（", body)   # not the last result while a new check runs
        tree, _ = self.draw(True, profile=True, logged_in=None)
        self.assertIn("登入狀態不明：按「登入 Epic」打開視窗看看", self.text(tree))

    def test_tag_and_reconsent_colors(self):
        import jsrun
        css = (jsrun.APP_JS.parent / "style.css").read_text(encoding="utf-8")
        self.assertIn(".mode-tag.neutral { color: var(--muted); }", css)
        # More specific than `.setting .txt small` (grey), so the reconsent line keeps --text.
        self.assertRegex(css, r"\.setting \.txt \.reconsent-line \{[^}]*color: var\(--text\)")
        self.assertNotIn('reconsent ? h("br")', jsrun.function("epicGroup"))   # it's a block already

    def test_the_consent_itself_is_unchanged(self):
        # The Beta sentence explains, it doesn't widen what is agreed to: it made no new consent
        # version (version 2 is the human verification: test_epic_verify.ConsentVersionTest).
        self.assertEqual(epic_claim.CONSENT_VERSION, 2)
        self.assertNotIn("試驗性", "".join(epic_claim.CONSENT_TEXT.values()))

    def test_readme_says_beta(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        self.assertIn("**自動領 Epic 免費遊戲（Beta）**", readme)
        self.assertIn("Epic 自動領取（Beta）是試驗性功能", readme)


class ApiTest(unittest.TestCase):
    def api(self, installed=True, consent=False):
        from unittest import mock
        from nekoradar.gui.api import Api
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name, installed=installed, consent=consent)
        self.saved = []
        return Api(mock.Mock(require_app=lambda: app, raw={"settings": {"auto_claim_epic": True}},
                             save_raw=self.saved.append)), app

    def test_consent_from_the_dialog(self):
        api, app = self.api()
        self.assertFalse(api.epic_status()["enabled"])
        self.assertTrue(api.epic_consent(True)["enabled"])
        self.assertEqual(self.saved, [])
        self.assertFalse(api.epic_consent(False)["enabled"])
        self.assertIn("停權", api.epic_status()["consent_text"])

    def test_withdrawing_switches_auto_claim_off(self):
        api, app = self.api(consent=True)
        api.epic_consent(False)
        self.assertEqual(self.saved, [{"settings": {"auto_claim_epic": False}}])
        self.assertIsNone(api.epic_status()["consented_at"])

    def test_sign_in_needs_playwright(self):
        api, _ = self.api(installed=False)
        self.assertIn("Playwright", api.epic_login()["error"])
        self.assertFalse(api.epic_status()["automatic"])

    def test_sign_in_check_is_announced(self):
        import threading
        api, app = self.api()
        pushed, seen = [], {}
        api._c.push = lambda kind, data: pushed.append(kind)
        done = threading.Event()

        def login(now=None, on_check=None):
            on_check()
            seen["checking"] = api.epic_status()["login_checking"]
            return True
        app.epic.login = login
        orig = api._c.push
        api._c.push = lambda kind, data: (pushed.append(kind), kind == "epic_login" and done.set())
        api.epic_login()
        self.assertTrue(done.wait(5))
        self.assertEqual(pushed, ["epic_login_checking", "epic_login"])
        self.assertIs(seen["checking"], True)
        self.assertFalse(api.epic_status()["login_checking"])

    def test_no_logout_while_signing_in_or_checking(self):
        from unittest import mock
        api, app = self.api()
        for flag in ("_epic_login_running", "_epic_login_checking"):
            with mock.patch.object(type(api), flag, True), mock.patch.object(profile, "delete") as delete:
                self.assertIn("等它結束", api.epic_logout()["error"])
            delete.assert_not_called()

    def test_logout_refusal_is_plain_words(self):
        from unittest import mock
        api, app = self.api()
        with mock.patch.object(profile, "delete", return_value=False):
            self.assertIn("Edge", api.epic_logout()["error"])


if __name__ == "__main__":
    unittest.main()
