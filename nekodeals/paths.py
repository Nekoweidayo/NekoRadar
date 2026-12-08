"""Where config and data live.

Packaged (.exe): %APPDATA%\\NekoDeals. From source: the repository folder.
NEKODEALS_HOME overrides both.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
CODE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def home() -> Path:
    if os.environ.get("NEKODEALS_HOME"):
        p = Path(os.environ["NEKODEALS_HOME"])
    elif FROZEN:
        p = Path(os.environ.get("APPDATA", Path.home())) / "NekoDeals"
    else:
        p = CODE_ROOT
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_path() -> Path:
    return Path(os.environ.get("NEKODEALS_CONFIG", home() / "config.toml"))


def example_config() -> Path:
    return CODE_ROOT / "config.example.toml"


def ensure_config() -> Path:
    path = config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(example_config().read_text(encoding="utf-8"), encoding="utf-8")
    return path
