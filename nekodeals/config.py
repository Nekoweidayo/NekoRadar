"""Load and validate config.toml into ready-to-use objects."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import registry
from .rules import Rule, RuleError

DEFAULT_SETTINGS: dict[str, Any] = {
    "interval_minutes": 360,
    "request_interval_seconds": 1.5,
    "default_notify": ["console"],
    "data_dir": "data",
    "plugins_dir": "plugins",
    "log_level": "INFO",
    "quiet_hours": "",            # e.g. "23:00-08:00": hold notifications until it ends
    "ignore": [],                 # deal keys, e.g. "steam:570" / "epic:<ns>:<id>"
    "ignore_title_regex": "",
    "auto_claim_steam": False,    # add free-to-keep Steam giveaways to the signed-in account
    "shared_history": True,       # download the project's shared Steam price history (read-only)
    "shared_history_url": "",     # empty = the project's own price-data branch
    "history_cc": "tw",           # region of the shared / IsThereAnyDeal history
}


class ConfigError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("設定檔有問題：\n  - " + "\n  - ".join(problems))
        self.problems = problems


@dataclass
class Config:
    path: Path
    settings: dict[str, Any]
    sources: dict[str, dict[str, Any]]
    notifiers: dict[str, dict[str, Any]]
    rules: list[Rule] = field(default_factory=list)

    @property
    def base(self) -> Path:
        return self.path.parent

    def resolve(self, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else self.base / q


def parse_quiet_hours(text: str) -> tuple[int, int] | None:
    if not text:
        return None
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", text)
    if not m:
        raise ValueError(f"quiet_hours 格式應為 HH:MM-HH:MM：{text!r}")
    a, b, c, d = map(int, m.groups())
    return a * 60 + b, c * 60 + d


def load(path: Path | str) -> Config:
    path = Path(path).resolve()
    if not path.exists():
        raise ConfigError([f"找不到設定檔 {path}，先執行 `python -m nekodeals init`"])
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError([f"TOML 語法錯誤：{e}"]) from None

    problems: list[str] = []
    settings = {**DEFAULT_SETTINGS, **raw.get("settings", {})}
    try:
        parse_quiet_hours(settings["quiet_hours"])
    except ValueError as e:
        problems.append(str(e))
    if settings["ignore_title_regex"]:
        try:
            re.compile(settings["ignore_title_regex"])
        except re.error as e:
            problems.append(f"ignore_title_regex 無效：{e}")
    if isinstance(settings["default_notify"], str):
        settings["default_notify"] = [settings["default_notify"]]
    for key, low in (("interval_minutes", 15), ("request_interval_seconds", 0.5)):
        try:
            settings[key] = max(low, float(settings[key]))
        except (TypeError, ValueError):
            problems.append(f"{key} 必須是數字（目前是 {settings[key]!r}）")
            settings[key] = DEFAULT_SETTINGS[key]

    cfg = Config(path, settings, {}, {})
    registry.load_builtins()
    registry.load_plugins(cfg.resolve(settings["plugins_dir"]))

    for name, s in (raw.get("sources") or {}).items():
        if not isinstance(s, dict) or "type" not in s:
            problems.append(f"來源「{name}」缺少 type")
        elif s["type"] not in registry.SOURCES:
            problems.append(f"來源「{name}」的 type 不存在：{s['type']}（可用：{', '.join(sorted(registry.SOURCES))}）")
        else:
            cfg.sources[name] = s

    for name, n in (raw.get("notifiers") or {}).items():
        if not isinstance(n, dict) or "type" not in n:
            problems.append(f"通知「{name}」缺少 type")
        elif n["type"] not in registry.NOTIFIERS:
            problems.append(f"通知「{name}」的 type 不存在：{n['type']}（可用：{', '.join(sorted(registry.NOTIFIERS))}）")
        else:
            cfg.notifiers[name] = n
    if "console" not in cfg.notifiers:
        cfg.notifiers["console"] = {"type": "console"}

    seen = set()
    for r in raw.get("rules") or []:
        try:
            rule = Rule.from_config(r)
        except RuleError as e:
            problems.append(str(e))
            continue
        if rule.name in seen:
            problems.append(f"規則名稱重複：{rule.name}")
        seen.add(rule.name)
        for s in rule.sources:
            if s not in cfg.sources:
                problems.append(f"規則「{rule.name}」指定的來源不存在：{s}")
        for n in rule.notify or settings["default_notify"]:
            if n not in cfg.notifiers:
                problems.append(f"規則「{rule.name}」指定的通知不存在：{n}")
        cfg.rules.append(rule)

    if problems:
        raise ConfigError(problems)
    cfg.rules.sort(key=lambda r: -r.priority)
    return cfg
