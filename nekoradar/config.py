"""Load and validate config.toml into ready-to-use objects."""
from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import registry
from .rules import Rule, RuleError

log = logging.getLogger("nekoradar.config")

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
    "auto_claim_epic": False,     # claim free-to-keep Epic giveaways (also needs the in-app consent)
    "shared_history": True,       # download the project's shared Steam price history (read-only)
    "shared_history_url": "",     # empty = the project's own price-data branch
    "history_cc": "tw",           # region of the shared / IsThereAnyDeal history
    "region": "tw",               # store region for the built-in sources (prices, language)
    "sources_off": [],            # built-in sources switched off, by name
    "steam_specials_count": 1000, # how many Steam specials to read, best reviewed first
}
SPECIALS_COUNTS = (200, 500, 1000, 2000)
# Settings older versions wrote that do nothing now (auto_claim_epic_tags: Epic claims every
# 0-yuan giveaway, like Steam). Dropped on load so an old config.toml still loads.
REMOVED_SETTINGS = ("auto_claim_epic_tags",)
MAX_TERMS = 10  # title searches per check, from the rules that name a game

# The sources everyone uses. Their queries are fixed here; the UI only switches them
# on or off. [sources] in config.toml can still add others (or override one by name).
BUILTIN_SOURCES: dict[str, dict[str, Any]] = {
    "Epic 免費遊戲": {"type": "epic_promotions", "interval_minutes": 180,
                    "about": "Epic 每週免費遊戲和下週預告"},
    "Steam 限時免費": {"type": "steam_search", "params": {"specials": 1, "maxprice": "free"},
                     "interval_minutes": 120, "about": "原本要錢、現在可以免費領的 Steam 遊戲"},
    "Steam 特價": {"type": "steam_search", "pages": 20,
                 "params": {"specials": 1, "category1": 998, "sort_by": "Reviews_DESC"},
                 "about": "評價最高的 {count} 款特價遊戲"},
    "Steam 指定遊戲": {"type": "steam_terms",
                    "about": "「名稱包含」規則裡寫的遊戲，直接到 Steam 搜尋，排名再後面也找得到"},
    "Steam 願望清單": {"type": "steam_wishlist", "steamid": "auto",
                    "about": "你願望清單裡正在特價的遊戲（用登入的 Steam 帳號，沒登入就用這台電腦 Steam 用戶端的帳號；願望清單要公開）"},
}
LANG = {"tw": ("tchinese", "zh-Hant"), "hk": ("tchinese", "zh-Hant"), "cn": ("schinese", "zh-CN"),
        "jp": ("japanese", "ja"), "kr": ("koreana", "ko")}


def specials_count(settings: dict[str, Any]) -> int:
    try:
        n = int(settings.get("steam_specials_count") or DEFAULT_SETTINGS["steam_specials_count"])
    except (TypeError, ValueError):
        n = DEFAULT_SETTINGS["steam_specials_count"]
    return max(50, min(3000, n // 50 * 50))


def title_terms(rules: list[dict[str, Any]] | None) -> list[str]:
    """Words from enabled rules' "name contains" conditions, searched on Steam directly."""
    out: list[str] = []
    for r in rules or []:
        if not isinstance(r, dict) or r.get("enabled") is False:
            continue
        for c in r.get("conditions") or []:
            if isinstance(c, dict) and c.get("field") == "title" and c.get("op") == "contains":
                v = str(c.get("value") or "").strip()
                if v and v.lower() not in (t.lower() for t in out):
                    out.append(v)
    return out[:MAX_TERMS]


def builtin_about(name: str, settings: dict[str, Any]) -> str:
    return BUILTIN_SOURCES.get(name, {}).get("about", "").replace("{count}", f"{specials_count(settings):,}")


def builtin_sources(settings: dict[str, Any], rules: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    region = str(settings.get("region") or "tw").lower()
    steam_lang, epic_locale = LANG.get(region, ("english", "en-US"))
    off = set(settings.get("sources_off") or [])
    out = {}
    for name, cfg in BUILTIN_SOURCES.items():
        c = {k: v for k, v in cfg.items() if k != "about"}
        if c["type"] == "epic_promotions":
            c.update(country=region.upper(), locale=epic_locale)
        else:
            c.update(cc=region, language=steam_lang)
        if name == "Steam 特價":
            c["pages"] = specials_count(settings) // 50
        if c["type"] == "steam_terms":
            c["terms"] = title_terms(rules)
        c["enabled"] = name not in off
        c["builtin"] = True
        out[name] = c
    return out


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
    removed: dict[str, Any] = field(default_factory=dict)   # REMOVED_SETTINGS the file still had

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
    if a > 24 or c > 24 or b > 59 or d > 59 or (a == 24 and b) or (c == 24 and d):
        raise ValueError(f"quiet_hours 的時間不正確：{text!r}")
    return a * 60 + b, c * 60 + d


def load(path: Path | str) -> Config:
    path = Path(path).resolve()
    if not path.exists():
        raise ConfigError([f"找不到設定檔 {path}，先執行 `python -m nekoradar init`"])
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
    removed: dict[str, Any] = {}
    for old in REMOVED_SETTINGS:  # settings of older versions: ignored, whatever their value
        if old in settings:
            removed[old] = settings.pop(old)
    if isinstance(removed.get("auto_claim_epic_tags"), list) and removed["auto_claim_epic_tags"]:
        log.info("設定檔的 auto_claim_epic_tags 已不再使用：類型篩選已拿掉，所有 0 元限免都會領")
    if isinstance(settings["default_notify"], str):
        settings["default_notify"] = [settings["default_notify"]]
    for key, low in (("interval_minutes", 15), ("request_interval_seconds", 0.5)):
        try:
            settings[key] = max(low, float(settings[key]))
        except (TypeError, ValueError):
            problems.append(f"{key} 必須是數字（目前是 {settings[key]!r}）")
            settings[key] = DEFAULT_SETTINGS[key]

    cfg = Config(path, settings, {}, {}, removed=removed)
    registry.load_builtins()
    registry.load_plugins(cfg.resolve(settings["plugins_dir"]))

    settings["steam_specials_count"] = specials_count(settings)
    cfg.sources.update(builtin_sources(settings, raw.get("rules")))
    for name, s in (raw.get("sources") or {}).items():
        if name in BUILTIN_SOURCES and isinstance(s, dict):
            if s.get("enabled") is False and name not in settings["sources_off"]:  # older config files
                settings["sources_off"] = [*settings["sources_off"], name]
                cfg.sources[name]["enabled"] = False
            continue  # the query itself is built in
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
