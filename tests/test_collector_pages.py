"""The price-data collector survives a bad search page: an empty or non-JSON answer is retried like
any temporary error (GETs only), a page that still fails is skipped and logged, what was collected
is saved, and too many failed pages fail the run (optimization report item 6, price-data workflow)."""
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / "tools"))
import price_collector  # noqa: E402
from nekoradar.engine import http_detail, http_reason  # noqa: E402
from nekoradar.net import Http, HttpError  # noqa: E402
from nekoradar.sources import Context  # noqa: E402
from nekoradar.sources.steam import GET_ITEMS, SEARCH, SteamSearch  # noqa: E402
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


class WorkflowTest(unittest.TestCase):
    def test_a_failed_collect_is_committed_then_fails_the_run(self):
        wf = (ROOT / ".github" / "workflows" / "price-data.yml").read_text(encoding="utf-8")
        collect = wf.index("name: Collect prices")
        self.assertIn("continue-on-error: true", wf[collect:wf.index("name: Commit")])
        last = wf.index("if: steps.collect.outcome == 'failure'")
        self.assertGreater(last, wf.index("git push origin HEAD:price-data"))
        commit = wf[wf.index("name: Commit"):wf.index("git push origin HEAD:price-data")]
        self.assertIn("if: steps.collect.outputs.saved == 'true'", commit)   # never after a crash


if __name__ == "__main__":
    unittest.main()
