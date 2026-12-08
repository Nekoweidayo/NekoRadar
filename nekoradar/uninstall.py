"""Uninstall.exe: remove NekoRadar from this PC.

Built as its own small exe next to NekoRadar.exe. Asks with Windows message
boxes, closes the NekoRadar running from this folder, removes its start-up
entry, optionally deletes the settings and data, then deletes the folder.
Standard library only, so the exe stays small.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

TITLE = "解除安裝 NekoRadar"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NO_WINDOW = 0x08000000

YES, NO = 6, 7
MB_YESNO, MB_OK = 0x4, 0x0
MB_ICONQUESTION, MB_ICONWARNING, MB_ICONINFO = 0x20, 0x30, 0x40
MB_DEFBUTTON2 = 0x100


def ask(text: str, flags: int) -> int:
    import ctypes
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags | 0x10000)  # MB_SETFOREGROUND


def app_folder() -> Path:
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def data_folder() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "NekoRadar"


# What the release zip puts in the program folder. Only these are deleted, so files
# the user put there themselves (or a folder that isn't really NekoRadar's) survive.
OURS = ("NekoRadar.exe", "_internal", "licenses", "README.md", "LICENSE")


def unsafe_folder(folder: Path) -> str:
    """Why this folder must not be treated as the program folder ("" = fine)."""
    folder = folder.resolve()
    if folder.parent == folder:
        return "這是磁碟的根目錄"
    home = Path.home().resolve()
    special = {home, home / "Desktop", home / "Downloads", home / "Documents", home / "OneDrive",
               home / "OneDrive" / "Desktop", home / "OneDrive" / "Documents"}
    for env in ("ProgramFiles", "ProgramFiles(x86)", "SystemRoot", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        if os.environ.get(env):
            special.add(Path(os.environ[env]).resolve())
    if folder in special:
        return "這是系統或個人資料夾"
    if not (folder / "NekoRadar.exe").is_file() or not (folder / "_internal").is_dir():
        return "這個資料夾裡找不到 NekoRadar 的程式檔"
    return ""


def remove_program(folder: Path) -> list[str]:
    """Delete NekoRadar's own files; returns the names that could not be deleted."""
    left = []
    for name in OURS:
        path = folder / name
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            try:
                path.unlink()
            except OSError:
                pass
        if path.exists():
            left.append(name)
    return left


def close_running(folder: Path) -> None:
    """Stop NekoRadar.exe processes started from this folder only."""
    script = ("Get-Process NekoRadar -ErrorAction SilentlyContinue | "
              "Where-Object { $_.Path -and $_.Path.StartsWith($env:NEKO_APP + '\\', 'OrdinalIgnoreCase') } | "
              "Stop-Process -Force")
    subprocess.run(["powershell", "-NoProfile", "-Command", script], env={**os.environ, "NEKO_APP": str(folder)},
                   creationflags=NO_WINDOW, timeout=30, check=False)


def remove_startup(folder: Path) -> None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
            for name in ("NekoRadar", "NekoDeals"):
                try:
                    value = str(winreg.QueryValueEx(k, name)[0])
                except OSError:
                    continue
                if name == "NekoDeals" or str(folder).lower() in value.lower():
                    winreg.DeleteValue(k, name)
    except OSError:
        pass


def delete_later(folder: Path) -> None:
    """Uninstall.exe can't delete itself while running: remove it a moment after we exit,
    then the folder only if it is empty now. Paths go through the environment, so cmd never
    parses them (a folder named with % or & can't change the command)."""
    env = {**os.environ, "NEKO_SELF": str(folder / "Uninstall.exe"), "NEKO_DIR": str(folder)}
    subprocess.Popen('cmd /d /c "timeout /t 2 /nobreak >nul & del /f /q "%NEKO_SELF%" & rmdir "%NEKO_DIR%""',
                     cwd=os.environ.get("TEMP") or None, env=env, creationflags=NO_WINDOW)


def main() -> int:
    folder, data = app_folder(), data_folder()
    why = unsafe_folder(folder)
    if why:
        ask(f"{why}，所以沒有做任何變更。\n\n{folder}", MB_OK | MB_ICONWARNING)
        return 1
    if ask(f"要從這台電腦移除 NekoRadar 嗎？\n\n程式位置：\n{folder}", MB_YESNO | MB_ICONQUESTION) != YES:
        return 0

    close_running(folder)
    remove_startup(folder)

    kept = ""
    if data.exists():
        wipe = ask("要一起刪除你的設定和資料嗎？\n\n"
                   "包含提醒規則、通知方式、價格紀錄和 Steam 登入。\n"
                   "選「否」會保留，之後重新安裝可以繼續使用。\n\n"
                   f"位置：{data}", MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2)
        if wipe == YES:
            shutil.rmtree(data, ignore_errors=True)
            if data.exists():
                kept = f"\n\n有些設定檔刪不掉，請之後手動刪除：\n{data}"
        else:
            kept = f"\n\n你的設定和資料保留在：\n{data}"

    left = remove_program(folder)
    note = f"\n\n有些檔案刪不掉（可能還在使用中），請之後手動刪除：\n{folder}" if left else ""
    ask("NekoRadar 已解除安裝。" + note + kept, MB_OK | MB_ICONINFO)
    delete_later(folder)
    return 0


if __name__ == "__main__":
    sys.exit(main())
