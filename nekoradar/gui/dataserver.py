"""A small read-only HTTP server on 127.0.0.1 that hands the window its big data (the deals list).

Why: pywebview returns a js_api value by running it as a script in WebView2
(window.evaluate_js), and WebView2 keeps the source of every script it ran for as long as the
window is open. The deals list is several MB, so every reload left that much behind for good
(measured: about 10 MB per reload with 2,300 deals). A fetch() answer is ordinary data the page
can free.

Who may read it: only the window's own page.
- Bound to 127.0.0.1 on a random port, never another address.
- A random token, new at every start, must come in the X-NekoRadar-Token header. The page gets it
  through the js_api bridge (Api.data_endpoint), which only our own page can call.
- Host must be exactly 127.0.0.1:<port> (a DNS-rebinding page arrives with its own host name),
  and Origin must be the window's own page (allow_origin, set when the page loads).
- GET only, to fixed read-only routes. The one other method answered is the CORS preflight
  (OPTIONS) the browser sends before a GET with the token header: it passes the same Host and
  Origin checks and returns no data. Everything else is refused.
"""
from __future__ import annotations

import hmac
import json
import logging
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

log = logging.getLogger("nekoradar.gui")

TOKEN_HEADER = "X-NekoRadar-Token"
Route = Callable[[dict[str, str]], Any]


class Raw:
    """A route's answer sent as it is (not as JSON), e.g. the background picture."""

    def __init__(self, body: bytes, content_type: str):
        self.body = body
        self.content_type = content_type


class NotFound:
    """A route's answer when it has nothing to give (e.g. no background picture): a 404."""


NOT_FOUND = NotFound()


class DataServer:
    def __init__(self, routes: dict[str, Route]):
        self.routes = dict(routes)
        self.token = secrets.token_urlsafe(32)
        self._origin: str | None = None
        self._lock = threading.Lock()
        self._warned: set[str] = set()   # refusal reasons already written to the log
        self._thread: threading.Thread | None = None
        self.httpd = _Server(("127.0.0.1", 0), _Handler)
        self.httpd.owner = self
        self.port = self.httpd.server_address[1]
        self.host = f"127.0.0.1:{self.port}"

    # ------------------------------------------------------------ lifecycle
    def start(self) -> "DataServer":
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.5},
                                        name="data-server", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        """Stop answering and free the port. Safe to call more than once."""
        if self._thread is not None:
            self.httpd.shutdown()
            self._thread.join(timeout=5)
            self._thread = None
        self.httpd.server_close()

    # ------------------------------------------------------------ who may ask
    def allow_origin(self, origin: str | None) -> None:
        """The window's own page, e.g. "http://127.0.0.1:51234". None: nobody until set again."""
        with self._lock:
            self._origin = origin

    @property
    def origin(self) -> str | None:
        with self._lock:
            return self._origin

    def warn_once(self, reason: str, detail: str) -> None:
        """One log line per kind of refusal, so a page that keeps knocking cannot flood the log.
        detail never holds the token (callers pass the method, path, Host and Origin only)."""
        with self._lock:
            if reason in self._warned:
                return
            self._warned.add(reason)
        log.warning("本機資料服務拒絕了一個請求（%s）：%s", reason, detail)

    def endpoint(self) -> dict[str, str]:
        return {"url": f"http://{self.host}", "token": self.token, "header": TOKEN_HEADER}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    owner: DataServer


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    timeout = 15                       # a connection that sends nothing must not hold a thread
    protocol_version = "HTTP/1.1"
    server_version = "NekoRadar"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - BaseHTTPRequestHandler's name
        pass  # nothing about requests in the log (the token travels in a header)

    # ------------------------------------------------------------ checks
    def _same_host(self) -> bool:
        return self.headers.get("Host", "") == self.server.owner.host

    def _good_origin(self) -> str | None:
        origin = self.headers.get("Origin", "")
        allowed = self.server.owner.origin
        return origin if allowed and origin == allowed else None

    def _good_token(self) -> bool:
        sent = self.headers.get(TOKEN_HEADER, "")
        return hmac.compare_digest(sent.encode("utf-8", "replace"), self.server.owner.token.encode())

    def _send(self, status: int, body: bytes = b"", origin: str | None = None,
              extra: dict[str, str] | None = None, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        if body:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Origin")
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _refuse(self, status: int, reason: str) -> None:
        path = urllib.parse.urlsplit(self.path).path[:100]
        self.server.owner.warn_once(reason, f"{self.command} {path} Host={self.headers.get('Host', '')[:100]!r} "
                                            f"Origin={self.headers.get('Origin', '')[:100]!r}")
        self.close_connection = True
        self._send(status, json.dumps({"error": "refused"}).encode())

    def _why_not(self, origin: str | None) -> str:
        """Why a request from outside the page is refused (Host first: that is DNS rebinding)."""
        if not self._same_host():
            return "Host 不對"
        if not origin:
            return "Origin 不對" if self.server.owner.origin else "視窗頁面還沒準備好"
        return ""

    # ------------------------------------------------------------ methods
    def do_GET(self) -> None:
        origin = self._good_origin()
        why = self._why_not(origin) or ("" if self._good_token() else "沒有 token 或 token 不對")
        if why:
            self._refuse(403, why)
            return
        url = urllib.parse.urlsplit(self.path)
        route = self.server.owner.routes.get(url.path.lstrip("/"))
        if route is None:
            self._send(404, json.dumps({"error": "not found"}).encode(), origin)
            return
        query = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            data = route(query)
            if isinstance(data, Raw):
                self._send(200, data.body, origin, content_type=data.content_type)
                return
            if isinstance(data, NotFound):
                self._send(404, json.dumps({"error": "not found"}).encode(), origin)
                return
            body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        except Exception as e:  # the routes are Api methods that already turn errors into {"error"}
            log.exception("data server %s", url.path)
            body = json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False).encode("utf-8")
        self._send(200, body, origin)

    def do_OPTIONS(self) -> None:
        """The CORS preflight for a GET with the token header: no data, same Host/Origin checks."""
        origin = self._good_origin()
        method = self.headers.get("Access-Control-Request-Method", "")
        asked = {h.strip().lower() for h in self.headers.get("Access-Control-Request-Headers", "").split(",") if h.strip()}
        why = self._why_not(origin) or ("" if method == "GET" and asked <= {TOKEN_HEADER.lower()}
                                        else "預檢要求的方法或標頭不允許")
        if why:
            self._refuse(403, why)
            return
        self._send(204, origin=origin, extra={"Access-Control-Allow-Methods": "GET",
                                             "Access-Control-Allow-Headers": TOKEN_HEADER,
                                             "Access-Control-Max-Age": "600"})

    def _not_allowed(self) -> None:
        """405 with no body (so a HEAD answer is right too)."""
        path = urllib.parse.urlsplit(self.path).path[:100]
        self.server.owner.warn_once("方法不允許", f"{self.command} {path}")
        self.close_connection = True
        self._send(405, extra={"Allow": "GET"})

    do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_TRACE = do_CONNECT = _not_allowed
