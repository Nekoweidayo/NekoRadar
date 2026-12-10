"""Registries for source types, notifier types and rule-expression functions.

Built-ins and plugins register the same way, so a plugin can add a store,
a notification channel or a helper usable inside rule expressions.
"""
from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Callable

log = logging.getLogger("nekoradar.registry")

SOURCES: dict[str, type] = {}
NOTIFIERS: dict[str, type] = {}
FUNCTIONS: dict[str, Callable] = {}
CLAIM_LABELS: dict[str, object] = {}   # store -> its labeler for the auto-claim kind choice (claim_filter)


def source(type_name: str):
    def deco(cls):
        SOURCES[type_name] = cls
        cls.type_name = type_name
        return cls
    return deco


def notifier(type_name: str):
    def deco(cls):
        NOTIFIERS[type_name] = cls
        cls.type_name = type_name
        return cls
    return deco


def function(name: str):
    def deco(fn):
        FUNCTIONS[name] = fn
        return fn
    return deco


def claim_labels(store: str):
    """Register a store's labeler (an object with labels(deal), name(key), known()); see claim_filter."""
    def deco(cls):
        CLAIM_LABELS[store] = cls()
        return cls
    return deco


def load_builtins() -> None:
    from . import notifiers, sources  # noqa: F401  (import registers)


def load_plugins(folder: Path) -> list[str]:
    loaded = []
    if not folder.is_dir():
        return loaded
    for path in sorted(folder.glob("*.py")):
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"nekoradar_plugin_{path.stem}", path)
        if not spec or not spec.loader:
            continue
        try:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            loaded.append(path.stem)
        except Exception:
            log.exception("plugin %s failed to load", path.name)
    return loaded
