"""Shared price history: run on a schedule (GitHub Actions), store Steam prices in git.

Every run looks at all Steam games on sale in one region and appends a point to
<data>/steam/<cc>/<appid>.json only when the price changed. Games that were on
sale last run but are not any more are looked up again, so the moment a sale
ends (price back to normal) is recorded too.

NekoRadar downloads these files to draw the price wave, so everyone gets the
same history without an API key, and nobody uploads anything.

Usage: python tools/price_collector.py --data DIR [--cc tw] [--max-pages 400]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nekoradar.net import Http, HttpError  # noqa: E402
from nekoradar.sources import Context  # noqa: E402
from nekoradar.sources.steam import SteamApps, SteamSearch  # noqa: E402
from nekoradar.store import Store  # noqa: E402

log = logging.getLogger("collector")
FORMAT = 1
# More than this share of the requests (search pages and store item batches) failed (after the
# retries): the run is marked failed so it shows in the Actions tab, after saving what it did collect.
MAX_FAILED_SHARE = 0.5


class PatientHttp(Http):
    """GitHub runners share IP addresses, so Steam rate-limits them (HTTP 429) much
    sooner than a home connection. Slow down and wait it out instead of failing.

    The waiting is done once, not once per request: when a request has used up every wait
    (15 minutes) and Steam still says 429, `limited` is set and the requests after it fail at the
    first 429, without waiting, until one is answered again. One collector run shares one
    PatientHttp, so its three loops (search pages, their GetItems batches, the lookup batches)
    each give up after MAX_FAILED_IN_A_ROW quick failures. Waiting 15 minutes for each of those
    requests would take longer than the workflow's timeout-minutes: the job would be cancelled
    before anything was saved.

    - While limited, every request is tried once only, whatever goes wrong (a 5xx or a timeout
      too, not just a 429): Steam is turning this runner away, so it is asked as little as possible.
    - Only a JSON object ends the limited state. Steam also answers a busy runner with 200 and
      `null`; that is no sign it is letting requests through again, and it is raised as the same
      "bad_body" HttpError the sources skip.
    - The whole run waits at most `budget` seconds for 429s (35 minutes), plus the round that
      was under way when it ran out. After that it stays limited for good, so a Steam that lets
      one request through after every wait cannot stretch the run past the timeout either.
      (Counted: the waits made here, not the few seconds between Http.request's own retries.)"""

    BUDGET = 35 * 60

    def __init__(self, waits=(60, 120, 180, 240, 300), sleep=time.sleep, budget=BUDGET):
        super().__init__(min_interval=3.0, retries=2)
        self.waits, self.sleep, self.budget = waits, sleep, budget
        self.limited = False   # Steam kept answering 429 through a whole round of waits (or the budget is spent)
        self.waited = 0        # seconds waited for 429s so far, this run
        self.spent = False     # waited >= budget: limited stays set

    def get_json(self, url, params=None, **kw):
        for wait in (*self.waits, None):
            retries = self.retries
            if self.limited:
                self.retries = 0   # one try: no Retry-After wait inside Http.request either
            try:
                answer = super().get_json(url, params, **kw)
                if not isinstance(answer, dict):
                    raise HttpError(url, None, f"回應不是 JSON 物件（{type(answer).__name__}）", kind="bad_body")
            except HttpError as e:
                if e.status != 429 or wait is None or self.limited:
                    if e.status == 429 and not self.limited:
                        self.limited = True
                        log.error("Steam still asks us to slow down after waiting %d minutes; "
                                  "not waiting for the requests after this one", sum(self.waits) // 60)
                    raise
                log.warning("Steam asked us to slow down; waiting %ds", wait)
                self.sleep(wait)
                self.waited += wait
                if self.waited >= self.budget and not self.spent:
                    self.spent = self.limited = True
                    log.error("waited %d minutes for Steam's rate limit in this run; not waiting any more",
                              self.waited // 60)
            else:
                self.limited = self.spent
                return answer
            finally:
                self.retries = retries


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record(folder: Path, deal, now: int) -> bool:
    """Append a point if the price changed. True when the file was written."""
    appid = str(deal.extra.get("steam_appid") or deal.id)
    if not appid.isdigit():
        return False  # a package or bundle: the shared data is per game
    appid = int(appid)
    path = folder / f"{appid}.json"
    data = load(path) or {"format": FORMAT, "appid": appid, "points": []}
    point = [now, deal.price_final, deal.price_original, deal.discount_pct]
    last = data["points"][-1] if data["points"] else None
    data["title"] = deal.title
    data["currency"] = deal.currency
    if last and last[1:] == point[1:]:
        return False
    data["points"].append(point)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return True


def mark_saved() -> None:
    """Tell the workflow the data folder is whole (every file and the index written), so the
    Commit step may run even when this run ends up marked failed. A crash before this point
    leaves saved unset and nothing is committed."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("saved=true\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--cc", default="tw")
    ap.add_argument("--max-pages", type=int, default=400, help="100 games per page")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    folder = args.data / "steam" / args.cc
    folder.mkdir(parents=True, exist_ok=True)
    index_path = args.data / "steam" / f"{args.cc}-index.json"
    index = load(index_path)
    now = int(time.time())

    # One PatientHttp for the whole run (the search and the lookup below): its `limited` state is shared.
    ctx = Context(PatientHttp(), Store(":memory:"), {})
    cfg = {"cc": args.cc, "language": "english", "params": {"specials": 1},
           "pages": args.max_pages, "page_size": 100, "only_discounted": True,
           "bundles": False}  # the shared data is per app id; bundles have none
    # A search page that still fails after the retries (an empty answer from a busy Steam) is
    # skipped, so one bad page does not throw away the whole run.
    search = SteamSearch("collector", {**cfg, "skip_failed_pages": True}, ctx)
    # Only games: the shared data is per app id, so packages and bundles ("sub1", "bundle2") are left out
    # even if the source ever returns them.
    on_sale = [d for d in search.fetch() if d.extra.get("steam_appid")]
    if search.failed_pages:
        log.error("%d of %d search pages failed and were skipped: %s", len(search.failed_pages),
                  search.pages_done, ", ".join(str(p + 1) for p in search.failed_pages[:50]))
    if search.failed_batches:
        log.error("%d of %d store item batches failed and were skipped", len(search.failed_batches),
                  search.batches_done)
    if not on_sale:
        log.error("Steam returned no discounted games; not touching the data")
        return 1
    log.info("%d games on sale", len(on_sale))

    # games that were on sale last time but no longer show up: look them up again
    # (this also covers the games on a skipped page or batch: looked up one by one instead)
    current = {int(d.extra.get("steam_appid") or d.id) for d in on_sale}
    gone = [a for a in index.get("on_sale", []) if a not in current]
    lookup = SteamApps("collector", {**cfg, "appids": gone, "only_discounted": False, "skip_failed_pages": True}, ctx)
    ended = lookup.fetch() if gone else []
    log.info("%d left the sale list, %d found again", len(gone), len(ended))
    # still discounted (their search page was skipped): keep them in the index to check next time
    current |= {int(d.extra.get("steam_appid") or d.id) for d in ended if d.discount_pct > 0}
    if lookup.failed_batches:
        log.error("%d of %d batches looking up the games that left the sale list failed",
                  len(lookup.failed_batches), lookup.batches_done)
        found = {int(d.extra.get("steam_appid") or d.id) for d in ended}
        current |= {a for a in gone if a not in found}  # look them up again next time

    written = sum(record(folder, d, now) for d in on_sale + ended)
    index_path.write_text(json.dumps({"format": FORMAT, "cc": args.cc, "updated": now,
                                      "on_sale": sorted(current)}, separators=(",", ":")), encoding="utf-8")
    log.info("%d files changed", written)
    mark_saved()
    if search.stopped or lookup.stopped:
        log.error("%d requests in a row failed (search pages or store item batches), so the rest were "
                  "not asked for; the data collected is saved, but this run counts as failed",
                  SteamSearch.MAX_FAILED_IN_A_ROW)
        return 1
    failed = len(search.failed_pages) + len(search.failed_batches) + len(lookup.failed_batches)
    tried = search.pages_done + search.batches_done + lookup.batches_done
    if tried and failed / tried > MAX_FAILED_SHARE:
        log.error("more than %d%% of the requests (search pages and store item batches) failed; the data "
                  "collected is saved, but this run counts as failed", MAX_FAILED_SHARE * 100)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
