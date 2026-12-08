"""Start with Windows through HKCU\\...\\Run (no admin rights needed)."""
from __future__ import annotations

import sys
from pathlib import Path

from . import paths

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "NekoRadar"


def supported() -> bool:
    return sys.platform == "win32"


def command() -> str:
    if paths.FROZEN:
        return f'"{sys.executable}" --minimized'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    launcher = paths.CODE_ROOT / "NekoRadar.pyw"
    return f'"{pythonw if pythonw.exists() else exe}" "{launcher}" --minimized'


def migrate() -> None:
    """The app was called NekoDeals: move its start-with-Windows entry to the new name."""
    if not supported():
        return
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
            try:
                winreg.QueryValueEx(k, paths.OLD_NAME)
            except OSError:
                return
            winreg.DeleteValue(k, paths.OLD_NAME)
            winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
    except OSError:
        pass


def enabled() -> bool:
    if not supported():
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, VALUE)
            return True
    except OSError:
        return False


def set_enabled(on: bool) -> None:
    if not supported():
        raise ValueError("只有 Windows 支援開機自動啟動")
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(k, VALUE)
            except FileNotFoundError:
                pass
