"""A notification POST is retried only when it surely never reached the server, so Discord or a
webhook never gets the same notification twice (optimization report item 1)."""
import errno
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
                       urllib.error.URLError(OSError(errno.ENETDOWN, "Network is down")),  # while connecting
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

    def test_a_2xx_whose_body_ends_in_a_tls_error_counts_as_sent(self):
        """ssl.SSLEOFError while reading the body is an OSError, not a ConnectionError: same rule."""
        for error in (ssl.SSLEOFError(8, "EOF occurred in violation of protocol"),
                      OSError(errno.ENETDOWN, "Network is down")):
            with self.subTest(error=error):
                resp = mock.MagicMock()
                resp.__enter__.return_value.status = 200
                resp.__enter__.return_value.read.side_effect = error
                with self.assertLogs("nekoradar.net", "WARNING"):
                    body, calls = self.post(resp, ok_response())
                self.assertEqual((body, calls), (b"", 1))

    def test_a_tls_or_network_error_while_waiting_for_the_answer_is_not_retried(self):
        """getresponse() raises these bare (not in a URLError): the POST already went out, so it is
        an HttpError flagged maybe_sent, not an ssl.SSLError passing through."""
        for effect in (ssl.SSLEOFError(8, "EOF occurred in violation of protocol"),
                       ssl.SSLError(1, "decryption failed or bad record mac"),
                       OSError(errno.ENETDOWN, "Network is down")):
            with self.subTest(effect=effect):
                err, calls = self.post(effect, ok_response())
                self.assertEqual(calls, 1)
                self.assertIsInstance(err, HttpError)
                self.assertTrue(err.maybe_sent)
                self.assertEqual((err.status, err.kind), (None, "connect"))

    def test_an_error_reading_a_non_2xx_answer_is_wrapped_too(self):
        """A 3xx whose body cannot be read is no proof of arrival, but still an HttpError."""
        resp = mock.MagicMock()
        resp.__enter__.return_value.status = 304
        resp.__enter__.return_value.read.side_effect = ssl.SSLEOFError(8, "EOF")
        err, calls = self.post(resp, ok_response())
        self.assertIsInstance(err, HttpError)
        self.assertEqual((calls, err.maybe_sent), (1, True))

    def test_a_get_retries_a_tls_or_network_error_and_gives_up_as_http_error(self):
        client = Http(min_interval=0, retries=2)
        with mock.patch("urllib.request.urlopen",
                        side_effect=[ssl.SSLEOFError(8, "EOF"), OSError(errno.ENETDOWN, "Network is down"),
                                     ok_response(b"{}")]) as urlopen, mock.patch("time.sleep"):
            self.assertEqual(client.get_json("https://store.steampowered.com/x"), {})
        self.assertEqual(urlopen.call_count, 3)
        with mock.patch("urllib.request.urlopen", side_effect=ssl.SSLEOFError(8, "EOF")) as urlopen, \
                mock.patch("time.sleep"):
            with self.assertRaises(HttpError) as cm:
                client.get_json("https://store.steampowered.com/x")
        self.assertEqual(urlopen.call_count, 3)
        self.assertFalse(cm.exception.maybe_sent)

    def test_a_get_retries_a_broken_answer(self):
        client = Http(min_interval=0, retries=2)
        with mock.patch("urllib.request.urlopen",
                        side_effect=[http.client.IncompleteRead(b""), ok_response(b"{}")]) as urlopen, \
                mock.patch("time.sleep"):
            self.assertEqual(client.get_json("https://store.steampowered.com/x"), {})
        self.assertEqual(urlopen.call_count, 2)

    def test_a_real_connect_timeout_is_retried(self):
        """A real socket to an address that never answers (10.255.255.1, not routed): the connection
        times out (or is unreachable) before anything is sent, so the POST is tried again.
        This test really sends a packet (a TCP SYN, twice) to 10.255.255.1, port 9; nothing else
        leaves the computer, and no test data is in it."""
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


DISCORD = "https://discord.com/api/webhooks/1/x"
ONE = "可能已經送到，為了不重複通知，這次不會再送。"
SOME = "這部分可能已經送到，為了不重複通知不會再送；其餘的下次檢查會補送。"


class NoticeWordsTest(unittest.TestCase):
    def test_one_batch_of_several_says_the_rest_comes_later(self):
        from nekoradar.engine import unanswered_notice
        e = HttpError(DISCORD, None, "t", kind="timeout", after=25, maybe_sent=True)
        one = unanswered_notice("dc", e)
        self.assertEqual(one, "用「dc」通知時沒能確認有沒有送到：超過 25 秒沒有回應，" + ONE
                         + "可以到 Discord 確認有沒有收到。")
        some = unanswered_notice("dc", e, rest_later=True)
        self.assertEqual(some, "用「dc」通知時沒能確認有沒有送到：超過 25 秒沒有回應，" + SOME
                         + "可以到 Discord 確認有沒有收到。")
        self.assertNotIn("通知失敗", one + some)

    def test_the_reason_follows_what_happened(self):
        """Timeout, 5xx, and a connection cut off after sending: each its own words, never 連不上."""
        from nekoradar.engine import friendly_error, unanswered_notice
        dropped = [HttpError(DISCORD, None, "[WinError 10054] reset", maybe_sent=True),
                   HttpError(DISCORD, None, "IncompleteRead(3 bytes read)", maybe_sent=True),
                   HttpError(DISCORD, None, "Remote end closed connection without response", maybe_sent=True),
                   HttpError(DISCORD, None, "EOF occurred in violation of protocol", maybe_sent=True)]
        cases = [(HttpError(DISCORD, 502, "Bad Gateway", maybe_sent=True), "Discord 伺服器暫時出錯"),
                 (HttpError(DISCORD, 503, "Unavailable", maybe_sent=True), "Discord 伺服器暫時出錯"),
                 (HttpError(DISCORD, None, "t", kind="timeout", after=25, maybe_sent=True), "超過 25 秒沒有回應"),
                 # an answer came, but not the JSON asked for (a POST that parses its answer)
                 (HttpError(DISCORD, None, "回應的內容看不懂（0 bytes）", kind="bad_body", maybe_sent=True),
                  "Discord 回傳的內容不完整或看不懂"),
                 *[(e, "連線在送出後中斷了") for e in dropped]]
        for e, reason in cases:
            with self.subTest(e=str(e)):
                for rest_later, end in ((False, ONE), (True, SOME)):
                    self.assertEqual(unanswered_notice("dc", e, rest_later),
                                     f"用「dc」通知時沒能確認有沒有送到：{reason}，{end}可以到 Discord 確認有沒有收到。")
                toast = friendly_error(e, notify=True)
                self.assertEqual(toast, f"{reason}，可能已經送到，為了不重複通知，這次不會再送")
                self.assertNotIn("連不上", toast)

    def test_a_plain_webhook_is_called_the_receiver(self):
        from nekoradar.engine import unanswered_notice
        url = "https://hooks.example.com/secret-path"
        for e, reason in ((HttpError(url, 500, "x", maybe_sent=True), "接收端伺服器暫時出錯"),
                          (HttpError(url, None, "t", kind="timeout", after=25, maybe_sent=True), "超過 25 秒沒有回應"),
                          (HttpError(url, None, "reset", maybe_sent=True), "連線在送出後中斷了")):
            with self.subTest(reason=reason):
                text = unanswered_notice("hook", e)
                self.assertEqual(text, f"用「hook」通知時沒能確認有沒有送到：{reason}，{ONE}"
                                       "可以到「hook」的接收端確認有沒有收到。")
                self.assertNotIn("secret-path", text)
                self.assertNotIn("通知管道", text)
                self.assertNotIn("hooks.example.com", text)

    def test_a_plain_webhook_is_never_called_by_its_host_name(self):
        """Every notify error of a webhook of the user's own says 接收端: in the toast and in 紀錄
        (friendly_error), whatever went wrong. A service known by name keeps its name."""
        from nekoradar.engine import friendly_error
        url = "https://hooks.example.com/secret-path"
        cases = [(HttpError(url, 500, "x", maybe_sent=True), "接收端伺服器暫時出錯，可能已經送到，為了不重複通知，這次不會再送"),
                 (HttpError(url, 503, "x"), "接收端伺服器忙線中，下次檢查時會再送一次"),
                 (HttpError(url, 429, "x"), "接收端限制了短時間內的傳送次數，下次檢查時會再送一次"),
                 (HttpError(url, None, "refused"), "連不上接收端（可能是網路問題），下次檢查時會再送一次"),
                 (HttpError(url, None, "t", kind="connect_timeout"),
                  "接收端一直沒有接受連線（可能是網路或防火牆問題），下次檢查時會再送一次"),
                 (HttpError(url, 404, "x"), "接收端拒絕了這則通知，請檢查這個通知管道的設定（例如 Webhook 網址是否正確）")]
        for e, words in cases:
            with self.subTest(words=words):
                self.assertEqual(friendly_error(e, notify=True), words)
        self.assertEqual(friendly_error(HttpError(DISCORD, 404, "x"), notify=True),
                         "Discord 拒絕了這則通知，請檢查這個通知管道的設定（例如 Webhook 網址是否正確）")
        self.assertEqual(friendly_error(HttpError(DISCORD, 503, "x"), notify=True),
                         "Discord 伺服器忙線中，下次檢查時會再送一次")
        # a store's error is worded as before
        self.assertEqual(friendly_error(HttpError("https://store.steampowered.com/x", 503, "x")),
                         "Steam 伺服器忙線中，稍後會自動再試")

    def test_a_rate_limited_notification_is_about_sending_not_asking(self):
        """429 from a notifier limits how often one may send; from a store, how often one may ask."""
        from nekoradar.engine import friendly_error, http_reason
        self.assertEqual(friendly_error(HttpError(DISCORD, 429, "x"), notify=True),
                         "Discord 限制了短時間內的傳送次數，下次檢查時會再送一次")
        steam = HttpError("https://store.steampowered.com/x", 429, "x")
        self.assertEqual(friendly_error(steam), "Steam 限制了短時間內的查詢次數，稍後會自動再試")
        self.assertEqual(http_reason(steam), "Steam 限制了短時間內的查詢次數")   # the scan progress line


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
        self.assertEqual(events[0]["message"], "用「hook」通知時沒能確認有沒有送到：超過 25 秒沒有回應，"
                         + ONE + "可以到「hook」的接收端確認有沒有收到。")
        _, calls = self.scan(lambda *a, **k: ok_response())
        self.assertEqual(calls, 0)                       # and not again at the next check

    def test_could_not_connect_is_retried_and_sent_next_time(self):
        for effect in (refused(), urllib.error.URLError(TimeoutError("timed out")),
                       urllib.error.URLError(OSError(errno.ENETDOWN, "Network is down"))):
            with self.subTest(effect=effect):
                self.setUp()
                self.check_owed(effect)
                self.assertFalse(any("可能已經送到" in e["message"] for e in self.app.store.events()))

    def test_a_connection_cut_off_after_sending_is_not_called_unreachable(self):
        for effect in (ConnectionResetError(10054, "reset"), ssl.SSLEOFError(8, "EOF occurred"),
                       http.client.RemoteDisconnected("closed")):
            with self.subTest(effect=effect):
                self.setUp()
                rep, calls = self.scan(effect)
                self.assertEqual(calls, 1)
                message = [e for e in self.app.store.events() if e["kind"] == "notify"][0]["message"]
                self.assertIn("：連線在送出後中斷了，可能已經送到，", message)
                self.assertNotIn("連不上", message + rep.errors["notify:hook"])

    def check_owed(self, effect):
        _, calls = self.scan(effect)
        self.assertEqual(calls, 4)                       # 1 try + 3 retries: nothing arrived
        _, calls = self.scan(lambda *a, **k: ok_response())
        self.assertEqual(calls, 1)                       # still owed, so the next check sends it
        _, calls = self.scan(lambda *a, **k: ok_response())
        self.assertEqual(calls, 0)


class EnginePartialUnsureTest(unittest.TestCase):
    """Through a whole scan: a rule's deals go to Discord 10 a message, and the 2nd message times
    out (it may have arrived). That is a warn in 紀錄, not an error; what may have arrived is never
    sent again, and only the messages after it are still owed."""

    def app(self, count):
        from nekoradar.models import Deal
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "config.toml"
        path.write_text(CONFIG.replace('type = "webhook"\nurl = "https://hooks.example.com/x"',
                                       'type = "discord_webhook"\nurl = "https://discord.com/api/webhooks/1/x"'),
                        encoding="utf-8")
        app = App(load(path), http=FakeHttp(), store=Store(":memory:"))
        self.addCleanup(app.store.close)
        self.assertEqual(type(app.notifiers["hook"]).__name__, "DiscordWebhook")
        app.notifiers["hook"].http = Http(min_interval=0, retries=3)
        deals = [Deal(store="epic", id=f"g{i:02}", title=f"Game {i:02}", url=f"https://example.com/{i}",
                      price_final=0, price_original=100, discount_pct=100, free_to_keep=True, source="epic")
                 for i in range(count)]
        patcher = mock.patch.object(app.sources["epic"], "fetch", return_value=deals)
        patcher.start()
        self.addCleanup(patcher.stop)
        return app

    def scan(self, app, *effects):
        """The scan's report, and the number of embeds in each Discord message that went out."""
        sent = []

        def urlopen(req, timeout=None):
            sent.append(len(__import__("json").loads(req.data)["embeds"]))
            effect = effects[len(sent) - 1] if len(sent) <= len(effects) else None
            if effect is not None:
                raise effect
            return ok_response()
        with mock.patch("urllib.request.urlopen", side_effect=urlopen), mock.patch("time.sleep"):
            return app.scan(), sent

    def notify_events(self, app):
        return [(e["level"], e["message"]) for e in app.store.events() if e["kind"] == "notify"]

    def test_the_middle_message_timing_out_leaves_only_the_rest_owed(self):
        """25 deals in 3 messages (10, 10, 5): the 2nd times out, so the 3rd never goes out."""
        app = self.app(25)
        rep, sent = self.scan(app, None, TimeoutError("timed out"))
        self.assertEqual(sent, [10, 10])                 # stopped there, and no retry of the 2nd
        self.assertEqual(self.notify_events(app), [
            ("warn", "用「hook」通知時沒能確認有沒有送到：超過 25 秒沒有回應，" + SOME
                     + "可以到 Discord 確認有沒有收到。")])
        self.assertIn("可能已經送到", rep.errors["notify:hook"])
        self.assertEqual(len(app.store.notified_keys()), 20)
        _, sent = self.scan(app)
        self.assertEqual(sent, [5])                      # the next check sends the rest, once
        _, sent = self.scan(app)
        self.assertEqual(sent, [])

    def test_the_last_message_timing_out_leaves_nothing_owed(self):
        """15 deals in 2 messages (10, 5): the 2nd, the last one, times out. Nothing is left to
        send later, so the record does not promise that."""
        app = self.app(15)
        _, sent = self.scan(app, None, TimeoutError("timed out"))
        self.assertEqual(sent, [10, 5])
        self.assertEqual(self.notify_events(app), [
            ("warn", "用「hook」通知時沒能確認有沒有送到：超過 25 秒沒有回應，" + ONE
                     + "可以到 Discord 確認有沒有收到。")])
        self.assertEqual(len(app.store.notified_keys()), 15)
        _, sent = self.scan(app)
        self.assertEqual(sent, [])                       # none of the 15 goes out again

    def test_a_message_that_surely_failed_is_an_error_and_is_sent_again(self):
        """For contrast: the 2nd message is refused outright (HTTP 400). An error, and it is owed."""
        app = self.app(15)
        _, sent = self.scan(app, None, urllib.error.HTTPError("u", 400, "Bad Request", {}, None))
        self.assertEqual(sent, [10, 5])
        (level, message), = self.notify_events(app)
        self.assertEqual(level, "error")
        self.assertTrue(message.startswith("用「hook」通知時中斷："))
        _, sent = self.scan(app)
        self.assertEqual(sent, [5])


if __name__ == "__main__":
    unittest.main()
