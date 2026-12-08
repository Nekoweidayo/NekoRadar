"""NekoDeals desktop app: WebView2 window + tray icon + background scheduler."""
from __future__ import annotations

import ctypes
import json
import logging
import sys
import threading
import time
import tomllib
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .. import paths
from ..config import ConfigError, load
from ..engine import App
from ..store import Store
from .api import UI_DEFAULTS, Api, backup, dump, validate_text

log = logging.getLogger("nekodeals.gui")
WEB = Path(__file__).resolve().parent / "web"
TITLE = "NekoDeals"


class Controller:
    def __init__(self, start_hidden: bool = False):
        self.config_path = paths.ensure_config()
        self.home = self.config_path.parent
        self.ui_path = self.home / "ui.json"
        self.ui = {**UI_DEFAULTS, **self._read_json(self.ui_path)}
        self.start_hidden = start_hidden or self.ui.get("start_minimized", False)
        self.raw: dict[str, Any] = {}
        self.app: App | None = None
        self.store: Store | None = None
        self.config_error: str | None = None
        self.window = None
        self.tray = None
        self.quitting = False
        self.scanning = False
        self.progress = ""
        self.last_scan: dict[str, Any] | None = None
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._pending: list[str] | None = None
        self._manual = False
        self.reload()

    # ------------------------------------------------------------ config
    @staticmethod
    def _read_json(p: Path) -> dict[str, Any]:
        try:
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}

    def reload(self) -> None:
        with self._lock:
            text = self.config_path.read_text(encoding="utf-8-sig")
            try:
                self.raw = tomllib.loads(text)
            except tomllib.TOMLDecodeError as e:
                self.raw, self.config_error, self.app = {}, f"TOML 語法錯誤：{e}", None
                return
            try:
                cfg = load(self.config_path)
            except ConfigError as e:
                self.config_error, self.app = str(e), None
                return
            if self.store is None:
                self.store = Store(cfg.resolve(cfg.settings["data_dir"]) / "nekodeals.db")
            self.app = App(cfg, store=self.store)
            self.config_error = None
        self._wake.set()  # intervals may have changed

    def require_app(self) -> App:
        if self.app is None:
            raise ValueError(self.config_error or "設定尚未載入")
        return self.app

    def save_text(self, text: str) -> dict[str, Any]:
        validate_text(text)
        backup(self.config_path)
        self.config_path.write_text(text, encoding="utf-8")
        self.reload()
        return {"ok": True, "config": self.raw}

    def save_raw(self, raw: dict[str, Any]) -> dict[str, Any]:
        return self.save_text(dump(raw))

    def save_ui(self, ui: dict[str, Any]) -> None:
        self.ui = {**UI_DEFAULTS, **ui}
        self.ui_path.write_text(json.dumps(self.ui, ensure_ascii=False, indent=1), encoding="utf-8")
        self.apply_titlebar()

    # ------------------------------------------------------------ scanning
    def request_scan(self, sources: list[str] | None = None) -> bool:
        if self.scanning:
            return False
        self._pending, self._manual = sources, True
        self._wake.set()
        return True

    def scheduler(self) -> None:
        time.sleep(3)  # let the window come up first
        while not self.quitting:
            manual, only = self._manual, self._pending
            self._manual, self._pending = False, None
            app = self.app
            if app is not None and app.sources:
                self.run_scan(app, only=only, only_due=not manual)
            wait = 3600.0
            if self.app is not None and self.app.sources:
                wait = max(30.0, min(self.app.next_due_in(time.time()), 3600.0))
                if self.last_scan and self.last_scan.get("held"):
                    wait = min(wait, 600.0)
            self._wake.wait(wait)
            self._wake.clear()

    def run_scan(self, app: App, only: list[str] | None, only_due: bool) -> None:
        if only_due and not any(app.due(n, time.time()) for n in app.sources):
            return
        self.scanning = True
        self.push("scan_start", {})

        def progress(stage: str, info: dict) -> None:
            self.progress = f"正在掃描 {info['name']}…" if stage == "source" else ""
            self.push("scan_progress", {"text": self.progress})

        try:
            rep = app.scan(only=only, only_due=only_due, progress=progress)
            self.last_scan = {"time": time.time(), "fetched": rep.fetched, "errors": rep.errors,
                              "matched": {k: len(v) for k, v in rep.matched.items()},
                              "sent": rep.sent, "held": rep.held}
        except Exception as e:
            log.exception("scan failed")
            self.last_scan = {"time": time.time(), "fetched": {}, "errors": {"scan": str(e)},
                              "matched": {}, "sent": {}, "held": False}
        finally:
            self.scanning = False
            self.progress = ""
        self.push("scan_done", self.last_scan)
        self.update_tray_title()

    # ------------------------------------------------------------ window / tray
    def push(self, kind: str, data: Any) -> None:
        w = self.window
        if w is None:
            return
        try:
            w.evaluate_js(f"window.nd && window.nd.onEvent({json.dumps(kind)}, {json.dumps(data, default=str)})")
        except Exception:
            pass  # window hidden or not ready

    def show(self) -> None:
        if self.window:
            self.window.show()
            self.window.restore()
            self.apply_titlebar()

    def window_action(self, action: str) -> None:
        if action == "hide" and self.window:
            self.window.hide()
        elif action == "quit":
            self.quit()

    def on_closing(self) -> bool:
        if self.quitting or not self.ui.get("close_to_tray", True) or self.tray is None:
            self.quitting = True
            self._wake.set()
            if self.tray:
                self.tray.stop()
            return True
        threading.Thread(target=self.window.hide, daemon=True).start()
        return False

    def quit(self) -> None:
        self.quitting = True
        self._wake.set()
        if self.tray:
            self.tray.stop()
        if self.window:
            self.window.destroy()

    def apply_titlebar(self) -> None:
        """Match the Windows title bar to the theme (Win10 20H1+ / Win11)."""
        if sys.platform != "win32":
            return
        theme = self.ui.get("theme", "system")
        if theme == "system":
            theme = "light" if _system_light() else "dark"
        try:
            hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
            if hwnd:
                value = ctypes.c_int(1 if theme == "dark" else 0)
                for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old id)
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
                backdrop = ctypes.c_int(2)  # Mica on Windows 11, ignored elsewhere
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop))
        except Exception:
            pass

    def update_tray_title(self) -> None:
        if self.tray and self.last_scan:
            n = sum(self.last_scan.get("sent", {}).values())
            self.tray.title = f"NekoDeals — 上次掃描 {time.strftime('%H:%M')}" + (f"，新通知 {n} 筆" if n else "")

    def start_tray(self) -> None:
        try:
            import pystray
            from .icon import make_icon
        except ImportError:
            log.warning("pystray 未安裝，沒有系統匣圖示")
            return
        menu = pystray.Menu(
            pystray.MenuItem("開啟 NekoDeals", lambda: self.show(), default=True),
            pystray.MenuItem("立即掃描", lambda: self.request_scan()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("結束", lambda: self.quit()),
        )
        self.tray = pystray.Icon("NekoDeals", make_icon(64), "NekoDeals", menu)
        self.tray.run_detached()


def _system_light() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except OSError:
        return False


def _single_instance() -> bool:
    if sys.platform != "win32":
        return True
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\NekoDeals.SingleInstance")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        else:
            ctypes.windll.user32.MessageBoxW(None, "NekoDeals 已經在執行中（請看系統匣）。", TITLE, 0x40)
        return False
    return True


def _setup_logging(home: Path) -> None:
    (home / "data").mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(home / "data" / "nekodeals.log", maxBytes=1_000_000, backupCount=2,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not _single_instance():
        return 0
    if sys.platform == "win32":
        try:  # crisp text on high-DPI screens
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        try:  # own taskbar identity (icon grouping, toast attribution)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NekoDeals.App")
        except Exception:
            pass
    import webview

    ctl = Controller(start_hidden="--minimized" in argv)
    _setup_logging(ctl.home)
    api = Api(ctl)
    dark = ctl.ui.get("theme") == "dark" or (ctl.ui.get("theme") == "system" and not _system_light())
    ctl.window = webview.create_window(
        TITLE, url=str(WEB / "index.html"), js_api=api, width=1320, height=860, min_size=(960, 640),
        background_color="#16161c" if dark else "#f5f5f8", hidden=ctl.start_hidden, text_select=False)
    ctl.window.events.closing += ctl.on_closing
    ctl.window.events.shown += lambda: ctl.apply_titlebar()
    ctl.start_tray()
    threading.Thread(target=ctl.scheduler, name="scheduler", daemon=True).start()
    webview.start(gui="edgechromium", debug="--debug" in argv, private_mode=True,
                  icon=str(WEB / "icon.ico"))
    ctl.quitting = True
    if ctl.tray:
        ctl.tray.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
