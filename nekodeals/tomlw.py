"""Minimal TOML writer for the config shape NekoDeals uses (tomllib only reads)."""
from __future__ import annotations

import math
import re
from typing import Any

_BARE = re.compile(r"[A-Za-z0-9_-]+")


def _key(k: str) -> str:
    return k if _BARE.fullmatch(k) else _str(k)


def _str(s: str) -> str:
    out = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    out = "".join(c if ord(c) >= 0x20 or c in "\\" else f"\\u{ord(c):04x}" for c in out)
    return f'"{out}"'


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            raise ValueError("TOML 不支援 NaN/Inf")
        return repr(v)
    if isinstance(v, str):
        return _str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_key(k)} = {_value(x)}" for k, x in v.items() if x is not None) + " }" \
            if v else "{}"
    raise TypeError(f"無法寫入 TOML 的值：{type(v).__name__}")


def _body(d: dict[str, Any]) -> list[str]:
    return [f"{_key(k)} = {_value(v)}" for k, v in d.items() if v is not None]


def dumps(cfg: dict[str, Any], header: str = "") -> str:
    lines: list[str] = [header.rstrip()] if header else []
    scalars = {k: v for k, v in cfg.items() if not isinstance(v, dict) and k != "rules"}
    lines += _body(scalars)
    for section in ("settings",):
        if isinstance(cfg.get(section), dict):
            lines += ["", f"[{section}]", *_body(cfg[section])]
    for group in ("sources", "notifiers"):
        for name, table in (cfg.get(group) or {}).items():
            lines += ["", f"[{group}.{_key(name)}]", *_body(table)]
    for k, v in cfg.items():
        if isinstance(v, dict) and k not in ("settings", "sources", "notifiers"):
            lines += ["", f"[{_key(k)}]", *_body(v)]
    for rule in cfg.get("rules") or []:
        lines += ["", "[[rules]]", *_body(rule)]
    return "\n".join(lines).lstrip("\n") + "\n"
