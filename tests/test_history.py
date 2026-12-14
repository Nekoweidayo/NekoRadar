import json
import tempfile
import unittest
from pathlib import Path

from helpers import FakeHttp

from nekoradar.history import SHARED_URL, History
from nekoradar.models import Deal
from nekoradar.net import HttpError
from nekoradar.store import Store

DAY = 86400
DEAL = Deal(store="steam", id="10", title="X", currency="TWD", price_final=26, price_original=268,
            discount_pct=90, extra={"steam_appid": 10})


def history(routes, **settings):
    store = Store(":memory:")
    return History(FakeHttp(routes), store, {"shared_history": True, **settings}), store


class HistoryTest(unittest.TestCase):
    def test_shared_points_merge_with_local(self):
        shared = {"format": 1, "appid": 10, "currency": "TWD", "points": [
            [1000, 268, 268, 0], [2000, 134, 268, 50], [3000, 268, 268, 0]]}
        h, _ = history({f"{SHARED_URL}/steam/tw/10.json": shared})
        local = [{"ts": 4000, "price_final": 26, "price_original": 268, "discount_pct": 90}]
        got = h.merged(DEAL, local)
        self.assertEqual([(p["ts"], p["price_final"], p["src"]) for p in got],
                         [(1000, 268, "shared"), (2000, 134, "shared"), (3000, 268, "shared"), (4000, 26, "local")])

    def test_same_change_from_two_sources_is_kept_once(self):
        shared = {"currency": "TWD", "points": [[1000, 26, 268, 90]]}
        h, _ = history({f"{SHARED_URL}/steam/tw/10.json": shared})
        got = h.merged(DEAL, [{"ts": 1500, "price_final": 26, "price_original": 268, "discount_pct": 90}])
        self.assertEqual(len(got), 1)

    def test_other_currency_and_switch_off_are_ignored(self):
        shared = {"currency": "USD", "points": [[1000, 1.49, 14.99, 90]]}
        h, _ = history({f"{SHARED_URL}/steam/tw/10.json": shared})
        self.assertEqual(h.merged(DEAL, []), [])
        h, _ = history({}, shared_history=False)  # no request at all when switched off
        self.assertEqual(h.merged(DEAL, []), [])

    def test_malformed_shared_points_are_dropped(self):
        shared = {"currency": "TWD", "points": [[1000, "<b>", 268, 0], "x", [2000, -1, 1, 1], [3000, 26, 268, 90]]}
        h, _ = history({f"{SHARED_URL}/steam/tw/10.json": shared})
        self.assertEqual([p["ts"] for p in h.merged(DEAL, [])], [3000])

    def test_not_recorded_yet_is_cached(self):
        h, store = history({f"{SHARED_URL}/steam/tw/10.json": HttpError("u", 404, "Not Found")})
        self.assertEqual(h.merged(DEAL, []), [])
        h.http.routes.clear()  # second call must come from the cache
        self.assertEqual(h.merged(DEAL, []), [])

    def test_an_unreadable_shared_file_is_nothing_and_not_offline(self):
        """Not JSON (net: kind "bad_body"): no points, and the next chart still asks (not offline)."""
        bad = HttpError(f"{SHARED_URL}/steam/tw/10.json", None, "回應的內容看不懂", kind="bad_body")
        h, _ = history({f"{SHARED_URL}/steam/tw/10.json": bad})
        self.assertEqual(h.merged(DEAL, []), [])
        self.assertTrue(h._online())

    def test_itad_history(self):
        lookup = {"found": True, "game": {"id": "abc-123"}}
        hist = [{"timestamp": "2024-11-21T18:00:00+00:00", "shop": {"id": 61},
                 "deal": {"price": {"amount": 26, "currency": "TWD"}, "regular": {"amount": 268}, "cut": 90}},
                {"timestamp": "2024-11-28T18:00:00+00:00", "shop": {"id": 61},
                 "deal": {"price": {"amount": 268, "currency": "TWD"}, "regular": {"amount": 268}, "cut": 0}}]
        h, _ = history({"https://api.isthereanydeal.com/games/lookup/v1": lookup,
                        "https://api.isthereanydeal.com/games/history/v2": hist}, shared_history=False)
        self.assertEqual(h.merged(DEAL, []), [])  # no key yet
        h.set_itad_key("my-key")
        self.assertEqual(h.itad_key(), "my-key")
        got = h.merged(DEAL, [])
        self.assertEqual([(p["price_final"], p["discount_pct"], p["src"]) for p in got], [(26, 90, "itad"), (268, 0, "itad")])
        url, params = h.http.gets[-1]
        self.assertEqual((params["country"], params["shops"], params["id"]), ("TW", 61, "abc-123"))
        self.assertNotIn("key", params)                                  # key goes in a header, not the URL
        self.assertEqual(h.http.headers, {"ITAD-API-Key": "my-key"})
        h.set_itad_key("")
        self.assertIsNone(h.itad_key())

    def test_bad_key_message(self):
        h, _ = history({"https://api.isthereanydeal.com/games/lookup/v1": HttpError("u", 403, "Forbidden")})
        with self.assertRaisesRegex(ValueError, "不接受"):
            h.check_itad_key("nope")


class CollectorTest(unittest.TestCase):
    def test_collects_on_sale_and_records_sale_end(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import price_collector as pc

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            on_sale = Deal(store="steam", id="1", title="A", currency="TWD", price_final=50, price_original=100,
                           discount_pct=50, extra={"steam_appid": 1})
            folder = data / "steam" / "tw"
            folder.mkdir(parents=True)
            self.assertTrue(pc.record(folder, on_sale, 100))
            self.assertFalse(pc.record(folder, on_sale, 200))       # unchanged: nothing written
            ended = Deal(store="steam", id="1", title="A", currency="TWD", price_final=100, price_original=100,
                         discount_pct=0, extra={"steam_appid": 1})
            self.assertTrue(pc.record(folder, ended, 300))
            saved = json.loads((folder / "1.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["points"], [[100, 50, 100, 50], [300, 100, 100, 0]])


if __name__ == "__main__":
    unittest.main()
