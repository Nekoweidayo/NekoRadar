"""The progress line the window shows (app.js progressMessage), run in Node when it is installed.

Every state says who is slow or refusing, why, what NekoRadar does about it and whether the user
needs to do anything; never the vague 「還在等」 the old wording used."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "nekoradar" / "gui" / "web" / "app.js"
NODE = shutil.which("node")


def _function(src: str, start: str) -> str:
    i = src.index(start)
    depth, j = 0, src.index("{", i)
    for j in range(j, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    raise ValueError(start)


def messages(cases: list[tuple[dict, float]]) -> list[dict]:
    src = APP_JS.read_text(encoding="utf-8")
    code = "\n".join([
        re.search(r"^const pad = .*$", src, re.M).group(0),
        re.search(r"^const dur = .*$", src, re.M).group(0),
        _function(src, "function progressMessage("),
        f"const cases = {json.dumps(cases, ensure_ascii=False)};",
        "process.stdout.write(JSON.stringify(cases.map(([p, t]) => progressMessage(p, t))));",
    ])
    out = subprocess.run([NODE, "-e", code], capture_output=True, check=True)
    return json.loads(out.stdout.decode("utf-8"))


STEAM = {"name": "Steam 特價", "index": 0, "count": 2, "store": "Steam", "started": 1000, "updated": 1000}


@unittest.skipUnless(NODE, "Node.js is not installed")
class ProgressText(unittest.TestCase):
    def one(self, p, t=1010):
        return messages([({**STEAM, **p}, t)])[0]

    def test_busy_server_counts_down_and_needs_nothing(self):
        m = self.one({"note": "Steam 伺服器忙線中", "detail": "HTTP 503", "advice": "不用做任何事",
                      "attempt": 2, "tries": 3, "until": 1022})
        self.assertEqual(m["what"], "Steam 伺服器忙線中。NekoRadar 會在 12 秒後自動重試（第 2/3 次），不用做任何事")
        self.assertEqual(m["detail"], "HTTP 503")
        self.assertTrue(m["waiting"])

    def test_rate_limit(self):
        m = self.one({"note": "Steam 限制了短時間內的查詢次數", "advice": "不用做任何事",
                      "attempt": 1, "tries": 3, "until": 1040})
        self.assertEqual(m["what"], "Steam 限制了短時間內的查詢次數。NekoRadar 會在 30 秒後自動重試（第 1/3 次），不用做任何事")

    def test_no_connection_asks_to_check_the_network(self):
        m = self.one({"note": "連不上 Steam（可能是網路問題）", "advice": "如果一直連不上，請檢查這台電腦的網路",
                      "attempt": 1, "tries": 3, "until": 1015})
        self.assertEqual(m["what"], "連不上 Steam（可能是網路問題）。NekoRadar 會在 5 秒後自動重試（第 1/3 次），"
                                    "如果一直連不上，請檢查這台電腦的網路")

    def test_slow_answer_after_retries(self):
        m = self.one({"note": "Steam 回應很慢（超過 25 秒沒有回應）", "detail": "連線逾時", "advice": "不用做任何事",
                      "attempt": 3, "tries": 3, "until": 1005}, t=1040)
        self.assertEqual(m["what"], "Steam 回應很慢（已等 35 秒），已自動重試 3 次。NekoRadar 會繼續檢查，不用做任何事")
        self.assertEqual(m["detail"], "連線逾時")

    def test_slow_answer_without_retries(self):
        m = self.one({}, t=1030)
        self.assertEqual(m["what"], "Steam 回應很慢（已等 30 秒）。NekoRadar 會繼續檢查，不用做任何事")
        self.assertEqual(m["detail"], "")

    def test_normal_steps(self):
        self.assertEqual(self.one({"text": "讀取遊戲資料，第 2/3 批"})["what"],
                         "正在檢查「Steam 特價」（第 1/2 個來源）：讀取遊戲資料，第 2/3 批")
        self.assertFalse(self.one({"text": "x"})["waiting"])
        self.assertEqual(messages([({"started": 1000, "updated": 1000}, 1001)])[0]["what"], "正在準備檢查")
        self.assertEqual(self.one({"name": "", "finishing": True, "text": ""}, t=1100)["what"], "正在比對提醒規則、送出通知")

    def test_never_says_still_waiting(self):
        states = [({**STEAM, **p}, t) for p, t in [
            ({"note": "Steam 伺服器忙線中", "until": 1020, "attempt": 1, "tries": 3}, 1010),
            ({"note": "Steam 伺服器忙線中", "until": 1005, "attempt": 3, "tries": 3}, 1100),
            ({}, 1100), ({"text": "搜尋特價"}, 1001)]]
        for m in messages(states):
            self.assertNotIn("還在等", m["what"] + m["say"])
            self.assertNotIn("HTTP", m["what"] + m["say"])


class SourceHasNoStillWaiting(unittest.TestCase):
    def test_app_js_and_readme_do_not_say_still_waiting(self):
        root = APP_JS.parents[3]
        for path in (APP_JS, root / "README.md", root / "nekoradar" / "engine.py"):
            self.assertNotIn("還在等", path.read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()
