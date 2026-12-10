"""The dedicated browser profile the Epic sign-in lives in.

%LOCALAPPDATA%\\NekoRadar\\epic-profile, readable only by the current Windows user.
The sign-in stays inside this profile: NekoRadar never copies its cookies out.
Signing out deletes the whole folder.

NekoRadar only changes permissions on, or deletes, a folder that is its own: one named
"epic-profile", or one holding the MARKER file it wrote when it created the folder.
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
NAME = "epic-profile"
MARKER = ".nekoradar-epic-profile"   # also remembers the root's permissions after tightening


class ProfileRefused(OSError):
    """The folder isn't NekoRadar's own Epic profile: it won't be touched."""


def profile_dir() -> Path:
    """NEKORADAR_EPIC_PROFILE overrides the place (tests, portable setups)."""
    if os.environ.get("NEKORADAR_EPIC_PROFILE"):
        return Path(os.environ["NEKORADAR_EPIC_PROFILE"])
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "NekoRadar" / NAME


def ours(folder: Path) -> bool:
    return folder.name.lower() == NAME or (folder / MARKER).is_file()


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


def _root_acl(folder: Path, run) -> str:
    """The root folder's permissions as icacls prints them (one cheap call, no /t)."""
    out = run(["icacls", str(folder)]).stdout or ""
    return "\n".join(line.replace(str(folder), "", 1).strip() for line in out.splitlines()[:-1] if line.strip())


def ensure(folder: Path | None = None, run=_run) -> Path:
    """Create the profile folder (if needed) and keep it private to the current user.

    The full tightening (root, then "/reset /t" over the contents) runs only when the
    folder is new or its root permissions are no longer the ones NekoRadar set; otherwise
    it costs one read of the root's permissions."""
    folder = folder or profile_dir()
    new = not folder.exists()
    if not new and not ours(folder):
        raise ProfileRefused(f"{folder} 不是 NekoRadar 的 Epic 專用資料夾")
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / MARKER
    if new or not marker.exists():
        # Mark it as ours at once: a folder with another name must stay recognizable (to tighten
        # later, or to delete on sign-out) even when tightening below fails. An empty marker
        # never matches the root's permissions, so the next start tries to tighten again.
        marker.write_text("", encoding="utf-8")
    if os.name != "nt":
        os.chmod(folder, 0o700)
        return folder
    try:
        before = marker.read_text(encoding="utf-8")
        if not new and before and before == _root_acl(folder, run):
            return folder  # still as NekoRadar left it
        sid = current_user_sid(run)
        if not sid:
            log.warning("Epic 登入資料夾：查不到目前的 Windows 使用者，沒有收緊權限")
            return folder
        first, contents = acl_commands(folder, sid)
        if run(first).returncode != 0:
            log.warning("Epic 登入資料夾：收緊權限失敗")
            return folder
        if any(p.name != MARKER for p in folder.iterdir()):
            if run(contents).returncode != 0:
                log.warning("Epic 登入資料夾：部分檔案沒有改成繼承權限")
        marker.write_text(_root_acl(folder, run), encoding="utf-8")  # only once tightening worked
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("Epic 登入資料夾：檢查或收緊權限時出錯（%s）", type(e).__name__)
    return folder


def exists(folder: Path | None = None) -> bool:
    folder = folder or profile_dir()
    try:
        return folder.is_dir() and any(p.name != MARKER for p in folder.iterdir())
    except OSError:
        return False


def delete(folder: Path | None = None) -> bool:
    """Remove the profile, sign-in included. True when nothing is left."""
    folder = folder or profile_dir()
    if not folder.exists():
        return True
    if not ours(folder):
        log.warning("Epic 登入資料夾：%s 不是 NekoRadar 的專用資料夾，沒有刪除", folder.name)
        return False

    def writable(func, path, _exc):  # read-only files Edge leaves behind
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    shutil.rmtree(folder, onexc=writable)
    return not folder.exists()
