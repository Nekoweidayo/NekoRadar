import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIXTURES = Path(__file__).parent / "fixtures"


# The fixtures are store answers captured in December 2026, and their offers run on real dates:
# Epic's giveaway and offers start 2026-12-10T16:00Z (the giveaway ends 2026-12-17T16:00Z, the
# rest 2027-01-07), and the Steam sale in steam_items.json ends 2026-12-10T18:00Z. A test that
# scans them has to run "then", or it goes red (or quietly stops seeing the Steam sale) once
# those dates pass. FIXED_NOW is the hour when every one of them is on: 2026-12-10T17:00Z, that
# is 2026-12-11 01:00 in Taiwan. test_sources checks this against the fixtures.
FIXED_NOW = datetime(2026, 12, 11, 1, 0, tzinfo=timezone(timedelta(hours=8))).timestamp()


def fix_clock(case, now=FIXED_NOW):
    """For the rest of this test, time.time() starts at `now` (2026-12-11 01:00 in Taiwan) and
    ticks on from there, whatever the real date is. Only time.time is moved: the logic that judges
    offers, quiet hours and the like reads the time only through time.time; time.strftime, used
    only for display (log stamps, the tray title), is not affected. Call it in setUp of every test
    that scans the fixtures."""
    started = time.monotonic()
    patch = mock.patch("time.time", lambda: now + (time.monotonic() - started))
    patch.start()
    case.addCleanup(patch.stop)
    return now


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeHttp:
    """Answers GETs from fixtures by URL prefix and records POSTs."""

    def __init__(self, routes=None):
        self.routes = routes or {
            "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions": fixture("epic_promotions.json"),
            "https://store.steampowered.com/search/results/": fixture("steam_search.json"),
            "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/": fixture("steam_items.json"),
            "https://api.steampowered.com/IStoreService/GetTagList/v1/": {
                "response": {"tags": [{"tagid": 1663, "name": "第一人稱射擊"}, {"tagid": 1685, "name": "合作"}]}},
        }
        self.gets = []
        self.posts = []

    def get_json(self, url, params=None, **kw):
        self.gets.append((url, params))
        self.headers = kw.get("headers")
        for prefix, data in self.routes.items():
            if url.startswith(prefix):
                if isinstance(data, Exception):
                    raise data
                if "GetItems" in url:  # answer only the ids asked for (apps, packages, bundles)
                    kinds = {"appid": 0, "packageid": 1, "bundleid": 2}
                    wanted = {(kinds[k], v) for i in json.loads(params["input_json"])["ids"] for k, v in i.items()}
                    items = [i for i in data["response"]["store_items"] if (i.get("item_type", 0), i["id"]) in wanted]
                    return {"response": {"store_items": items}}
                return data
        raise AssertionError(f"unexpected GET {url}")

    def post_json(self, url, payload, headers=None):
        self.posts.append((url, payload))
        return b""

    def request(self, url, params=None, *, method="GET", data=None, headers=None):
        self.posts.append((url, data))
        return b""
