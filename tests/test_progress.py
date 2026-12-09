"""Scan progress: what the "立即檢查" bar is told while a scan runs."""
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from helpers import FakeHttp

from nekoradar.config import load
from nekoradar.engine import App, _wait_text
from nekoradar.gui.app import overall_percent
from nekoradar.net import Http, HttpError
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
        self.assertIsNone(self.app.ctx.progress)                    # nothing left hooked after the scan
        self.assertIsNone(self.app.http.on_wait)

    def test_estimate_from_last_time(self):
        first = [i for s, i in self.scan() if s == "source"]
        self.assertIsNone(first[0]["estimate"])                     # never ran: no guess
        again = [i for s, i in self.scan() if s == "source"]
        self.assertIsInstance(again[0]["estimate"], float)

    def test_retry_wait_reaches_progress(self):
        events = []

        def fetch():
            self.app.http.on_wait("store.steampowered.com", 4.6, 2, 3, HttpError("u", None, "timed out"))
            return []
        self.app.sources["steam"].fetch = fetch
        self.app.scan(only=["steam"], progress=lambda stage, info: events.append((stage, info)))
        waits = [i["text"] for s, i in events if s == "wait"]
        self.assertEqual(waits, ["Steam 沒有回應，5 秒後重試（第 2/3 次）"])

    def test_wait_text(self):
        self.assertEqual(_wait_text("api.steampowered.com", 2.2, 1, 3, HttpError("u", 429, "x")),
                         "Steam 限制了連線次數，2 秒後重試（第 1/3 次）")
        self.assertIn("Epic 暫時有問題（HTTP 503）",
                      _wait_text("store-site-backend-static.ak.epicgames.com", 8, 3, 3, HttpError("u", 503, "x")))

    def test_overall_percent(self):
        self.assertIsNone(overall_percent({"text": "準備中…"}))
        self.assertEqual(overall_percent({"index": 1, "count": 4, "fraction": 0.5}), 37)
        self.assertEqual(overall_percent({"index": 3, "count": 4, "fraction": 1.0}), 100)


class HttpWaitHook(unittest.TestCase):
    def test_on_wait_is_called_before_each_retry(self):
        http = Http(min_interval=0, retries=2)
        seen = []
        http.on_wait = lambda host, secs, attempt, tries, err: seen.append((host, attempt, tries, err.status))
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timed out")), \
                mock.patch("time.sleep"):
            with self.assertRaises(HttpError):
                http.get_json("https://store.steampowered.com/x")
        self.assertEqual(seen, [("store.steampowered.com", 1, 2, None), ("store.steampowered.com", 2, 2, None)])

    def test_a_broken_hook_does_not_break_requests(self):
        http = Http(min_interval=0, retries=1)
        http.on_wait = lambda *a: 1 / 0
        ok = mock.MagicMock()
        ok.__enter__.return_value.read.return_value = b'{"a": 1}'
        with mock.patch("urllib.request.urlopen", side_effect=[urllib.error.URLError("x"), ok]), \
                mock.patch("time.sleep"):
            self.assertEqual(http.get_json("https://store.steampowered.com/x"), {"a": 1})


if __name__ == "__main__":
    unittest.main()
