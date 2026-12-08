"""Where config and data live.

Packaged (.exe): %APPDATA%\\NekoRadar. From source: the repository folder.
NEKORADAR_HOME overrides both.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
OLD_NAME = "NekoDeals"
CODE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def home() -> Path:
    if os.environ.get("NEKORADAR_HOME"):
        p = Path(os.environ["NEKORADAR_HOME"])
    elif FROZEN:
        appdata = Path(os.environ.get("APPDATA", Path.home()))
        p = appdata / "NekoRadar"
        old = appdata / OLD_NAME  # the app was called NekoDeals before
        if not p.exists() and old.is_dir():
            try:
                old.rename(p)
            except OSError:
                pass
    else:
        p = CODE_ROOT
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_file(data_dir: Path) -> Path:
    """The database in data_dir; renames the one the app made under its old name."""
    new = data_dir / "nekoradar.db"
    if not new.exists():
        for suffix in ("", "-wal", "-shm"):
            old = data_dir / f"{OLD_NAME.lower()}.db{suffix}"
            if old.exists():
                try:
                    old.rename(data_dir / f"nekoradar.db{suffix}")
                except OSError:
                    pass
    return new


def config_path() -> Path:
    return Path(os.environ.get("NEKORADAR_CONFIG", home() / "config.toml"))


def example_config() -> Path:
    return CODE_ROOT / "config.example.toml"


def ensure_config() -> Path:
    path = config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(example_config().read_text(encoding="utf-8"), encoding="utf-8")
    return path
