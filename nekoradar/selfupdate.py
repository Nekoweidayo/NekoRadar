"""「下載並安裝」: fetch the newer release's setup.exe, check it against SHA256SUMS, run it.

Only NekoRadar's own GitHub releases are accepted, over https, from GitHub's download hosts
(github.com redirects release files to release-assets.githubusercontent.com, formerly
objects.githubusercontent.com). Every redirect is checked too. The installer is downloaded into a
new folder under the user's own temp folder (mkdtemp: only this user can read or write it), and it
is run only after its SHA-256 matches the release's SHA256SUMS; otherwise the folder is deleted.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import REPO, __version__
from .net import USER_AGENT
from .updates import version_tuple

log = logging.getLogger("nekoradar.selfupdate")

ALLOWED_HOSTS = ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
SUMS = "SHA256SUMS"
MAX_INSTALLER = 300 * 1024 * 1024
MAX_SUMS = 64 * 1024
TEMP_PREFIX = "NekoRadar-update-"
MARKER = ".nekoradar-update"   # only folders with this file are ours to clean up later
# Inno Setup: progress window only, no questions, no reboot; /RELAUNCH=1 makes installer.iss
# start NekoRadar again when it is done (its normal 「啟動 NekoRadar」 box is skipped when silent).
INSTALLER_ARGS = ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/RELAUNCH=1"]
APP_ID = "{6F3C2A51-8E4D-4B7A-9C1E-5D2B7A9F4E30}"   # installer.iss AppId
_TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


class UpdateError(Exception):
    """Something the user is told as is; the download folder is already gone."""


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ what to download
def plan(release: dict[str, Any], current: str = __version__) -> dict[str, Any]:
    """The latest release (GitHub API JSON) → {"version", "tag", "installer": {name,url,size}, "sums": {...}}.

    Raises UpdateError when the release is not newer, or its files are missing or not where
    NekoRadar's own releases keep them."""
    tag = str(release.get("tag_name") or "")
    m = _TAG.match(tag)
    if not m:
        raise UpdateError(f"看不懂新版的版本號「{tag[:40]}」")
    version = ".".join(m.groups())
    if version_tuple(version) <= version_tuple(current):
        raise UpdateError(f"{version} 沒有比目前的 {current} 新，不需要安裝")
    if release.get("draft") or release.get("prerelease"):
        raise UpdateError("這個版本還沒正式發布")
    want = {f"NekoRadar-{version}-setup.exe": "installer", SUMS: "sums"}
    found: dict[str, dict[str, Any]] = {}
    for a in release.get("assets") or []:
        name = str(a.get("name") or "")
        if name in want:
            url = str(a.get("browser_download_url") or "")
            check_url(url)
            if url != f"{DOWNLOAD_PREFIX}{tag}/{name}":
                raise UpdateError(f"{name} 的下載網址不是 NekoRadar 的 Release")
            found[want[name]] = {"name": name, "url": url, "size": int(a.get("size") or 0)}
    if "installer" not in found:
        raise UpdateError(f"這個版本沒有附安裝檔 NekoRadar-{version}-setup.exe")
    if "sums" not in found:
        raise UpdateError("這個版本沒有附 SHA256SUMS，沒辦法確認安裝檔完整，所以不會自動安裝")
    if found["installer"]["size"] > MAX_INSTALLER:
        raise UpdateError("安裝檔大小不對勁，不會自動安裝")
    return {"version": version, "tag": tag, **found}


def check_url(url: str) -> None:
    """https on one of GitHub's download hosts, no user/password, no other port."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or (u.hostname or "") not in ALLOWED_HOSTS or u.username or u.password \
            or u.port not in (None, 443):
        raise UpdateError(f"下載網址不是 GitHub 的下載網址（{u.scheme}://{u.hostname or ''}）")


def parse_sums(text: str) -> dict[str, str]:
    """「<64 hex>  <name>」 lines (sha256sum format, also 「*name」) → {name: hex}."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64}) [ *]?(\S+)\s*$", line.strip())
        if m:
            out[m.group(2)] = m.group(1).lower()
    return out


# ------------------------------------------------------------------ download
class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_CheckedRedirects)


def _open(url: str, timeout: float = 30):
    check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"})
    resp = _opener.open(req, timeout=timeout)
    check_url(resp.geturl())
    return resp


def _fetch(url: str, dest: Path, limit: int, cancel: threading.Event,
           progress: Callable[[int, int], None] | None = None, size: int = 0) -> str:
    """Stream url into dest; returns the SHA-256. Stops at `limit` bytes or when cancel is set."""
    digest = hashlib.sha256()
    done = 0
    try:
        resp = _open(url)
    except urllib.error.HTTPError as e:
        raise UpdateError(f"下載失敗（GitHub 回應 {e.code}）") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise UpdateError(f"下載失敗：{getattr(e, 'reason', e)}") from None
    with resp, open(dest, "xb") as f:
        total = int(resp.headers.get("Content-Length") or 0) or size
        if total > limit:
            raise UpdateError("檔案大小不對勁，已停止下載")
        while True:
            if cancel.is_set():
                raise Cancelled()
            try:
                chunk = resp.read(64 * 1024)
            except (TimeoutError, ConnectionError, OSError) as e:
                raise UpdateError(f"下載中斷：{e}") from None
            if not chunk:
                break
            done += len(chunk)
            if done > limit:
                raise UpdateError("檔案大小不對勁，已停止下載")
            digest.update(chunk)
            f.write(chunk)
            if progress:
                progress(done, total)
    if size and done != size:
        raise UpdateError("下載的檔案不完整，請再試一次")
    return digest.hexdigest()


def new_folder() -> Path:
    """A fresh folder in the user's temp folder; mkdtemp makes it readable by this user only."""
    d = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    (d / MARKER).write_text("NekoRadar 下載新版用的暫存資料夾，安裝後可以刪除。\n", encoding="utf-8")
    return d


def download(p: dict[str, Any], cancel: threading.Event,
             progress: Callable[[int, int], None] | None = None, folder: Path | None = None) -> Path:
    """SHA256SUMS, then the installer, then compare. Returns the checked installer's path.

    On any failure or cancel the folder is deleted and the exception goes up."""
    folder = folder or new_folder()
    try:
        sums_path = folder / SUMS
        _fetch(p["sums"]["url"], sums_path, MAX_SUMS, cancel, size=p["sums"].get("size") or 0)
        want = parse_sums(sums_path.read_text(encoding="utf-8", errors="replace")).get(p["installer"]["name"])
        if not want:
            raise UpdateError(f"SHA256SUMS 裡沒有 {p['installer']['name']}，沒辦法確認安裝檔完整，所以不會安裝")
        exe = folder / p["installer"]["name"]
        got = _fetch(p["installer"]["url"], exe, MAX_INSTALLER, cancel, progress, p["installer"].get("size") or 0)
        if got != want:
            raise UpdateError("下載的安裝檔和 SHA256SUMS 對不上（檔案可能損壞或被改過），已刪除，不會安裝")
        return exe
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def cleanup_leftovers(temp: Path | None = None, older_than: float = 3600, now: float | None = None) -> int:
    """Delete earlier download folders (ours: the prefix and the marker file), once the install is long done."""
    temp = temp or Path(tempfile.gettempdir())
    now = time.time() if now is None else now
    n = 0
    for d in temp.glob(TEMP_PREFIX + "*"):
        try:
            if d.is_dir() and not d.is_symlink() and (d / MARKER).is_file() and now - d.stat().st_mtime > older_than:
                shutil.rmtree(d)
                n += 1
        except OSError:
            continue
    return n


# ------------------------------------------------------------------ install
def installed_dir() -> Path | None:
    """Where the installer put NekoRadar for this user (HKCU uninstall entry), or None."""
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1") as k:
            return Path(winreg.QueryValueEx(k, "InstallLocation")[0])
    except OSError:
        return None


def can_install(exe: str | None = None, frozen: bool | None = None, where: Path | None = None) -> bool:
    """Only the installed program updates itself: a zip copy or the source would get a second install."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if not frozen:
        return False
    where = installed_dir() if where is None else where
    if not where:
        return False
    here = Path(exe or sys.executable).resolve().parent
    try:
        return os.path.normcase(str(here)) == os.path.normcase(str(Path(where).resolve()))
    except OSError:
        return False


def install_command(installer: Path) -> list[str]:
    return [str(installer), *INSTALLER_ARGS]


def launch(installer: Path, popen: Callable[..., Any] = subprocess.Popen) -> None:
    """Start the installer on its own (it waits for NekoRadar to close, see installer.iss)."""
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    popen(install_command(installer), cwd=str(installer.parent), close_fds=True,
          creationflags=flags if sys.platform == "win32" else 0)


# ------------------------------------------------------------------ the job the window follows
class Job:
    """One 下載並安裝 at a time. state(): {"stage", "done", "total", "error", "version"}.

    stages: idle → downloading → installing (installer started, NekoRadar closes) | error | cancelled."""

    def __init__(self, on_ready: Callable[[Path], None]):
        self._on_ready = on_ready     # start the installer and close NekoRadar
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._state: dict[str, Any] = {"stage": "idle"}
        self._thread: threading.Thread | None = None

    def state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _set(self, **kw: Any) -> None:
        with self._lock:
            self._state.update(kw)

    def start(self, release: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._state["stage"] in ("downloading", "installing"):
                return dict(self._state)
        p = plan(release)  # UpdateError goes back to the window before anything is downloaded
        self._cancel = threading.Event()
        with self._lock:
            self._state = {"stage": "downloading", "done": 0, "total": p["installer"]["size"], "error": "",
                           "version": p["version"]}
            self._thread = threading.Thread(target=self._run, args=(p, self._cancel), name="self-update", daemon=True)
            self._thread.start()
            return dict(self._state)

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        return self.state()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _run(self, p: dict[str, Any], cancel: threading.Event) -> None:
        try:
            exe = download(p, cancel, lambda done, total: self._set(done=done, total=total))
            self._set(stage="installing")
            try:
                self._on_ready(exe)
            except Exception as e:
                shutil.rmtree(exe.parent, ignore_errors=True)
                raise UpdateError(f"沒辦法啟動安裝程式：{e}") from None
        except Cancelled:
            self._set(stage="cancelled")
        except UpdateError as e:
            self._set(stage="error", error=str(e))
        except Exception as e:
            log.exception("self-update")
            self._set(stage="error", error=f"{type(e).__name__}: {e}")
