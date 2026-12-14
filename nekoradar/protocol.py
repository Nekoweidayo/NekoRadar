"""The nekoradar: link behind a notification's 「我已經有了」 button.

A Windows notification sent through PowerShell can't call back into the running program;
a button on it can only open a link. So NekoRadar registers its own link type for the
current user (HKCU, no admin rights), and the button opens

    nekoradar://epic-owned/<namespace>/<offer id>

Windows then starts NekoRadar with that link as its only argument. That short-lived
process marks the offer in the database and exits; it never opens a window.

Any program or web page can open such a link (a browser asks first), so it is kept
harmless: exactly one action exists, both ids must be plain id characters, the offer must
be an Epic deal NekoRadar itself saved, and all it does is put a mark on it that the user
can take off again in the app. Nothing in the link is ever run, opened or shown as is.
"""
from __future__ import annotations

import logging
import re
import sys

from . import paths

log = logging.getLogger("nekoradar.protocol")

SCHEME = "nekoradar"
CLASS_KEY = rf"Software\Classes\{SCHEME}"
_MARK = re.compile(r"nekoradar://epic-owned/([A-Za-z0-9_-]{1,64})/([A-Za-z0-9_-]{1,64})/?", re.IGNORECASE)
COMMAND_KEY = r"\shell\open\command"
DESCRIPTION = "URL:NekoRadar"
OWNER_VALUE, OWNER = "NekoRadar.Owner", "NekoRadar"   # marks the key as written by NekoRadar
LOCK_WAIT = 30.0   # seconds to wait for the app's database while it writes
_registered: bool | None = None


def mark_url(namespace: str, offer: str) -> str:
    return f"{SCHEME}://epic-owned/{namespace}/{offer}"


def parse(url: str) -> tuple[str, str] | None:
    """(namespace, offer id) of a mark link; None for anything else."""
    m = _MARK.fullmatch(url.strip()) if isinstance(url, str) and len(url) < 200 else None
    return (m.group(1), m.group(2)) if m else None


def is_link(arg: str) -> bool:
    return isinstance(arg, str) and arg.lower().startswith(SCHEME + ":")


def command() -> str:
    """What Windows runs for a nekoradar: link ("%1" is the link): the installed NekoRadar.exe."""
    return f'"{sys.executable}" "%1"'


def _read(winreg, sub: str, name: str = "") -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + sub) as k:
            value = winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None
    return value if isinstance(value, str) else None


def _ours(winreg) -> bool | None:
    """Who owns HKCU\\Software\\Classes\\nekoradar: True = NekoRadar wrote it, False = something
    else did, None = nobody (the key is not there)."""
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLASS_KEY).Close()
    except OSError:
        return None
    # Test builds before the owner mark wrote only the description; nothing else writes that.
    return _read(winreg, "", OWNER_VALUE) == OWNER or _read(winreg, "") == DESCRIPTION


def register(winreg=None) -> bool:
    """Point the link type at this copy of NekoRadar. Called when the desktop app starts.

    Only the packaged app registers: run from the source code there is no NekoRadar.exe to point
    at, and a link to a Python file in some working folder is not something to leave behind.
    A nekoradar key that some other program wrote is left alone."""
    global _registered
    _registered = False
    if not paths.FROZEN or (winreg is None and sys.platform != "win32"):
        return False
    try:
        if winreg is None:
            import winreg
        owner = _ours(winreg)
        if owner is False:
            log.info("the nekoradar: link type belongs to another program; left alone")
            return False
        if owner and _read(winreg, COMMAND_KEY) == command():
            _registered = True
            return True
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, DESCRIPTION)
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
            winreg.SetValueEx(k, OWNER_VALUE, 0, winreg.REG_SZ, OWNER)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + COMMAND_KEY) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, command())
        _registered = True
    except (OSError, ImportError) as e:
        log.info("could not register the nekoradar: link type: %s", type(e).__name__)
    return _registered


def registered(winreg=None) -> bool:
    """Does a nekoradar: link start this copy of NekoRadar? (Then notifications may carry the
    button.) Not just "is something registered": the command must be exactly ours."""
    global _registered
    if _registered is None or winreg is not None:
        _registered = False
        if paths.FROZEN and (winreg is not None or sys.platform == "win32"):
            try:
                if winreg is None:
                    import winreg
                _registered = _ours(winreg) is True and _read(winreg, COMMAND_KEY) == command()
            except ImportError:
                pass
    return _registered


def open_store():
    """The database the desktop app uses, for the short-lived process a link starts.
    Raises when the settings can't be read or there is no database yet: then there is nothing
    to mark, and making an empty database in some default place would only hide that."""
    from .config import db_path, load
    from .store import Store
    path = db_path(load(paths.config_path()))
    if not path.exists():
        raise FileNotFoundError("no database yet")
    # The app may be in the middle of a scan: wait for it rather than give up after 5 s.
    return Store(path, timeout=LOCK_WAIT)


FAILED_TITLE = "沒有標記成功"
FAILED = "請稍後再按一次，或打開 NekoRadar，在「特價」頁標記。"
UNDO = "標錯了可以在「特價」頁或「設定」→「Epic 已擁有紀錄」取消。"


def handle(url: str, store=None, tell=None) -> int:
    """Do what a nekoradar: link asks. Returns the process exit code (0 = done or nothing to do).
    tell(title, body): how to answer the user; by default a Windows notification.
    Whatever goes wrong, the user hears about it: the button gave no other feedback."""
    from . import epic_owned
    tell = tell or _tell
    pair = parse(url)
    if pair is None:
        log.warning("ignored a nekoradar: link that is not a known action")
        return 2
    own = store is None
    try:
        if own:
            store = open_store()
        deal = store.deal(f"epic:{pair[0]}:{pair[1]}")
        if deal is None or epic_owned.ids(deal) != pair:
            log.warning("ignored a nekoradar: link for an offer that is not in the list")
            tell("NekoRadar", "找不到這款遊戲，沒有標記。請打開 NekoRadar，在「特價」頁標記。")
            return 3
        changed = epic_owned.set_owned(store, deal, True)
    except Exception as e:   # database locked or damaged, settings unreadable, ...
        log.warning("could not mark from a nekoradar: link: %s", type(e).__name__)
        tell(FAILED_TITLE, FAILED)
        return 1
    finally:
        if own and store is not None:
            store.close()
    tell(f"已標記：{deal.title}" if changed else f"之前就標記過了：{deal.title}", "之後不再通知這一款。" + UNDO)
    return 0


def _tell(title: str, body: str) -> None:
    try:
        from .notifiers.toast import WindowsToast
        WindowsToast("mark", {"type": "windows_toast"}, None).show_plain(title, body)
    except Exception as e:  # nothing else to tell the user with
        log.info("could not show the confirmation: %s", type(e).__name__)
