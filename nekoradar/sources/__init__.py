"""Deal sources. Each configured `[sources.<name>]` becomes one Source instance."""
from __future__ import annotations

import contextvars
import logging
from dataclasses import dataclass
from typing import Any, Callable

from ..models import Deal
from ..net import Http
from ..store import Store


# Set by the engine around each source's fetch: progress(text, fraction of this source done 0..1 or None).
# A context variable so only the scan thread reports; Context itself is shared by the whole program.
PROGRESS: contextvars.ContextVar[Callable[[str, float | None], None] | None] = \
    contextvars.ContextVar("nekoradar_progress", default=None)


@dataclass
class Context:
    http: Http
    store: Store
    settings: dict[str, Any]


class Source:
    type_name = "base"
    label = ""
    description = ""
    defaults: dict[str, Any] = {}
    hosts: dict[str, str] = {}          # host it asks -> store name the user knows, for "Steam 伺服器忙線中"
    schema: list[dict[str, Any]] = []   # form fields for the UI

    def __init__(self, name: str, cfg: dict[str, Any], ctx: Context):
        self.name = name
        self.cfg = {**self.defaults, **cfg}
        self.ctx = ctx
        self.log = logging.getLogger(f"nekoradar.source.{name}")

    @property
    def interval_minutes(self) -> float:
        try:
            return max(15.0, float(self.cfg.get("interval_minutes") or self.ctx.settings.get("interval_minutes", 360)))
        except (TypeError, ValueError):
            return float(self.ctx.settings.get("interval_minutes", 360))

    def fetch(self) -> list[Deal]:
        raise NotImplementedError

    def step(self, text: str, fraction: float | None = None) -> None:
        """Tell the UI what this source is doing now, e.g. "讀取遊戲資料 3/20"."""
        cb = PROGRESS.get()
        if cb:
            try:
                cb(text, None if fraction is None else max(0.0, min(1.0, fraction)))
            except Exception:
                pass


from . import epic, steam  # noqa: E402,F401  (registers built-in types)
