import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import price_collector  # noqa: E402
from nekoradar.net import Http, HttpError  # noqa: E402


class PatientHttpTest(unittest.TestCase):
    def test_waits_out_rate_limits(self):
        slept, answers = [], [HttpError("u", 429, "Too Many"), HttpError("u", 429, "Too Many"), {"ok": 1}]

        def fake(self, url, params=None, **kw):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        h = price_collector.PatientHttp(waits=(5, 10, 20), sleep=slept.append)
        with mock.patch.object(Http, "get_json", fake):
            self.assertEqual(h.get_json("u"), {"ok": 1})
        self.assertEqual(slept, [5, 10])

    def test_gives_up_eventually_and_on_other_errors(self):
        h = price_collector.PatientHttp(waits=(1,), sleep=lambda s: None)
        with mock.patch.object(Http, "get_json", side_effect=HttpError("u", 429, "x")):
            with self.assertRaises(HttpError):
                h.get_json("u")
        with mock.patch.object(Http, "get_json", side_effect=HttpError("u", 403, "x")) as m:
            with self.assertRaises(HttpError):
                h.get_json("u")
            self.assertEqual(m.call_count, 1)


class RecordTest(unittest.TestCase):
    def test_bundles_and_packages_are_skipped(self):
        from nekoradar.models import Deal
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            for deal_id in ("bundle98115", "sub1686532"):
                deal = Deal(store="steam", id=deal_id, title="B", price_final=10, price_original=20,
                            discount_pct=50, extra={"steam_appid": None})
                self.assertFalse(price_collector.record(folder, deal, 1))
            game = Deal(store="steam", id="10", title="G", price_final=5, price_original=10, discount_pct=50,
                        extra={"steam_appid": 10})
            self.assertTrue(price_collector.record(folder, game, 1))
            self.assertEqual([p.name for p in folder.iterdir()], ["10.json"])
