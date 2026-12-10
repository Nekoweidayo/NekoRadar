"""A notification POST is retried only when it surely never reached the server, so Discord or a
webhook never gets the same notification twice (optimization report item 1)."""
import http.client
import socket
import ssl
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from helpers import FakeHttp

from nekoradar.config import load
from nekoradar.engine import App
from nekoradar.net import Http, HttpError
from nekoradar.notifiers import PartialSend
from nekoradar.store import Store


def ok_response(body=b"{}"):
    resp = mock.MagicMock()
    resp.__enter__.return_value.read.return_value = body
    return resp


def refused():
    return urllib.error.URLError(ConnectionRefusedError(10061, "refused"))


class PostRetryTest(unittest.TestCase):
    def post(self, *effects):
        http = Http(min_interval=0, retries=3)
        with mock.patch("urllib.request.urlopen", side_effect=list(effects)) as urlopen, \
                mock.patch("time.sleep"):
            try:
                return http.post_json("https://discord.com/api/webhooks/1/x", {"a": 1}), urlopen.call_count
            except HttpError as e:
                return e, urlopen.call_count

    def test_timeout_after_sending_is_not_retried(self):
        """The answer timed out: Discord may already have it. Sent once, flagged maybe_sent."""
        err, calls = self.post(TimeoutError("timed out"), ok_response())
        self.assertEqual(calls, 1)
        self.assertIsInstance(err, HttpError)
        self.assertTrue(err.maybe_sent)
        self.assertEqual(err.kind, "timeout")

    def test_dropped_connection_and_5xx_are_not_retried(self):
        for effect in (ConnectionResetError(10054, "reset"),
                       urllib.error.URLError(ConnectionResetError(10054, "reset")),
                       urllib.error.URLError(ConnectionAbortedError(10053, "aborted")),
                       http.client.IncompleteRead(b"par"), http.client.BadStatusLine("x"),
                       http.client.RemoteDisconnected("closed"),
                       urllib.error.HTTPError("u", 502, "Bad Gateway", {}, None)):
            with self.subTest(effect=effect):
                err, calls = self.post(effect, ok_response())
                self.assertEqual(calls, 1)
                self.assertTrue(err.maybe_sent)

    def test_never_sent_is_retried(self):
        """Could not connect at all (refused, no DNS, no route): nothing arrived, so try again."""
        unreachable = OSError(10065, "unreachable")
        unreachable.errno = __import__("errno").EHOSTUNREACH
        for effect in (refused(), urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")),
                       urllib.error.URLError(unreachable),
                       urllib.error.URLError(TimeoutError("timed out")),          # connect timed out
                       urllib.error.URLError(TimeoutError(10060, "connect failed")),
                       urllib.error.URLError(ssl.SSLError(1, "handshake failure")),
                       urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))):
            with self.subTest(effect=effect):
                body, calls = self.post(effect, effect, ok_response(b"done"))
                self.assertEqual(body, b"done")
                self.assertEqual(calls, 3)

    def test_never_sent_gives_up_after_the_retries(self):
        err, calls = self.post(*[refused()] * 4)
        self.assertEqual(calls, 4)
        self.assertFalse(err.maybe_sent)

    def test_429_is_retried(self):
        """Rate limited: the server turned it away without acting on it."""
        err = urllib.error.HTTPError("u", 429, "Too Many Requests", {"Retry-After": "1"}, None)
        body, calls = self.post(err, ok_response(b"done"))
        self.assertEqual((body, calls), (b"done", 2))

    def test_a_2xx_whose_body_times_out_counts_as_sent(self):
        """The server already answered 200: it has the POST. Reading the rest failing is no failure."""
        resp = mock.MagicMock()
        resp.__enter__.return_value.status = 204
        resp.__enter__.return_value.read.side_effect = TimeoutError("timed out")
        with self.assertLogs("nekoradar.net", "WARNING") as logs:
            body, calls = self.post(resp, ok_response())
        self.assertEqual((body, calls), (b"", 1))
        self.assertIn("answered HTTP 204", logs.output[0])

    def test_a_get_retries_a_broken_answer(self):
        client = Http(min_interval=0, retries=2)
        with mock.patch("urllib.request.urlopen",
                        side_effect=[http.client.IncompleteRead(b""), ok_response(b"{}")]) as urlopen, \
                mock.patch("time.sleep"):
            self.assertEqual(client.get_json("https://store.steampowered.com/x"), {})
        self.assertEqual(urlopen.call_count, 2)

    def test_a_real_connect_timeout_is_retried(self):
        """A real socket to an address that never answers (10.255.255.1, not routed): the connection
        times out (or is unreachable) before anything is sent, so the POST is tried again."""
        import urllib.request
        http = Http(min_interval=0, retries=1, timeout=0.3)
        with mock.patch("urllib.request.urlopen", wraps=urllib.request.urlopen) as urlopen, \
                mock.patch("time.sleep"):
            with self.assertRaises(HttpError) as cm:
                http.post_json("http://10.255.255.1:9/hook", {"a": 1})
        self.assertEqual(urlopen.call_count, 2)
        self.assertFalse(cm.exception.maybe_sent)
        self.assertIn(cm.exception.kind, ("connect_timeout", "connect"))

    def test_a_get_still_retries_a_timeout(self):
        http = Http(min_interval=0, retries=2)
        with mock.patch("urllib.request.urlopen",
                        side_effect=[TimeoutError("timed out"), ok_response(b"{}")]) as urlopen, \
                mock.patch("time.sleep"):
            self.assertEqual(http.get_json("https://store.steampowered.com/x"), {})
        self.assertEqual(urlopen.call_count, 2)


class PartialSendTest(unittest.TestCase):
    def discord(self, fail_on, error):
        from nekoradar.notifiers.discord import DiscordWebhook
        calls = []

        class H:
            def post_json(self, url, body):
                calls.append(body)
                if len(calls) == fail_on:
                    raise error
        return DiscordWebhook("d", {"type": "discord", "url": "https://discord.com/api/webhooks/1/x"}, H(), None)

    def test_a_chunk_that_may_have_arrived_counts_as_sent(self):
        err = HttpError("https://discord.com/api/webhooks/1/x", None, "timed out", kind="timeout", maybe_sent=True)
        with self.assertRaises(PartialSend) as cm:
            self.discord(2, err).send("r", [{"title": str(i), "store": "steam"} for i in range(25)])
        self.assertEqual(cm.exception.sent, 20)
        with self.assertRaises(PartialSend) as cm:      # even the first message
            self.discord(1, err).send("r", [{"title": str(i), "store": "steam"} for i in range(5)])
        self.assertEqual(cm.exception.sent, 5)

    def test_a_chunk_that_surely_failed_does_not(self):
        err = HttpError("https://discord.com/api/webhooks/1/x", None, "refused")
        with self.assertRaises(HttpError):
            self.discord(1, err).send("r", [{"title": "a", "store": "steam"}])

    def test_text_webhook_reports_how_many_arrived(self):
        from nekoradar.notifiers.basic import Webhook
        calls = []

        class H:
            def request(self, url, **kw):
                calls.append(kw["data"])
                if len(calls) == 3:
                    raise HttpError(url, 500, "x")
        n = Webhook("w", {"type": "webhook", "url": "https://ntfy.sh/t", "body_template": "{title}"}, H(), None)
        with self.assertRaises(PartialSend) as cm:
            n.send("r", [{"title": str(i)} for i in range(5)])
        self.assertEqual(cm.exception.sent, 2)
        with self.subTest("the third may have arrived"):
            calls.clear()

            class Unsure:
                def request(self, url, **kw):
                    calls.append(kw["data"])
                    if len(calls) == 3:
                        raise HttpError(url, None, "timed out", kind="timeout", maybe_sent=True)
            n.http = Unsure()
            with self.assertRaises(PartialSend) as cm:
                n.send("r", [{"title": str(i)} for i in range(5)])
            self.assertEqual(cm.exception.sent, 3)


class BatchedWithUnsureTest(unittest.TestCase):
    """notify = ["hook", "toast"]: the hook times out (may have arrived), the toast waits for the
    batch. The deals are marked notified before the batch decides, so they never go out again."""

    def test_an_unsure_hook_is_not_resent_after_the_batch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "config.toml"
        path.write_text(CONFIG.replace('default_notify = ["hook"]', 'default_notify = ["hook", "toast"]')
                        + '\n[notifiers.toast]\ntype = "windows_toast"\n', encoding="utf-8")
        app = App(load(path), http=FakeHttp(), store=Store(":memory:"))
        self.addCleanup(app.store.close)
        app.notifiers["hook"].http = Http(min_interval=0, retries=3)
        toast = app.notifiers["toast"]
        self.assertTrue(toast.batch)
        for batch_ok in (False, True):
            with self.subTest(batch_ok=batch_ok):
                app.store.db.execute("DELETE FROM notified")
                batches = []
                fail = OSError("toast down")

                def send_batch(groups):
                    batches.append(groups)
                    if not batch_ok:
                        raise fail
                with mock.patch.object(toast, "send_batch", side_effect=send_batch), \
                        mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")) as urlopen, \
                        mock.patch("time.sleep"):
                    app.scan()
                self.assertEqual(urlopen.call_count, 1)
                self.assertEqual(len(batches), 1)
                self.assertTrue(app.store.notified_keys())        # marked although the toast failed
                with mock.patch.object(toast, "send_batch") as again, \
                        mock.patch("urllib.request.urlopen") as urlopen:
                    app.scan()
                self.assertEqual(urlopen.call_count, 0)           # the hook is not sent again
                again.assert_not_called()


class NoticeWordsTest(unittest.TestCase):
    def test_one_batch_of_several_says_the_rest_comes_later(self):
        from nekoradar.engine import unanswered_notice
        e = HttpError("https://discord.com/api/webhooks/1/x", None, "t", kind="timeout", after=25, maybe_sent=True)
        one = unanswered_notice("dc", e)
        self.assertEqual(one, "用「dc」通知時沒等到回應：Discord 回應很慢（超過 25 秒沒有回應），可能已經送到，"
                              "為了不重複通知，這次的通知不會再送。可以到 Discord 確認有沒有收到")
        some = unanswered_notice("dc", e, rest_later=True)
        self.assertIn("這批可能已經送到，為了不重複通知不會再送；其餘的下次檢查會補送", some)
        self.assertNotIn("通知失敗", one + some)


CONFIG = """
[settings]
default_notify = ["hook"]
sources_off = ["Epic 免費遊戲", "Steam 限時免費", "Steam 特價", "Steam 願望清單", "Steam 指定遊戲"]
quiet_hours = ""

[sources.epic]
type = "epic_promotions"

[notifiers.hook]
type = "webhook"
url = "https://hooks.example.com/x"

[[rules]]
name = "free"
conditions = [{ field = "free_to_keep", op = "==", value = true }]
"""


class EngineNotifyOnceTest(unittest.TestCase):
    """Through a whole scan: the real Http client sends the webhook POSTs."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "config.toml"
        path.write_text(CONFIG, encoding="utf-8")
        self.app = App(load(path), http=FakeHttp(), store=Store(":memory:"))
        self.addCleanup(self.app.store.close)
        self.app.notifiers["hook"].http = Http(min_interval=0, retries=3)

    def scan(self, effect):
        with mock.patch("urllib.request.urlopen", side_effect=effect) as urlopen, mock.patch("time.sleep"):
            rep = self.app.scan()
        return rep, urlopen.call_count

    def test_timeout_is_sent_once_and_logged_not_resent(self):
        rep, calls = self.scan(TimeoutError("timed out"))
        self.assertEqual(calls, 1)                       # no retry inside this scan
        self.assertIn("可能已經送到", rep.errors["notify:hook"])
        events = [e for e in self.app.store.events() if e["kind"] == "notify"]
        self.assertEqual([e["level"] for e in events], ["warn"])
        self.assertTrue(events[0]["message"].startswith("用「hook」通知時沒等到回應："))
        self.assertIn("這次的通知不會再送", events[0]["message"])
        self.assertIn("確認有沒有收到", events[0]["message"])
        _, calls = self.scan(lambda *a, **k: ok_response())
        self.assertEqual(calls, 0)                       # and not again at the next check

    def test_could_not_connect_is_retried_and_sent_next_time(self):
        for effect in (refused(), urllib.error.URLError(TimeoutError("timed out"))):
            with self.subTest(effect=effect):
                self.setUp()
                self.check_owed(effect)

    def check_owed(self, effect):
        _, calls = self.scan(effect)
        self.assertEqual(calls, 4)                       # 1 try + 3 retries: nothing arrived
        _, calls = self.scan(lambda *a, **k: ok_response())
        self.assertEqual(calls, 1)                       # still owed, so the next check sends it
        _, calls = self.scan(lambda *a, **k: ok_response())
        self.assertEqual(calls, 0)


if __name__ == "__main__":
    unittest.main()
