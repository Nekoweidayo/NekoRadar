"""The dedicated browser profile the Epic sign-in lives in.

%LOCALAPPDATA%\\NekoRadar\\epic-profile, readable only by the current Windows user.
The sign-in stays inside this profile: NekoRadar never copies its cookies out.
Signing out deletes the whole folder.
"""
from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess
from pathlib import Path

log = logging.getLogger("nekoradar.epic")

NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def profile_dir() -> Path:
    """NEKORADAR_EPIC_PROFILE overrides the place (tests, portable setups)."""
    if os.environ.get("NEKORADAR_EPIC_PROFILE"):
        return Path(os.environ["NEKORADAR_EPIC_PROFILE"])
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "NekoRadar" / "epic-profile"


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=120,
                          creationflags=NO_WINDOW if os.name == "nt" else 0)


def current_user_sid(run=_run) -> str:
    """The current user's SID ("S-1-5-21-..."), or "" when whoami can't tell."""
    try:
        out = run(["whoami", "/user", "/fo", "csv", "/nh"]).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""
    for part in out.replace('"', "").split(","):
        part = part.strip()
        if part.startswith("S-1-"):
            return part
    return ""


def acl_commands(folder: Path, sid: str) -> list[list[str]]:
    """icacls calls that leave the folder to the current user only.

    The root drops inherited entries and grants the user full control, inherited by
    everything below ((OI)(CI)); the contents are then reset to inherit from the root.
    Not "/inheritance:r" with "/t": that would strip every file's inherited entries one by
    one and leave files nobody can open if it stops halfway."""
    who = f"*{sid}"
    return [["icacls", str(folder), "/inheritance:r", "/grant:r", f"{who}:(OI)(CI)F", "/q"],
            ["icacls", str(folder / "*"), "/reset", "/t", "/c", "/q"]]


def ensure(folder: Path | None = None, run=_run) -> Path:
    """Create the profile folder (if needed) and keep it private to the current user."""
    folder = folder or profile_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(folder, 0o700)
        return folder
    sid = current_user_sid(run)
    if not sid:
        log.warning("Epic 登入資料夾：查不到目前的 Windows 使用者，沒有收緊權限")
        return folder
    first, contents = acl_commands(folder, sid)
    r = run(first)
    if r.returncode != 0:
        log.warning("Epic 登入資料夾：收緊權限失敗（icacls 結束碼 %s）", r.returncode)
        return folder
    if any(folder.iterdir()):
        r = run(contents)
        if r.returncode != 0:
            log.warning("Epic 登入資料夾：部分檔案沒有改成繼承權限（icacls 結束碼 %s）", r.returncode)
    return folder


def exists(folder: Path | None = None) -> bool:
    folder = folder or profile_dir()
    return folder.is_dir() and any(folder.iterdir())


def delete(folder: Path | None = None) -> bool:
    """Remove the profile, sign-in included. True when nothing is left."""
    folder = folder or profile_dir()
    if not folder.exists():
        return True

    def writable(func, path, _exc):  # read-only files Edge leaves behind
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    shutil.rmtree(folder, onexc=writable)
    return not folder.exists()
