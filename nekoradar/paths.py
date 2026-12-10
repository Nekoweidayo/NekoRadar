"""Where config and data live.

Packaged (.exe): %APPDATA%\\NekoRadar. From source: the repository folder.
NEKORADAR_HOME overrides both.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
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


# Waits between tries when the file is busy (os.replace on Windows fails while another program has
# it open): growing, about 2 seconds in all.
REPLACE_WAITS = (0.05, 0.1, 0.2, 0.4, 0.6, 0.65)


def write_atomic(path: Path, data: str | bytes) -> None:
    """Replace path with data so that a power cut leaves either the old file or the new one,
    never half of each: write a temp file next to it, flush it to disk, then rename it over.
    Text is written like Path.write_text(encoding="utf-8") (CRLF on Windows)."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        if isinstance(data, str):
            f = open(fd, "w", encoding="utf-8")
        else:
            f = open(fd, "wb")
        with f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for wait in (*REPLACE_WAITS, None):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # e.g. an antivirus scanner has the file open for a moment
                if wait is None:
                    raise
                time.sleep(wait)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
