"""The two ways to get Epic's authorization code to epic_account.EpicAccount.login().

  window   a second NekoRadar window that shows Epic's own sign-in page. The user signs in
           there (password, captcha, two-step code: all theirs, all on Epic's page). When Epic
           arrives at its page that shows the code, the code is read from that one page and
           the window closes.
  browser  the user's normal browser opens the same address; they copy what the last page
           shows and paste it into NekoRadar. Always available, and offered by itself when
           the window can't be opened or Epic doesn't show the code in it.

The sign-in window is a plain WebView2 window: no script is injected into Epic's pages, the
browser's identity is not changed, nothing is hidden from Epic, and it gets no access to
NekoRadar (no js_api). The only thing read from it is the text of Epic's code page, and
only when the address is that page on www.epicgames.com. The code is never logged.
"""
from __future__ import annotations

import logging
import threading
import webbrowser
from typing import Any, Callable

from ..epic_account import LOGIN_URL, EpicAccount, EpicError, extract_code, is_code_page

log = logging.getLogger("nekoradar.gui.epic")

READ_PAGE = "document.body ? document.body.innerText : ''"
NO_CODE = "Epic 的頁面沒有顯示授權碼（可能是 Epic 改版，或這個視窗被 Epic 擋下）。請改用瀏覽器登入"
NO_WINDOW = "打不開登入視窗。請改用瀏覽器登入"


def _new_window(url: str):
    import webview
    return webview.create_window("登入 Epic Games（Epic 自己的頁面）", url=url, width=560, height=780,
                                 min_size=(420, 560), text_select=True)


class SignIn:
    """One sign-in at a time. state: idle / window / browser / working / done / failed / closed."""

    def __init__(self, account: Callable[[], EpicAccount], new_window: Callable[[str], Any] | None = None,
                 open_browser: Callable[[str], Any] | None = None, on_done: Callable[[dict], None] | None = None):
        self._account = account
        self._new_window = new_window or _new_window
        self._open_browser = open_browser or webbrowser.open
        self._on_done = on_done
        self._lock = threading.RLock()
        self._window = None
        self._st: dict[str, Any] = {"state": "idle"}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._st)

    def _set(self, state: str, **more: Any) -> dict[str, Any]:
        with self._lock:
            self._st = {"state": state, **more}
            return dict(self._st)

    # ------------------------------------------------ in a NekoRadar window
    def open_window(self) -> dict[str, Any]:
        self._account()._need_consent()
        self._close_window()
        with self._lock:
            if self._st["state"] == "working":
                return dict(self._st)
            self._set("window")
            try:
                w = self._new_window(LOGIN_URL)
                w.events.loaded += self._loaded
                w.events.closed += self._closed
                self._window = w
            except Exception as e:
                log.warning("Epic sign-in window: %s", type(e).__name__)
                self._window = None
                return self._set("failed", error=NO_WINDOW, fallback=True)
            return dict(self._st)

    def _loaded(self, *_: Any) -> None:
        w = self._window
        if w is None or self.status()["state"] != "window":
            return
        try:
            if not is_code_page(w.get_current_url()):
                return   # still on the sign-in pages: nothing of them is read
            text = w.evaluate_js(READ_PAGE)
        except Exception as e:
            log.info("Epic sign-in window could not be read: %s", type(e).__name__)
            text = None
        code = extract_code(text)
        self._set("working" if code else "failed", **({} if code else {"error": NO_CODE, "fallback": True}))
        self._close_window()
        if code:
            self._finish(code)

    def _closed(self, *_: Any) -> None:
        with self._lock:
            self._window = None
            if self._st["state"] == "window":   # closed by the user before Epic showed the code
                self._set("closed")

    def _close_window(self) -> None:
        """Never called with the lock held: closing the window runs _closed, which takes it."""
        with self._lock:
            w, self._window = self._window, None
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass

    # ------------------------------------------------ in the user's browser
    def open_browser(self) -> dict[str, Any]:
        self._account()._need_consent()
        self._close_window()
        with self._lock:
            if self._st["state"] == "working":
                return dict(self._st)
            self._set("browser")
        self._open_browser(LOGIN_URL)
        return self.status()

    def submit(self, text: str) -> dict[str, Any]:
        """What the user pasted from the last page: the code, or the page's whole text."""
        self._account()._need_consent()
        code = extract_code(text)
        if code is None:
            raise EpicError("這裡面找不到授權碼。請複製 Epic 最後那一頁的全部內容（一段以 { 開頭的文字）再貼上")
        with self._lock:
            if self._st["state"] == "working":
                return dict(self._st)
            self._set("working")
        self._finish(code)
        return self.status()

    # ------------------------------------------------ both
    def _finish(self, code: str) -> None:
        try:
            result = self._account().login(code)
        except EpicError as e:
            self._set("failed", error=str(e), fallback=False)
            return
        except Exception as e:  # only the kind: an unexpected error's text is not ours to trust
            log.warning("Epic sign-in: %s", type(e).__name__)
            self._set("failed", error=f"登入時出錯（{type(e).__name__}），沒有保存任何登入資料", fallback=False)
            return
        self._set("done", result=result)
        if self._on_done:
            try:
                self._on_done(result)
            except Exception:
                log.exception("after Epic sign-in")

    def cancel(self) -> None:
        with self._lock:
            if self._st["state"] != "working":
                self._set("idle")
        self._close_window()
