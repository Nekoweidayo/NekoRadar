"""What the "立即檢查" bar is told while a scan runs: one place that defines the shape and the math."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class ScanProgress:
    started: float                  # when the scan started (time.time())
    updated: float = 0.0            # when the last event came in
    text: str = "準備中…"          # what it does now: "讀取遊戲資料 8/20"
    name: str = ""                  # which source; empty before the first one and while finishing
    index: int = 0                  # that source is number index+1 ...
    count: int = 0                  # ... of count (0: not known yet)
    fraction: float = 0.0           # of that source, 0..1
    estimate: float | None = None   # seconds the same sources took last time
    note: str = ""                  # why it waits: "Steam 沒有回應"
    retry: str = ""                 # which retry: "第 2/3 次"
    until: float | None = None      # when that retry starts; the UI counts down to it
    finishing: bool = False         # past the sources: rules and notifications

    def __post_init__(self) -> None:
        self.updated = self.updated or self.started

    @property
    def percent(self) -> int | None:
        """Whole scan 0..100; None while not known (before the first source)."""
        if not self.count:
            return None
        return max(0, min(100, int(100 * (self.index + self.fraction) / self.count)))

    def apply(self, stage: str, info: dict[str, Any], now: float) -> bool:
        """Take one engine event (source / step / wait / finish). False: nothing to show for it."""
        if stage in ("source", "step", "wait"):
            self.name = info.get("name", self.name)
            self.index = info.get("index", self.index)
            self.count = info.get("count", self.count)
            self.estimate = info.get("estimate", self.estimate)
        if stage in ("source", "step"):
            self.text = info.get("text", "")
            if info.get("fraction") is not None:
                self.fraction = float(info["fraction"])
            self.note, self.retry, self.until = "", "", None
        elif stage == "wait":
            self.note = info.get("reason", "")
            self.retry = f"第 {info['attempt']}/{info['tries']} 次" if info.get("tries") else ""
            self.until = now + float(info.get("secs") or 0)
        elif stage == "finish":
            self.name, self.text, self.finishing = "", info.get("text", ""), True
            self.note, self.retry, self.until = "", "", None
            if self.count:
                self.index, self.fraction = self.count - 1, 1.0
        else:
            return False
        self.updated = now
        return True

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "percent": self.percent}
