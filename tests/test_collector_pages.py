"""The price-data collector survives a bad search page: an empty or non-JSON answer is retried like
any temporary error (GETs only), a page that still fails is skipped and logged, what was collected
is saved, and too many failed pages fail the run (optimization report item 6, price-data workflow)."""
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / "tools"))
import price_collector  # noqa: E402
from nekoradar.engine import http_detail, http_reason  # noqa: E402
from nekoradar.net import Http, HttpError  # noqa: E402
from nekoradar.sources import Context  # noqa: E402
from nekoradar.sources.steam import GET_ITEMS, SEARCH, WISHLIST, SteamApps, SteamSearch, SteamTerms, SteamWishlist  # noqa: E402
from nekoradar.store import Store  # noqa: E402


def response(body):
    resp = mock.MagicMock()
    resp.__enter__.return_value.read.return_value = body
    return resp


class BadBodyRetryTest(unittest.TestCase):
    def test_an_empty_answer_to_a_get_is_retried(self):
        http = Http(min_interval=0, retries=3)
        with mock.patch("urllib.request.urlopen", side_effect=[response(b""), response(b"<html>busy"),
                                                               response(b'{"ok": 1}')]) as urlopen, \
                mock.patch("time.sleep"):
            self.assertEqual(http.get_json("https://store.steampowered.com/search/results/"), {"ok": 1})
        self.assertEqual(urlopen.call_count, 3)

    def test_gives_up_as_a_temporary_error(self):
        http = Http(min_interval=0, retries=2)
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: response(b"")) as urlopen, \
                mock.patch("time.sleep"):
            with self.assertRaises(HttpError) as cm:
                http.get_json("https://store.steampowered.com/search/results/")
        self.assertEqual(urlopen.call_count, 3)
        e = cm.exception
        self.assertEqual((e.status, e.kind, e.maybe_sent), (None, "bad_body", False))
        self.assertEqual(http_reason(e), "Steam 回傳的內容不完整或看不懂")
        self.assertEqual(http_detail(e), "回應不是 JSON")

    def test_a_post_with_an_unreadable_answer_is_not_sent_again(self):
        """Same rule as item 1: the POST arrived (an answer came), so it is never repeated."""
        http = Http(min_interval=0, retries=3)
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: response(b"")) as urlopen, \
                mock.patch("time.sleep"):
            with self.assertRaises(HttpError) as cm:
                http.request("https://hooks.example.com/x", method="POST", data=b"{}", parse=json.loads)
        self.assertEqual(urlopen.call_count, 1)
        self.assertTrue(cm.exception.maybe_sent)

    def test_raw_requests_are_not_parsed(self):
        http = Http(min_interval=0, retries=3)
        with mock.patch("urllib.request.urlopen", side_effect=[response(b"")]):
            self.assertEqual(http.request("https://example.com/x"), b"")


def search_page(ids, total):
    rows = "".join(f'<a href="https://store.steampowered.com/app/{i}/" data-ds-appid="{i}">'
                   f'<span class="title">Game {i}</span><div data-discount="50" data-price-final="500"></div></a>'
                   for i in ids)
    return {"success": 1, "results_html": rows, "total_count": total, "start": 0}


def store_item(appid, discount=50):
    return {"item_type": 0, "id": appid, "appid": appid, "success": 1, "visible": True, "name": f"Game {appid}",
            "best_purchase_option": {"final_price_in_cents": str(1000 - 10 * discount),
                                     "original_price_in_cents": "1000", "formatted_final_price": "NT$ 5.00",
                                     "discount_pct": discount}}


class FakeSteam:
    """Search pages of `size` games each (app ids page*1000 + 1..size); pages in `bad` answer with an
    error; GetItems answers for any id, still discounted unless listed in `full_price`."""

    def __init__(self, pages, size=3, bad=(), full_price=(), bad_batches=()):
        self.pages, self.size, self.bad, self.full_price = pages, size, set(bad), set(full_price)
        self.bad_batches = set(bad_batches)   # GetItems calls (0-based, in order) that answer empty
        self.searched = []
        self.batches = 0

    def get_json(self, url, params=None, **kw):
        if url.startswith(SEARCH):
            page = params["start"] // params["count"]
            self.searched.append(page)
            if page in self.bad:
                raise HttpError(url, None, "empty", kind="bad_body")
            ids = [page * 1000 + n for n in range(1, self.size + 1)] if page < self.pages else []
            return search_page(ids, self.pages * params["count"])
        if url.startswith(GET_ITEMS):
            self.batches += 1
            if self.batches - 1 in self.bad_batches:
                raise HttpError(url, None, "回應的內容看不懂（0 bytes）", kind="bad_body")
            ids = [i["appid"] for i in json.loads(params["input_json"])["ids"] if "appid" in i]
            return {"response": {"store_items": [store_item(a, 0 if a in self.full_price else 50) for a in ids]}}
        return {"response": {"tags": []}}


class OddAnswers(FakeSteam):
    """Valid JSON that is not an object (null, a list) for the search pages and GetItems calls listed."""

    def __init__(self, *a, odd_pages=None, odd_batches=None, **kw):
        super().__init__(*a, **kw)
        self.odd_pages, self.odd_batches = odd_pages or {}, odd_batches or {}

    def get_json(self, url, params=None, **kw):
        answer = super().get_json(url, params, **kw)
        if url.startswith(SEARCH) and self.searched[-1] in self.odd_pages:
            return self.odd_pages[self.searched[-1]]
        if url.startswith(GET_ITEMS) and self.batches - 1 in self.odd_batches:
            return self.odd_batches[self.batches - 1]
        return answer


class SkipFailedPagesTest(unittest.TestCase):
    def search(self, steam, skip=True, pages=10):
        ctx = Context(steam, Store(":memory:"), {})
        self.addCleanup(ctx.store.close)
        s = SteamSearch("t", {"pages": pages, "page_size": 3, "skip_failed_pages": skip, "bundles": False}, ctx)
        return s, s.targets()[0]

    def test_a_failed_page_is_skipped_and_the_rest_read(self):
        steam = FakeSteam(4, bad={1})
        with self.assertLogs("nekoradar.source.t", "WARNING") as logs:
            s, ids = self.search(steam)
        self.assertEqual(ids, [1, 2, 3, 2001, 2002, 2003, 3001, 3002, 3003])
        self.assertEqual((s.failed_pages, s.pages_done), ([1], 4))
        self.assertIn("search page 2/4 failed, skipped", logs.output[0])

    def test_the_last_page_failing_does_not_read_past_the_end(self):
        steam = FakeSteam(3, bad={2})
        s, _ = self.search(steam)
        self.assertEqual(steam.searched, [0, 1, 2])
        self.assertEqual((s.failed_pages, s.pages_done), ([2], 3))

    def test_a_good_page_resets_the_count_in_a_row(self):
        """12 pages, every other one of the first ten broken: never 5 in a row, so all 12 are tried."""
        steam = FakeSteam(12, bad={0, 2, 4, 6, 8})
        with self.assertLogs("nekoradar.source.t", "WARNING"):
            s, ids = self.search(steam, pages=12)
        self.assertEqual(steam.searched, list(range(12)))
        self.assertEqual(s.failed_pages, [0, 2, 4, 6, 8])
        self.assertEqual(len(ids), 7 * 3)

    def test_many_failures_in_a_row_stop_the_search(self):
        steam = FakeSteam(20, bad=set(range(2, 20)))
        with self.assertLogs("nekoradar.source.t", "WARNING"):
            s, ids = self.search(steam, pages=20)
        self.assertEqual(len(steam.searched), 2 + SteamSearch.MAX_FAILED_IN_A_ROW)
        self.assertEqual(s.failed_pages, list(range(2, 20)))      # the ones not tried count as failed
        self.assertEqual(s.pages_done, 20)
        self.assertEqual(len(ids), 6)

    def test_the_app_still_fails_the_whole_search(self):
        """Without skip_failed_pages (the app's own sources) a failed page fails the check as before."""
        with self.assertRaises(HttpError):
            self.search(FakeSteam(4, bad={1}), skip=False)

    def test_a_page_that_is_json_but_not_an_object_is_skipped_too(self):
        """null or a list is valid JSON, so the client does not retry it; the source treats it as
        the unusable answer it is (bad_body) instead of stopping on an AttributeError."""
        for odd in (None, [], [1, 2], "busy", 0):
            with self.subTest(odd=odd):
                steam = OddAnswers(4, odd_pages={1: odd})
                with self.assertLogs("nekoradar.source.t", "WARNING") as logs:
                    s, ids = self.search(steam)
                self.assertEqual(ids, [1, 2, 3, 2001, 2002, 2003, 3001, 3002, 3003])
                self.assertEqual((s.failed_pages, s.pages_done, s.pages_stopped), ([1], 4, False))
                self.assertIn("search page 2/4 failed, skipped", logs.output[0])
        with self.assertRaises(HttpError) as cm:              # the app's own sources: a temporary error
            self.search(OddAnswers(4, odd_pages={1: None}), skip=False)
        self.assertEqual((cm.exception.status, cm.exception.kind), (None, "bad_body"))
        self.assertEqual(http_reason(cm.exception), "Steam 回傳的內容不完整或看不懂")

    def test_stopping_early_is_flagged(self):
        s, _ = self.search(FakeSteam(4, bad={1}))
        self.assertFalse(s.pages_stopped or s.stopped)       # one skipped page is not "stopped"
        with self.assertLogs("nekoradar.source.t", "WARNING"):
            s, _ = self.search(FakeSteam(20, bad=set(range(2, 20))), pages=20)
        self.assertTrue(s.pages_stopped and s.stopped)
        s.ctx.http.bad = set()
        s.targets()                                             # the next search starts clean
        self.assertFalse(s.stopped)

    def test_only_an_http_error_is_skipped(self):
        """Anything else (a bug in the parsing, say) is raised even with skip_failed_pages."""
        steam = FakeSteam(4)
        with mock.patch("nekoradar.sources.steam.parse_search_html", side_effect=TypeError("a bug")):
            with self.assertRaises(TypeError):
                self.search(steam)


class OtherSourcesOddAnswerTest(unittest.TestCase):
    """The app's other Steam sources: JSON that is not an object is the same temporary error
    ("bad_body") as an empty answer, not an AttributeError."""

    def source(self, cls, cfg, answer):
        asked = []

        class Steam:
            def get_json(self, url, params=None, **kw):
                asked.append(url)
                return answer
        ctx = Context(Steam(), Store(":memory:"), {})
        self.addCleanup(ctx.store.close)
        return cls("t", cfg, ctx), asked

    def test_name_search_and_wishlist(self):
        cases = [(SteamTerms, {"terms": ["Hollow Knight", "Celeste"]}, SEARCH),
                 (SteamWishlist, {"steamid": "76561198000000001"}, WISHLIST)]
        for cls, cfg, url in cases:
            for odd in (None, [], "busy"):
                with self.subTest(source=cls.__name__, odd=odd):
                    s, asked = self.source(cls, cfg, odd)
                    with self.assertRaises(HttpError) as cm:
                        s.app_ids()
                    e = cm.exception
                    self.assertEqual((e.status, e.kind, e.url), (None, "bad_body", url))
                    self.assertEqual(http_reason(e), "Steam 回傳的內容不完整或看不懂")
                    self.assertEqual(asked, [url])            # the first answer ends it
            with self.subTest(source=cls.__name__, odd="an object"):
                s, _ = self.source(cls, cfg, {})              # an object with nothing in it is fine
                with self.assertNoLogs("nekoradar.source.t", "ERROR"):
                    self.assertEqual(s.app_ids(), [])


class SkipFailedBatchesTest(unittest.TestCase):
    """GetItems batches of 50 (SteamSource._details), with skip_failed_pages."""

    def apps(self, steam, count, skip=True):
        ctx = Context(steam, Store(":memory:"), {})
        self.addCleanup(ctx.store.close)
        return SteamApps("t", {"appids": list(range(1, count + 1)), "skip_failed_pages": skip,
                               "bundles": False, "only_discounted": False}, ctx)

    def test_many_batches_failing_in_a_row_stop_asking(self):
        """12 batches; the 3rd and every one after it fail: after 5 in a row no more requests go
        out, the rest count as failed, and what the first two answered is kept."""
        n = SteamApps.MAX_FAILED_IN_A_ROW
        steam = FakeSteam(0, bad_batches=set(range(2, 12)))
        s = self.apps(steam, 600)
        with self.assertLogs("nekoradar.source.t", "WARNING") as logs:
            deals = s.fetch()
        self.assertEqual(steam.batches, 2 + n)                     # not all 12
        self.assertEqual(s.failed_batches, list(range(2, 12)))    # the ones not tried count as failed
        self.assertEqual(s.batches_done, 12)
        self.assertTrue(s.batches_stopped)
        self.assertEqual(sorted(int(d.id) for d in deals), list(range(1, 101)))
        self.assertIn(f"{n} store item batches in a row failed; not trying the other 5", logs.output[-1])

    def test_a_good_batch_resets_the_count_in_a_row(self):
        steam = FakeSteam(0, bad_batches={0, 1, 2, 3, 5, 6, 7, 8})  # 4 failed, 1 good, 4 failed, 3 good
        s = self.apps(steam, 600)
        with self.assertLogs("nekoradar.source.t", "WARNING"):
            deals = s.fetch()
        self.assertEqual(steam.batches, 12)
        self.assertEqual((s.failed_batches, s.batches_done, s.batches_stopped),
                         ([0, 1, 2, 3, 5, 6, 7, 8], 12, False))
        self.assertEqual(len(deals), 200)

    def test_a_batch_that_is_json_but_not_an_object_is_skipped_too(self):
        for odd in (None, [], "busy"):
            with self.subTest(odd=odd):
                steam = OddAnswers(0, odd_batches={1: odd})
                s = self.apps(steam, 120)
                with self.assertLogs("nekoradar.source.t", "WARNING") as logs:
                    deals = s.fetch()
                self.assertEqual((s.failed_batches, s.batches_done, s.stopped), ([1], 3, False))
                self.assertEqual(len(deals), 70)
                self.assertIn("store item batch 2/3 (50 items) failed, skipped", logs.output[0])
        s = self.apps(OddAnswers(0, odd_batches={0: None}), 120, skip=False)
        with self.assertRaises(HttpError) as cm:
            s.fetch()
        self.assertEqual(cm.exception.kind, "bad_body")

    def test_without_skip_a_failed_batch_fails_the_fetch(self):
        """The app's own sources: the HttpError comes out, and nothing is listed as skipped."""
        steam = FakeSteam(0, bad_batches={1})
        s = self.apps(steam, 120, skip=False)
        with self.assertRaises(HttpError):
            s.fetch()
        self.assertEqual((s.failed_batches, s.batches_done, s.batches_stopped), ([], 1, False))
        self.assertEqual(steam.batches, 2)

    def test_only_an_http_error_is_skipped(self):
        class Buggy(FakeSteam):
            def get_json(self, url, params=None, **kw):
                if url.startswith(GET_ITEMS):
                    raise TypeError("a bug")
                return super().get_json(url, params, **kw)
        s = self.apps(Buggy(0), 120)
        with self.assertRaises(TypeError):
            s.fetch()
        self.assertEqual(s.failed_batches, [])

    def test_each_fetch_starts_counting_again(self):
        steam = FakeSteam(0, bad_batches={1})
        s = self.apps(steam, 120)
        with self.assertLogs("nekoradar.source.t", "WARNING"):
            s.fetch()
        self.assertEqual((s.failed_batches, s.batches_done), ([1], 3))
        s.fetch()                                                   # all three answer this time
        self.assertEqual((s.failed_batches, s.batches_done, s.batches_stopped), ([], 3, False))


class CollectorCase(unittest.TestCase):
    def run_collector(self, steam, index=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        if index is not None:
            (data / "steam").mkdir(parents=True)
            (data / "steam" / "tw-index.json").write_text(json.dumps({"on_sale": index}), encoding="utf-8")
        output = data / "github_output"
        output.write_text("", encoding="utf-8")
        with mock.patch.object(price_collector, "PatientHttp", lambda: steam), \
                mock.patch.dict("os.environ", {"GITHUB_OUTPUT": str(output)}), \
                mock.patch.object(price_collector.logging, "basicConfig"):  # keep the test run's logging as is
            try:
                code = price_collector.main(["--data", str(data), "--max-pages", "10"])
            finally:
                self.saved = output.read_text(encoding="utf-8")
        files = sorted(int(p.stem) for p in (data / "steam" / "tw").glob("*.json"))
        written_index = json.loads((data / "steam" / "tw-index.json").read_text(encoding="utf-8")) \
            if (data / "steam" / "tw-index.json").exists() else None
        return code, files, written_index


class CollectorRunTest(CollectorCase):

    def test_one_bad_page_is_skipped_and_the_rest_saved(self):
        steam = FakeSteam(4, bad={1})
        with self.assertLogs("collector", "ERROR") as logs:
            code, files, index = self.run_collector(steam)
        self.assertEqual(code, 0)                                   # 1 of 4 pages: still a good run
        self.assertEqual(files, [1, 2, 3, 2001, 2002, 2003, 3001, 3002, 3003])
        self.assertEqual(index["on_sale"], files)
        self.assertIn("1 of 4 search pages failed and were skipped: 2", logs.output[0])

    def test_games_of_a_skipped_page_are_looked_up_one_by_one(self):
        """Last run's games that were on the skipped page: their price is still recorded, and they
        stay in the index while discounted; one whose sale ended is recorded at full price."""
        steam = FakeSteam(4, bad={1}, full_price={1002})
        with self.assertLogs("collector", "ERROR"):
            code, files, index = self.run_collector(steam, index=[1001, 1002, 2001])
        self.assertEqual(code, 0)
        self.assertIn(1001, files)
        self.assertIn(1002, files)
        self.assertIn(1001, index["on_sale"])
        self.assertNotIn(1002, index["on_sale"])

    def test_too_many_failed_pages_save_the_data_and_fail_the_run(self):
        steam = FakeSteam(4, bad={1, 2, 3})
        with self.assertLogs("collector", "ERROR") as logs:
            code, files, index = self.run_collector(steam)
        self.assertEqual(code, 1)
        self.assertEqual(files, [1, 2, 3])                          # what was collected is still written
        self.assertEqual(index["on_sale"], [1, 2, 3])
        self.assertTrue(any("counts as failed" in line for line in logs.output))

    def test_nothing_found_touches_nothing(self):
        with self.assertLogs("collector", "ERROR"):
            code, files, index = self.run_collector(FakeSteam(4, bad={0, 1, 2, 3}))
        self.assertEqual((code, files, index), (1, [], None))


class FailedBatchTest(CollectorCase):
    def test_an_empty_store_item_batch_is_skipped_and_the_rest_saved(self):
        """30 games a page, 4 pages: 120 games in GetItems batches of 50, 50, 20; the 2nd answers empty."""
        steam = FakeSteam(4, size=30, bad_batches={1})
        with self.assertLogs("collector", "ERROR") as logs:
            code, files, index = self.run_collector(steam)
        self.assertEqual(code, 0)                                   # 1 of 4 pages + 3 batches failed
        self.assertEqual(len(files), 70)
        self.assertEqual(index["on_sale"], files)
        self.assertEqual(self.saved, "saved=true\n")
        self.assertIn("1 of 3 store item batches failed and were skipped", "\n".join(logs.output))

    def test_most_batches_failing_saves_the_rest_and_fails_the_run(self):
        steam = FakeSteam(1, size=120, bad_batches={0, 1})          # 1 page, batches of 50, 50, 20
        with self.assertLogs("collector", "ERROR"):
            code, files, _ = self.run_collector(steam)
        # 2 failed of 1 page + 3 batches = 50 %: not more than half, so still a good run
        self.assertEqual((code, len(files)), (0, 20))
        steam = FakeSteam(1, size=120, bad_batches={0, 1, 2})
        with self.assertLogs("collector", "ERROR"):
            code, files, _ = self.run_collector(steam)
        self.assertEqual((code, files, self.saved), (1, [], ""))   # nothing found: nothing touched

    def test_failed_batches_of_the_search_count_towards_the_failed_share(self):
        """1 page of 200 games: 4 batches of 50, and the 1st, 2nd and 4th fail (never 5 in a row,
        and no lookup this run). 3 of 1 page + 4 batches = 60 %: more than half, so the run counts
        as failed, after saving the 50 games of the batch that answered."""
        steam = FakeSteam(1, size=200, bad_batches={0, 1, 3})
        with self.assertLogs("collector", "ERROR") as logs:
            code, files, index = self.run_collector(steam)
        self.assertEqual(steam.batches, 4)                          # all were asked for
        self.assertEqual(code, 1)
        self.assertEqual(files, list(range(101, 151)))
        self.assertEqual(index["on_sale"], files)
        self.assertEqual(self.saved, "saved=true\n")
        self.assertIn("3 of 4 store item batches failed and were skipped", "\n".join(logs.output))
        self.assertTrue(any("more than 50% of the requests" in line for line in logs.output))
        self.assertFalse(any("in a row" in line for line in logs.output))

    def test_failed_lookup_batches_keep_those_games_for_next_time(self):
        steam = FakeSteam(1, bad_batches={1})                       # batch 0: search, batch 1: the lookup
        with self.assertLogs("collector", "ERROR"):
            code, files, index = self.run_collector(steam, index=[5001, 5002])
        self.assertEqual(code, 0)                                   # 1 failed of 1 page + 2 batches
        self.assertEqual(files, [1, 2, 3])
        self.assertEqual(index["on_sale"], [1, 2, 3, 5001, 5002])
        self.assertEqual(self.saved, "saved=true\n")

    def test_a_lookup_that_fails_too_often_fails_the_run_and_keeps_the_games(self):
        """Looking up the games that left the sale list fails (both batches): the run returns 1,
        those games stay in the index for next time, and what the search found is written."""
        steam = FakeSteam(1, bad_batches={1, 2, 3})                 # batch 0: search, 1-3: the lookup
        gone = list(range(5001, 5121))                              # 120 games: batches of 50, 50, 20
        with self.assertLogs("collector", "ERROR"):
            code, files, index = self.run_collector(steam, index=gone)
        self.assertEqual(code, 1)                                   # 3 failed of 1 page + 4 batches
        self.assertEqual(files, [1, 2, 3])
        self.assertEqual(index["on_sale"], [1, 2, 3, *gone])
        self.assertEqual(self.saved, "saved=true\n")

    def test_a_failed_lookup_batch_still_takes_the_games_back_at_full_price_off_the_index(self):
        """120 games left the sale list: batches of 50, 50, 20, the 2nd fails. The ones in the
        batches that answered are back at full price: recorded and off the index. The 50 of the
        failed batch stay in the index, to be looked up next time."""
        gone = list(range(5001, 5121))
        steam = FakeSteam(1, bad_batches={2}, full_price=set(gone))  # batch 0: search, 1-3: the lookup
        with self.assertLogs("collector", "ERROR"):
            code, files, index = self.run_collector(steam, index=gone)
        self.assertEqual(code, 0)                                   # 1 failed of 1 page + 4 batches
        answered = gone[:50] + gone[100:]
        self.assertEqual(files, [1, 2, 3, *answered])
        self.assertEqual(index["on_sale"], [1, 2, 3, *gone[50:100]])
        self.assertEqual(self.saved, "saved=true\n")

    def test_batches_failing_in_a_row_save_what_came_and_fail_the_run(self):
        """1 page of 600 games: 12 batches, the first two answer and the rest fail. After 5 in a row
        the collector stops asking, writes the 100 games it has, and the run counts as failed."""
        steam = FakeSteam(1, size=600, bad_batches=set(range(2, 12)))
        with self.assertLogs("collector", "ERROR") as logs:
            code, files, index = self.run_collector(steam)
        self.assertEqual(steam.batches, 2 + SteamSearch.MAX_FAILED_IN_A_ROW)
        self.assertEqual(code, 1)
        self.assertEqual(len(files), 100)
        self.assertEqual(index["on_sale"], files)
        self.assertEqual(self.saved, "saved=true\n")
        self.assertTrue(any("requests in a row failed (search pages or store item batches), so the rest "
                            "were not asked for" in line for line in logs.output))

    def test_batches_failing_in_a_row_fail_the_run_whatever_the_share(self):
        """30 batches, only the last five fail: 5 of 31 requests is far under half, but five in a
        row means Steam went down before the end, so the run still counts as failed."""
        steam = FakeSteam(1, size=1500, bad_batches=set(range(25, 30)))
        with self.assertLogs("collector", "ERROR"):
            code, files, _ = self.run_collector(steam)
        self.assertEqual((code, len(files), self.saved), (1, 1250, "saved=true\n"))

    def test_search_pages_failing_in_a_row_fail_the_run_like_batches_do(self):
        """10 pages, the last five fail: the search stops there (5 in a row). 5 of 10 pages + 1
        batch is under half, but stopping early fails the run whatever the share, the same as for
        the batches; what the first five pages found is saved first."""
        steam = FakeSteam(10, bad={5, 6, 7, 8, 9})
        with self.assertLogs("collector", "ERROR") as logs:
            code, files, index = self.run_collector(steam)
        self.assertEqual(code, 1)
        self.assertEqual(len(files), 15)
        self.assertEqual(index["on_sale"], files)
        self.assertEqual(self.saved, "saved=true\n")
        self.assertTrue(any("requests in a row failed" in line for line in logs.output))
        self.assertFalse(any("more than 50%" in line for line in logs.output))

    def test_a_json_answer_that_is_not_an_object_does_not_end_the_run(self):
        """Page 2 answers null and the 2nd GetItems batch answers []: both are skipped, the rest is saved."""
        steam = OddAnswers(4, size=30, odd_pages={1: None}, odd_batches={1: []})
        with self.assertLogs("collector", "ERROR") as logs:
            code, files, index = self.run_collector(steam)
        self.assertEqual(code, 0)                                   # 2 failed of 4 pages + 2 batches
        self.assertEqual(len(files), 50)                            # 90 games found, the 2nd batch (40) lost
        self.assertEqual(index["on_sale"], files)
        self.assertEqual(self.saved, "saved=true\n")
        text = "\n".join(logs.output)
        self.assertIn("1 of 4 search pages failed and were skipped: 2", text)
        self.assertIn("1 of 2 store item batches failed and were skipped", text)

    def test_lookup_batches_failing_in_a_row_save_the_search_and_fail_the_run(self):
        """The search is whole (1 page of 500 games, 10 batches). 350 games left the sale list: 7
        lookup batches, the 1st answers (back at full price), the next five fail, and the 7th is
        never asked for. The run counts as failed (6 of 18 requests: not by the share), everything
        is saved, and the games of the six batches without an answer stay in the index."""
        gone = list(range(5001, 5351))
        steam = FakeSteam(1, size=500, bad_batches=set(range(11, 16)), full_price=set(gone))   # batches 0-9: the search
        with self.assertLogs("collector", "ERROR") as logs:
            code, files, index = self.run_collector(steam, index=gone)
        self.assertEqual(steam.batches, 10 + 1 + SteamSearch.MAX_FAILED_IN_A_ROW)   # the 7th lookup batch: not asked
        self.assertEqual(code, 1)
        self.assertEqual(self.saved, "saved=true\n")
        found = list(range(1, 501))
        self.assertEqual(files, [*found, *gone[:50]])               # the answered lookup batch is recorded
        self.assertEqual(index["on_sale"], [*found, *gone[50:]])    # ...and off the index; the rest stay
        text = "\n".join(logs.output)
        self.assertIn("6 of 7 batches looking up the games that left the sale list failed", text)
        self.assertIn("requests in a row failed", text)
        self.assertNotIn("more than 50%", text)

    def test_exactly_half_failing_still_counts_as_a_good_run(self):
        """2 of 4 requests failed (page 2 of 2, and the one lookup batch): half is not "more than
        half", so the run is still good (MAX_FAILED_SHARE = 0.5)."""
        steam = FakeSteam(2, size=30, bad={1}, bad_batches={1})      # batch 0: search, 1: the lookup
        with self.assertLogs("collector", "ERROR"):
            code, files, _ = self.run_collector(steam, index=list(range(5001, 5011)))
        self.assertEqual((steam.searched, steam.batches), ([0, 1], 2))
        self.assertEqual(code, 0)
        self.assertEqual(len(files), 30)
        self.assertEqual(price_collector.MAX_FAILED_SHARE, 0.5)

    def test_saved_is_only_written_once_the_index_is(self):
        steam = FakeSteam(2)
        with mock.patch.object(price_collector, "record", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.run_collector(steam)
        self.assertEqual(self.saved, "")


class RateLimited:
    """urllib.request.urlopen for a Steam that answers through a FakeSteam until the request named
    by `since` ("page" or "batch", n: the n-th search page or GetItems call, 0-based), and HTTP 429
    for every request from then on, whatever it asks. `until`: answers again after that many 429s."""

    def __init__(self, steam, since, until=None, nulls=()):
        self.steam, self.since, self.until = steam, since, until
        self.nulls = set(nulls)   # while down, these requests (1 = the first one refused) get 200 and `null`
        self.down = False
        self.calls = self.refused = self.odd = 0

    def __call__(self, req, timeout=None):
        self.calls += 1
        url = urllib.parse.urlsplit(req.full_url)
        base = f"{url.scheme}://{url.netloc}{url.path}"
        params = {k: int(v) if v.isdigit() else v for k, v in urllib.parse.parse_qsl(url.query)}
        kind, n = self.since
        if (kind == "page" and base.startswith(SEARCH) and params["start"] // params["count"] >= n) \
                or (kind == "batch" and base.startswith(GET_ITEMS) and self.steam.batches >= n):
            self.down = True
        if self.down and self.until is not None and self.refused >= self.until:
            self.down, self.since = False, ("never", 0)
        resp = mock.MagicMock()
        resp.__enter__.return_value.status = 200
        if self.down and self.refused + self.odd + 1 in self.nulls:
            self.odd += 1
            resp.__enter__.return_value.read.return_value = b"null"
            return resp
        if self.down:
            self.refused += 1
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
        resp.__enter__.return_value.read.return_value = json.dumps(self.steam.get_json(base, params)).encode("utf-8")
        return resp


class RefusedAtFirst:
    """urlopen for a Steam that says 429 to the first 3 tries of every request (one Http.request
    with its 2 retries), then answers it: every request costs one patient wait of 60 seconds."""

    def __init__(self, steam):
        self.steam, self.tries, self.refused = steam, {}, 0

    def __call__(self, req, timeout=None):
        n = self.tries[req.full_url] = self.tries.get(req.full_url, 0) + 1
        if n <= 3:
            self.refused += 1
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
        url = urllib.parse.urlsplit(req.full_url)
        params = {k: int(v) if v.isdigit() else v for k, v in urllib.parse.parse_qsl(url.query)}
        resp = mock.MagicMock()
        resp.__enter__.return_value.status = 200
        resp.__enter__.return_value.read.return_value = json.dumps(
            self.steam.get_json(f"{url.scheme}://{url.netloc}{url.path}", params)).encode("utf-8")
        return resp


ROUND = 60 + 120 + 180 + 240 + 300      # PatientHttp's waits for one request: 15 minutes
TIMEOUT = 120 * 60                      # timeout-minutes of price-data.yml


class RateLimitTest(CollectorCase):
    """Steam answers 429 from some request on and never recovers. The collector waits its 15
    minutes once, then gives up quickly on what is left: the run ends (and saves what it has) far
    inside the workflow's 120 minutes. Every wait is recorded instead of slept."""

    def run_limited(self, wire, index=None):
        self.waited, self.patient = [], []
        self.made = []
        real = price_collector.PatientHttp

        def patient():
            self.made.append(real(sleep=self.patient.append))
            return self.made[-1]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        (data / "steam").mkdir(parents=True)
        if index is not None:
            (data / "steam" / "tw-index.json").write_text(json.dumps({"on_sale": index}), encoding="utf-8")
        output = data / "github_output"
        output.write_text("", encoding="utf-8")
        with mock.patch.object(price_collector, "PatientHttp", patient), \
                mock.patch("urllib.request.urlopen", side_effect=wire), \
                mock.patch("time.sleep", side_effect=self.waited.append), \
                mock.patch("random.random", return_value=0.5), \
                mock.patch.dict("os.environ", {"GITHUB_OUTPUT": str(output)}), \
                mock.patch.object(price_collector.logging, "basicConfig"), \
                self.assertLogs("collector", "ERROR") as logs, self.assertLogs("nekoradar", "WARNING"):
            code = price_collector.main(["--data", str(data), "--max-pages", "10"])
        self.saved = output.read_text(encoding="utf-8")
        self.logs = "\n".join(logs.output)
        files = sorted(int(p.stem) for p in (data / "steam" / "tw").glob("*.json"))
        written = json.loads((data / "steam" / "tw-index.json").read_text(encoding="utf-8")) \
            if (data / "steam" / "tw-index.json").exists() else None
        return code, files, written

    def check_waits(self):
        """One round of patient waits, once; everything slept together stays far under the timeout."""
        self.assertEqual(len(self.made), 1)                         # one PatientHttp for the whole run
        self.assertEqual(self.patient, [60, 120, 180, 240, 300])
        total = sum(self.patient) + sum(self.waited)
        self.assertLess(total, 25 * 60, f"waited {total / 60:.0f} minutes")
        self.assertLess(total, TIMEOUT / 4)
        self.assertIn("Steam still asks us to slow down after waiting 15 minutes", self.logs)
        return total

    def test_429_from_the_middle_of_the_search_batches(self):
        """6 pages of 100: 12 batches. From the 5th batch on Steam only says 429: it is waited for
        once (15 minutes), the next four fail at once, the search stops, and the lookup of the
        games that left the sale list fails just as fast. The 200 games that came are saved."""
        steam = FakeSteam(6, size=100)
        wire = RateLimited(steam, ("batch", 4))
        code, files, index = self.run_limited(wire, index=list(range(9001, 9121)))
        self.check_waits()
        self.assertEqual(steam.batches, 4)
        self.assertEqual((code, len(files), self.saved), (1, 200, "saved=true\n"))
        self.assertEqual(index["on_sale"], sorted([*files, *range(9001, 9121)]))   # the lookup failed: kept
        # the waited-for batch: 6 rounds of 3 tries; then 4 batches and 3 lookup batches, 1 try each
        self.assertEqual(wire.refused, 6 * 3 + 4 + 3)

    def test_429_for_the_last_few_batches_only(self):
        """Only the 11th and 12th batch (and then the lookup) get 429: not five in a row, so nothing
        stops early, but the second one must not wait another 15 minutes."""
        steam = FakeSteam(6, size=100)
        wire = RateLimited(steam, ("batch", 10))
        code, files, index = self.run_limited(wire, index=list(range(9001, 9121)))
        self.check_waits()
        self.assertEqual((code, len(files), self.saved), (0, 500, "saved=true\n"))   # 5 failed of 6 + 12 + 3
        self.assertEqual(index["on_sale"], sorted([*files, *range(9001, 9121)]))
        self.assertEqual(wire.refused, 6 * 3 + 1 + 3)

    def test_429_from_the_last_search_pages_on(self):
        """The 8th page and everything after it gets 429: three pages fail (one waited for), then
        the batches fail at once and stop after five. Nothing came, so nothing is touched, and the
        run ends in about 15 minutes instead of 15 minutes per page and batch."""
        steam = FakeSteam(10, size=100)
        wire = RateLimited(steam, ("page", 7))
        code, files, index = self.run_limited(wire)
        total = self.check_waits()
        self.assertEqual((code, files, index, self.saved), (1, [], None, ""))
        self.assertEqual(steam.searched, list(range(7)))
        # 3 pages (the first waited for: 6 rounds of 3 tries), the tag list, then 5 of the 14 batches
        self.assertEqual(wire.refused, 6 * 3 + 2 + 1 + 5)
        self.assertGreater(TIMEOUT / total, 4)

    def test_a_null_answer_between_429s_does_not_start_the_waiting_again(self):
        """429 for a whole round, then one request gets 200 and `null`, then 429 again. `null` is
        not Steam letting requests through: the limited state stays, and the 429s after it are not
        waited for. (Taken as a success, every null would buy the next request its own 15 minutes.)"""
        for nulls in ({19}, {19, 21, 23, 25}):                      # the 18 before: the round's 6 x 3 tries
            with self.subTest(nulls=nulls):
                steam = FakeSteam(6, size=100)
                wire = RateLimited(steam, ("batch", 4), nulls=nulls)
                code, files, index = self.run_limited(wire, index=list(range(9001, 9121)))
                self.check_waits()                                  # one round, once
                self.assertEqual(wire.odd, len(nulls))
                self.assertTrue(self.made[0].limited)
                self.assertEqual(steam.batches, 4)                  # a null is no answer: nothing came of it
                self.assertEqual((code, len(files), self.saved), (1, 200, "saved=true\n"))
                self.assertEqual(wire.refused + wire.odd, 6 * 3 + 4 + 3)

    def test_a_null_answer_is_a_failed_request_for_the_collector(self):
        http = price_collector.PatientHttp(sleep=lambda s: None)
        for body in (b"null", b"[]", b"[1, 2]", b'"busy"', b"0"):
            with self.subTest(body=body):
                http.limited = True
                with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: response(body)) as urlopen, \
                        mock.patch("time.sleep"):
                    with self.assertRaises(HttpError) as cm:
                        http.get_json(SEARCH, {"start": 0, "count": 3})
                self.assertEqual((cm.exception.status, cm.exception.kind), (None, "bad_body"))
                self.assertTrue(http.limited)                       # not an answer that ends it
                self.assertEqual(urlopen.call_count, 1)             # valid JSON: nothing to retry
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: response(b"{}")), mock.patch("time.sleep"):
            self.assertEqual(http.get_json(SEARCH, {"start": 0, "count": 3}), {})
        self.assertFalse(http.limited)                              # an object does

    def test_the_whole_run_waits_no_longer_than_its_budget(self):
        """Steam refuses every request at first and answers it after one 60-second wait, so no
        request ever uses up a whole round. 10 pages, the tag list, 20 batches and 6 lookup batches
        would be 37 waits; after 35 minutes of them the collector stops waiting for good: the last
        two lookup batches fail at their first 429, and everything collected is saved."""
        steam = FakeSteam(10, size=100)
        wire = RefusedAtFirst(steam)
        gone = list(range(20001, 20301))                            # 6 lookup batches
        code, files, index = self.run_limited(wire, index=gone)
        http = self.made[0]
        budget = price_collector.PatientHttp.BUDGET
        self.assertEqual(budget, 35 * 60)
        self.assertEqual(self.patient, [60] * 35)
        self.assertEqual((http.waited, http.spent, http.limited), (budget, True, True))
        total = sum(self.patient) + sum(self.waited)
        self.assertLessEqual(sum(self.patient), budget + ROUND)
        self.assertLess(total, TIMEOUT / 2, f"waited {total / 60:.0f} minutes")
        self.assertIn("waited 35 minutes for Steam's rate limit in this run; not waiting any more", self.logs)
        self.assertEqual(wire.refused, 35 * 3 + 2)                  # the last two: one try each
        self.assertEqual((code, len(files), self.saved), (0, 1000 + 200, "saved=true\n"))
        self.assertEqual(index["on_sale"], sorted([*range(1, 101), *[p * 1000 + n for p in range(1, 10) for n in range(1, 101)],
                                                   *gone]))          # still discounted, or not looked up: kept

    def test_a_spent_budget_stays_limited_after_an_answer(self):
        waits = []
        http = price_collector.PatientHttp(sleep=waits.append, budget=120)
        steam = FakeSteam(3)
        wire = RefusedAtFirst(steam)

        def ask(page):
            return http.get_json(SEARCH, {"start": page * 3, "count": 3})
        with mock.patch("urllib.request.urlopen", side_effect=wire), mock.patch("time.sleep"), \
                self.assertLogs("collector", "WARNING") as logs, self.assertLogs("nekoradar.net", "WARNING"):
            self.assertEqual(ask(0)["total_count"], 9)
            self.assertEqual((http.waited, http.spent, http.limited), (60, False, False))
            self.assertEqual(ask(1)["total_count"], 9)              # the 2nd wait spends the budget; then answered
            self.assertEqual((http.waited, http.spent, http.limited), (120, True, True))
            with self.assertRaises(HttpError) as cm:
                ask(2)                                              # refused: not waited for any more
            self.assertEqual(cm.exception.status, 429)
            self.assertEqual(ask(1)["total_count"], 9)              # an answer does not end it now
            self.assertTrue(http.limited)
        self.assertEqual(waits, [60, 60])
        self.assertEqual(sum("not waiting any more" in line for line in logs.output), 1)

    def test_while_limited_other_errors_are_tried_once_too(self):
        """Not only a 429: while Steam is turning the runner away, a 503 or a timeout is not
        retried either (written down in PatientHttp's docstring)."""
        http = price_collector.PatientHttp(sleep=lambda s: None)
        for error in (urllib.error.HTTPError("u", 503, "Unavailable", {}, None), TimeoutError("timed out")):
            with self.subTest(error=error):
                for limited, tries in ((False, 3), (True, 1)):
                    http.limited = limited
                    with mock.patch("urllib.request.urlopen", side_effect=error) as urlopen, mock.patch("time.sleep"), \
                            self.assertLogs("nekoradar.net", "WARNING") if not limited else self.assertNoLogs("collector", "ERROR"):
                        with self.assertRaises(HttpError):
                            http.get_json(SEARCH, {"start": 0, "count": 3})
                    self.assertEqual((urlopen.call_count, http.limited, http.retries), (tries, limited, 2))
        self.assertIn("tried once only, whatever goes wrong", " ".join(price_collector.PatientHttp.__doc__.split()))

    def test_without_the_shared_state_the_same_run_would_pass_the_timeout(self):
        """What the three tests above guard against, in numbers: every request waiting its own 15
        minutes (3 pages + 5 batches here) is 2 hours of waiting alone."""
        self.assertGreaterEqual((3 + 5) * ROUND, TIMEOUT)

    def test_an_answer_ends_the_limited_state(self):
        """Steam answers again after a while: the next 429 is waited for patiently again."""
        waits = []
        http = price_collector.PatientHttp(sleep=waits.append)
        steam = FakeSteam(3)
        wire = RateLimited(steam, ("page", 0), until=6 * 3 + 2)     # one whole round, and two requests more

        def ask(page=0):
            return http.get_json(SEARCH, {"start": page * 3, "count": 3})
        with mock.patch("urllib.request.urlopen", side_effect=wire), mock.patch("time.sleep"), \
                self.assertLogs("collector", "WARNING"), self.assertLogs("nekoradar.net", "WARNING"):
            with self.assertRaises(HttpError):
                ask()                                               # waits the whole round
            self.assertTrue(http.limited)
            self.assertEqual((waits, wire.calls), ([60, 120, 180, 240, 300], 18))
            for _ in range(2):
                with self.assertRaises(HttpError) as cm:
                    ask()                                           # 1 try each, no wait
                self.assertEqual(cm.exception.status, 429)
            self.assertEqual((len(waits), wire.calls, http.retries), (5, 20, 2))
            self.assertEqual(ask()["total_count"], 9)               # Steam is back
            self.assertFalse(http.limited)
            wire.since, wire.until = ("page", 1), wire.refused + 3  # 429 again, for one request's 3 tries
            self.assertEqual(ask(1)["total_count"], 9)              # waited 60 s for it, then answered
        self.assertEqual(waits, [60, 120, 180, 240, 300, 60])
        self.assertFalse(http.limited)

    def test_other_errors_do_not_start_or_end_the_limited_state(self):
        http = price_collector.PatientHttp(sleep=lambda s: None)
        with mock.patch("urllib.request.urlopen",
                        side_effect=urllib.error.HTTPError("u", 503, "Unavailable", {}, None)) as urlopen, \
                mock.patch("time.sleep"), self.assertLogs("nekoradar.net", "WARNING"):
            with self.assertRaises(HttpError):
                http.get_json(SEARCH, {"start": 0, "count": 3})
            self.assertEqual((http.limited, urlopen.call_count), (False, 3))
            http.limited = True
            with self.assertRaises(HttpError):
                http.get_json(SEARCH, {"start": 0, "count": 3})
        self.assertTrue(http.limited)                               # only an answer ends it
        self.assertEqual((urlopen.call_count, http.retries), (4, 2))


class WorkflowTest(unittest.TestCase):
    def test_a_failed_collect_is_committed_then_fails_the_run(self):
        wf = (ROOT / ".github" / "workflows" / "price-data.yml").read_text(encoding="utf-8")
        collect = wf.index("name: Collect prices")
        self.assertIn("continue-on-error: true", wf[collect:wf.index("name: Commit")])
        last = wf.index("if: steps.collect.outcome == 'failure'")
        self.assertGreater(last, wf.index("git push origin HEAD:price-data"))
        commit = wf[wf.index("name: Commit"):wf.index("git push origin HEAD:price-data")]
        self.assertIn("if: steps.collect.outputs.saved == 'true'", commit)   # never after a crash
        self.assertIn("committed only if the collector finished writing (saved=true)", wf[last:])
        self.assertIn(f"timeout-minutes: {TIMEOUT // 60}", wf)      # what RateLimitTest measures against


if __name__ == "__main__":
    unittest.main()
