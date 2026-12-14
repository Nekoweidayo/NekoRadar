"""How long the window's backend calls take, through the real code of one version of NekoRadar.

usage: python tools/bench_backend.py <repo> <out.json> [lines] [--old]

<repo>   the folder of the version to measure (this repo, or another version exported with
         `git worktree add` / `git archive`), so two versions can be compared on the same data
<lines>  how many log lines to write (default 5,000): checks of 5 sources and a notification of
         10 games each, a failed claim now and then, over 52 days
--old    write every line as a version without recorded checks would (no check numbers), to
         measure old data; otherwise the older half is old and the newer half recorded

It runs in a new temporary NEKORADAR_HOME: nothing of the owner's (settings, database, Steam
sign-in) is read or touched. Each call is run once to warm up, then 15 times; out.json gets the
median, min and max in ms and the peak memory of one call, and the data the window would get
(tools/bench_ui.py draws the window from it). Write out.json outside the repo (e.g. %TEMP%).
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from unittest import mock

args = [a for a in sys.argv[1:] if not a.startswith("--")]
if len(args) < 2:
    sys.exit(__doc__)
repo, out = Path(args[0]).resolve(), Path(args[1])
N_EVENTS = int(args[2]) if len(args) > 2 else 5000
ALL_OLD = "--old" in sys.argv
home = Path(tempfile.mkdtemp(prefix="nekoradar-bench-home-"))
os.environ["NEKORADAR_HOME"] = str(home)
os.environ.pop("NEKORADAR_CONFIG", None)
sys.path.insert(0, str(repo))

from nekoradar import local_steam  # noqa: E402

local_steam.detect = lambda *a, **k: {}   # the Steam client on this computer is not looked at

from nekoradar import store as store_mod  # noqa: E402
from nekoradar.gui.api import Api  # noqa: E402
from nekoradar.gui.app import Controller  # noqa: E402
from nekoradar.models import Deal  # noqa: E402

c = Controller(start_hidden=True)
api = Api(c)
s = c.store
NOW = int(time.time())
has_runs = hasattr(s, "check_run") and not ALL_OLD

# 1,000 deals on sale and 3 giveaways
deals = [Deal(store="steam", id=str(10000 + i), title=f"Game {i}", url=f"https://store.steampowered.com/app/{10000 + i}/",
              image="", currency="NT$", price_final=100 + i % 400, price_original=1000, discount_pct=10 + i % 90,
              ends_at=NOW + (1 + i % 9) * 86400, review_pct=50 + i % 50, review_count=100 + i, tags=["動作", f"t{i % 30}"],
              kind=("game", "dlc", "bundle")[i % 3]) for i in range(1000)]
frees = [Deal(store="steam", id=str(900 + i), title=f"Free {i}", url=f"https://store.steampowered.com/app/{900 + i}/",
              currency="NT$", price_final=0, price_original=300, discount_pct=100, free_to_keep=True, ends_at=NOW + 3 * 86400,
              extra={"steam_appid": 900 + i, "steam_packageid": 900 + i}) for i in range(3)]
s.save_deals("Steam 特價", deals, NOW - 600)
s.save_deals("Steam 限時免費", frees, NOW - 600)

SRC = ["Epic 免費遊戲", "Steam 限時免費", "Steam 特價", "Steam 願望清單", "Steam 指定遊戲"]
checks = N_EVENTS // 6
span = 52 * 86400
written = 0
for k in range(checks):
    ts = NOW - 60 - (checks - k) * (span // checks)
    lines = [("info", "source", f"檢查「{n}」：找到 {1000 + k % 7} 款", {"found": 1000 + k % 7, "source": n}) for n in SRC]
    if k % 25 == 0:
        lines.append(("error", "claim", f"自動領取《Free {k % 3}》（Steam）：失敗。Steam 拒絕", [{"key": f"steam:{900 + k % 3}",
                      "title": f"Free {k % 3}", "url": "u", "store": "steam", "result": "failed", "how": "自動", "reason": "Steam 拒絕"}]))
    else:
        lines.append(("info", "notify", "「好評」通知了 10 款", [{"key": f"steam:{10000 + j}", "title": f"Game {j}", "url": "u",
                      "discount_pct": 90} for j in range(k % 50, k % 50 + 10)]))
    with mock.patch.object(store_mod.time, "time", lambda: ts):
        if has_runs and k > checks // 2:
            with s.check_run():
                for line in lines:
                    s.log_event(*line)
        else:
            for line in lines:
                s.log_event(*line)
    written += len(lines)
print("lines written:", written, "| checks recorded:", "newer half" if has_runs else "none")


def bench(fn, n=15):
    fn()   # warm up
    times = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t) * 1000)
    tracemalloc.start()
    fn()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return {"ms": round(statistics.median(times), 2), "min": round(min(times), 2), "max": round(max(times), 2),
            "peak_kb": round(peak / 1024)}


db = next(home.rglob("nekoradar.db"))
ops = {
    "open_db": lambda: store_mod.Store(db).close(),
    "events_all": lambda: api.events(300),
    "deals_1000": lambda: api.deals({"sort": "-discount_pct"}),
}
if hasattr(api, "event_counts"):   # versions with the log's filter
    ops["events_error"] = lambda: api.events(300, "error", "")
    ops["events_search"] = lambda: api.events(300, "all", "Game 12")
    ops["event_counts"] = lambda: api.event_counts("")
    ops["event_counts_search"] = lambda: api.event_counts("Game 12")
if hasattr(api, "attention"):
    ops["attention"] = lambda: api.attention()
result = {name: bench(fn) for name, fn in ops.items()}
print(json.dumps(result, ensure_ascii=False, indent=1))

data = {"info": api.info(), "state": api.state(), "deals": api.deals({"sort": "-discount_pct"}),
        "config": {"config": json.loads(json.dumps(c.raw)), "ui": c.ui},
        "steam_status": {"logged_in": True, "account_name": "x", "steamid": "1", "owned_apps": 1, "lost": None, "auto_claim": True},
        "events": {"all": api.events(300)}, "counts": {}, "attention": {"items": []}, "now": NOW, "backend": result}
if "events_error" in ops:
    data["events"] = {f: api.events(300, f, "") for f in store_mod.EVENT_FILTERS}
    data["counts"] = api.event_counts("")["counts"]
if "attention" in ops:
    data["attention"] = api.attention()
data["info"]["system_accent"] = None
out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
s.close()
shutil.rmtree(home, ignore_errors=True)   # what is still open stays in the temp folder
