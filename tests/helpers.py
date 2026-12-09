import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIXTURES = Path(__file__).parent / "fixtures"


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
