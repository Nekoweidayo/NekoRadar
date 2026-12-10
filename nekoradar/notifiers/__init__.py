"""Notification channels. Each `[notifiers.<name>]` becomes one Notifier."""
from __future__ import annotations

import logging
import string
from pathlib import Path
from typing import Any

DEFAULT_TEMPLATE = "【{store}】{title}  {off_text}  {price_text}（原價 {original_text}）{ends_hint}\n{url}"


class _Blank(dict):
    def __missing__(self, key):
        return ""


class _SafeFormatter(string.Formatter):
    """str.format without attribute/index access, missing fields become ''."""

    def get_field(self, field_name, args, kwargs):
        if "." in field_name or "[" in field_name:
            raise ValueError(f"模板欄位不支援 . 或 []：{field_name}")
        return kwargs[field_name], field_name


_FMT = _SafeFormatter()


def render(template: str, values: dict[str, Any]) -> str:
    v = _Blank(values)
    if "ends_hint" not in v:
        v["ends_hint"] = f"  截止 {values['ends_text']}" if values.get("ends_text") else ""
        if values.get("upcoming"):
            v["ends_hint"] = f"  {values.get('starts_text', '')} 開始"
    if "off_text" not in v:  # "-75%", or "免費" / "即將免費" for giveaways
        free = values.get("price_final") == 0
        v["off_text"] = ("即將免費" if values.get("upcoming") else "免費") if free else f"-{values.get('discount_pct', 0)}%"
    v["rule"] = values.get("rule", "")
    try:
        return _FMT.vformat(template, (), v)
    except (ValueError, KeyError, IndexError) as e:
        return f"[模板錯誤：{e}] {values.get('title', '')} {values.get('url', '')}"


def maybe_sent(e: BaseException) -> bool:
    """A send that failed after it may already have arrived (net.HttpError.maybe_sent: a POST
    timed out or the connection broke after sending). It must not be sent again."""
    return bool(getattr(e, "maybe_sent", False))


class PartialSend(Exception):
    """Raised when the first `sent` items went out before a later part failed."""

    def __init__(self, sent: int, cause: Exception):
        super().__init__(str(cause))
        self.sent, self.cause = sent, cause

    @staticmethod
    def after(sent: int, size: int, cause: Exception) -> Exception:
        """What to raise when the part after the first `sent` items (`size` of them) failed.
        If that part may have arrived anyway (cause.maybe_sent: a POST timed out), count it as sent
        so it is never sent twice. Nothing sent: the cause itself."""
        if maybe_sent(cause):
            sent += size
        return PartialSend(sent, cause) if sent else cause


class Notifier:
    # batch = True: the engine collects everything from one scan and calls
    # send_batch once (one Windows notification per check instead of many).
    batch = False

    def send_batch(self, groups: list[tuple[str, list[dict[str, Any]], str]]) -> None:
        for rule, items, template in groups:
            self.send(rule, items, template)

    type_name = "base"
    label = ""
    advanced = False   # True: not offered when adding a notifier in the app (config file only)
    defaults: dict[str, Any] = {}
    schema: list[dict[str, Any]] = []

    def __init__(self, name: str, cfg: dict[str, Any], http, base: Path | None = None):
        self.base = base or Path.cwd()   # folder that relative paths are resolved against
        self.name = name
        self.cfg = {**self.defaults, **cfg}
        self.http = http
        self.log = logging.getLogger(f"nekoradar.notify.{name}")

    def text(self, values: dict[str, Any], template: str = "") -> str:
        return render(template or self.cfg.get("template") or DEFAULT_TEMPLATE, values)

    def send(self, rule: str, items: list[dict[str, Any]], template: str = "") -> None:
        """items: deal field dicts (see Deal.fields), with 'rule' added. Three outcomes:
        - returns: everything arrived;
        - raises PartialSend(sent, cause): the first `sent` items arrived (or may have: see
          PartialSend.after), the rest did not and will be sent at the next check;
        - raises any other exception: nothing arrived, and it will be sent at the next check,
          unless maybe_sent(e) says it may have arrived anyway; then it is never sent again."""
        raise NotImplementedError


from . import basic, discord, toast  # noqa: E402,F401
