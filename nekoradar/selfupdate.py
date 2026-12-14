"""「下載並安裝」: fetch the newer release's setup.exe, check it against SHA256SUMS, run it.

Only NekoRadar's own GitHub releases are accepted, over https, from GitHub's download hosts
(github.com redirects release files to release-assets.githubusercontent.com, formerly
objects.githubusercontent.com). Every redirect is checked too. The installer is downloaded into a
new folder under the user's own temp folder (mkdtemp: only this user can read or write it), and it
is run only after its SHA-256 matches the release's SHA256SUMS; otherwise the folder is deleted.
"""
from __future__ import annotations

import hashlib
import json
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
PENDING = "pending.json"       # written just before the installer starts: {"from", "to", "time"}
INSTALL_LOG = "install.log"    # Inno Setup's /LOG, next to the installer
ALIVE_FOR = 3.0                # the installer must still run after this many seconds before NekoRadar closes
# Inno Setup: progress window only, no questions, no reboot. installer.iss starts NekoRadar again after
# any silent install (LaunchAfterSilentInstall); /RELAUNCH=1 marks it as ours: wait for NekoRadar to close
# first, and open the old version with --update-failed when it stops before the files are in place.
# /LOG= is added per run.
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
        raise UpdateError(f"{version} 沒有比目前的 {current} 新")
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
        raise UpdateError("這個版本沒有附官方核對檔（SHA256SUMS），沒辦法確認安裝檔完整")
    if found["installer"]["size"] > MAX_INSTALLER:
        raise UpdateError("安裝檔大小不對勁")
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
        log.warning("download %s: HTTP %s", url.rsplit("/", 1)[-1], e.code)
        raise UpdateError("GitHub 暫時沒辦法提供這個檔案，請稍後再試") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        log.warning("download %s: %s", url.rsplit("/", 1)[-1], getattr(e, "reason", e))
        raise UpdateError("連不上 GitHub，請確認網路後再試") from None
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
                log.warning("download %s interrupted: %s", url.rsplit("/", 1)[-1], e)
                raise UpdateError("下載到一半中斷了，請確認網路後再試") from None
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
            raise UpdateError("官方核對檔（SHA256SUMS）裡沒有這個安裝檔，沒辦法確認它完整")
        exe = folder / p["installer"]["name"]
        got = _fetch(p["installer"]["url"], exe, MAX_INSTALLER, cancel, progress, p["installer"].get("size") or 0)
        if got != want:
            raise UpdateError("下載的安裝檔和官方核對檔對不上，檔案可能損壞或被改過，已經刪除")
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
    return [str(installer), *INSTALLER_ARGS, f"/LOG={installer.parent / INSTALL_LOG}"]


def launch(installer: Path, version: str, popen: Callable[..., Any] = subprocess.Popen,
           alive_for: float = ALIVE_FOR, sleep: Callable[[float], None] = time.sleep) -> None:
    """Start the installer on its own (it waits for NekoRadar to close, see installer.iss).

    Returns only when it is still running after `alive_for` seconds, so NekoRadar does not close
    for an installer that an antivirus blocked or that failed at once (UpdateError then)."""
    pending = installer.parent / PENDING
    pending.write_text(json.dumps({"from": __version__, "to": version, "time": time.time()}), encoding="utf-8")
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        proc = popen(install_command(installer), cwd=str(installer.parent), close_fds=True,
                     creationflags=flags if sys.platform == "win32" else 0)
    except OSError:
        log.exception("installer did not start")
        pending.unlink(missing_ok=True)
        raise UpdateError("安裝程式沒辦法啟動（可能被防毒軟體擋下）") from None
    waited = 0.0
    while waited < alive_for:
        sleep(0.25)
        waited += 0.25
        code = proc.poll()
        if code is not None:
            log.warning("installer ended after %.2fs with exit code %s", waited, code)
            pending.unlink(missing_ok=True)
            raise UpdateError("安裝程式一啟動就結束了（可能被防毒軟體擋下）")


# ------------------------------------------------------------------ after the installer
NOTICE: str | None = None   # what the window says once after a failed automatic install (api.update_notice)


def failed_notice(current: str = __version__, to: str = "") -> str:
    what = f" NekoRadar {to} " if to else "新版"
    return (f"上次自動安裝{what}沒有完成，已維持原本的 {current} 版。"
            "可以再按一次「下載並安裝」，或改按「前往下載」自己安裝。")


def startup(update_failed: bool = False, temp: Path | None = None, now: float | None = None,
            current: str = __version__, log_dir: Path | None = None) -> str | None:
    """At start: did the last 下載並安裝 finish? The notice to show once, or None. Then old folders go.

    update_failed: installer.iss opened this (old) version again with --update-failed. Without it, an
    attempt still pending after half an hour while this is not the new version also counts as failed
    (the installer never got to the end); a younger one may still be running, so it is left alone.
    log_dir: NekoRadar's own log folder; the failed attempt's install.log is copied there first,
    because its temp folder is cleaned up later."""
    temp = temp or Path(tempfile.gettempdir())
    now = time.time() if now is None else now
    notice = None
    for d in temp.glob(TEMP_PREFIX + "*"):
        pending = d / PENDING
        try:
            if not (d / MARKER).is_file() or not pending.is_file():
                continue
            info = json.loads(pending.read_text(encoding="utf-8"))
            to = str(info.get("to") or "")
            if version_tuple(to) <= version_tuple(current):
                pending.unlink()   # it worked: this is the new version
                continue
            if update_failed or now - float(info.get("time") or 0) > 1800:
                kept = d / INSTALL_LOG
                if log_dir and kept.is_file():
                    try:
                        log_dir.mkdir(parents=True, exist_ok=True)
                        kept = Path(shutil.copy2(kept, log_dir / "install-failed.log"))
                    except OSError:
                        log.exception("copying the installer log")
                log.warning("automatic install of %s did not finish; installer log: %s", to, kept)
                notice = failed_notice(current, to)
                pending.unlink()
        except (OSError, ValueError, TypeError):
            continue
    if update_failed and not notice:
        notice = failed_notice(current)
    cleanup_leftovers(temp, now=now)
    return notice


# ------------------------------------------------------------------ the job the window follows
class Job:
    """One 下載並安裝 at a time. state(): {"stage", "done", "total", "error", "version"}.

    stages: idle → preparing (the window asked; the release is being read again) → downloading →
    installing (installer started, NekoRadar closes) | error | cancelled. A cancel that comes while
    preparing wins: start() then never downloads."""
    BUSY = ("preparing", "downloading", "installing")

    def __init__(self, on_ready: Callable[[Path, str], None]):
        self._on_ready = on_ready     # (installer, version): start the installer and close NekoRadar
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

    def prepare(self) -> dict[str, Any] | None:
        """Take the job before the slow release check. The current state when one already runs, else None."""
        with self._lock:
            if self._state["stage"] in self.BUSY:
                return dict(self._state)
            self._cancel = threading.Event()
            self._state = {"stage": "preparing", "done": 0, "total": 0, "error": "", "version": ""}
            return None

    def abandon(self) -> None:
        """The release check failed: back to idle (unless a cancel already said so)."""
        with self._lock:
            if self._state["stage"] == "preparing":
                self._state = {"stage": "idle"}

    def start(self, release: dict[str, Any], prepared: bool = False) -> dict[str, Any]:
        """Check the release and start downloading, all under one lock. prepared: prepare() came first."""
        with self._lock:
            stage = self._state["stage"]
            if stage in self.BUSY and not (prepared and stage == "preparing"):
                return dict(self._state)
            if prepared and stage == "cancelled":
                return dict(self._state)          # closed while the release was being read
            if not prepared:
                self._cancel = threading.Event()
            try:
                p = plan(release)  # UpdateError goes back to the window before anything is downloaded
            except UpdateError:
                self._state = {"stage": "idle"}
                raise
            self._state = {"stage": "downloading", "done": 0, "total": p["installer"]["size"], "error": "",
                           "version": p["version"]}
            self._thread = threading.Thread(target=self._run, args=(p, self._cancel), name="self-update", daemon=True)
            self._thread.start()
            return dict(self._state)

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            self._cancel.set()
            if self._state["stage"] == "preparing":
                self._state = {"stage": "cancelled", "done": 0, "total": 0, "error": "", "version": ""}
            return dict(self._state)

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _run(self, p: dict[str, Any], cancel: threading.Event) -> None:
        try:
            exe = download(p, cancel, lambda done, total: self._set(done=done, total=total))
            if cancel.is_set():   # cancelled right as the last bytes came in: nothing starts
                shutil.rmtree(exe.parent, ignore_errors=True)
                raise Cancelled()
            self._set(stage="installing")
            try:
                self._on_ready(exe, p["version"])
            except UpdateError:
                shutil.rmtree(exe.parent, ignore_errors=True)
                raise
            except Exception:
                log.exception("starting the installer")
                shutil.rmtree(exe.parent, ignore_errors=True)
                raise UpdateError("安裝程式沒辦法啟動") from None
        except Cancelled:
            self._set(stage="cancelled")
        except UpdateError as e:
            self._set(stage="error", error=str(e))
        except Exception:
            log.exception("self-update")   # the details go to the log, the window gets plain words
            self._set(stage="error", error="下載時發生意外的問題，詳細情形記在 NekoRadar 的紀錄檔裡")
