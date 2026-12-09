"""Scan progress: what the "立即檢查" bar is told while a scan runs."""
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from helpers import FakeHttp

from nekoradar.config import load
from nekoradar.engine import App, ScanReport, _wait_reason, store_name
from nekoradar.gui.app import Controller
from nekoradar.progress import ScanProgress as Progress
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
        waits = [(i["name"], i["reason"], i["secs"], i["attempt"], i["tries"]) for s, i in events if s == "wait"]
        self.assertEqual(waits, [("steam", "Steam 沒有回應", 4.6, 2, 3)])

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

    def test_wait_reason(self):
        self.assertEqual(_wait_reason("api.steampowered.com", HttpError("u", 429, "x")), "Steam 限制了連線次數")
        self.assertEqual(_wait_reason("store-site-backend-static.ak.epicgames.com", HttpError("u", 503, "x")),
                         "Epic 暫時有問題（HTTP 503）")

    def test_store_names_come_from_the_sources(self):
        self.assertEqual(store_name("store.steampowered.com"), "Steam")
        self.assertEqual(store_name("steamcommunity.com"), "Steam")
        self.assertEqual(store_name("store-site-backend-static.ak.epicgames.com"), "Epic")
        self.assertEqual(store_name("raw.githubusercontent.com"), "raw.githubusercontent.com")  # not a source
        self.assertEqual(store_name("notsteampowered.com.example"), "notsteampowered.com.example")



class ProgressShape(unittest.TestCase):
    """progress.ScanProgress: the one definition of the progress data and its percentage."""

    def test_percent(self):
        self.assertIsNone(Progress(started=0).percent)          # before the first source
        self.assertEqual(Progress(started=0, index=1, count=4, fraction=0.5).percent, 37)
        self.assertEqual(Progress(started=0, index=3, count=4, fraction=1.0).percent, 100)
        self.assertEqual(Progress(started=0, count=2).as_dict()["percent"], 0)

    def test_percent_stays_within_0_and_100(self):
        self.assertEqual(Progress(started=0, index=5, count=4, fraction=1.0).percent, 100)   # past the last source
        self.assertEqual(Progress(started=0, index=3, count=4, fraction=3.0).percent, 100)   # a source overshooting
        self.assertEqual(Progress(started=0, index=-1, count=4, fraction=0.0).percent, 0)
        self.assertEqual(Progress(started=0, index=0, count=4, fraction=-2.0).percent, 0)

    def test_a_source_step_fraction_stays_within_0_and_1(self):
        from nekoradar.sources import Source
        seen = []
        src = Source.__new__(Source)
        token = PROGRESS.set(lambda text, frac: seen.append(frac))
        try:
            for f in (-0.5, 0.25, 1.7, None):
                src.step("x", f)
        finally:
            PROGRESS.reset(token)
        self.assertEqual(seen, [0.0, 0.25, 1.0, None])

    def test_wait_counts_down_and_the_next_step_clears_it(self):
        p = Progress(started=100)
        where = {"name": "steam", "index": 0, "count": 2, "estimate": None}
        p.apply("source", {**where, "text": "", "fraction": 0.0}, 101)
        p.apply("step", {**where, "text": "讀取遊戲資料 3/20", "fraction": 0.4}, 102)
        p.apply("wait", {**where, "reason": "Steam 沒有回應", "secs": 4.6, "attempt": 2, "tries": 3}, 103)
        self.assertEqual((p.note, p.retry, p.until, p.text), ("Steam 沒有回應", "第 2/3 次", 107.6, "讀取遊戲資料 3/20"))
        p.apply("step", {**where, "text": "讀取遊戲資料 4/20", "fraction": None}, 110)
        self.assertEqual((p.note, p.retry, p.until), ("", "", None))
        self.assertEqual(p.fraction, 0.4)                           # a step without a fraction keeps it

    def test_unknown_stage_is_ignored(self):
        p = Progress(started=1)
        self.assertFalse(p.apply("done", {}, 5))
        self.assertEqual(p.updated, 1)


class ControllerProgress(unittest.TestCase):
    """Controller.run_scan turns engine events into what the window and tray are told."""

    def controller(self):
        c = Controller.__new__(Controller)                          # no config, window or tray needed
        c.window, c.tray, c.scanning, c.progress, c.last_scan = None, None, False, {}, None
        self.pushed = []
        c.push = lambda kind, data: self.pushed.append((kind, data))
        return c

    def test_source_wait_step_finish(self):
        c = self.controller()
        c.tray = mock.Mock(title="")
        titles, during = [], []
        where = {"name": "Steam 特價", "index": 1, "count": 2, "estimate": 30.0}

        class FakeApp:
            def scan(self, only, only_due, progress, stored_only):
                progress("source", {**where, "text": "", "fraction": 0.0})
                titles.append(c.tray.title)
                progress("wait", {**where, "reason": "Steam 沒有回應", "secs": 5.0, "attempt": 1, "tries": 3})
                during.append(dict(c.progress))
                progress("step", {**where, "text": "讀取遊戲資料 8/20", "fraction": 0.5})
                titles.append(c.tray.title)
                progress("finish", {"text": "比對提醒規則、送出通知…"})
                progress("done", {})
                return ScanReport(fetched={"Steam 特價": 3})

        with mock.patch("time.time", return_value=1000.0):
            c.run_scan(FakeApp(), only=None, only_due=False)
        kinds = [k for k, _ in self.pushed]
        self.assertEqual(kinds, ["scan_start", "scan_progress", "scan_progress", "scan_progress", "scan_progress",
                                 "scan_done"])                     # "done" is not shown
        start, source, wait, step, finish = (d for _, d in self.pushed[:5])
        self.assertIsNone(start["percent"])
        self.assertEqual((source["name"], source["percent"]), ("Steam 特價", 50))
        self.assertEqual((wait["note"], wait["retry"], wait["until"]), ("Steam 沒有回應", "第 1/3 次", 1005.0))
        self.assertEqual(during[0]["until"], 1005.0)                # the state API sees the same data
        self.assertEqual((step["note"], step["until"], step["text"], step["percent"]), ("", None, "讀取遊戲資料 8/20", 75))
        self.assertEqual((finish["name"], finish["percent"], finish["finishing"]), ("", 100, True))
        self.assertEqual(titles, ["NekoRadar：正在檢查特價… 50%", "NekoRadar：正在檢查特價… 75%"])
        self.assertFalse(c.scanning)
        self.assertEqual(c.progress, {})
        self.assertEqual(self.pushed[-1][1]["fetched"], {"Steam 特價": 3})

    def test_a_failed_scan_still_ends(self):
        c = self.controller()

        class Broken:
            def scan(self, **kw):
                raise RuntimeError("boom")
        c.run_scan(Broken(), only=None, only_due=False)
        self.assertEqual(self.pushed[-1][0], "scan_done")
        self.assertEqual(self.pushed[-1][1]["errors"], {"scan": "boom"})
        self.assertEqual((c.scanning, c.progress), (False, {}))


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
