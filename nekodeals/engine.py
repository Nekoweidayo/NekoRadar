"""One scan: fetch sources, store deals, match rules, send notifications."""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from . import registry
from .config import Config, parse_quiet_hours
from .models import Deal
from .net import Http
from .rules import RuleError, sort_values
from .sources import Context, Source
from .store import Store

log = logging.getLogger("nekodeals")


@dataclass
class ScanReport:
    fetched: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    matched: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    sent: dict[str, int] = field(default_factory=dict)
    held: bool = False


class App:
    def __init__(self, config: Config, http: Http | None = None, store: Store | None = None):
        self.config = config
        s = config.settings
        self.http = http or Http(min_interval=float(s["request_interval_seconds"]))
        self.store = store or Store(config.resolve(s["data_dir"]) / "nekodeals.db")
        self.ctx = Context(self.http, self.store, s)
        self.sources: dict[str, Source] = {
            name: registry.SOURCES[c["type"]](name, c, self.ctx)
            for name, c in config.sources.items() if c.get("enabled", True)}
        self.notifiers = {name: registry.NOTIFIERS[c["type"]](name, c, self.http, config.base)
                          for name, c in config.notifiers.items() if c.get("enabled", True)}

    # ------------------------------------------------------------ helpers
    def due(self, name: str, now: float) -> bool:
        last = self.store.get(f"last_run:{name}") or 0
        return now - last >= self.sources[name].interval_minutes * 60

    def next_due_in(self, now: float) -> float:
        waits = [max(0.0, (self.store.get(f"last_run:{n}") or 0) + s.interval_minutes * 60 - now)
                 for n, s in self.sources.items()]
        return min(waits) if waits else 3600

    def in_quiet_hours(self, now: float) -> bool:
        span = parse_quiet_hours(self.config.settings["quiet_hours"])
        if not span:
            return False
        t = datetime.fromtimestamp(now)
        m = t.hour * 60 + t.minute
        a, b = span
        return a <= m < b if a <= b else (m >= a or m < b)

    def ignored(self, deal: Deal) -> bool:
        s = self.config.settings
        if deal.key in s["ignore"]:
            return True
        rx = s["ignore_title_regex"]
        return bool(rx and re.search(rx, deal.title, re.IGNORECASE))

    def values(self, deal: Deal) -> dict[str, Any]:
        v = deal.fields()
        history = self.store.price_history(deal.key)
        prices = [h["price_final"] for h in history if h["price_final"] is not None]
        v["history_low"] = min(prices) if prices else None
        v["history_points"] = len(history)
        # Only meaningful once this PC has seen the price change at least once.
        v["at_history_low"] = (len(prices) > 1 and deal.price_final is not None
                               and deal.price_final <= min(prices))
        return v

    # ------------------------------------------------------------ scan
    def scan(self, only: list[str] | None = None, only_due: bool = False, dry_run: bool = False,
             now: float | None = None, progress: Callable[[str, dict], None] | None = None) -> ScanReport:
        now = time.time() if now is None else now
        report = ScanReport()
        progress = progress or (lambda stage, info: None)
        fresh: list[Deal] = []
        for name, src in self.sources.items():
            if only and name not in only:
                continue
            if only_due and not self.due(name, now):
                report.skipped.append(name)
                continue
            progress("source", {"name": name})
            try:
                deals = src.fetch()
                for d in deals:
                    d.source = name
                self.store.save_deals(name, deals, int(now))
                self.store.put(f"last_run:{name}", now)
                report.fetched[name] = len(deals)
                fresh += deals
                log.info("來源 %s：%d 筆", name, len(deals))
                self.store.log_event("info", "source", f"檢查「{name}」：找到 {len(deals)} 款")
            except Exception as e:
                report.errors[name] = f"{type(e).__name__}: {e}"
                log.warning("來源 %s 失敗：%s", name, e)
                self.store.log_event("error", "source", f"檢查「{name}」失敗：{e}")
                log.debug("trace", exc_info=True)

        fresh = [d for d in fresh if not self.ignored(d)]
        held = not dry_run and self.in_quiet_hours(now)
        report.held = held
        claimed: set[str] = set()
        cache = {d.key: self.values(d) for d in fresh}
        for rule in self.config.rules:
            if not rule.enabled:
                continue
            hits = []
            for d in fresh:
                if d.key in claimed:
                    continue
                try:
                    if rule.matches(d, cache[d.key]):
                        hits.append(d)
                except (RuleError, TypeError, ValueError, ZeroDivisionError) as e:
                    report.errors[f"rule:{rule.name}"] = str(e)
                    self.store.log_event("error", "rule", f"規則「{rule.name}」有錯誤：{e}")
                    hits = []
                    break
            if rule.stop:
                claimed.update(d.key for d in hits)
            new = [d for d in hits
                   if dry_run or self.store.should_notify(rule.name, rule.renotify, rule.cooldown_hours, d, int(now))]
            items = sort_values([{**cache[d.key], "rule": rule.name} for d in new], rule.sort)
            if rule.limit:
                items = items[:rule.limit]
            if not items:
                continue
            report.matched[rule.name] = items
            if dry_run or held:
                continue
            ok = 0
            for n in rule.notify or self.config.settings["default_notify"]:
                notifier = self.notifiers.get(n)
                if notifier is None:
                    continue
                try:
                    notifier.send(rule.name, items, rule.template)
                    ok += 1
                except Exception as e:
                    report.errors[f"notify:{n}"] = f"{type(e).__name__}: {e}"
                    log.warning("通知 %s 失敗：%s", n, e)
                    self.store.log_event("error", "notify", f"用「{n}」通知失敗：{e}")
            if ok:
                by_key = {d.key: d for d in new}
                for v in items:
                    self.store.mark_notified(rule.name, by_key[v["key"]], int(now))
                report.sent[rule.name] = len(items)
                self.store.log_event("info", "notify", f"「{rule.name}」通知了 {len(items)} 款",
                                     [{"key": v["key"], "title": v["title"], "url": v["url"],
                                       "discount_pct": v["discount_pct"], "price_text": v["price_text"]}
                                      for v in items])
        progress("done", {})
        return report
