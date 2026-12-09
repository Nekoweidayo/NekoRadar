"""Small stdlib HTTP client: polite per-host spacing, retries, JSON helpers."""
from __future__ import annotations

import json
import logging
import contextvars
import random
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
    "connect" (could not reach the host)."""

    def __init__(self, url: str, status: int | None, message: str, kind: str = "",
                 after: float | None = None):
        super().__init__(f"{status or 'ERR'} {message} ({_short(url)})")
        self.url = url
        self.status = status
        self.kind = kind or ("" if status is not None else "connect")
        self.after = after


def _failure_kind(e: BaseException) -> str:
    """urllib wraps what fails while connecting and sending in URLError; a timeout while waiting
    for the answer comes through bare."""
    reason = getattr(e, "reason", e)
    timed_out = isinstance(reason, TimeoutError) or "timed out" in str(reason)
    if isinstance(e, urllib.error.URLError):
        return "connect_timeout" if timed_out else "connect"
    return "timeout" if timed_out else "connect"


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
                data: bytes | None = None, headers: dict[str, str] | None = None) -> bytes:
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
        last_err: HttpError | None = None
        for attempt in range(self.retries + 1):
            self._wait_turn(host)
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                last_err = HttpError(url, e.code, e.reason)
                if e.code not in (429, 500, 502, 503, 504):
                    raise last_err from None
                retry_after = e.headers.get("Retry-After") if e.headers else None
                delay = min(60.0, float(retry_after)) if retry_after and retry_after.isdigit() else 0
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last_err = HttpError(url, None, str(getattr(e, "reason", e)),
                                     kind=_failure_kind(e), after=self.timeout)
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
        return json.loads(self.request(url, params, **kw).decode("utf-8"))

    def post_json(self, url: str, payload: Any, headers: dict[str, str] | None = None) -> bytes:
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        return self.request(url, method="POST", data=json.dumps(payload).encode("utf-8"), headers=hdrs)
