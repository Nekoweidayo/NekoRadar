"""NekoRadar desktop app: WebView2 window + tray icon + background scheduler."""
from __future__ import annotations

import ctypes
import json
import os
import logging
import sys
import threading
import urllib.parse
import webbrowser
import time
import tomllib
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .. import paths
from ..config import ConfigError, db_path, load
from ..engine import App
from ..progress import ScanProgress
from ..steam_account import SteamAccount
from ..store import Store
from .api import UI_DEFAULTS, Api, backup, data_routes, dump, validate_text
from .dataserver import DataServer

log = logging.getLogger("nekoradar.gui")
WEB = Path(__file__).resolve().parent / "web"
TITLE = "NekoRadar"
SHOW_EVENT = "Local\\NekoRadar.Show"   # a second launch sets this to bring the window back


class Controller:
    def __init__(self, start_hidden: bool = False):
        self.config_path = paths.ensure_config()
        self.home = self.config_path.parent
        self.ui_path = self.home / "ui.json"
        self.ui = {**UI_DEFAULTS, **self._read_ui(self.ui_path)}
        self.start_hidden = start_hidden or self.ui.get("start_minimized", False)
        self.raw: dict[str, Any] = {}
        self.raw_loaded = False  # self.raw is config.toml as read (False while it cannot be parsed)
        self.app: App | None = None
        self.store: Store | None = None
        self.config_error: str | None = None
        self.window = None
        self._want_window = threading.Event()  # set when the tray / a second launch asks for the window
        self.tray = None
        self.quitting = False
        self.scanning = False
        self.progress: dict[str, Any] = {}  # ScanProgress.as_dict() while scanning
        self.last_scan: dict[str, Any] | None = None
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._pending: list[str] | None = None
        self._manual = False
        self._steam: SteamAccount | None = None
        self.data: DataServer | None = None   # the window's read-only data server (main() starts it)
        self.reload()

    # ------------------------------------------------------------ config
    @staticmethod
    def _read_ui(p: Path) -> dict[str, Any]:
        """The saved window preferences; {} (the defaults) when there are none. A damaged file is
        kept as ui.json.bad for a look later, and the app starts with the defaults."""
        try:
            ui = json.loads(p.read_text(encoding="utf-8-sig"))
        except OSError:
            return {}
        except ValueError as e:
            ui = e
        if isinstance(ui, dict):
            return ui
        log.warning("%s is damaged (%s); kept as %s.bad, using the default preferences", p.name,
                    ui if isinstance(ui, Exception) else type(ui).__name__, p.name)
        try:
            os.replace(p, p.with_name(p.name + ".bad"))
        except OSError:
            log.exception("keeping the damaged %s", p.name)
        return {}

    def reload(self) -> None:
        try:
            self._reload()
        except Exception as e:
            log.exception("reload")
            self.config_error, self.app = f"設定或資料讀不進來：{e}", None

    def _reload(self) -> None:
        with self._lock:
            self.raw_loaded = False
            try:
                text = self.config_path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                self.raw, self.app = {}, None
                self.config_error = "設定檔不是 UTF-8 編碼。請用記事本打開 config.toml，另存新檔時編碼選 UTF-8。"
                return
            try:
                self.raw = tomllib.loads(text)
                self.raw_loaded = True
            except tomllib.TOMLDecodeError as e:
                self.raw, self.config_error, self.app = {}, f"TOML 語法錯誤：{e}", None
                return
            try:
                cfg = load(self.config_path)
            except ConfigError as e:
                self.config_error, self.app = str(e), None
                return
            if self.store is None:
                self.store = Store(db_path(cfg))
            self.app = App(cfg, store=self.store)
            self.config_error = None
        self._wake.set()  # intervals may have changed

    def steam(self) -> SteamAccount:
        if self.store is None:
            raise ValueError(self.config_error or "設定尚未載入")
        if self._steam is None:
            self._steam = SteamAccount(self.store)
        return self._steam

    def require_app(self) -> App:
        if self.app is None:
            raise ValueError(self.config_error or "設定尚未載入")
        return self.app

    def save_text(self, text: str) -> dict[str, Any]:
        validate_text(text)
        backup(self.config_path)
        paths.write_atomic(self.config_path, text)
        self.reload()
        return {"ok": True, "config": self.raw}

    def save_raw(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Save settings edited from what was read. Refused while config.toml could not be read
        (self.raw is then {}), or for nothing at all: that would replace the real settings.
        The raw text editor (save_text) is how a broken file gets fixed."""
        if not self.raw_loaded or not isinstance(raw, dict) or not raw:
            raise ValueError("設定檔現在讀不進來，為了不蓋掉原本的設定，這次沒有儲存。"
                             "請先用「編輯設定檔」修正，或按「重新載入」再試一次。")
        return self.save_text(dump(raw))

    def save_ui(self, ui: dict[str, Any]) -> None:
        self.ui = {**UI_DEFAULTS, **self.ui, **ui}
        paths.write_atomic(self.ui_path, json.dumps(self.ui, ensure_ascii=False, indent=1))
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
            wait = 300.0
            try:
                wait = self._scheduler_step()
            except Exception:  # keep scheduling whatever happens
                log.exception("scheduler")
            self._wake.wait(wait)
            self._wake.clear()

    def _scheduler_step(self) -> float:
        manual, only = self._manual, self._pending
        self._manual, self._pending = False, None
        app = self.app
        if app is not None and app.sources:
            held = bool(self.last_scan and self.last_scan.get("held"))
            if held and not manual and not app.in_quiet_hours(time.time()):
                # quiet hours just ended: check what is due, then send everything that was held
                self.run_scan(app, only=None, only_due=True)
                self.run_scan(app, only=None, only_due=False, stored_only=True)
            else:
                self.run_scan(app, only=only, only_due=not manual)
        if self.app is None or not self.app.sources:
            return 3600.0
        wait = max(30.0, min(self.app.next_due_in(time.time()), 3600.0))
        if self.last_scan and self.last_scan.get("held"):
            wait = min(wait, 300.0)
        return wait

    def run_scan(self, app: App, only: list[str] | None, only_due: bool, stored_only: bool = False) -> None:
        if only_due and not stored_only and not any(app.due(n, time.time()) for n in app.sources):
            return
        self.scanning = True
        prog = ScanProgress(started=time.time())
        self.progress = prog.as_dict()
        self.push("scan_start", self.progress)

        def progress(stage: str, info: dict) -> None:
            if not prog.apply(stage, info, time.time()):
                return
            self.progress = prog.as_dict()
            self.push("scan_progress", self.progress)
            if self.tray:
                pct = prog.percent
                self.tray.title = "NekoRadar：正在檢查特價…" + (f" {pct}%" if pct is not None else "")

        try:
            rep = app.scan(only=only, only_due=only_due, progress=progress, stored_only=stored_only)
            self.last_scan = {"time": time.time(), "fetched": rep.fetched, "errors": rep.errors,
                              "matched": {k: len(v) for k, v in rep.matched.items()},
                              "sent": rep.sent, "held": rep.held, "claimed": rep.claimed,
                              "steam_lost": rep.steam_lost, "details": rep.details}
        except Exception as e:
            log.exception("scan failed")
            self.last_scan = {"time": time.time(), "fetched": {}, "errors": {"scan": str(e)},
                              "matched": {}, "sent": {}, "held": False}
        finally:
            self.scanning = False
            self.progress = {}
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
        if self.window is None:  # closed to the tray: main() builds a new one
            self._want_window.set()
            return
        if self.window:
            self.window.show()
            self.window.restore()
            self.apply_titlebar()
            hwnd = _own_window()
            if hwnd:
                ctypes.windll.user32.SetForegroundWindow(hwnd)

    def listen_for_show(self) -> None:
        """Wait for a second NekoRadar launch to ask for the window."""
        if sys.platform != "win32":
            return
        k32 = ctypes.windll.kernel32
        k32.CreateEventW.restype = ctypes.c_void_p
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ev = k32.CreateEventW(None, False, False, SHOW_EVENT)
        if not ev:
            return
        while not self.quitting:
            if k32.WaitForSingleObject(ev, 1000) == 0:  # WAIT_OBJECT_0
                self.show()

    def window_action(self, action: str) -> None:
        if action == "hide" and self.window:
            self.window.destroy()
        elif action == "quit":
            self.quit()

    def on_closing(self) -> bool:
        if self.quitting or not self.ui.get("close_to_tray", True) or self.tray is None:
            self.quitting = True
            self._wake.set()
            if self.tray:
                self.tray.stop()
            return True
        # Let the window close: the browser engine (WebView2, ~150 MB) goes with it and the
        # tray keeps checking in a few MB. Opening it again starts a fresh window.
        if not self.ui.get("tray_hint_shown"):
            try:
                self.tray.notify("NekoRadar 會在背景繼續檢查特價。點右下角的圖示打開視窗；要完全關閉請按右鍵 → 結束。",
                                 "NekoRadar 還在執行")
            except Exception:
                pass
            self.save_ui({"tray_hint_shown": True})
        return True

    def quit(self) -> None:
        self.quitting = True
        self._wake.set()
        self._want_window.set()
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
            hwnd = _own_window()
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
            self.tray.title = f"NekoRadar：{time.strftime('%H:%M')} 檢查過" + (f"，有 {n} 則新通知" if n else "")

    def start_tray(self) -> None:
        try:
            import pystray
            from .icon import make_icon
        except ImportError:
            log.warning("pystray 未安裝，沒有系統匣圖示")
            return
        menu = pystray.Menu(
            pystray.MenuItem("打開 NekoRadar", lambda: self.show(), default=True),
            pystray.MenuItem("立即檢查特價", lambda: self.request_scan()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("結束", lambda: self.quit()),
        )
        self.tray = pystray.Icon("NekoRadar", make_icon(32), "NekoRadar", menu)
        self.tray.run_detached()


def _trim_memory() -> None:
    """Back in the tray: hand memory the window used back to Windows."""
    import gc
    gc.collect()
    if sys.platform == "win32":
        try:
            k32 = ctypes.windll.kernel32
            k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
            k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value)
        except Exception:
            pass


def _own_window() -> int | None:
    """Our main window. Looked up by process, not just by title: Windows 11 keeps
    taskbar proxy windows with the same title in explorer.exe."""
    if sys.platform != "win32":
        return None
    import ctypes.wintypes as wt
    import os
    u32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def check(hwnd, _):
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            buf = ctypes.create_unicode_buffer(64)
            u32.GetWindowTextW(hwnd, buf, 64)
            cls = ctypes.create_unicode_buffer(64)
            u32.GetClassNameW(hwnd, cls, 64)
            if buf.value == TITLE and cls.value.startswith("WindowsForms"):
                found.append(hwnd)
                return False
        return True

    u32.EnumWindows(check, 0)
    return found[0] if found else None


def _is_own_page(uri: str, port: int | None = None) -> bool:
    """Our UI is served by pywebview's local server (or file://). Anything else is foreign.
    With port, only that local server counts (not other programs on 127.0.0.1)."""
    u = urllib.parse.urlsplit(uri)
    if u.scheme == "http" and u.hostname == "127.0.0.1":
        return port is None or u.port == port
    return u.scheme == "file" or uri == "about:blank"


def _lock_navigation(window, on_origin=None) -> None:
    """Runs on the UI thread before the first page loads. Blocks dropped files/links and
    any navigation away from our own page; web links open in the normal browser instead.
    on_origin(origin) is told the page's origin ("http://127.0.0.1:<port>") once it is pinned:
    the data server answers that page only."""
    try:
        wv = window.native.browser.webview
    except AttributeError:
        log.error("無法鎖定視窗導覽：找不到 WebView2")
        return

    own = {"port": None}

    def guard(_sender, args) -> None:
        uri = str(args.Uri)
        if _is_own_page(uri, own["port"]):
            u = urllib.parse.urlsplit(uri)
            if u.scheme == "http" and own["port"] is None:
                own["port"] = u.port  # the first local page is ours; pin its port
                if on_origin and u.port:
                    on_origin(f"http://127.0.0.1:{u.port}")
            return
        args.Cancel = True
        log.warning("已阻擋視窗內開啟外部頁面：%s", uri[:200])
        if uri.startswith(("https://", "http://")):
            webbrowser.open(uri)

    wv.NavigationStarting += guard
    try:
        wv.AllowExternalDrop = False
    except Exception as e:  # older WebView2 SDK: the navigation guard still applies
        log.info("AllowExternalDrop unavailable: %s", e)


def _window_guard(ctl: "Controller"):
    """_lock_navigation for this window, telling the data server which page may ask it."""
    def guard(window) -> None:
        if ctl.data:
            ctl.data.allow_origin(None)  # a new window: nobody until its page is pinned
        _lock_navigation(window, ctl.data.allow_origin if ctl.data else None)
    return guard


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
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.OpenEventW.restype = ctypes.c_void_p
    k32.SetEvent.argtypes = k32.CloseHandle.argtypes = [ctypes.c_void_p]
    _single_instance.mutex = k32.CreateMutexW(None, False, "Local\\NekoRadar.SingleInstance")
    if k32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return True
    if "--minimized" in sys.argv:
        return False  # autostart while already running: nothing to do
    ev = k32.OpenEventW(0x0002, False, SHOW_EVENT)  # EVENT_MODIFY_STATE
    if ev:
        k32.SetEvent(ev)
        k32.CloseHandle(ev)
    else:
        ctypes.windll.user32.MessageBoxW(None, "NekoRadar 已經在執行，請看右下角的系統匣圖示。", TITLE, 0x40)
    return False


def _setup_logging(home: Path) -> None:
    (home / "data").mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(home / "data" / "nekoradar.log", maxBytes=1_000_000, backupCount=2,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def _setup_link_logging(home: Path) -> None:
    """Logging for the short-lived process a nekoradar: link starts. It appends to the same log
    but never rotates it (the running app does that; two processes rotating one file on Windows
    fail or lose lines), and opens the file only if there is something to write."""
    path = home / "data" / "nekoradar.log"
    if not path.parent.is_dir():
        return
    handler = logging.FileHandler(path, encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s[link]: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    from .. import protocol
    link = next((a for a in argv if protocol.is_link(a)), None)
    if link is not None:
        # A notification's 「我已經有了」 button: mark it and leave. No window, and no second
        # copy of the app (the one that is running reads the same database).
        _setup_link_logging(paths.home())
        try:
            return protocol.handle(link)
        except Exception:
            log.exception("nekoradar: link")
            return 1
    if not _single_instance():
        return 0
    if sys.platform == "win32":
        try:  # crisp text on high-DPI screens
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        try:  # own taskbar identity (icon grouping, toast attribution)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NekoRadar.App")
        except Exception:
            pass
    import webview

    _setup_logging(paths.home())
    try:  # 下載並安裝: did the last one finish? (--update-failed: installer.iss opened this old version again)
        from .. import selfupdate
        selfupdate.NOTICE = selfupdate.startup(update_failed="--update-failed" in argv,
                                               log_dir=paths.home() / "data")  # next to nekoradar.log
    except Exception:
        log.exception("update cleanup")
    try:  # the app was called NekoDeals: carry over its start-with-Windows entry
        from .. import autostart
        autostart.migrate()
    except Exception:
        log.exception("autostart migrate")
    try:  # lets a notification's 「我已經有了」 button reach NekoRadar (HKCU, this user only)
        protocol.register()
    except Exception:
        log.exception("protocol register")
    try:
        ctl = Controller(start_hidden="--minimized" in argv)
    except Exception as e:  # e.g. the database file is damaged: say so instead of vanishing
        log.exception("startup")
        ctypes.windll.user32.MessageBoxW(None, f"NekoRadar 無法啟動：\n{e}\n\n資料夾：{paths.home()}",
                                         "NekoRadar", 0x10)
        return 1
    api = Api(ctl)
    try:  # big answers (the deals list) go over fetch() instead of the js_api bridge, see dataserver.py
        ctl.data = DataServer(data_routes(api)).start()
    except OSError:  # no local port: the window falls back to the js_api bridge
        log.exception("data server")
        ctl.data = None
    try:
        return _run(ctl, api, argv, webview)
    finally:
        if ctl.data:
            ctl.data.stop()


def _run(ctl: "Controller", api: Api, argv: list[str], webview) -> int:
    # A small, static UI does not need the GPU process: without it WebView2 uses ~160 MB
    # less private memory. Background services the app never uses are switched off too.
    # Set the variable yourself to override.
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", " ".join([
        "--disable-gpu", "--renderer-process-limit=1", "--disable-extensions", "--disable-sync",
        "--disable-background-networking", "--disable-component-update", "--no-first-run",
        "--disable-features=Translate,AutofillServerCommunication,OptimizationHints,MediaRouter"]))
    ctl.start_tray()
    threading.Thread(target=ctl.scheduler, name="scheduler", daemon=True).start()
    threading.Thread(target=ctl.listen_for_show, name="show-signal", daemon=True).start()
    if ctl.tray is None:  # no tray to come back from: always show the window
        ctl.start_hidden = False
    wanted = not ctl.start_hidden
    # The window only exists while it is open. Closed to the tray, nothing but Python runs.
    while not ctl.quitting:
        if not wanted:
            ctl._want_window.wait()
            ctl._want_window.clear()
            if ctl.quitting:
                break
        wanted = False
        dark = ctl.ui.get("theme") == "dark" or (ctl.ui.get("theme") == "system" and not _system_light())
        ctl.window = webview.create_window(
            TITLE, url=str(WEB / "index.html"), js_api=api, width=1320, height=860, min_size=(960, 640),
            background_color="#202020" if dark else "#f3f3f3", text_select=False)
        ctl.window.events.before_show += _window_guard(ctl)
        ctl.window.events.closing += ctl.on_closing
        ctl.window.events.shown += lambda: ctl.apply_titlebar()
        webview.start(gui="edgechromium", debug="--debug" in argv, private_mode=True,
                      icon=str(WEB / "icon.ico"))
        ctl.window = None
        if ctl.data:
            ctl.data.allow_origin(None)  # the window is gone: nobody until the next one is pinned
        if ctl.tray is None:
            break
        _trim_memory()
    ctl.quitting = True
    if ctl.tray:
        ctl.tray.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
