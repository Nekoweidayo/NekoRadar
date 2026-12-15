"""Run pieces of the window's app.js in Node, for tests of its pure functions.

Tests that use it skip when Node is not installed (the app itself never needs Node)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "nekoradar" / "gui" / "web" / "app.js"
NODE = shutil.which("node")


def source() -> str:
    return APP_JS.read_text(encoding="utf-8")


def function(name: str, src: str | None = None) -> str:
    """The text of `function name(...) {...}` in app.js, by matching braces."""
    src = src or source()
    i = src.index(f"function {name}(")
    if src[max(0, i - 6):i] == "async ":
        i -= 6
    depth, j = 0, src.index("{", src.index(")", i))
    for j in range(j, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    raise ValueError(name)


def block(start: str, src: str | None = None) -> str:
    """The text from `start` (e.g. "VIEWS.deals = () => {") to its matching closing brace."""
    src = src or source()
    i = src.index(start)
    depth = 0
    for j in range(src.index("{", i), len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1] + ";"
    raise ValueError(start)


def const(name: str, src: str | None = None) -> str:
    """A one-line `const name = ...;` from app.js."""
    return re.search(rf"^const {name} = .*$", src or source(), re.M).group(0)


def call(pieces: list[str], fn: str, cases: list[list]) -> list:
    """fn(*case) for every case, in Node, with the given app.js pieces defined; JSON in and out."""
    code = "\n".join([*pieces, f"const cases = {json.dumps(cases, ensure_ascii=False)};",
                      f"process.stdout.write(JSON.stringify(cases.map((c) => {fn}(...c))));"])
    out = subprocess.run([NODE, "-"], input=code.encode("utf-8"), capture_output=True, check=True)
    return json.loads(out.stdout.decode("utf-8"))


def run(code: str):
    """Run code in Node; it ends by calling done(result) (it may await first). JSON out."""
    code = "\n".join(["const done = (r) => process.stdout.write(JSON.stringify(r));",
                      f"(async () => {{ {code}\n}})().catch((e) => {{ console.error(e); process.exit(1); }});"])
    # through stdin: Windows refuses a command line over 32,767 characters
    out = subprocess.run([NODE, "-"], input=code.encode("utf-8"), capture_output=True)
    if out.returncode:
        raise AssertionError("Node failed:\n" + out.stderr.decode("utf-8", "replace")[-2000:])
    return json.loads(out.stdout.decode("utf-8"))
