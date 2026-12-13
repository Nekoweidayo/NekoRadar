"""Epic's human verification: the user is asked first, answers it themselves, and the claim
goes on. A fake browser stands in for Edge, and the test plays the user: nothing here talks
to Epic, and nothing answers a verification."""
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import helpers  # noqa: F401  (puts the repo on sys.path)

from nekoradar import epic_claim
from nekoradar.engine import App
from nekoradar.epic_claim import driver as drv
from nekoradar.epic_claim import verify
from nekoradar.notifiers.toast import WindowsToast
from test_epic_claim import NOW, NS, OFFER, Harness, Out, giveaway, make_app, live_feed
from nekoradar.sources.epic import parse_feed

CHECKOUT = f"https://store.epicgames.com/purchase?offers=1-{NS}-{OFFER}"
READY = drv.PageState(drv.READY, offer=f"{NS}-{OFFER}", total=0.0)
CAPTCHA = drv.PageState(drv.CAPTCHA)


class VerifyDriver(drv.Driver):
    """A checkout that shows a human verification. The "user" answers it when the window is
    shown to them (solves=True), or never does. Every call is listed in `calls`."""

    def __init__(self, test, first=CAPTCHA, then=READY, after=drv.DONE, solves=True, order_then=drv.DONE,
                 tick=0.0, clock=None, closes=False):
        self.first, self.then, self.after, self.order_then = first, then, after, order_then
        self.solves, self.tick, self.clock, self.closes = solves, tick, clock, closes
        self.solved = threading.Event()
        self.calls = []
        self.thread = None
        self.test = test

    def _here(self, what):
        # the browser is only ever used from the thread that opened it
        self.thread = self.thread or threading.current_thread()
        self.test.assertIs(threading.current_thread(), self.thread)
        self.calls.append(what)

    def open_checkout(self, namespace, offer_id):
        self._here("open")
        return self.first

    def show(self):
        self._here("show")
        if self.solves:
            self.solved.set()

    def _waited(self):
        if self.clock is not None:
            self.clock[0] += self.tick
        if self.closes:
            raise drv.DriverError("Epic 驗證視窗已經關掉，或讀不到畫面")

    def wait_checkout(self, seconds, stop=None):
        self._here(f"wait_checkout:{seconds:g}")
        self._waited()
        return self.then if self.solved.is_set() else CAPTCHA

    def wait_order(self, seconds, stop=None):
        self._here(f"wait_order:{seconds:g}")
        self._waited()
        return self.order_then if self.solved.is_set() else drv.CAPTCHA

    def place_order(self):
        self._here("press")
        return self.after

    def close(self):
        self._here("close")

    def count(self, what):
        return sum(1 for c in self.calls if c == what or c.startswith(what + ":"))


class Run:
    """A claimer that asks about verifications, and what it handed over late."""

    def __init__(self, test, driver, ask=600, **kw):
        self.h = Harness(test, driver=driver, ask=ask, **kw)
        self.claimer, self.store, self.driver = self.h.claimer, self.h.store, driver
        self.claimer.poll = 0.01
        self.late = []
        self.got = threading.Event()
        self.claimer.on_late = self._late
        test.addCleanup(epic_claim.STOP.clear)   # (cleanups run last-first: after finish)
        test.addCleanup(self.finish)

    def _late(self, results):
        self.late += results
        self.got.set()

    def finish(self, test=None):
        """Wait for the run's thread to end (it must: nothing is left waiting)."""
        worker = epic_claim._worker
        if worker is not None:
            worker.join(10)
            if test is not None:
                test.assertFalse(worker.is_alive())
        if worker is not None and worker.is_alive():   # don't leave it waiting on the next test
            epic_claim.STOP.set()
            worker.join(10)

    def mark(self, deal):
        return self.store.get(epic_claim.MARK + deal.key) or {}


def wait_for(test, what, seconds=10):
    end = time.monotonic() + seconds
    while not what():
        test.assertLess(time.monotonic(), end, "timed out")
        time.sleep(0.01)


class AgreedTest(unittest.TestCase):
    def test_asked_agreed_verified_then_claimed(self):
        d = giveaway()
        r = Run(self, VerifyDriver(self))
        [asked] = r.claimer.run([d], NOW)
        # The scan gets its answer at once: the claim is waiting, not over.
        self.assertEqual((asked.outcome, asked.tell), (epic_claim.VERIFY, True))
        self.assertTrue(asked.url.startswith("http://127.0.0.1:"))
        st = epic_claim.waiting()
        self.assertEqual((st["key"], st["title"], st["state"]), (d.key, d.title, "asking"))
        self.assertTrue(epic_claim.BUSY.locked())            # Edge is still open, minimized
        self.assertEqual(r.driver.count("show"), 0)          # ...and nothing came forward
        self.assertEqual(r.h.opened_urls, [])
        self.assertTrue(epic_claim.agree())                  # the user: "show me"
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        [done] = r.late
        self.assertEqual((done.outcome, done.tell), (epic_claim.CLAIMED, True))
        calls = r.driver.calls
        self.assertEqual(r.driver.count("show"), 1)
        self.assertEqual(calls[calls.index("show") + 1], "wait_checkout:300")
        self.assertEqual(calls[-2:], ["press", "close"])
        self.assertEqual(r.driver.count("press"), 1)
        self.assertEqual(r.h.opened_urls, [])                # the default browser was never needed
        self.assertIsNone(epic_claim.waiting())
        self.assertFalse(epic_claim.BUSY.locked())
        self.assertTrue(r.mark(d).get("done"))
        self.assertEqual(r.claimer.run([d], NOW + 86400), [])   # claimed: never again

    def test_nothing_comes_forward_before_the_user_agrees(self):
        clock = [0.0]
        r = Run(self, VerifyDriver(self, clock=clock, tick=1.0))
        r.claimer.clock = lambda: clock[0]
        r.claimer.run([giveaway()], NOW)
        wait_for(self, lambda: r.driver.count("wait_checkout") >= 5)   # looked many times, asked for nothing
        self.assertEqual(r.driver.count("show"), 0)
        self.assertEqual(r.driver.count("press"), 0)
        self.assertEqual(set(r.driver.calls), {"open", "wait_checkout:1"})
        epic_claim.decline()

    def test_a_clicked_notification_is_the_users_yes(self):
        r = Run(self, VerifyDriver(self))
        [asked] = r.claimer.run([giveaway()], NOW)
        with urllib.request.urlopen(asked.url, timeout=5) as page:
            self.assertEqual(page.status, 200)
            self.assertIn("驗證視窗", page.read().decode("utf-8"))
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.CLAIMED)
        self.assertEqual(r.driver.count("show"), 1)
        with self.assertRaises(OSError):                     # the wait is over: the link is gone
            urllib.request.urlopen(asked.url, timeout=2)

    def test_a_verification_that_passes_by_itself_needs_no_window(self):
        driver = VerifyDriver(self)
        r = Run(self, driver)
        gate = threading.Event()
        look = driver.wait_checkout
        driver.wait_checkout = lambda s, stop=None: (gate.wait(5), driver.solved.set(), look(s, stop))[2]
        r.claimer.run([giveaway()], NOW)
        gate.set()                                           # Cloudflare lets the browser through
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.CLAIMED)
        self.assertEqual(driver.count("show"), 0)

    def test_verification_after_pressing_is_waited_for_and_never_pressed_twice(self):
        d = giveaway()
        r = Run(self, VerifyDriver(self, first=READY, after=drv.CAPTCHA))
        [asked] = r.claimer.run([d], NOW)
        self.assertEqual(asked.outcome, epic_claim.VERIFY)
        self.assertEqual(r.driver.count("show"), 0)
        epic_claim.agree()
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.CLAIMED)
        self.assertEqual(r.driver.count("press"), 1)
        self.assertIn("wait_order:300", r.driver.calls)
        self.assertEqual(r.driver.count("wait_checkout"), 0)

    def test_no_confirmation_after_the_verification_is_unsure(self):
        d = giveaway()
        r = Run(self, VerifyDriver(self, first=READY, after=drv.CAPTCHA, order_then=drv.NO_CONFIRMATION))
        r.claimer.run([d], NOW)
        epic_claim.agree()
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.UNSURE)
        self.assertEqual(r.driver.count("press"), 1)
        self.assertEqual(r.claimer.run([d], NOW + 86400), [])   # never pressed again

    def test_verification_that_comes_up_right_before_the_press(self):
        driver = VerifyDriver(self, first=READY)
        answers = iter([drv.NOT_PRESSED_CAPTCHA, drv.DONE])
        press = driver.place_order
        driver.place_order = lambda: (press(), next(answers))[1]
        r = Run(self, driver)
        [asked] = r.claimer.run([giveaway()], NOW)
        self.assertEqual(asked.outcome, epic_claim.VERIFY)
        epic_claim.agree()
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.CLAIMED)
        self.assertEqual(driver.count("press"), 2)           # the first one pressed nothing

    def test_the_wait_is_not_the_runs_time(self):
        # Two giveaways; the first waits far longer than a run's budget. The second is still tried.
        clock = [0.0]
        a, b = giveaway(), giveaway(id=f"{NS}:{'d' * 32}", title="Other Game")
        b.extra = {**b.extra, "epic_offer_id": "d" * 32}
        driver = VerifyDriver(self, clock=clock, tick=100.0)
        opens = iter([CAPTCHA, drv.PageState(drv.READY, offer=f"{NS}-{'d' * 32}", total=0.0)])
        first_open = driver.open_checkout
        driver.open_checkout = lambda ns, offer: (first_open(ns, offer), next(opens))[1]
        r = Run(self, driver)
        r.claimer.clock = lambda: clock[0]
        r.claimer.run([a, b], NOW)
        wait_for(self, lambda: clock[0] >= 300)              # well past BUDGET (180) already
        epic_claim.agree()
        wait_for(self, lambda: len(r.late) == 2)
        r.finish(self)
        self.assertEqual([x.outcome for x in r.late], [epic_claim.CLAIMED, epic_claim.CLAIMED])


class GaveUpTest(unittest.TestCase):
    def timed_out(self, **kw):
        clock = [0.0]
        r = Run(self, VerifyDriver(self, clock=clock, tick=200.0, **kw))
        r.claimer.clock = lambda: clock[0]
        return r

    def test_no_answer_in_time_falls_back_to_the_default_browser(self):
        d = giveaway()
        r = self.timed_out()
        [asked] = r.claimer.run([d], NOW)
        self.assertEqual(asked.outcome, epic_claim.VERIFY)
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        [late] = r.late
        self.assertEqual((late.outcome, late.tell, late.url), (epic_claim.MANUAL, True, CHECKOUT))
        self.assertIn("沒有等到你同意", late.reason)
        self.assertIn("10 分鐘", late.reason)
        self.assertEqual(r.h.opened_urls, [CHECKOUT])        # the user's own browser, to press it themselves
        self.assertEqual(r.driver.count("show"), 0)          # Edge never came forward
        self.assertEqual(r.driver.count("press"), 0)
        self.assertEqual(r.driver.calls[-1], "close")
        self.assertIsNone(epic_claim.waiting())
        self.assertFalse(r.mark(d).get("done"))              # tried again tomorrow
        self.assertFalse(epic_claim.agree())                 # too late: nothing is waiting

    def test_agreed_but_still_blocked_falls_back(self):
        d = giveaway()
        r = Run(self, VerifyDriver(self, solves=False))
        r.store.put(epic_claim.MARK + d.key, {"ends_at": d.ends_at, "told": True, "offer": f"{NS}-{OFFER}"})
        r.claimer.run([d], NOW)
        epic_claim.agree()
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        [late] = r.late
        # The user took part: told, and the checkout page opened, though this giveaway was told before.
        self.assertEqual((late.outcome, late.tell), (epic_claim.MANUAL, True))
        self.assertIn("5 分鐘還沒有通過", late.reason)
        self.assertEqual(r.h.opened_urls, [CHECKOUT])
        self.assertEqual(r.driver.count("show"), 1)
        self.assertEqual(r.driver.count("press"), 0)
        self.assertEqual(r.driver.calls[-1], "close")

    def test_no_answer_about_a_giveaway_already_told_is_quiet(self):
        d = giveaway()
        r = self.timed_out()
        r.store.put(epic_claim.MARK + d.key, {"ends_at": d.ends_at, "told": True, "offer": f"{NS}-{OFFER}"})
        r.claimer.run([d], NOW)
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual((r.late[0].outcome, r.late[0].tell), (epic_claim.MANUAL, False))
        self.assertEqual(r.h.opened_urls, [])                # once per giveaway, as before

    def test_closing_the_window_falls_back(self):
        r = Run(self, VerifyDriver(self, closes=True))
        r.claimer.run([giveaway()], NOW)
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.MANUAL)
        self.assertIn("視窗已經關掉", r.late[0].reason)
        self.assertEqual(r.h.opened_urls, [CHECKOUT])
        self.assertEqual(r.driver.calls[-1], "close")

    def test_i_will_claim_it_myself_ends_the_wait_at_once(self):
        r = Run(self, VerifyDriver(self))
        r.claimer.run([giveaway()], NOW)
        self.assertTrue(epic_claim.decline())
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.MANUAL)
        self.assertIn("你選擇自己領取", r.late[0].reason)
        self.assertEqual(r.h.opened_urls, [CHECKOUT])
        self.assertEqual(r.driver.count("show"), 0)

    def test_no_answer_after_pressing_falls_back_without_pressing_again(self):
        r = self.timed_out(first=READY, after=drv.CAPTCHA)
        r.claimer.run([giveaway()], NOW)
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.MANUAL)
        self.assertEqual(r.driver.count("press"), 1)
        self.assertEqual(r.driver.count("show"), 0)

    def test_the_rest_of_the_run_goes_to_the_user(self):
        a, b = giveaway(), giveaway(id=f"{NS}:{'d' * 32}", title="Other Game")
        b.extra = {**b.extra, "epic_offer_id": "d" * 32}
        r = self.timed_out()
        r.claimer.run([a, b], NOW)
        wait_for(self, lambda: len(r.late) == 2)
        r.finish(self)
        self.assertEqual([x.outcome for x in r.late], [epic_claim.MANUAL, epic_claim.MANUAL])
        self.assertEqual(r.late[1].reason, "Epic 要求人機驗證")
        self.assertEqual(r.driver.count("open"), 1)          # the second wasn't made to wait as well

    def test_not_asked_when_asking_is_off(self):
        r = Run(self, VerifyDriver(self), ask=0)
        [res] = r.claimer.run([giveaway()], NOW)
        self.assertEqual((res.outcome, res.reason), (epic_claim.MANUAL, "Epic 要求人機驗證"))
        self.assertEqual(r.late, [])
        self.assertIsNone(epic_claim.waiting())


class ChecksAfterVerifyingTest(unittest.TestCase):
    """The three checks are the same after a verification: one that disagrees, and nothing is pressed."""

    def after_verifying(self, then=READY, deal=None):
        r = Run(self, VerifyDriver(self, then=then))
        [asked] = r.claimer.run([deal or giveaway()], NOW)
        if asked.outcome != epic_claim.VERIFY:
            return r, asked
        epic_claim.agree()
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        return r, r.late[0]

    def test_another_offer_in_the_address(self):
        r, res = self.after_verifying(drv.PageState(drv.READY, offer=f"{NS}-{'c' * 32}", total=0.0))
        self.assertEqual((res.outcome, res.reason), (epic_claim.ABORTED, "結帳網址的商品和偵測到的限免不一致"))
        self.assertEqual(r.driver.count("press"), 0)
        self.assertEqual(r.h.opened_urls, [])

    def test_total_is_not_zero(self):
        r, res = self.after_verifying(drv.PageState(drv.READY, offer=f"{NS}-{OFFER}", total=268.0))
        self.assertEqual((res.outcome, res.reason), (epic_claim.ABORTED, "結帳頁的總價不是 0"))
        self.assertEqual(r.driver.count("press"), 0)

    def test_total_unreadable(self):
        r, res = self.after_verifying(drv.PageState(drv.READY, offer=f"{NS}-{OFFER}", total=None))
        self.assertEqual(res.outcome, epic_claim.MANUAL)
        self.assertEqual(r.driver.count("press"), 0)

    def test_total_changes_right_before_the_press(self):
        driver = VerifyDriver(self, after=drv.NOT_FREE)   # the driver's own last look
        r = Run(self, driver)
        r.claimer.run([giveaway()], NOW)
        epic_claim.agree()
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.ABORTED)

    def test_not_100_percent_off_never_opens_anything(self):
        r, res = self.after_verifying(deal=giveaway(discount_pct=90))
        self.assertEqual(res.outcome, epic_claim.ABORTED)
        self.assertEqual(r.driver.calls, ["close"])

    def test_consent_withdrawn_while_waiting_presses_nothing(self):
        r = Run(self, VerifyDriver(self))
        r.claimer.run([giveaway()], NOW)
        epic_claim.agree()
        r.claimer.set_consent(False)
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        # (set_consent may land before or after the window was shown: either way nothing is pressed)
        self.assertEqual((r.late[0].outcome, r.late[0].reason), (epic_claim.MANUAL, epic_claim.WITHDRAWN))
        self.assertEqual(r.driver.count("press"), 0)

    def test_sign_in_needed_after_verifying(self):
        r, res = self.after_verifying(drv.PageState(drv.LOGIN))
        self.assertEqual(res.outcome, epic_claim.MANUAL)
        self.assertIn("登入", res.reason)
        self.assertEqual(r.driver.count("press"), 0)

    def test_already_owned_after_verifying(self):
        r, res = self.after_verifying(drv.PageState(drv.OWNED, offer=f"{NS}-{OFFER}"))
        self.assertEqual(res.outcome, epic_claim.OWNED)
        self.assertEqual(r.driver.count("press"), 0)


class BackgroundTest(unittest.TestCase):
    def test_another_scan_meanwhile_claims_nothing_and_says_why(self):
        d = giveaway()
        r = Run(self, VerifyDriver(self))
        r.claimer.run([d], NOW)
        other = Harness(self, ask=600)                       # the claimer a saved setting made anew
        self.assertEqual(other.claimer.run([giveaway(id=f"{NS}:{'d' * 32}")], NOW), [])
        self.assertEqual(other.claimer.paused, "claim")
        self.assertEqual(other.made, 0)
        self.assertEqual(other.claimer.status()["verify"]["key"], d.key)
        epic_claim.agree()                                   # ...and its button still reaches the wait
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.CLAIMED)

    def test_sign_in_window_open_is_still_told_apart(self):
        h = Harness(self)
        self.assertTrue(epic_claim.BUSY.acquire(blocking=False))
        self.addCleanup(epic_claim.BUSY.release)
        self.assertEqual(h.claimer.run([giveaway()], NOW), [])
        self.assertEqual(h.claimer.paused, "login")

    def test_closing_the_program_closes_edge_and_forgets_the_try(self):
        d = giveaway()
        r = Run(self, VerifyDriver(self))
        r.store.put(epic_claim.MARK + d.key, {"ends_at": d.ends_at, "told": True, "offer": f"{NS}-{OFFER}", "day": "2000-01-01"})
        r.claimer.run([d], NOW)
        epic_claim.shutdown(10)
        self.assertFalse(epic_claim._worker.is_alive())
        self.assertEqual(r.driver.calls[-1], "close")
        self.assertEqual(r.late, [])                         # nothing announced, no browser opened
        self.assertEqual(r.h.opened_urls, [])
        self.assertEqual(r.mark(d).get("day"), "2000-01-01")  # as if not tried: the next start tries
        self.assertIsNone(epic_claim.waiting())
        self.assertFalse(epic_claim.BUSY.locked())

    def test_closing_the_program_after_the_press_is_unsure(self):
        d = giveaway()
        r = Run(self, VerifyDriver(self, first=READY, after=drv.CAPTCHA))
        r.claimer.run([d], NOW)
        epic_claim.shutdown(10)
        self.assertEqual(r.late[0].outcome, epic_claim.UNSURE)
        self.assertTrue(r.mark(d).get("done"))               # never pressed again

    def test_nothing_new_is_started_while_closing(self):
        epic_claim.STOP.set()
        r = Run(self, VerifyDriver(self))
        self.assertEqual(r.claimer.run([giveaway()], NOW), [])
        self.assertEqual(r.h.made, 0)

    def test_an_error_in_the_run_still_reaches_the_scan(self):
        r = Run(self, VerifyDriver(self))
        r.claimer._run = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
        with self.assertRaises(RuntimeError):
            r.claimer.run([giveaway()], NOW)
        self.assertFalse(epic_claim.BUSY.locked())


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.hits = []
        self.link = verify.Link(lambda: self.hits.append(1) or True)
        self.addCleanup(self.link.close)

    def get(self, url, host=None):
        req = urllib.request.Request(url, headers={"Host": host} if host else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_only_this_computer_and_only_the_token(self):
        self.assertTrue(self.link.url.startswith("http://127.0.0.1:"))
        self.assertEqual(self.link.server.server_address[0], "127.0.0.1")
        base = self.link.url.rsplit("/", 1)[0]
        self.assertEqual(self.get(base + "/"), 404)
        self.assertEqual(self.get(base + "/wrong"), 404)
        self.assertEqual(self.get(self.link.url + "x"), 404)
        self.assertEqual(self.get(self.link.url, host="evil.example"), 404)   # another site's name for this port
        self.assertEqual(self.hits, [])
        self.assertEqual(self.get(self.link.url), 200)
        self.assertEqual(self.hits, [1])

    def test_other_methods_do_nothing(self):
        req = urllib.request.Request(self.link.url, data=b"x", method="POST")
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(self.hits, [])

    def test_a_yes_that_comes_too_late_is_refused(self):
        w = verify.Waiting()
        self.assertFalse(w.agree())
        url = w.begin("k", "T", 60)
        w.decline()
        self.assertEqual(self.get(url), 404)                 # declined already
        w.end()
        self.assertIsNone(w.status())

    def test_the_page_hears_about_every_change(self):
        w, seen = verify.Waiting(), []
        w.listener = seen.append
        w.begin("k", "T", 60)
        w.agree()
        w.opened(30)
        w.end()
        self.assertEqual([s and s["state"] for s in seen], ["asking", "open", None])


class ConsentVersionTest(unittest.TestCase):
    def old(self, mode, installed=True):
        h = Harness(self, consent=False, installed=installed)
        h.store.put(epic_claim.CONSENT_KEY, {"version": 1, "mode": mode, "ts": NOW})
        return h

    def test_version_2_says_the_claim_goes_on_after_a_verification(self):
        self.assertEqual(epic_claim.CONSENT_VERSION, 2)
        text = epic_claim.CONSENT_TEXT[epic_claim.AUTO]
        for part in ("人機驗證時會先問你", "讓你自己完成驗證", "接著幫你領", "停權"):
            self.assertIn(part, text)
        self.assertNotIn("人機驗證", epic_claim.CONSENT_TEXT[epic_claim.SEMI])   # nothing changed for it

    def test_automatic_consent_of_version_1_must_be_given_again(self):
        h = self.old(epic_claim.AUTO)
        self.assertFalse(h.claimer.enabled())
        st = h.claimer.status()
        self.assertEqual((st["needs_reconsent"], st["reconsent_why"], st["consented"]), (True, "version", False))
        self.assertEqual(h.claimer.run([giveaway()], NOW), [])
        self.assertEqual(h.made, 0)
        h.claimer.set_consent(True, NOW + 5)
        self.assertEqual(h.store.get(epic_claim.CONSENT_KEY)["version"], 2)
        st = h.claimer.status()
        self.assertEqual((st["needs_reconsent"], st["reconsent_why"], st["enabled"]), (False, "", True))

    def test_semi_automatic_consent_of_version_1_still_counts(self):
        h = self.old(epic_claim.SEMI, installed=False)
        self.assertTrue(h.claimer.enabled())
        self.assertFalse(h.claimer.status()["needs_reconsent"])
        [r] = h.claimer.run([giveaway()], NOW)
        self.assertEqual(r.outcome, epic_claim.MANUAL)

    def test_automatic_consent_of_version_1_covers_semi_automatic(self):
        self.assertTrue(self.old(epic_claim.AUTO, installed=False).claimer.enabled())

    def test_semi_consent_then_playwright_is_still_the_mode_reason(self):
        h = self.old(epic_claim.SEMI)
        self.assertEqual(h.claimer.status()["reconsent_why"], "mode")

    def test_unknown_versions_do_not_count(self):
        for v in (0, 3, "2", True, None):
            h = Harness(self, consent=False)
            h.store.put(epic_claim.CONSENT_KEY, {"version": v, "mode": epic_claim.AUTO, "ts": NOW})
            self.assertFalse(h.claimer.enabled(), v)
            self.assertFalse(h.claimer.status()["needs_reconsent"], v)

    def test_scan_says_once_why_it_stopped(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name, consent=False)
        app.store.put(epic_claim.CONSENT_KEY, {"version": 1, "mode": epic_claim.AUTO, "ts": NOW})
        now = EngineVerifyTest.now_for_feed()
        report = app.scan(now=now)
        self.assertEqual(report.notes.get("epic_reconsent"), App.EPIC_RECONSENT_VERSION)
        self.assertIn("人機驗證會先問你", App.EPIC_RECONSENT_VERSION)
        self.assertNotIn("epic_reconsent", app.scan(now=now + 60).notes)


class Toast(WindowsToast):
    def __init__(self):
        super().__init__("toast", {"type": "windows_toast"}, None, Path("."))
        self.shown = []

    def _show(self, toasts):
        self.shown += toasts


class EngineVerifyTest(unittest.TestCase):
    @staticmethod
    def now_for_feed():
        return max(d.starts_at for d in parse_feed(live_feed(), "x", "zh-Hant", False) if epic_claim.claimable(d)) + 60

    def app(self, driver):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name, driver=driver)
        app.epic.ask_seconds, app.epic.poll = 600, 0.01
        app.epic.on_late = app.epic_late
        app.notifiers["toast"] = Toast()
        app.config.settings["default_notify"] = ["out", "toast"]
        self.pushed = []
        self.got = threading.Event()
        app.on_epic_late = lambda data: (self.pushed.append(data), self.got.set())
        self.addCleanup(epic_claim.STOP.clear)
        self.addCleanup(self.finish)
        return app

    def finish(self):
        worker = epic_claim._worker
        if worker is not None and worker.is_alive():
            epic_claim.decline()
            worker.join(10)
            epic_claim.STOP.set()
            worker.join(10)

    def driver(self, **kw):
        d = VerifyDriver(self, **kw)
        first = iter([CAPTCHA])
        d.then = None
        seen = {}

        def open_checkout(ns, offer):
            d._here("open")
            seen["offer"] = f"{ns}-{offer}"
            return next(first, drv.PageState(drv.READY, offer=f"{ns}-{offer}", total=0.0))

        def wait_checkout(seconds, stop=None):
            d._here(f"wait_checkout:{seconds:g}")
            return drv.PageState(drv.READY, offer=seen["offer"], total=0.0) if d.solved.is_set() else CAPTCHA

        d.open_checkout, d.wait_checkout = open_checkout, wait_checkout
        return d

    def test_the_question_is_its_own_notification_and_only_the_toast_gets_the_link(self):
        app = self.app(self.driver())
        report = app.scan(now=self.now_for_feed())
        st = epic_claim.waiting()
        self.assertEqual(st["state"], "asking")
        title = st["title"]
        self.assertEqual(report.notes["epic_verify"], App.EPIC_VERIFY_NOTE.format(title=title))
        self.assertNotIn(f"claim:{title}", report.errors)     # not a failure: it is waiting for the user
        self.assertEqual(report.claimed, [])
        # Elsewhere (Discord, a webhook...): where to go, and never the link to this computer.
        [(label, [item], template)] = [s for s in app.notifiers["out"].sent if s[0] == "Epic 要你完成人機驗證"]
        text = app.notifiers["toast"].text(item, template)
        self.assertEqual(text, f"{title}：要你完成 Epic 的人機驗證才能領。請在 10 分鐘內到這台電腦打開 NekoRadar，"
                               "按「打開驗證視窗」自己完成驗證，完成後程式會接著幫你領。")
        self.assertTrue(item["url"].startswith("https://store.epicgames.com/"))
        self.assertNotIn("127.0.0.1", text)
        # The Windows notification: by itself (not merged with the scan's others), and clicking it is the yes.
        asks = [t for t in app.notifiers["toast"].shown if "人機驗證" in t["body"]]
        self.assertEqual(len(asks), 1)
        self.assertTrue(asks[0]["url"].startswith("http://127.0.0.1:"))
        self.assertTrue(asks[0]["body"].endswith("按這裡打開驗證視窗，完成後程式會接著幫你領。"))
        self.assertIn(title, asks[0]["title"])
        self.assertEqual(app.opened, [])
        events = [e for e in app.store.events() if "人機驗證" in e["message"]]
        self.assertEqual(len(events), 1)

        # A scan meanwhile is not held up, claims nothing more, and says why.
        again = app.scan(now=self.now_for_feed() + 60)
        self.assertEqual(again.notes.get("epic"), App.EPIC_STILL)
        self.assertEqual(again.claimed, [])

        with urllib.request.urlopen(asks[0]["url"], timeout=5):   # the user clicks the notification
            pass
        self.assertTrue(self.got.wait(10))
        epic_claim._worker.join(10)
        self.assertFalse(epic_claim._worker.is_alive())
        claimed = [t for p in self.pushed for t in p["claimed"]]
        self.assertIn(title, claimed)
        late = [s for s in app.notifiers["out"].sent if s[0] == "自動領取"]
        self.assertTrue(late and any(i["title"] == title for s in late for i in s[1]))
        self.assertTrue(any("已加入你的 Epic 收藏庫" in t["body"] for t in app.notifiers["toast"].shown))

    def test_no_answer_is_announced_late_with_the_checkout_link(self):
        clock = [0.0]
        driver = self.driver()
        wait = driver.wait_checkout
        driver.wait_checkout = lambda s, stop=None: (clock.__setitem__(0, clock[0] + 400), wait(s, stop))[1]
        app = self.app(driver)
        app.epic.clock = lambda: clock[0]
        app.scan(now=self.now_for_feed())
        self.assertTrue(self.got.wait(10))
        epic_claim._worker.join(10)
        problems = [p for data in self.pushed for p in data["problems"]]
        self.assertTrue(problems and "沒有等到你同意" in problems[0]["reason"])
        manual = [s for s in app.notifiers["out"].sent if s[0] == "Epic 需要手動領取"]
        self.assertTrue(manual)
        self.assertIn("purchase?offers=1-", manual[0][1][0]["url"])
        self.assertTrue(app.opened and all("purchase?offers=1-" in u for u in app.opened))
        self.assertEqual(driver.count("show"), 0)

    def test_without_a_link_the_notification_says_to_open_the_app(self):
        app = self.app(self.driver())
        r = epic_claim.ClaimResult(giveaway(), epic_claim.VERIFY, "Epic 要求人機驗證", url="")
        app._epic_announce([r], NOW, held=False)
        [shown] = app.notifiers["toast"].shown
        self.assertTrue(shown["body"].endswith(App.EPIC_VERIFY_NO_LINK))
        self.assertTrue(shown["url"].startswith("https://store.epicgames.com/"))


class ApiVerifyTest(unittest.TestCase):
    def api(self):
        from unittest import mock
        from nekoradar.gui.api import Api
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = make_app(self, tmp.name)
        return Api(mock.Mock(require_app=lambda: app, raw={"settings": {"auto_claim_epic": True}})), app

    def test_button_without_a_wait_says_so(self):
        api, _ = self.api()
        self.assertIsNone(api.epic_status()["verify"])
        self.assertIn("現在沒有在等人機驗證", api.epic_verify_open()["error"])
        self.assertEqual(api.epic_verify_skip(), {"verify": None})

    def test_button_is_the_users_yes(self):
        api, _ = self.api()
        r = Run(self, VerifyDriver(self))
        r.claimer.run([giveaway()], NOW)
        self.assertEqual(api.epic_status()["verify"]["state"], "asking")
        self.assertNotIn("error", api.epic_verify_open())
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.CLAIMED)
        self.assertIsNone(api.epic_status()["verify"])

    def test_skip_button_ends_the_wait(self):
        api, _ = self.api()
        r = Run(self, VerifyDriver(self))
        r.claimer.run([giveaway()], NOW)
        api.epic_verify_skip()
        self.assertTrue(r.got.wait(10))
        r.finish(self)
        self.assertEqual(r.late[0].outcome, epic_claim.MANUAL)


class WordingTest(unittest.TestCase):
    def test_settings_page_and_consent_window_say_it(self):
        js = (Path(__file__).resolve().parents[1] / "nekoradar" / "gui" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("遇到人機驗證會先問你，同意後打開視窗讓你自己完成驗證", js)          # the settings row
        self.assertIn("遇到人機驗證會先問你：你同意後才打開那個 Edge 視窗，讓你自己完成驗證", js)  # the consent window
        self.assertIn("需要你處理：Epic 人機驗證", js)
        for api in ("epic_verify_open", "epic_verify_skip"):
            self.assertIn(f'call("{api}")', js)

    def test_readme_says_it(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        for part in ("會先問你", "你沒同意之前不會跳視窗、不搶焦點", "10 分鐘內沒等到你同意", "不會代你通過"):
            self.assertIn(part, readme)


if __name__ == "__main__":
    unittest.main()
