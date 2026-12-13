"""Asking the user before showing them Epic's human verification.

A claim that meets a human-verification page does not answer it and does not put a window in
front of the user unasked. It asks, and waits here for the answer:

- yes: the notification was clicked (it opens a one-time link to this computer, below), or the
  button in the app was pressed. Only then is the Edge window brought forward, and the user
  answers the verification themselves.
- no: the user said they'd rather claim it by hand.
- nothing: the claimer gives up after a while.

The state is the module's, not an EpicClaimer's: the desktop app builds a new claimer whenever
the settings are saved, and a wait must outlive that.

The link: a Windows notification can only open an address when clicked, so the click is told
apart by an HTTP server on 127.0.0.1, on a port picked by the system, that exists only while a
wait is on and answers only GET /<random token>. It takes nothing from the request and gives
nothing back but a line of text.
"""
from __future__ import annotations

import hmac
import html
import logging
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

log = logging.getLogger("nekoradar.epic")

ASKING, OPEN = "asking", "open"
PAGE = ("<!doctype html><html lang=\"zh-Hant\"><meta charset=\"utf-8\"><title>NekoRadar</title>"
        "<body style=\"font-family:sans-serif;margin:3em\"><p>{}</p></body></html>")
AGREED_TEXT = "NekoRadar 正在打開 Epic 的驗證視窗，請在那個視窗自己完成驗證，完成後會接著幫你領。這個分頁可以關掉了。"
STALE_TEXT = "這個連結已經失效。"


class Link:
    """The one-time address a clicked notification opens; hit() is called when it is."""

    def __init__(self, hit: Callable[[], bool]):
        token = secrets.token_urlsafe(24)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 (the base class's name)
                port = self.server.server_address[1]
                # Host: a page elsewhere that got this port to resolve as its own name is refused.
                ok = (self.headers.get("Host") == f"127.0.0.1:{port}"
                      and hmac.compare_digest(self.path.encode(), f"/{token}".encode()) and hit())
                body = PAGE.format(html.escape(AGREED_TEXT if ok else STALE_TEXT)).encode("utf-8")
                self.send_response(200 if ok else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # the address holds the token: nothing is logged
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/{token}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                         name="epic-verify-link", daemon=True).start()

    def close(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            log.warning("Epic：關閉驗證連結時出錯")


class Waiting:
    """The verification a claim is waiting on (one at a time: only one browser is ever open)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.agreed = threading.Event()
        self.declined = threading.Event()
        self.info: dict[str, Any] | None = None
        self.link: Link | None = None
        self.listener: Callable[[dict[str, Any] | None], Any] | None = None  # the app's page

    def begin(self, key: str, title: str, seconds: float) -> str:
        """Start asking about this giveaway. Returns the link for a notification ("" if the
        link couldn't be made: the button in the app still works)."""
        with self.lock:
            self.agreed.clear()
            self.declined.clear()
            try:
                self.link = Link(self.agree)
            except Exception as e:
                log.warning("Epic：無法建立驗證連結（%s）", type(e).__name__)
                self.link = None
            self.info = {"key": key, "title": title, "state": ASKING, "until": int(time.time() + seconds)}
            url = self.link.url if self.link else ""
        self._changed()
        return url

    def agree(self) -> bool:
        """The user said yes. False when nothing is being asked (any more)."""
        with self.lock:
            if not self.info or self.declined.is_set():
                return False
            self.agreed.set()
        return True

    def decline(self) -> bool:
        with self.lock:
            if not self.info or self.info["state"] != ASKING or self.agreed.is_set():
                return False
            self.declined.set()
        return True

    def opened(self, seconds: float) -> None:
        """The window is in front of the user now; they have this long."""
        with self.lock:
            if self.info:
                self.info = {**self.info, "state": OPEN, "until": int(time.time() + seconds)}
        self._changed()

    def end(self) -> None:
        with self.lock:
            link, self.link, had, self.info = self.link, None, self.info, None
        if link:
            link.close()
        if had:
            self._changed()

    def status(self) -> dict[str, Any] | None:
        with self.lock:
            return dict(self.info) if self.info else None

    def _changed(self) -> None:
        listener = self.listener
        if listener:
            try:
                listener(self.status())
            except Exception:
                log.warning("Epic：通知畫面驗證狀態時出錯")


NOW = Waiting()
