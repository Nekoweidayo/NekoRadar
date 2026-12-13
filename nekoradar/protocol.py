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
from pathlib import Path

from . import paths

log = logging.getLogger("nekoradar.protocol")

SCHEME = "nekoradar"
CLASS_KEY = rf"Software\Classes\{SCHEME}"
_MARK = re.compile(r"nekoradar://epic-owned/([A-Za-z0-9_-]{1,64})/([A-Za-z0-9_-]{1,64})/?", re.IGNORECASE)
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
    """What Windows runs for a nekoradar: link ("%1" is the link)."""
    if paths.FROZEN:
        return f'"{sys.executable}" "%1"'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    launcher = paths.CODE_ROOT / "NekoRadar.pyw"
    return f'"{pythonw if pythonw.exists() else exe}" "{launcher}" "%1"'


def register() -> bool:
    """Point the link type at this copy of NekoRadar. Called when the desktop app starts."""
    global _registered
    if sys.platform != "win32":
        _registered = False
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:NekoRadar")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + r"\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, command())
        _registered = True
    except (OSError, ImportError) as e:
        log.info("could not register the nekoradar: link type: %s", e)
        _registered = False
    return _registered


def registered() -> bool:
    """Is the link type registered for this user? (Then notifications may carry the button.)"""
    global _registered
    if _registered is None:
        _registered = False
        if sys.platform == "win32":
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + r"\shell\open\command") as k:
                    _registered = bool(winreg.QueryValueEx(k, "")[0])
            except (OSError, ImportError):
                pass
    return _registered


def unregister() -> None:
    global _registered
    _registered = False
    if sys.platform != "win32":
        return
    import winreg
    for sub in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + sub)
        except OSError:
            pass


def _open_store():
    """The database the desktop app uses. A config that can't be read falls back to the default place."""
    from .store import Store
    data = paths.home() / "data"
    try:
        from .config import load
        cfg = load(paths.config_path())
        data = cfg.resolve(cfg.settings["data_dir"])
    except Exception as e:
        log.info("config not readable, using the default data folder: %s", type(e).__name__)
    return Store(paths.db_file(Path(data)))


def handle(url: str, store=None, tell=None) -> int:
    """Do what a nekoradar: link asks. Returns the process exit code (0 = done or nothing to do).
    tell(title, body): how to answer the user; by default a Windows notification."""
    from . import epic_owned
    tell = tell or _tell
    pair = parse(url)
    if pair is None:
        log.warning("ignored a nekoradar: link that is not a known action")
        return 2
    own = store is None
    store = store or _open_store()
    try:
        deal = store.deal(f"epic:{pair[0]}:{pair[1]}")
        if deal is None or epic_owned.ids(deal) != pair:
            log.warning("ignored a nekoradar: link for an offer that is not in the list")
            tell("NekoRadar", "找不到這款遊戲，沒有標記。請打開 NekoRadar，在「特價」頁標記。")
            return 3
        changed = epic_owned.set_owned(store, deal, True)
        tell(f"已標記：{deal.title}" if changed else f"之前就標記過了：{deal.title}",
             "之後不再通知這一款。標錯了可以在 NekoRadar 的「特價」頁點這款取消。")
        return 0
    finally:
        if own:
            store.close()


def _tell(title: str, body: str) -> None:
    try:
        from .notifiers.toast import WindowsToast
        WindowsToast("mark", {"type": "windows_toast"}, None).show_plain(title, body)
    except Exception as e:  # the mark is saved either way
        log.info("could not show the confirmation: %s", e)
