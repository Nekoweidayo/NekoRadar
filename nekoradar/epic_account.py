"""Optional: sign in to Epic and read which games the account has.

OFF BY DEFAULT, and only after the user has read the risks and agreed (see RISKS):

  - This is not an official use. Epic gives third parties no way to read a library; this
    presents itself with the Epic Games Launcher's client id and calls the launcher's
    undocumented services, as the open-source launchers do.
  - The saved sign-in could do whatever the launcher can. NekoRadar only reads the library
    list with it, but the token itself is not limited to that.
  - It stops working whenever Epic changes its sign-in or these services.

What this module does, and all it does:

  - The user signs in on Epic's own page (a window showing Epic's site, or their own
    browser). NekoRadar never sees the password; captchas and two-step codes are the
    user's. Nothing hides that this is an embedded window or a script: no changed
    browser fingerprint, no solver service, NekoRadar's own User-Agent on its requests.
  - The page ends with a one-time authorization code. It is exchanged for tokens.
  - Only the refresh token is kept, encrypted for the current Windows user (secret.py),
    in the kv table. The access token lives in memory for one sync and is then dropped.
  - Two requests exist, to the two addresses in ENDPOINTS: the token exchange and the
    library list. Nothing here downloads games, touches cloud saves or asks for game
    launch tokens, and no other Epic account service is called.
  - The library is read at most once a day and cached on this PC through
    epic_owned.EpicOwned.set_library(), next to the user's own 「我已經有了」 marks.
  - When any step fails for a reason other than "could not reach Epic" (token refused,
    an address that changed, an answer that makes no sense) the sign-in is forgotten,
    the user is told once that 「Epic 登入已失效」, and NekoRadar is back to the manual
    marks. There is no retry loop.
  - No log line, 紀錄 entry, notification or error text ever carries a token or a code.

Source and license: the client id and secret, the two service addresses and the shape of
the requests follow Legendary (https://github.com/derrod/legendary, GPL-3.0-or-later,
legendary/api/egs.py: get_auth_url, start_session, get_library_items). They are written
out here; Legendary is not a dependency and none of its other features are reproduced.
NekoRadar is GPL-3.0 as well.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any

from . import secret
from .epic_owned import EpicOwned, valid_id
from .net import USER_AGENT
from .steam_account import Response, Transport

log = logging.getLogger("nekoradar.epic")

# The Epic Games Launcher's own OAuth client ("launcherAppClient2"), as published in Legendary.
CLIENT_ID = "34a02cf8f4414e29b15921876da36f9a"
CLIENT_SECRET = "daafbccc737745039dffe53d94fc76cf"
TOKEN_URL = "https://account-public-service-prod03.ol.epicgames.com/account/api/oauth/token"
LIBRARY_URL = "https://library-service.live.use1a.on.epicgames.com/library/api/public/items"
ENDPOINTS = (TOKEN_URL, LIBRARY_URL)   # every address this module may ask; _ask refuses any other

# Where the user signs in: Epic's page, which then shows {"authorizationCode": "..."}.
REDIRECT_URL = f"https://www.epicgames.com/id/api/redirect?clientId={CLIENT_ID}&responseType=code"
LOGIN_URL = "https://www.epicgames.com/id/login?redirectUrl=" + urllib.parse.quote(REDIRECT_URL)

ACCOUNT_KEY = "epic_library:account"   # {refresh (encrypted), refresh_expires, display_name, since}
CONSENT_KEY = "epic_library:consent"   # {version, ts}: kept apart from anything Steam
LOST_KEY = "epic_library:lost"         # {reason, ts, told}
SYNC_KEY = "epic_library:sync"         # {last_try, last_ok, fails, library_ts}

CONSENT_VERSION = 1
RISKS = [
    "這不是 Epic 官方允許的用法。Epic 沒有提供讓其他程式讀收藏庫的方式；這個功能是借用 Epic 啟動器的身分，"
    "呼叫啟動器自己用的、沒有公開文件的介面。Epic 沒有允許，也沒有保證不會因此限制帳號。",
    "保存的登入憑證，權限等同整個 Epic 啟動器。NekoRadar 只拿它讀「你有哪些遊戲」，不下載、不碰雲端存檔、"
    "不買東西；但憑證本身沒有這個限制，萬一外流，別人能做的事比 Steam 的多。憑證只存在這台電腦，"
    "用 Windows 加密，只有這個 Windows 帳號讀得到。",
    "Epic 改版時會失效。Epic 改登入流程或這些介面時，這個功能會壞掉，要等 NekoRadar 更新；"
    "那時會顯示「Epic 登入已失效」，並回到手動標記「我已經有了」。",
]

DAY = 86400
RETRY_AFTER = 3600          # after Epic couldn't be reached: not before an hour later
MAX_PAGES = 100             # library pages per sync; a cursor that never ends is a broken answer
_CODE = re.compile(r"[A-Za-z0-9]{16,64}")
_ERROR_CODE = re.compile(r"[A-Za-z0-9_.]{1,100}")


class EpicError(Exception):
    """Something about the Epic sign-in, in words for the user. Never carries a token or a code."""


class EpicUnreachable(EpicError):
    """Epic could not be asked right now (no connection, a server error, too many requests).
    The saved sign-in is kept; the next try is at least RETRY_AFTER away."""


class EpicLoginLost(EpicError):
    """The saved sign-in is gone for good: Epic refused it, an address changed, or the answer
    made no sense. Only a new sign-in brings the library back."""


class _Refused(EpicError):
    """Epic answered, and the answer is not usable."""


def urllib_transport(method: str, url: str, form: dict[str, str] | None, headers: dict[str, str]) -> Response:
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", **headers}
    if data is not None:
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **kw):
            return None   # the token must never follow a redirect to another address

    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=25) as r:
            return Response(r.status, {}, r.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, {}, e.read() or b"")
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        raise EpicUnreachable("連不上 Epic（可能是網路問題），稍後會再試") from None


def extract_code(text: Any) -> str | None:
    """The authorization code from what the user copied or the sign-in page shows: the page's
    JSON ({"authorizationCode": "..."}, or an older {"redirectUrl": "...?code=..."}), or the
    code by itself. None when there is no code in it."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if len(text) > 4000:
        return None
    if _CODE.fullmatch(text):
        return text
    try:
        page = json.loads(text)
    except ValueError:
        page = None
    if isinstance(page, dict):
        code = page.get("authorizationCode")
        if isinstance(code, str) and _CODE.fullmatch(code):
            return code
        query = urllib.parse.urlsplit(str(page.get("redirectUrl") or "")).query
        code = (urllib.parse.parse_qs(query).get("code") or [""])[0]
        if _CODE.fullmatch(code):
            return code
    m = re.search(r'"authorizationCode"\s*:\s*"([A-Za-z0-9]{16,64})"', text)   # copied with stray text around it
    return m.group(1) if m else None


def is_code_page(url: Any) -> bool:
    """Is this the page of Epic's own site that shows the authorization code?"""
    try:
        u = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return False
    return u.scheme == "https" and u.hostname == "www.epicgames.com" and u.path.rstrip("/") == "/id/api/redirect"


def _when(text: Any) -> int | None:
    """Epic's "2026-12-13T10:00:00.000Z" as unix seconds."""
    try:
        return int(datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError):
        return None


class EpicAccount:
    """State lives in the Store's kv table, so every App instance shares it."""

    def __init__(self, store, transport: Transport | None = None):
        self.store = store
        self.send = transport or urllib_transport
        self.owned = EpicOwned(store)

    # ------------------------------------------------ consent
    def consented(self) -> bool:
        c = self.store.get(CONSENT_KEY)
        return isinstance(c, dict) and c.get("version") == CONSENT_VERSION

    def agree(self, now: float | None = None) -> None:
        """The user read RISKS and ticked the box. Recorded apart from the Steam sign-in."""
        self.store.put(CONSENT_KEY, {"version": CONSENT_VERSION, "ts": int(time.time() if now is None else now)})

    def _need_consent(self) -> None:
        if not self.consented():
            raise EpicError("要先看過風險說明並勾選同意，才能登入 Epic")

    # ------------------------------------------------ saved state
    def _state(self) -> dict[str, Any]:
        st = self.store.get(ACCOUNT_KEY)
        return st if isinstance(st, dict) else {}

    def _sync(self) -> dict[str, Any]:
        st = self.store.get(SYNC_KEY)
        return st if isinstance(st, dict) else {}

    @property
    def logged_in(self) -> bool:
        return bool(self._state().get("refresh"))

    def status(self) -> dict[str, Any]:
        st, sync, lib = self._state(), self._sync(), self.owned.library_info()
        lost = None if st.get("refresh") else self.lost()
        return {"consented": self.consented(), "logged_in": bool(st.get("refresh")),
                "display_name": st.get("display_name") or "", "since": st.get("since"),
                "refresh_expires": st.get("refresh_expires"),
                "library_count": lib["count"] if lib else None, "library_checked": lib["ts"] if lib else None,
                "last_try": sync.get("last_try"), "waiting": bool(sync.get("fails")),
                "lost": {"reason": lost.get("reason"), "ts": lost.get("ts")} if lost else None}

    def logout(self) -> None:
        """登出並刪除: the sign-in, what was read with it, and the agreement. The user's own
        「我已經有了」 marks stay."""
        with self.store.lock:
            self.store.put(ACCOUNT_KEY, {})
            self.store.put(SYNC_KEY, {})
            self.store.put(LOST_KEY, None)
            self.store.put(CONSENT_KEY, None)
            self.owned.clear_library()

    def lost(self) -> dict[str, Any] | None:
        lost = self.store.get(LOST_KEY)
        return lost if isinstance(lost, dict) and lost else None

    def mark_told(self, now: float | None = None) -> None:
        """The user has been told the sign-in was lost (once is enough)."""
        lost = self.lost()
        if lost is not None:
            self.store.put(LOST_KEY, {**lost, "told": int(time.time() if now is None else now)})

    def dismiss_lost(self) -> None:
        self.store.put(LOST_KEY, None)

    def _lose(self, reason: str, token: str | None) -> EpicLoginLost:
        """Forget the sign-in and what was read with it; remember why, to tell the user once.
        token: the saved (encrypted) refresh token that was found dead; if a new sign-in
        replaced it meanwhile, nothing is forgotten."""
        with self.store.lock:
            st = self._state()
            if token is not None and st.get("refresh") != token:
                return EpicLoginLost("Epic 登入剛剛更新了，稍後再試")
            self.store.put(LOST_KEY, {"reason": reason, "ts": int(time.time())})
            self.store.put(ACCOUNT_KEY, {})
            self.store.put(SYNC_KEY, {})
            self.owned.clear_library()
        log.warning("Epic sign-in lost: %s", reason)
        return EpicLoginLost(f"Epic 登入已失效：{reason}")

    # ------------------------------------------------ the two requests
    def _ask(self, method: str, url: str, form: dict[str, str] | None, headers: dict[str, str]) -> Any:
        """One request to one of ENDPOINTS; the answer's JSON. EpicUnreachable when Epic can't be
        asked now, _Refused for every other failure. Neither ever quotes what was sent or received."""
        if url.split("?", 1)[0] not in ENDPOINTS:
            raise _Refused("程式內部錯誤：不在允許清單裡的位址")
        kind = ""
        try:
            r = self.send(method, url, form, headers)
        except EpicError:
            raise
        except Exception as e:  # whatever a transport throws: only its kind, never its text
            kind = type(e).__name__
        if kind:   # raised out here, so the error doesn't even keep the original as its context
            raise EpicUnreachable(f"連不上 Epic（{kind}），稍後會再試")
        if r.status >= 500 or r.status == 429:
            raise EpicUnreachable(f"Epic 伺服器暫時沒辦法回應（HTTP {r.status}），稍後會再試")
        try:
            data = r.json()
        except (ValueError, UnicodeDecodeError):
            raise _Refused(f"Epic 的回應看不懂（HTTP {r.status}）") from None
        if not isinstance(data, dict):
            raise _Refused(f"Epic 的回應看不懂（HTTP {r.status}）")
        code = data.get("errorCode")
        if code is not None or r.status >= 400:
            code = code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else ""
            if code.endswith("corrective_action_required"):
                raise _Refused("Epic 要你先到 Epic 網站完成一個步驟（例如同意新的條款或補資料），完成後再登入一次")
            raise _Refused(f"Epic 拒絕了（HTTP {r.status}{f'，{code}' if code else ''}）")
        return data

    def _tokens(self, grant: dict[str, str]) -> dict[str, Any]:
        basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode("ascii")
        data = self._ask("POST", TOKEN_URL, {**grant, "token_type": "eg1"}, {"Authorization": f"Basic {basic}"})
        if not all(isinstance(data.get(k), str) and data[k] for k in ("access_token", "refresh_token")):
            raise _Refused("Epic 的回應裡沒有登入憑證")
        return data

    def _remember(self, tokens: dict[str, Any], now: float, fresh: bool) -> None:
        """Keep the new refresh token (Epic gives a new one at every exchange; the old one stops
        working) and what the settings page shows. The access token is not saved."""
        st = {} if fresh else self._state()
        name = tokens.get("displayName")
        self.store.put(ACCOUNT_KEY, {
            "refresh": secret.protect(tokens["refresh_token"]),
            "refresh_expires": _when(tokens.get("refresh_expires_at")),
            "display_name": name if isinstance(name, str) else st.get("display_name") or "",
            "since": int(now) if fresh else st.get("since") or int(now)})

    def _library(self, access: str) -> list[tuple[str, str]]:
        """Every (namespace, catalog item id) of the library, page by page."""
        out: list[tuple[str, str]] = []
        cursor, seen = "", set()
        for _ in range(MAX_PAGES):
            url = LIBRARY_URL + "?" + urllib.parse.urlencode(
                {"includeMetadata": "true", **({"cursor": cursor} if cursor else {})})
            data = self._ask("GET", url, None, {"Authorization": f"bearer {access}"})
            records = data.get("records")
            if not isinstance(records, list):
                raise _Refused("Epic 的收藏庫回應看不懂")
            good = [(r.get("namespace"), r.get("catalogItemId")) for r in records if isinstance(r, dict)]
            good = [(ns, item) for ns, item in good if valid_id(ns) and valid_id(item)]
            if records and not good:
                raise _Refused("Epic 的收藏庫回應看不懂")
            out += [(ns, item) for ns, item in good if ns != "ue"]   # "ue": Unreal Engine assets, not games
            meta = data.get("responseMetadata")
            cursor = meta.get("nextCursor") if isinstance(meta, dict) else None
            if not cursor:
                return out
            if not isinstance(cursor, str) or cursor in seen:
                raise _Refused("Epic 的收藏庫回應看不懂")
            seen.add(cursor)
        raise _Refused("Epic 的收藏庫回應看不懂")

    # ------------------------------------------------ sign in
    def login(self, code: str, now: float | None = None) -> dict[str, Any]:
        """Finish a sign-in with the authorization code from Epic's page, then read the library
        once. On any failure nothing is saved and nothing of an earlier sign-in is touched."""
        self._need_consent()
        now = time.time() if now is None else now
        code = extract_code(code)
        if code is None:
            raise EpicError("這不是 Epic 登入頁給的授權碼。請複製頁面上 authorizationCode 後面引號裡的那一串，或整頁內容")
        try:
            tokens = self._tokens({"grant_type": "authorization_code", "code": code})
        except _Refused as e:
            raise EpicError(f"登入沒有成功：{e}。授權碼只能用一次，而且幾分鐘就過期，請重新登入一次") from None
        try:
            items = self._library(tokens["access_token"])
        except _Refused as e:
            raise EpicError(f"Epic 讓你登入了，但讀不到收藏庫（{e}），所以沒有保存這次登入。"
                            "可能是 Epic 改版了，請先用「我已經有了」手動標記") from None
        with self.store.lock:
            self._remember(tokens, now, fresh=True)
            self.store.put(LOST_KEY, None)
            count = self.owned.set_library(items, now)
            self.store.put(SYNC_KEY, {"last_try": int(now), "last_ok": int(now), "fails": 0, "library_ts": int(now)})
        log.info("signed in to Epic; library has %d items", count)
        return {"display_name": self._state().get("display_name") or "", "library_count": count}

    # ------------------------------------------------ keep it fresh
    def due_at(self) -> float | None:
        """When the next sync may run; None when there is nothing to sync."""
        st, sync = self._state(), self._sync()
        if not st.get("refresh") or not self.consented():
            return None
        last_try, last_ok = float(sync.get("last_try") or 0), float(sync.get("last_ok") or 0)
        fails = int(sync.get("fails") or 0)
        if fails:   # Epic couldn't be reached: an hour, and after three in a row a day
            return last_try + (RETRY_AFTER if fails < 3 else DAY)
        wait = DAY
        exp = st.get("refresh_expires")
        if isinstance(exp, (int, float)) and last_ok and exp > last_ok:
            # a refresh token that lives less than two days is renewed at half its life,
            # so a running NekoRadar doesn't lose the sign-in between two daily syncs
            wait = min(DAY, max(RETRY_AFTER, (exp - last_ok) / 2))
        return last_ok + wait

    def sync(self, now: float | None = None) -> bool:
        """If it is time: renew the sign-in and, at most once a day, read the library again.
        True when something was done. Raises EpicLoginLost (sign-in forgotten, tell the user)
        or EpicUnreachable (kept, tried again later)."""
        now = time.time() if now is None else now
        due = self.due_at()
        if due is None or now < due:
            return False
        saved = self._state()["refresh"]
        sync = self._sync()
        try:
            refresh = secret.unprotect(saved)
        except (OSError, ValueError):
            raise self._lose("讀不到保存的登入資料（可能換了電腦或 Windows 帳號）", saved) from None
        try:
            tokens = self._tokens({"grant_type": "refresh_token", "refresh_token": refresh})
        except EpicUnreachable:
            self.store.put(SYNC_KEY, {**sync, "last_try": int(now), "fails": int(sync.get("fails") or 0) + 1})
            raise
        except _Refused as e:
            raise self._lose(f"Epic 不再接受保存的登入（{e}）", saved) from None
        with self.store.lock:
            if self._state().get("refresh") != saved:
                return False   # signed out or signed in again meanwhile: leave the newer state alone
            self._remember(tokens, now, fresh=False)
            saved = self._state()["refresh"]
            sync = {**sync, "last_try": int(now), "last_ok": int(now), "fails": 0}
            self.store.put(SYNC_KEY, sync)
        if now - float(sync.get("library_ts") or 0) < DAY:
            return True   # the library was read less than a day ago
        try:
            items = self._library(tokens["access_token"])
        except EpicUnreachable:
            self.store.put(SYNC_KEY, {**sync, "fails": 1})
            raise
        except _Refused as e:
            raise self._lose(f"讀不到 Epic 收藏庫（{e}）", saved) from None
        with self.store.lock:
            if self._state().get("refresh") != saved:
                return False
            count = self.owned.set_library(items, now)
            self.store.put(SYNC_KEY, {**sync, "library_ts": int(now)})
        log.info("Epic library read again: %d items", count)
        return True
