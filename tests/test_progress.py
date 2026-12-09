"""Scan progress: what the "立即檢查" bar is told while a scan runs."""
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from helpers import FakeHttp

from nekoradar.config import load
from nekoradar.engine import App, _wait_text, store_name
from nekoradar.gui.app import overall_percent
from nekoradar import net
from nekoradar.net import Http, HttpError
from nekoradar.sources import PROGRESS
from nekoradar.store import Store
from test_engine import CONFIG


class ScanProgress(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.app = App(load(d / "config.toml"), http=FakeHttp(), store=Store(":memory:"))

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def scan(self):
        events = []
        self.app.scan(progress=lambda stage, info: events.append((stage, dict(info))))
        return events

    def test_sources_steps_and_finish(self):
        events = self.scan()
        sources = [i for s, i in events if s == "source"]
        self.assertEqual([(i["name"], i["index"], i["count"]) for i in sources], [("epic", 0, 2), ("steam", 1, 2)])
        steps = [i for s, i in events if s == "step" and i["name"] == "steam"]
        texts = [i["text"] for i in steps]
        self.assertTrue(any(t.startswith("搜尋特價 第 1/1 頁") for t in texts), texts)
        self.assertTrue(any(t.startswith("讀取遊戲資料 1/") for t in texts), texts)
        fracs = [i["fraction"] for i in steps]
        self.assertEqual(fracs, sorted(fracs))                      # never goes backwards
        self.assertTrue(all(0 <= f <= 1 for f in fracs))
        self.assertEqual([s for s, _ in events if s in ("finish", "done")], ["finish", "done"])
        self.assertIsNone(PROGRESS.get())                           # nothing left hooked after the scan
        self.assertIsNone(net.ON_WAIT.get())

    def test_estimate_from_last_time(self):
        first = [i for s, i in self.scan() if s == "source"]
        self.assertIsNone(first[0]["estimate"])                     # never ran: no guess
        again = [i for s, i in self.scan() if s == "source"]
        self.assertIsInstance(again[0]["estimate"], float)

    def test_retry_wait_reaches_progress(self):
        events = []

        def fetch():
            net.ON_WAIT.get()("store.steampowered.com", 4.6, 2, 3, HttpError("u", None, "timed out"))
            return []
        self.app.sources["steam"].fetch = fetch
        self.app.scan(only=["steam"], progress=lambda stage, info: events.append((stage, info)))
        waits = [i["text"] for s, i in events if s == "wait"]
        self.assertEqual(waits, ["Steam 沒有回應，5 秒後重試（第 2/3 次）"])

    def test_other_threads_retries_are_not_scan_progress(self):
        """The UI thread shares the one Http: its retries during a scan must not show as scan progress."""
        events, other = [], []
        http = Http(min_interval=0, retries=1)
        self.app.http = self.app.ctx.http = http

        def ui_request():
            with self.assertRaises(HttpError):
                http.get_json("https://store.steampowered.com/ui")

        def fetch():
            t = threading.Thread(target=ui_request)
            t.start()
            t.join()
            self.app.sources["steam"].step("讀取遊戲資料 1/1", 1.0)
            seen = []
            t = threading.Thread(target=lambda: seen.append(PROGRESS.get()))
            t.start()
            t.join()
            other.extend(seen)
            return []
        self.app.sources["steam"].fetch = fetch
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timed out")), \
                mock.patch("time.sleep"):
            self.app.scan(only=["steam"], progress=lambda stage, info: events.append((stage, info)))
        self.assertEqual([s for s, _ in events if s == "wait"], [])
        self.assertEqual([i["text"] for s, i in events if s == "step"], ["讀取遊戲資料 1/1"])
        self.assertEqual(other, [None])                             # another thread has no progress hook

    def test_scan_threads_own_retries_still_show(self):
        events = []
        http = Http(min_interval=0, retries=1)
        self.app.http = self.app.ctx.http = http

        def fetch():
            with self.assertRaises(HttpError):
                http.get_json("https://store.steampowered.com/x")
            return []
        self.app.sources["steam"].fetch = fetch
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timed out")), \
                mock.patch("time.sleep"):
            self.app.scan(only=["steam"], progress=lambda stage, info: events.append((stage, info)))
        self.assertEqual(len([s for s, _ in events if s == "wait"]), 1)

    def test_wait_text(self):
        self.assertEqual(_wait_text("api.steampowered.com", 2.2, 1, 3, HttpError("u", 429, "x")),
                         "Steam 限制了連線次數，2 秒後重試（第 1/3 次）")
        self.assertIn("Epic 暫時有問題（HTTP 503）",
                      _wait_text("store-site-backend-static.ak.epicgames.com", 8, 3, 3, HttpError("u", 503, "x")))

    def test_store_names_come_from_the_sources(self):
        self.assertEqual(store_name("store.steampowered.com"), "Steam")
        self.assertEqual(store_name("steamcommunity.com"), "Steam")
        self.assertEqual(store_name("store-site-backend-static.ak.epicgames.com"), "Epic")
        self.assertEqual(store_name("raw.githubusercontent.com"), "GitHub")
        self.assertEqual(store_name("notsteampowered.com.example"), "notsteampowered.com.example")

    def test_overall_percent(self):
        self.assertIsNone(overall_percent({"text": "準備中…"}))
        self.assertEqual(overall_percent({"index": 1, "count": 4, "fraction": 0.5}), 37)
        self.assertEqual(overall_percent({"index": 3, "count": 4, "fraction": 1.0}), 100)


class HttpWaitHook(unittest.TestCase):
    def test_on_wait_is_called_before_each_retry(self):
        http = Http(min_interval=0, retries=2)
        seen = []
        token = net.ON_WAIT.set(lambda host, secs, attempt, tries, err: seen.append((host, attempt, tries, err.status)))
        self.addCleanup(net.ON_WAIT.reset, token)
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timed out")), \
                mock.patch("time.sleep"):
            with self.assertRaises(HttpError):
                http.get_json("https://store.steampowered.com/x")
        self.assertEqual(seen, [("store.steampowered.com", 1, 2, None), ("store.steampowered.com", 2, 2, None)])

    def test_a_broken_hook_does_not_break_requests(self):
        http = Http(min_interval=0, retries=1)
        token = net.ON_WAIT.set(lambda *a: 1 / 0)
        self.addCleanup(net.ON_WAIT.reset, token)
        ok = mock.MagicMock()
        ok.__enter__.return_value.read.return_value = b'{"a": 1}'
        with mock.patch("urllib.request.urlopen", side_effect=[urllib.error.URLError("x"), ok]), \
                mock.patch("time.sleep"):
            self.assertEqual(http.get_json("https://store.steampowered.com/x"), {"a": 1})


if __name__ == "__main__":
    unittest.main()
