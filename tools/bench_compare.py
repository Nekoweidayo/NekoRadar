"""Compare versions of NekoRadar on the same data: tools/bench_backend.py and tools/bench_ui.py,
the versions taking turns, several rounds.

usage: python tools/bench_compare.py <name>=<repo> [<name>=<repo> ...] [--lines 5000,10000]
       [--rounds 3] [--out <folder>] [--old] [--no-ui]

e.g.   git worktree add %TEMP%\\nekoradar-main main
       python tools/bench_compare.py main=%TEMP%\\nekoradar-main branch=.

--out    where the data and summary go (default %TEMP%\\nekoradar-bench; keep it outside the repo)
--old    every log line written as old data (no check numbers), see bench_backend.py
--no-ui  only the backend (no Playwright needed)

Writes <out>/summary.json and prints a table: for each number, the median of the rounds and the
range 最小～最大 over the rounds (each round's number is itself the median of 15 calls).
"""
from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def option(name, default):
    if name in sys.argv:
        return sys.argv[sys.argv.index(name) + 1]
    return default


def last_json(text):
    for line in reversed(text.splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    raise SystemExit(f"no result:\n{text}")


def run(*cmd):
    done = subprocess.run([sys.executable, *map(str, cmd)], capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise SystemExit(f"{cmd[0]} failed:\n{done.stdout}\n{done.stderr}")
    return done.stdout


versions = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a and not a.startswith("--"))
if not versions:
    sys.exit(__doc__)
lines = [int(n) for n in option("--lines", "5000,10000").split(",")]
rounds = int(option("--rounds", "3"))
out = Path(option("--out", Path(os.environ.get("TEMP", tempfile.gettempdir())) / "nekoradar-bench"))
out.mkdir(parents=True, exist_ok=True)
old = ["--old"] if "--old" in sys.argv else []

res = {}
for n in lines:
    for rnd in range(rounds):
        for name, repo in versions.items():
            data = out / f"bench-{name}-{n}.json"
            run(HERE / "bench_backend.py", repo, data, n, *old)
            for k, x in json.loads(data.read_text(encoding="utf-8"))["backend"].items():
                res.setdefault(f"backend/{n}/{k}", {}).setdefault(name, []).append(x["ms"])
            if "--no-ui" not in sys.argv:
                ui = last_json(run(HERE / "bench_ui.py", repo, data, 10, "--only-all"))
                if ui.pop("errors", None):
                    print("errors in the page:", name, file=sys.stderr)
                for k, x in ui.items():
                    for kk, xx in (x.items() if isinstance(x, dict) else [("", x)]):
                        if isinstance(xx, (int, float)):
                            res.setdefault(f"ui/{n}/{k}{'.' + kk if kk else ''}", {}).setdefault(name, []).append(xx)
            print(f"{n} lines, round {rnd + 1}, {name}: done", flush=True)

summary = {k: {name: {"median": round(statistics.median(v), 2), "min": round(min(v), 2), "max": round(max(v), 2), "runs": v}
               for name, v in by.items()} for k, by in res.items()}
(out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
names = list(versions)
print("\n| | " + " | ".join(names) + " |\n|---|" + "---|" * len(names))
for k, by in summary.items():
    print(f"| {k} | " + " | ".join(f"{by[n]['median']:g}（{by[n]['min']:g}～{by[n]['max']:g}）" if n in by else "—" for n in names) + " |")
print(f"\n{out / 'summary.json'}")
