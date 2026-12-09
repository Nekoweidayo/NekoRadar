"""What the "立即檢查" bar is told while a scan runs: one place that defines the shape and the math."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class ScanProgress:
    started: float                  # when the scan started (time.time())
    updated: float = 0.0            # when the last event came in
    text: str = ""                  # what it does now: "讀取遊戲資料，第 2/3 批"
    name: str = ""                  # which source; empty before the first one and while finishing
    store: str = ""                 # who that source talks to: "Steam"
    index: int = 0                  # that source is number index+1 ...
    count: int = 0                  # ... of count (0: not known yet)
    fraction: float = 0.0           # of that source, 0..1
    estimate: float | None = None   # seconds the same sources took last time
    note: str = ""                  # why it waits: "Steam 伺服器忙線中"
    detail: str = ""                # the same for a tooltip: "HTTP 503"
    advice: str = ""                # what the user should do: "不用做任何事"
    retry: str = ""                 # which retry: "第 2/3 次"
    attempt: int = 0                # retries so far for the current step (kept after the countdown)
    tries: int = 0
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
            self.store = info.get("store", self.store)
        if stage in ("source", "step"):
            self.text = info.get("text", "")
            if info.get("fraction") is not None:
                self.fraction = float(info["fraction"])
            self._clear_wait()
        elif stage == "wait":
            self.note, self.detail = info.get("reason", ""), info.get("detail", "")
            self.advice = info.get("advice", "")
            self.attempt, self.tries = int(info.get("attempt") or 0), int(info.get("tries") or 0)
            self.retry = f"第 {self.attempt}/{self.tries} 次" if self.tries else ""
            self.until = now + float(info.get("secs") or 0)
        elif stage == "finish":
            self.name, self.text, self.finishing = "", info.get("text", ""), True
            self._clear_wait()
            if self.count:
                self.index, self.fraction = self.count - 1, 1.0
        else:
            return False
        self.updated = now
        return True

    def _clear_wait(self) -> None:
        self.note, self.detail, self.advice, self.retry, self.until = "", "", "", "", None
        self.attempt, self.tries = 0, 0

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "percent": self.percent}
