"""The optional Epic sign-in that reads the library (epic_account.py, gui/epic_login.py).

Every answer from "Epic" here is made up: these tests never connect to Epic."""
import base64
import http.server
import json
import logging
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, FakeHttp

from nekoradar import epic_account
from nekoradar.config import load
from nekoradar.engine import App
from nekoradar.epic_account import (LIBRARY_URL, LOGIN_URL, RISKS, TOKEN_URL, EpicAccount, EpicError,
                                    EpicLoginLost, EpicUnreachable, extract_code, is_code_page)
from nekoradar.epic_owned import EpicOwned
from nekoradar.gui.api import Api
from nekoradar.models import Deal
from nekoradar.steam_account import Response
from nekoradar.store import Store

# Made-up values that look like the real ones, so a leak would be found by searching for them.
CODE = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
ACCESS = "eg1~ACCESS-made-up-token-0123456789"
REFRESH = "eg1~REFRESH-made-up-token-9876543210"
REFRESH2 = "eg1~REFRESH-second-made-up-token-555"
SECRETS = (CODE, ACCESS, REFRESH, REFRESH2)
DAY = 86400
T0 = 1_800_000_000


def tokens(refresh=REFRESH, access=ACCESS, **kw):
    return {"access_token": access, "refresh_token": refresh, "expires_at": "2027-01-15T10:00:00.000Z",
            "refresh_expires_at": "2027-02-15T10:00:00.000Z", "displayName": "Neko", **kw}


def ok(data, status=200):
    return Response(status, {}, json.dumps(data).encode())


class FakeEpic:
    """Answers the two requests epic_account.py may send, and records everything asked."""

    def __init__(self):
        self.calls = []
        self.token = [ok(tokens()), ok(tokens(refresh=REFRESH2))]
        self.pages = {"": ok({"records": [{"namespace": "ns1", "catalogItemId": "item1"},
                                          {"namespace": "ue", "catalogItemId": "asset1"}],
                              "responseMetadata": {"nextCursor": "c2"}}),
                      "c2": ok({"records": [{"namespace": "ns2", "catalogItemId": "item2"}],
                                "responseMetadata": {}})}

    def __call__(self, method, url, form, headers):
        self.calls.append((method, url, dict(form or {}), dict(headers)))
        if url == TOKEN_URL:
            r = self.token[0] if len(self.token) == 1 else self.token.pop(0)
        elif url.startswith(LIBRARY_URL + "?"):
            cursor = re.search(r"cursor=([^&]*)", url)
            r = self.pages[cursor.group(1) if cursor else ""]
        else:
            raise AssertionError(f"asked an address it must not: {url}")
        if isinstance(r, Exception):
            raise r
        return r

    def asked(self):
        return [u.split("?")[0] for _, u, _, _ in self.calls]


def fake_protect(text):
    return "enc:" + base64.b64encode(text.encode()[::-1]).decode()


def fake_unprotect(blob):
    if not blob.startswith("enc:"):
        raise OSError("can't")
    return base64.b64decode(blob[4:])[::-1].decode()


def epic_offer(ns="ns1", oid="offer1", items=None):
    return Deal(store="epic", id=f"{ns}:{oid}", title=f"{ns} game", free_to_keep=True, price_final=0,
                extra={"epic_namespace": ns, "epic_offer_id": oid, "mystery": False,
                       "epic_items": items if items is not None else [[ns, "item1"]]})


class Base(unittest.TestCase):
    def setUp(self):
        p1 = mock.patch.object(epic_account.secret, "protect", side_effect=fake_protect)
        p2 = mock.patch.object(epic_account.secret, "unprotect", side_effect=fake_unprotect)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.epic = FakeEpic()
        self.acc = EpicAccount(self.store, self.epic)
        # every log line, at every level, from every logger: searched for secrets afterwards
        self.lines = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = lambda rec: self.lines.append(rec.getMessage())
        root = logging.getLogger()
        old = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(root.setLevel, old)

    def signed_in(self, now=T0):
        self.acc.agree(now)
        return self.acc.login(CODE, now)

    def everything_saved(self):
        """All text in the database: kv values, events, every table."""
        out = []
        for (name,) in self.store.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in self.store.db.execute(f"SELECT * FROM {name}").fetchall():
                out.append(json.dumps([str(x) for x in row], ensure_ascii=False))
        return "\n".join(out)

    def assertNoSecrets(self, *texts):
        blob = "\n".join([*map(str, texts), *self.lines, self.everything_saved()])
        for s in SECRETS:
            self.assertNotIn(s, blob)
        self.assertNotIn(fake_protect(ACCESS), blob)          # the access token is not saved at all


class ConsentTest(Base):
    def test_the_risks_say_the_three_things(self):
        self.assertEqual(len(RISKS), 3)
        self.assertIn("不是 Epic 官方允許的用法", RISKS[0])
        self.assertIn("權限等同整個 Epic 啟動器", RISKS[1])
        self.assertIn("Epic 改版時會失效", RISKS[2])

    def test_off_until_agreed_and_the_agreement_is_its_own(self):
        self.assertFalse(self.acc.consented())
        self.assertEqual(self.acc.status()["logged_in"], False)
        with self.assertRaises(EpicError):
            self.acc.login(CODE, T0)
        self.assertEqual(self.epic.calls, [])
        self.acc.agree(T0)
        self.assertTrue(self.acc.consented())
        self.assertEqual(self.store.get(epic_account.CONSENT_KEY), {"version": 1, "ts": T0})
        self.assertFalse([k for k in self.store.keys_like("steam%")])          # nothing Steam's touched
        self.store.put(epic_account.CONSENT_KEY, {"version": 0, "ts": T0})     # an older text of the risks
        self.assertFalse(self.acc.consented())


class CodeTest(unittest.TestCase):
    def test_finds_the_code_in_what_the_page_shows_or_the_user_pasted(self):
        page = json.dumps({"warning": "Do not share this code with any 3rd party service.",
                           "redirectUrl": f"https://localhost/launcher/authorized?code={CODE}",
                           "authorizationCode": CODE, "exchangeCode": None, "sid": None})
        for text in (CODE, f"  {CODE}\n", page, "copied: " + page + " (end)",
                     json.dumps({"redirectUrl": f"https://localhost/x?code={CODE}"})):
            self.assertEqual(extract_code(text), CODE, text)
        for bad in ("", "short", "x" * 5000, '{"authorizationCode": null}', "not json at all", None, 5,
                    json.dumps({"authorizationCode": "has spaces in it and more"})):
            self.assertIsNone(extract_code(bad), bad)

    def test_only_epics_own_code_page_counts(self):
        self.assertTrue(is_code_page("https://www.epicgames.com/id/api/redirect?clientId=x&responseType=code"))
        for url in ("https://www.epicgames.com/id/login", "http://www.epicgames.com/id/api/redirect",
                    "https://evil.example/id/api/redirect", "https://www.epicgames.com.evil.example/id/api/redirect",
                    "https://www.epicgames.com/id/api/redirect/../login", "", None):
            self.assertFalse(is_code_page(url), url)

    def test_the_sign_in_page_is_epics_and_asks_for_a_code(self):
        self.assertTrue(LOGIN_URL.startswith("https://www.epicgames.com/id/login?redirectUrl="))
        self.assertIn("responseType%3Dcode", LOGIN_URL)


class LoginTest(Base):
    def test_signs_in_reads_the_library_and_keeps_only_the_encrypted_refresh_token(self):
        r = self.signed_in()
        self.assertEqual(r, {"display_name": "Neko", "library_count": 2})
        st = self.acc.status()
        self.assertTrue(st["logged_in"])
        self.assertEqual(st["display_name"], "Neko")
        self.assertEqual(st["library_count"], 2)                               # "ue" assets left out
        self.assertEqual(self.store.get(epic_account.ACCOUNT_KEY)["refresh"], fake_protect(REFRESH))
        # the code went to the token address, with the launcher client, and nowhere else
        method, url, form, headers = self.epic.calls[0]
        self.assertEqual((method, url), ("POST", TOKEN_URL))
        self.assertEqual(form, {"grant_type": "authorization_code", "code": CODE, "token_type": "eg1"})
        self.assertTrue(headers["Authorization"].startswith("Basic "))
        self.assertEqual(self.epic.asked(), [TOKEN_URL, LIBRARY_URL, LIBRARY_URL])
        self.assertEqual(self.epic.calls[1][3], {"Authorization": f"bearer {ACCESS}"})
        self.assertNoSecrets(r, st)

    def test_the_library_fills_the_owned_list(self):
        self.signed_in()
        book = EpicOwned(self.store)
        self.assertEqual(book.lookup(epic_offer()).state, "owned")
        self.assertEqual(book.lookup(epic_offer("ns2", items=[["ns2", "item2"]])).source, "library")
        self.assertEqual(book.lookup(epic_offer("ns3", items=[["ns3", "x"]])).state, "")

    def test_a_refused_code_saves_nothing_and_says_why_without_the_code(self):
        self.acc.agree(T0)
        self.epic.token = [ok({"errorCode": "errors.com.epicgames.account.oauth.authorization_code_not_found",
                               "errorMessage": f"Sorry the authorization code {CODE} was not found"}, 400)]
        with self.assertRaises(EpicError) as cm:
            self.acc.login(CODE, T0)
        self.assertIn("授權碼只能用一次", str(cm.exception))
        self.assertFalse(self.acc.logged_in)
        self.assertNoSecrets(cm.exception)

    def test_corrective_action_is_explained(self):
        self.acc.agree(T0)
        self.epic.token = [ok({"errorCode": "errors.com.epicgames.oauth.corrective_action_required"}, 400)]
        with self.assertRaises(EpicError) as cm:
            self.acc.login(CODE, T0)
        self.assertIn("先到 Epic 網站完成一個步驟", str(cm.exception))

    def test_a_library_answer_it_cant_read_saves_nothing(self):
        self.acc.agree(T0)
        for page in (ok({"what": "changed"}), ok([1, 2]), Response(200, {}, b"<html>"), ok({}, 404),
                     ok({"records": [{"namespace": "bad ns!", "catalogItemId": "x"}]}),
                     ok({"records": [], "responseMetadata": {"nextCursor": ""}}, 403)):
            self.epic.pages[""] = page
            self.epic.token = [ok(tokens())]
            with self.assertRaises(EpicError) as cm:
                self.acc.login(CODE, T0)
            self.assertIn("沒有保存這次登入", str(cm.exception))
            self.assertFalse(self.acc.logged_in)
            self.assertIsNone(EpicOwned(self.store).library_info())
        self.assertNoSecrets(cm.exception)

    def test_a_cursor_that_never_ends_is_a_broken_answer(self):
        self.acc.agree(T0)
        self.epic.pages["c2"] = ok({"records": [], "responseMetadata": {"nextCursor": "c2"}})
        with self.assertRaises(EpicError):
            self.acc.login(CODE, T0)
        self.assertLess(len(self.epic.calls), 10)

    def test_junk_instead_of_a_code_asks_nothing(self):
        self.acc.agree(T0)
        with self.assertRaises(EpicError):
            self.acc.login("not a code", T0)
        self.assertEqual(self.epic.calls, [])

    def test_only_the_allowed_addresses_can_be_asked(self):
        with self.assertRaises(epic_account._Refused):
            self.acc._ask("GET", "https://launcher-public-service-prod06.ol.epicgames.com/launcher/api/x", None, {})
        self.assertEqual(self.epic.calls, [])

    def test_no_download_cloud_save_or_game_token_code_exists(self):
        src = (ROOT / "nekoradar" / "epic_account.py").read_text(encoding="utf-8")
        urls = set(re.findall(r'https://[^\s"\'?{]+', src.split('"""', 2)[2]))   # past the module docstring
        self.assertEqual(urls, {"https://account-public-service-prod03.ol.epicgames.com/account/api/oauth/token",
                                "https://library-service.live.use1a.on.epicgames.com/library/api/public/items",
                                "https://www.epicgames.com/id/api/redirect", "https://www.epicgames.com/id/login"})
        for gone in ("launcher-public-service", "datastorage", "cloudstorage", "exchange_code", "/exchange",
                     "entitlement", "manifest", "/assets/", "gameToken", "ownership"):
            self.assertNotIn(gone, src.split('"""', 2)[2], gone)


class SyncTest(Base):
    def test_nothing_to_do_when_not_signed_in(self):
        self.assertIsNone(self.acc.due_at())
        self.assertFalse(self.acc.sync(T0))
        self.assertEqual(self.epic.calls, [])

    def test_the_library_is_read_at_most_once_a_day(self):
        self.signed_in(T0)
        n = len(self.epic.calls)
        for later in (60, 3600, DAY - 1):
            self.assertFalse(self.acc.sync(T0 + later))
        self.assertEqual(len(self.epic.calls), n)
        self.assertTrue(self.acc.sync(T0 + DAY))
        self.assertEqual(self.epic.asked()[n:], [TOKEN_URL, LIBRARY_URL, LIBRARY_URL])
        self.assertEqual(self.epic.calls[n][2]["grant_type"], "refresh_token")
        self.assertEqual(self.epic.calls[n][2]["refresh_token"], REFRESH)
        # Epic gave a new refresh token: that one is kept now
        self.assertEqual(self.store.get(epic_account.ACCOUNT_KEY)["refresh"], fake_protect(REFRESH2))
        self.assertEqual(EpicOwned(self.store).library_info()["ts"], T0 + DAY)
        self.assertNoSecrets()

    def test_a_short_lived_refresh_token_is_renewed_in_time_without_reading_the_library_again(self):
        self.epic.token = [ok(tokens(refresh_expires_at="2027-01-15T18:00:00.000Z"))]
        self.acc.agree(T0)
        now = 1_800_000_000
        with mock.patch.object(epic_account, "_when", return_value=now + 8 * 3600):
            self.acc.login(CODE, now)
        due = self.acc.due_at()
        self.assertEqual(due, now + 4 * 3600)                                  # half of its 8 hours
        n = len(self.epic.calls)
        self.assertTrue(self.acc.sync(due))
        self.assertEqual(self.epic.asked()[n:], [TOKEN_URL])                   # renewed only

    def test_epic_out_of_reach_keeps_the_sign_in_and_backs_off(self):
        self.signed_in(T0)
        self.epic.token = [ok({}, 503)]
        n = len(self.epic.calls)
        with self.assertRaises(EpicUnreachable):
            self.acc.sync(T0 + DAY)
        self.assertTrue(self.acc.logged_in)
        self.assertEqual(self.acc.due_at(), T0 + DAY + 3600)                   # an hour, not right away
        self.assertFalse(self.acc.sync(T0 + DAY + 60))
        for i in (1, 2):
            with self.assertRaises(EpicUnreachable):
                self.acc.sync(self.acc.due_at())
        self.assertEqual(self.acc.due_at() - self.store.get(epic_account.SYNC_KEY)["last_try"], DAY)   # then a day
        self.assertEqual(len(self.epic.calls) - n, 3)
        self.assertTrue(self.acc.status()["waiting"])
        self.assertIsNone(self.acc.lost())

    def test_a_transport_error_never_carries_its_text(self):
        self.signed_in(T0)
        self.epic.token = [ConnectionResetError(f"reset while sending refresh_token={REFRESH}")]
        with self.assertRaises(EpicUnreachable) as cm:
            self.acc.sync(T0 + DAY)
        self.assertNoSecrets(cm.exception, repr(cm.exception), cm.exception.__cause__, cm.exception.__context__)

    def test_any_other_failure_loses_the_sign_in_once_and_falls_back_to_manual_marks(self):
        for answer in (ok({"errorCode": "errors.com.epicgames.account.auth_token.invalid_refresh_token"}, 400),
                       ok({}, 404), Response(200, {}, b"<html>moved</html>"), ok({"access_token": ACCESS})):
            with self.subTest(answer=answer.body[:40]):
                self.store.put(epic_account.LOST_KEY, None)
                self.epic.token = [ok(tokens()), answer]
                self.signed_in(T0)
                book = EpicOwned(self.store)
                book.mark(epic_offer("mine", "o"))
                self.assertEqual(book.lookup(epic_offer()).state, "owned")
                with self.assertRaises(EpicLoginLost) as cm:
                    self.acc.sync(T0 + DAY)
                self.assertIn("Epic 登入已失效", str(cm.exception))
                self.assertFalse(self.acc.logged_in)
                self.assertIsNone(book.library_info())                          # what was read is gone...
                self.assertEqual(book.lookup(epic_offer()).state, "")
                self.assertEqual(book.lookup(epic_offer("mine", "o")).state, "owned")   # ...the marks stay
                self.assertIsNotNone(self.acc.lost())
                n = len(self.epic.calls)
                self.assertIsNone(self.acc.due_at())                            # no retrying
                self.assertFalse(self.acc.sync(T0 + 9 * DAY))
                self.assertEqual(len(self.epic.calls), n)
                self.assertNoSecrets(cm.exception, self.acc.status())
                book.clear_manual()

    def test_a_library_that_stopped_making_sense_loses_the_sign_in(self):
        self.signed_in(T0)
        self.epic.pages[""] = ok({"records": "changed"})
        with self.assertRaises(EpicLoginLost):
            self.acc.sync(T0 + DAY)
        self.assertFalse(self.acc.logged_in)

    def test_a_token_this_windows_user_cant_decrypt_is_a_lost_sign_in(self):
        self.signed_in(T0)
        self.store.put(epic_account.ACCOUNT_KEY, {**self.store.get(epic_account.ACCOUNT_KEY), "refresh": "other-user"})
        with self.assertRaises(EpicLoginLost) as cm:
            self.acc.sync(T0 + DAY)
        self.assertIn("換了電腦或 Windows 帳號", str(cm.exception))

    def test_sign_out_deletes_the_sign_in_the_library_and_the_agreement_but_not_the_marks(self):
        self.signed_in(T0)
        EpicOwned(self.store).mark(epic_offer("mine", "o"))
        self.acc.logout()
        self.assertFalse(self.acc.logged_in)
        self.assertFalse(self.acc.consented())
        self.assertIsNone(EpicOwned(self.store).library_info())
        self.assertEqual(len(EpicOwned(self.store).manual()), 1)
        self.assertNotIn("enc:", self.everything_saved())
        self.assertIsNone(self.acc.due_at())


class LocalServerTest(unittest.TestCase):
    """The transport against a server on this PC (not Epic): a redirect is never followed."""

    def test_a_redirect_is_not_followed(self):
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()
            do_GET = do_POST

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = epic_account.urllib_transport("POST", f"http://127.0.0.1:{srv.server_port}/token",
                                              {"refresh_token": "x"}, {})
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(r.status, 302)
        self.assertEqual(seen, ["/token"])

    def test_no_connection_is_out_of_reach_without_details(self):
        with self.assertRaises(EpicUnreachable) as cm:
            epic_account.urllib_transport("GET", "http://127.0.0.1:1/nothing", None, {})
        self.assertNotIn("127.0.0.1", str(cm.exception))


CONFIG = """
[settings]
default_notify = ["log"]
sources_off = ["Epic 免費遊戲", "Steam 限時免費", "Steam 特價", "Steam 願望清單", "Steam 指定遊戲"]

[sources.epic]
type = "epic_promotions"

[notifiers.log]
type = "file"
path = "out.jsonl"
format = "jsonl"

[[rules]]
name = "free"
conditions = [{ field = "free_to_keep", op = "==", value = true }]
"""


class EngineTest(Base):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.app = App(load(self.dir / "config.toml"), http=FakeHttp(), store=self.store)
        self.app.epic_account = self.acc

    def sent(self):
        p = self.dir / "out.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def test_owned_per_the_library_is_not_announced(self):
        self.app.scan(dry_run=True)
        deal = next(d for d in self.store.active_deals() if not d.extra.get("mystery") and d.extra.get("epic_items"))
        ns, item = deal.extra["epic_items"][0]
        self.epic.pages = {"": ok({"records": [{"namespace": ns, "catalogItemId": item}]})}
        self.signed_in(T0)
        v = self.app.values(deal)
        self.assertEqual((v["owned"], v["owned_source"]), (True, "library"))
        self.assertTrue(App.silenced(v))
        others = [d for d in self.store.active_deals() if d.store == "epic" and d.key != deal.key
                  and not d.extra.get("mystery")]
        self.assertTrue(others)
        self.assertIs(self.app.values(others[0])["owned"], False)               # a library is known now

    def test_a_scan_syncs_when_due_and_tells_once_when_the_sign_in_is_lost(self):
        self.signed_in(T0)
        self.epic.token = [ok({"errorCode": "errors.com.epicgames.account.auth_token.invalid_refresh_token"}, 400)]
        with mock.patch("time.time", return_value=T0 + DAY + 5):
            rep = self.app.scan()
        self.assertIn("Epic 登入已失效", rep.epic_lost and f"Epic 登入已失效：{rep.epic_lost}")
        self.assertIn("epic", rep.errors)
        notices = [x for x in self.sent() if x.get("rule") == "Epic 登入失效"]
        self.assertEqual(len(notices), 1)
        self.assertIn("Epic 登入已失效", [e["message"] for e in self.store.events()][0])
        with mock.patch("time.time", return_value=T0 + 2 * DAY):
            rep2 = self.app.scan()
        self.assertEqual(rep2.epic_lost, "")
        self.assertEqual(len([x for x in self.sent() if x.get("rule") == "Epic 登入失效"]), 1)   # told once
        self.assertNoSecrets(json.dumps(self.sent(), ensure_ascii=False), rep.errors)

    def test_epic_out_of_reach_never_stops_a_scan(self):
        self.signed_in(T0)
        self.epic.token = [ok({}, 503)]
        with mock.patch("time.time", return_value=T0 + DAY + 5):
            rep = self.app.scan()
        self.assertEqual(rep.epic_lost, "")
        self.assertNotIn("epic", rep.errors)
        self.assertTrue(self.acc.logged_in)


class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def fire(self):
        for fn in self.handlers:
            fn()


class FakeWindow:
    def __init__(self, url):
        self.url, self.page, self.destroyed, self.read = url, "", False, 0
        self.events = mock.Mock(loaded=FakeEvent(), closed=FakeEvent())

    def get_current_url(self):
        return self.url

    def evaluate_js(self, script):
        self.read += 1
        return self.page

    def destroy(self):
        self.destroyed = True
        self.events.closed.fire()


class SignInTest(Base):
    def make(self, **kw):
        from nekoradar.gui.epic_login import SignIn
        self.windows, self.opened, self.done = [], [], []

        def new_window(url):
            w = FakeWindow(url)
            self.windows.append(w)
            return w
        return SignIn(lambda: self.acc, new_window=kw.get("new_window", new_window),
                      open_browser=self.opened.append, on_done=self.done.append)

    def test_the_window_reads_only_epics_code_page_then_closes(self):
        self.acc.agree(T0)
        s = self.make()
        self.assertEqual(s.open_window()["state"], "window")
        w = self.windows[0]
        self.assertEqual(w.url, LOGIN_URL)
        w.url = "https://www.epicgames.com/id/login/mfa"                       # still signing in: nothing read
        w.events.loaded.fire()
        self.assertEqual(w.read, 0)
        w.url = "https://www.epicgames.com/id/api/redirect?clientId=x&responseType=code"
        w.page = json.dumps({"authorizationCode": CODE})
        w.events.loaded.fire()
        self.assertEqual(w.read, 1)
        self.assertTrue(w.destroyed)
        st = s.status()
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["result"]["library_count"], 2)
        self.assertEqual(len(self.done), 1)
        self.assertNoSecrets(st)

    def test_no_code_on_the_page_points_to_the_browser(self):
        self.acc.agree(T0)
        s = self.make()
        s.open_window()
        w = self.windows[0]
        w.url, w.page = "https://www.epicgames.com/id/api/redirect", "Access denied"
        w.events.loaded.fire()
        st = s.status()
        self.assertEqual((st["state"], st["fallback"]), ("failed", True))
        self.assertIn("改用瀏覽器", st["error"])
        self.assertEqual(self.epic.calls, [])

    def test_a_window_that_cant_open_points_to_the_browser(self):
        self.acc.agree(T0)
        s = self.make(new_window=mock.Mock(side_effect=RuntimeError("no webview")))
        st = s.open_window()
        self.assertEqual((st["state"], st["fallback"]), ("failed", True))

    def test_closing_the_window_before_the_code_is_just_closed(self):
        self.acc.agree(T0)
        s = self.make()
        s.open_window()
        self.windows[0].destroy()
        self.assertEqual(s.status()["state"], "closed")
        self.assertFalse(self.acc.logged_in)

    def test_the_browser_way_opens_epics_page_and_takes_the_pasted_text(self):
        self.acc.agree(T0)
        s = self.make()
        self.assertEqual(s.open_browser()["state"], "browser")
        self.assertEqual(self.opened, [LOGIN_URL])
        with self.assertRaises(EpicError):
            s.submit("I could not find it")
        st = s.submit(json.dumps({"redirectUrl": "https://localhost/launcher/authorized?code=" + CODE,
                                  "authorizationCode": CODE}))
        self.assertEqual(st["state"], "done")
        self.assertTrue(self.acc.logged_in)
        self.assertNoSecrets(st)

    def test_a_failed_sign_in_says_why_and_keeps_nothing(self):
        self.acc.agree(T0)
        self.epic.token = [ok({"errorCode": "errors.com.epicgames.account.oauth.authorization_code_not_found"}, 400)]
        st = self.make().submit(CODE)
        self.assertEqual(st["state"], "failed")
        self.assertIn("登入沒有成功", st["error"])
        self.assertFalse(self.acc.logged_in)
        self.assertNoSecrets(st)

    def test_nothing_opens_before_the_risks_are_agreed(self):
        s = self.make()
        for go in (s.open_window, s.open_browser, lambda: s.submit(CODE)):
            with self.assertRaises(EpicError):
                go()
        self.assertEqual((self.windows, self.opened, self.epic.calls), ([], [], []))

    def test_the_window_is_plain_nothing_is_hidden_or_changed(self):
        src = (ROOT / "nekoradar" / "gui" / "epic_login.py").read_text(encoding="utf-8")
        code = src.split('"""', 2)[2]
        for never in ("webdriver", "navigator", "user_agent", "userAgent", "user-agent", "stealth", "captcha",
                      "js_api", "inject", "fingerprint"):
            self.assertNotIn(never.lower(), code.lower(), never)
        self.assertIn("NekoRadar/", epic_account.USER_AGENT)                     # says what it is


class ApiTest(Base):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        (d / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.app = App(load(d / "config.toml"), http=FakeHttp(), store=self.store)
        self.app.epic_account = self.acc
        ctl = mock.Mock(require_app=lambda: self.app, app=self.app, raw={}, store=self.store)
        self.api = Api(ctl)

    def test_status_carries_the_risks_and_off_by_default(self):
        st = self.api.epic_library_status()
        self.assertEqual(st["risks"], RISKS)
        self.assertEqual((st["consented"], st["logged_in"], st["sign_in"]["state"]), (False, False, "idle"))

    def test_agreeing_needs_the_box_ticked(self):
        for no in (False, None, "yes", 1):
            self.assertIn("error", self.api.epic_library_agree(no))
        self.assertFalse(self.acc.consented())
        self.assertEqual(self.api.epic_library_agree(True), {"ok": True})
        self.assertTrue(self.acc.consented())
        self.assertIn("已同意「登入 Epic 讀收藏庫」的風險說明", [e["message"] for e in self.store.events()])

    def test_sign_in_with_a_pasted_code_and_sign_out(self):
        self.api.epic_library_agree(True)
        st = self.api.epic_library_sign_in_code(json.dumps({"authorizationCode": CODE}))
        self.assertEqual(st["state"], "done")
        self.assertTrue(self.api.epic_library_status()["logged_in"])
        self.assertTrue(self.api.epic_library_sign_out())
        self.assertFalse(self.api.epic_library_status()["logged_in"])
        self.assertIn("error", self.api.epic_library_sign_in_code("junk"))
        self.assertNoSecrets(json.dumps(self.api.epic_library_status(), ensure_ascii=False))

    def test_the_window_offers_the_sign_in_and_its_way_back(self):
        js = (ROOT / "nekoradar" / "gui" / "web" / "app.js").read_text(encoding="utf-8")
        for needed in ('"epic_library_agree"', '"epic_library_sign_in"', '"epic_library_sign_in_code"',
                       '"epic_library_sign_out"', "Epic 登入已失效", "登出並刪除", "改用我的瀏覽器登入",
                       "我看完了，了解並接受這些風險"):
            self.assertIn(needed, js)


class LicenseTest(unittest.TestCase):
    def test_legendary_is_credited_and_not_a_dependency(self):
        src = (ROOT / "nekoradar" / "epic_account.py").read_text(encoding="utf-8")
        self.assertIn("https://github.com/derrod/legendary", src)
        self.assertIn("GPL-3.0", src)
        self.assertIn("Legendary", (ROOT / "tools" / "collect_licenses.py").read_text(encoding="utf-8"))
        for req in ("requirements.txt", "requirements-build.txt"):
            self.assertNotIn("legendary", (ROOT / req).read_text(encoding="utf-8").lower())


if __name__ == "__main__":
    unittest.main()
