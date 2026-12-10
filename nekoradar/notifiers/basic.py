"""Console, file, generic webhook and external command notifiers."""
from __future__ import annotations

import sys

import json
import subprocess
import time
from pathlib import Path

from ..registry import notifier
from . import Notifier, PartialSend


@notifier("console")
class Console(Notifier):
    label = "主控台"
    advanced = True
    schema = [{"key": "template", "label": "內容格式", "type": "textarea", "help": "可用 {title} 名稱、{off_text} 折扣或「免費」、{price_text} 價格、{original_text} 原價、{ends_hint} 結束時間、{url} 連結"}]

    def send(self, rule, items, template=""):
        if sys.stdout is None:  # the windowed exe has no console: this is not a delivered notice
            raise RuntimeError("沒有主控台可以顯示，請改用 Windows 通知")
        print(f"\n== {rule}：{len(items)} 筆 ==")
        for v in items:
            print(self.text(v, template))


@notifier("file")
class File(Notifier):
    """Append to a file: format = "jsonl" (one deal per line) or "text"."""
    label = "寫入檔案"
    advanced = True
    defaults = {"path": "data/notifications.log", "format": "text"}
    schema = [{"key": "path", "label": "檔案路徑", "type": "text"},
              {"key": "format", "label": "格式", "type": "select", "options": ["text", "jsonl"]}, {"key": "template", "label": "內容格式", "type": "textarea", "help": "可用 {title} 名稱、{off_text} 折扣或「免費」、{price_text} 價格、{original_text} 原價、{ends_hint} 結束時間、{url} 連結"}]

    def send(self, rule, items, template=""):
        path = Path(self.cfg["path"])
        if not path.is_absolute():
            path = self.base / path
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with path.open("a", encoding="utf-8") as f:
            for v in items:
                if self.cfg["format"] == "jsonl":
                    f.write(json.dumps({"time": stamp, **v}, ensure_ascii=False, default=str) + "\n")
                else:
                    f.write(f"[{stamp}] {self.text(v, template)}\n")


@notifier("webhook")
class Webhook(Notifier):
    """POST JSON {"rule", "deals": [...]} to any URL (Home Assistant, n8n, ntfy...).
    With `body_template`, POSTs that rendered text per deal instead."""
    label = "Webhook（自訂）"
    advanced = True
    defaults = {"url": "", "headers": {}, "body_template": ""}
    schema = [{"key": "url", "label": "網址", "type": "secret"},
              {"key": "headers", "label": "HTTP 標頭", "type": "kv"},
              {"key": "body_template", "label": "改送純文字", "type": "textarea",
               "help": "留空＝送 JSON；填了就每筆送一次這段文字（ntfy 等服務可用）"}]

    def send(self, rule, items, template=""):
        url = self.cfg["url"]
        if not url:
            raise ValueError(f"通知「{self.name}」沒有設定 url")
        if self.cfg["body_template"]:
            for i, v in enumerate(items):
                body = self.text(v, self.cfg["body_template"]).encode("utf-8")
                try:
                    self.http.request(url, method="POST", data=body,
                                      headers={"Content-Type": "text/plain; charset=utf-8", **self.cfg["headers"]})
                except Exception as e:
                    raise PartialSend.after(i, 1, e) from e  # the first i already arrived
        else:
            self.http.post_json(url, {"rule": rule, "deals": items}, headers=self.cfg["headers"])


@notifier("command")
class Command(Notifier):
    """Run your own program; it gets {"rule", "deals"} as JSON on stdin."""
    label = "執行程式"
    advanced = True
    defaults = {"args": [], "timeout": 60}
    schema = [{"key": "args", "label": "指令與參數", "type": "list", "help": "例如 python, C:\\my\\script.py"},
              {"key": "timeout", "label": "逾時（秒）", "type": "number"}]

    def send(self, rule, items, template=""):
        args = self.cfg["args"]
        if not args:
            raise ValueError(f"通知「{self.name}」沒有設定 args")
        payload = json.dumps({"rule": rule, "deals": items}, ensure_ascii=False, default=str)
        result = subprocess.run(args, input=payload.encode("utf-8"), capture_output=True,
                                timeout=float(self.cfg["timeout"]))
        if result.returncode != 0:
            raise RuntimeError(f"指令回傳 {result.returncode}：{result.stderr.decode(errors='replace')[:300]}")

