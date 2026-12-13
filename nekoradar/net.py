"""Small stdlib HTTP client: polite per-host spacing, retries, JSON helpers."""
from __future__ import annotations

import json
import logging
import contextvars
import errno
import http.client
import random
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

log = logging.getLogger("nekoradar.net")

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NekoRadar/0.1"


_PUBLIC_HOSTS = ("steampowered.com", "steamcommunity.com", "epicgames.com", "isthereanydeal.com",
                 "github.com", "githubusercontent.com")


def _short(url: str) -> str:
    """For logs and errors. Store APIs keep their path; any other address (webhooks, ntfy
    topics, Slack...) may carry a secret in the path, so only the host is shown."""
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ""
    if any(host == h or host.endswith("." + h) for h in _PUBLIC_HOSTS):
        return f"{u.scheme}://{host}{u.path}"
    return f"{u.scheme}://{host}/…"


# Told before each retry wait, so the UI can say why nothing moves: (host, seconds, attempt, tries, error).
# A context variable, not an Http attribute: the one Http is shared by the whole program, and only
# the scan thread's own requests belong to the scan's progress (not a retry the UI started meanwhile).
ON_WAIT: contextvars.ContextVar[Callable[[str, float, int, int, Exception], None] | None] = \
    contextvars.ContextVar("nekoradar_on_wait", default=None)


class HttpError(Exception):
    """status is the HTTP status, or None when no answer came back. Then kind says why:
    "timeout" (connected, but no answer within `after` seconds), "connect_timeout" (the connection
    itself timed out, e.g. WinError 10060: mostly this computer's network or firewall) or
    "connect" (could not reach the host) or "bad_body" (an answer came, but not the JSON asked for:
    e.g. an empty page while Steam is busy; then status is None too).
    maybe_sent: a POST failed after it may already have reached the server (a timeout, a dropped
    connection, a 5xx). It was not retried, so a notification is never sent twice; it may have
    arrived or not."""

    def __init__(self, url: str, status: int | None, message: str, kind: str = "",
                 after: float | None = None, maybe_sent: bool = False):
        super().__init__(f"{status or 'ERR'} {message} ({_short(url)})")
        self.url = url
        self.status = status
        self.kind = kind or ("" if status is not None else "connect")
        self.after = after
        self.maybe_sent = maybe_sent


def _failure_kind(e: BaseException) -> str:
    """urllib wraps what fails while connecting and sending in URLError; what fails while waiting
    for the answer or reading it (a timeout, a reset, a TLS error) comes through bare."""
    reason = getattr(e, "reason", e)
    timed_out = isinstance(reason, TimeoutError) or "timed out" in str(reason)
    if isinstance(e, urllib.error.URLError):
        return "connect_timeout" if timed_out else "connect"
    return "timeout" if timed_out else "connect"


# Methods that may be sent again without doing the thing twice (RFC 9110 idempotent methods).
_IDEMPOTENT = ("GET", "HEAD", "OPTIONS", "PUT", "DELETE")
_UNREACHABLE = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN}  # no way to the host: nothing left this computer


def _never_sent(e: BaseException) -> bool:
    """True only when the request surely never reached the server: the host name did not resolve,
    the connection was refused or timed out (kind "connect_timeout"), there is no route to the
    host, or the TLS handshake failed (a bad certificate too). urllib wraps all of these in
    URLError. A dropped connection (reset, aborted), or a timeout, TLS error or any other OSError
    while waiting for the answer (these come bare, not in a URLError) may come after the server
    already got the request, so it is not one of these.

    The trade-off: urllib wraps in URLError whatever fails in h.request(), which is connecting
    *and* sending the request. So a timeout or TLS error there could in theory come after part of
    the body went out. A notification is a few KB, which the socket buffer takes in one go, so a
    send that times out halfway practically never happens; treating every such timeout as "may
    have arrived" would instead lose, for good, notifications that surely never left (e.g. a
    firewall dropping the connection). So these are retried."""
    if not isinstance(e, urllib.error.URLError) or isinstance(e, urllib.error.HTTPError):
        return False
    reason = e.reason
    if isinstance(reason, (ConnectionResetError, ConnectionAbortedError)):
        return False
    return (isinstance(reason, (socket.gaierror, ConnectionRefusedError, TimeoutError, ssl.SSLError))
            or (isinstance(reason, OSError) and reason.errno in _UNREACHABLE)
            or _failure_kind(e) == "connect_timeout")


class Http:
    def __init__(self, min_interval: float = 1.5, timeout: float = 25, retries: int = 3,
                 user_agent: str = USER_AGENT):
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self.user_agent = user_agent
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def _wait_turn(self, host: str) -> None:
        with self._lock:
            gap = self._last.get(host, 0) + self.min_interval - time.monotonic()
            if gap > 0:
                time.sleep(gap)
            self._last[host] = time.monotonic()

    def request(self, url: str, params: dict[str, Any] | None = None, *, method: str = "GET",
                data: bytes | None = None, headers: dict[str, str] | None = None,
                parse: Callable[[bytes], Any] | None = None) -> Any:
        """The answer's bytes, or parse(bytes). A ValueError from parse (an empty or cut-off answer)
        counts as a failed try, retried like a 5xx: a GET only, never a POST."""
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise HttpError(url, None, "只支援 http:// 或 https:// 網址")
        # hostname, not netloc: a webhook address may carry user:password@, and host goes to the log,
        # the retry callback and the per-host spacing (the same server is one turn, whoever signs in)
        host = parts.hostname or ""
        hdrs = {"User-Agent": self.user_agent, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"}
        hdrs.update(headers or {})
        # A POST (a Discord or webhook notification) is retried only when the server surely did not
        # get it: never sent (see _never_sent) or turned away with 429. After a timeout or a 5xx it
        # may already have arrived, and sending it again would show the notification twice.
        idempotent = method.upper() in _IDEMPOTENT
        last_err: HttpError | None = None
        for attempt in range(self.retries + 1):
            self._wait_turn(host)
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
            answered: int | None = None  # the status, once the server has answered
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    answered = resp.status
                    body = resp.read()
            except urllib.error.HTTPError as e:
                last_err = HttpError(url, e.code, e.reason,
                                     maybe_sent=not idempotent and e.code >= 500)
                if e.code not in (429, 500, 502, 503, 504) or last_err.maybe_sent:
                    if last_err.maybe_sent:
                        log.warning("%s %s failed after it may have been sent; not retrying: %s", method, host, last_err)
                    raise last_err from None
                retry_after = e.headers.get("Retry-After") if e.headers else None
                delay = min(60.0, float(retry_after)) if retry_after and retry_after.isdigit() else 0
            except (OSError, http.client.HTTPException) as e:
                # OSError: URLError (connecting, sending), and bare from waiting for the answer and
                # reading it: TimeoutError, ConnectionError, ssl.SSLError (SSLEOFError...), ENETDOWN...
                # HTTPException: IncompleteRead, BadStatusLine... the connection broke mid-answer
                if answered is not None and not idempotent and 200 <= answered < 300 and parse is None:
                    # the server already said 2xx: it got the POST; only reading the rest failed
                    log.warning("%s %s answered HTTP %s, then reading the answer failed (%s); counted as sent",
                                method, host, answered, e)
                    return b""
                last_err = HttpError(url, None, str(getattr(e, "reason", e)),
                                     kind=_failure_kind(e), after=self.timeout,
                                     maybe_sent=not idempotent and not _never_sent(e))
                if last_err.maybe_sent:
                    log.warning("%s %s failed after it may have been sent; not retrying: %s", method, host, last_err)
                    raise last_err from None
                delay = 0
            else:
                if parse is None:
                    return body
                try:
                    return parse(body)
                except ValueError as e:  # the answer came, but is not what was asked for (empty, cut off)
                    last_err = HttpError(url, None, f"回應的內容看不懂（{len(body)} bytes）：{e}",
                                         kind="bad_body", maybe_sent=not idempotent)
                    if last_err.maybe_sent:
                        raise last_err from None
                delay = 0
            if attempt < self.retries:
                delay = max(delay, 2 ** (attempt + 1) + random.random())
                log.warning("retry %s in %.1fs: %s", host, delay, last_err)
                on_wait = ON_WAIT.get()
                if on_wait:
                    try:
                        on_wait(host, delay, attempt + 1, self.retries, last_err)
                    except Exception:
                        pass  # progress display must never break a request
                time.sleep(delay)
        assert last_err is not None
        raise last_err

    def get_json(self, url: str, params: dict[str, Any] | None = None, **kw: Any) -> Any:
        return self.request(url, params, parse=lambda b: json.loads(b.decode("utf-8")), **kw)

    def post_json(self, url: str, payload: Any, headers: dict[str, str] | None = None) -> bytes:
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        return self.request(url, method="POST", data=json.dumps(payload).encode("utf-8"), headers=hdrs)
