"""Steam sign-in and free-license claiming.

Sign-in uses Steam's own IAuthenticationService (the same flow as the Steam
website): either a QR code scanned with the Steam mobile app, or account name +
password (+ Steam Guard). NekoRadar never stores the password; it keeps only
the refresh token, encrypted for the current Windows user (see secret.py).

With the refresh token we get store.steampowered.com cookies and can
  - read which apps/packages the account owns (dynamicstore/userdata), and
  - add free licenses (freelicense/addfreelicense/<packageid>), which is what
    the "add to account" button does for 100%-off giveaways.

Only free (price 0) packages are ever claimed. Nothing is ever bought.
"""
from __future__ import annotations

import base64
import gzip
import html
import re
import json
import logging
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from . import secret
from .net import USER_AGENT

log = logging.getLogger("nekoradar.steam")

AUTH = "https://api.steampowered.com/IAuthenticationService/"
STORE = "https://store.steampowered.com"
KV_KEY = "steam:account"
OWNED_KEY = "steam:owned"
LOST_KEY = "steam:lost"   # the sign-in Steam stopped accepting: {account_name, steamid, reason, ts}

# EResults that mean the sign-in itself is gone: k_EResultRevoked (26) and k_EResultExpired (27)
# in Steam's EResult enum. Anything else Steam refuses with (AccessDenied 15, InvalidParam 8,
# RateLimitExceeded 84, ...) can also come from a hiccup or a busy server, so it is treated as
# "try again at the next scan" and the sign-in is kept.
LOGIN_REFUSED = {26, 27}

# EAuthSessionGuardType
GUARD_NONE, GUARD_EMAIL, GUARD_DEVICE_CODE, GUARD_DEVICE_CONFIRM, GUARD_EMAIL_CONFIRM = 1, 2, 3, 4, 5

ERESULT = {
    2: "Steam 回報失敗，請稍後再試", 5: "帳號或密碼錯誤", 9: "登入工作階段已失效，請重新開始",
    15: "Steam 拒絕存取", 20: "Steam 暫時無法服務，請稍後再試", 27: "登入已逾時，請重新開始",
    29: "這個遊戲已經在你的收藏庫", 63: "需要 Steam Guard 驗證", 65: "驗證碼錯誤",
    84: "嘗試次數太多，請過一段時間再試", 88: "驗證碼錯誤或已過期",
}


class SteamError(Exception):
    pass


class SteamRefused(SteamError):
    """Steam answered, with an EResult that isn't a temporary problem."""

    def __init__(self, message: str, eresult: int):
        super().__init__(message)
        self.eresult = eresult


class SteamLoginLost(SteamError):
    """The saved sign-in no longer works (expired, revoked by a password change or
    "sign out everywhere", or unreadable under another Windows account). Only a new
    sign-in fixes it; NekoRadar has forgotten the old one."""


class NeedsBaseGame(SteamError):
    """A DLC whose base game is not in the library; Steam refuses the DLC until it is.
    A free-to-play base game can't be added from the web either (Steam answers
    purchaseresultdetail 5, tested 2026-12-09), only by the Steam client."""

    def __init__(self, message: str, appid: int, name: str, free: bool):
        super().__init__(message)
        self.appid, self.name, self.free = int(appid), name, free


# ---------------------------------------------------------------- protobuf (just what we need)
def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def pb(fields: list[tuple[int, str, Any]]) -> bytes:
    """Encode (field number, kind, value); kind is str / bytes / uint / bool / fixed64 / msg."""
    out = bytearray()
    for num, kind, value in fields:
        if value is None:
            continue
        if kind in ("uint", "bool"):
            out += _varint(num << 3) + _varint(int(value))
        elif kind == "fixed64":
            out += _varint(num << 3 | 1) + int(value).to_bytes(8, "little")
        else:
            raw = value.encode("utf-8") if kind == "str" else value
            if kind == "msg":
                raw = pb(value)
            out += _varint(num << 3 | 2) + _varint(len(raw)) + raw
    return bytes(out)


# ---------------------------------------------------------------- helpers
def rsa_encrypt(text: str, mod_hex: str, exp_hex: str) -> str:
    """RSA PKCS#1 v1.5, as Steam's login page does it."""
    n, e = int(mod_hex, 16), int(exp_hex, 16)
    k = (n.bit_length() + 7) // 8
    msg = text.encode("utf-8")
    if len(msg) > k - 11:
        raise SteamError("密碼太長")
    pad = bytearray()
    while len(pad) < k - 3 - len(msg):
        b = secrets.token_bytes(1)
        if b != b"\x00":
            pad += b
    em = b"\x00\x02" + bytes(pad) + b"\x00" + msg
    return base64.b64encode(pow(int.from_bytes(em, "big"), e, n).to_bytes(k, "big")).decode("ascii")


def jwt_claims(token: str) -> dict[str, Any]:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {}


@dataclass
class Response:
    status: int
    headers: dict[str, list[str]]
    body: bytes

    def header(self, name: str) -> str | None:
        v = self.headers.get(name.lower())
        return v[0] if v else None

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8") or "null")


Transport = Callable[[str, str, "dict[str, str] | None", "dict[str, str]"], Response]


def _inflate(body: bytes) -> bytes:
    """Steam sometimes gzips error answers even when we did not ask for it."""
    if body[:2] == bytes((0x1F, 0x8B)):
        try:
            return gzip.decompress(body)
        except (OSError, EOFError):
            pass
    return body


# Steam's EPurchaseResultDetail, for the codes a free license can actually hit
PURCHASE_RESULT = {
    5: "這個項目目前不能領取（可能已經下架或活動結束）",
    9: "你已經擁有這個項目了",
    13: "你所在的地區不能領取這個項目",
    19: "你所在的地區不能領取這個項目",
    20: "你的 Steam 帳號被限制，不能領取",
    21: "你的 Steam 帳號還沒驗證 Email，先到 Steam 帳號設定驗證",
    24: "這是 DLC，要先擁有主程式才能領取",
    44: "你的 Steam 帳號被鎖定，不能領取",
    46: "已經達到 Steam 的領取上限，過一陣子再試",
    53: "領取太頻繁了，Steam 要你過一陣子再試",
    54: "你擁有的某個遊戲和這個項目衝突，Steam 不讓你領取",
}


def urllib_transport(method: str, url: str, form: dict[str, str] | None, headers: dict[str, str]) -> Response:
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    hdrs = {"User-Agent": USER_AGENT, **headers}
    if data is not None:
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **kw):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req, timeout=25) as r:
            heads: dict[str, list[str]] = {}
            for k, v in r.headers.items():
                heads.setdefault(k.lower(), []).append(v)
            return Response(r.status, heads, _inflate(r.read()))
    except urllib.error.HTTPError as e:
        heads = {}
        for k, v in (e.headers or {}).items():
            heads.setdefault(k.lower(), []).append(v)
        return Response(e.code, heads, _inflate(e.read() or b""))
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise SteamError(f"連不上 Steam：{getattr(e, 'reason', e)}") from None


# ---------------------------------------------------------------- account
class SteamAccount:
    """State lives in the Store's kv table, so every App instance shares it."""

    def __init__(self, store, transport: Transport | None = None):
        self.store = store
        self.send = transport or urllib_transport
        self.pending: dict[str, Any] | None = None   # sign-in in progress

    # ------------------------------------------------ saved state
    def _state(self) -> dict[str, Any]:
        return self.store.get(KV_KEY) or {}

    def _save(self, **changes: Any) -> None:
        with self.store.lock:  # read-merge-write in one go, so a logout can't be undone
            st = self._state()
            if not st.get("refresh"):
                return  # signed out meanwhile
            self.store.put(KV_KEY, {**st, **changes})

    @property
    def logged_in(self) -> bool:
        return bool(self._state().get("refresh"))

    def status(self) -> dict[str, Any]:
        st = self._state()
        owned = self.store.get(OWNED_KEY) or {}
        lost = None if st.get("refresh") else self.lost()
        return {"logged_in": bool(st.get("refresh")), "account_name": st.get("account_name"),
                "steamid": st.get("steamid"), "owned_apps": len(owned.get("apps", [])),
                "owned_checked": owned.get("ts"),
                "lost": {k: lost.get(k) for k in ("account_name", "reason", "ts")} if lost else None}

    def logout(self) -> None:
        self.store.put(KV_KEY, {})
        self.store.put(OWNED_KEY, {})
        self.store.put(LOST_KEY, None)
        self.pending = None

    def lost(self) -> dict[str, Any] | None:
        """The sign-in that stopped working, until the user signs in again or logs out."""
        return self.store.get(LOST_KEY) or None

    def dismiss_lost(self) -> None:
        """The user has seen that the sign-in stopped working and doesn't want the reminder."""
        self.store.put(LOST_KEY, None)

    def _lose(self, reason: str, token: str) -> SteamError:
        """Forget a sign-in Steam no longer accepts, remember whose it was and why.
        token: the saved (encrypted) refresh token that was found dead. If a new sign-in replaced
        it meanwhile, nothing is forgotten and a plain SteamError comes back instead."""
        with self.store.lock:
            st = self._state()
            if not st.get("refresh") or st["refresh"] != token:
                log.info("Steam sign-in changed while it was being checked; keeping the new one")
                return SteamError("Steam 登入剛剛更新了，稍後再試")
            self.store.put(LOST_KEY, {"account_name": st.get("account_name") or "",
                                      "steamid": st.get("steamid") or "", "reason": reason,
                                      "ts": int(time.time())})
            self.store.put(KV_KEY, {})
            self.store.put(OWNED_KEY, {})
        log.warning("Steam sign-in lost: %s", reason)
        return SteamLoginLost(f"{reason}，請重新登入 Steam")

    def check_login(self) -> str | None:
        """Ask Steam whether the saved sign-in still works, by turning it into fresh store
        cookies. Returns why it stopped working, or None (fine, signed out, or Steam couldn't
        be asked right now: that is not a reason to bother the user)."""
        if not self.logged_in:
            return None
        try:
            self._cookie(force=True)
        except SteamLoginLost as e:
            return str(e)
        except SteamError as e:
            log.info("Steam sign-in check skipped: %s", e)
        return None

    # ------------------------------------------------ web API
    def _api(self, name: str, fields: list[tuple[int, str, Any]], get: bool = False) -> dict[str, Any]:
        form = {"input_protobuf_encoded": base64.b64encode(pb(fields)).decode("ascii")}
        url = AUTH + name + "/v1?format=json"
        if get:
            r = self.send("GET", url + "&" + urllib.parse.urlencode(form), None, {})
        else:
            r = self.send("POST", url, form, {"Origin": "https://store.steampowered.com",
                                              "Referer": "https://store.steampowered.com/"})
        eresult = int(r.header("x-eresult") or (1 if r.status == 200 else 2))
        if eresult != 1:
            msg = r.header("x-error_message") or ""
            if r.status >= 500 and eresult == 2:
                raise SteamError("Steam 暫時無法服務（可能在維護），請稍後再試")
            raise SteamRefused(ERESULT.get(eresult, f"Steam 錯誤代碼 {eresult}") + (f"（{msg}）" if msg else ""), eresult)
        if r.status != 200:
            raise SteamError(f"Steam 回應 HTTP {r.status}")
        try:
            return (r.json() or {}).get("response") or {}
        except ValueError:
            raise SteamError("Steam 回傳的資料看不懂，可能正在維護，請稍後再試") from None

    @staticmethod
    def _device() -> list[tuple[int, str, Any]]:
        return [(1, "str", "NekoRadar (Windows)"), (2, "uint", 2)]  # platform: WebBrowser

    # ------------------------------------------------ sign-in: QR code
    def begin_qr(self) -> dict[str, Any]:
        res = self._api("BeginAuthSessionViaQR", [
            (1, "str", "NekoRadar (Windows)"), (2, "uint", 2), (3, "msg", self._device()), (4, "str", "Community")])
        self.pending = {"kind": "qr", "client_id": int(res["client_id"]),
                        "request_id": base64.b64decode(res["request_id"]),
                        "interval": float(res.get("interval") or 5), "challenge_url": res["challenge_url"]}
        return {"challenge_url": res["challenge_url"], "interval": self.pending["interval"]}

    # ------------------------------------------------ sign-in: password
    def begin_password(self, account: str, password: str) -> dict[str, Any]:
        account = account.strip()
        if not account or not password:
            raise SteamError("請輸入帳號和密碼")
        key = self._api("GetPasswordRSAPublicKey", [(1, "str", account)], get=True)
        enc = rsa_encrypt(password, key["publickey_mod"], key["publickey_exp"])
        res = self._api("BeginAuthSessionViaCredentials", [
            (1, "str", "NekoRadar (Windows)"), (2, "str", account), (3, "str", enc),
            (4, "uint", int(key["timestamp"])), (5, "bool", True), (6, "uint", 2), (7, "uint", 1),
            (8, "str", "Community"), (9, "msg", self._device())])
        kinds = [int(c.get("confirmation_type", 0)) for c in res.get("allowed_confirmations") or []]
        self.pending = {"kind": "password", "client_id": int(res["client_id"]),
                        "request_id": base64.b64decode(res["request_id"]), "steamid": int(res["steamid"]),
                        "interval": float(res.get("interval") or 5), "guards": kinds}
        if GUARD_DEVICE_CODE in kinds:
            need = "device_code"
        elif GUARD_EMAIL in kinds:
            need = "email_code"
        elif GUARD_DEVICE_CONFIRM in kinds or GUARD_EMAIL_CONFIRM in kinds:
            need = "confirm"
        else:
            need = "none"
        return {"need": need, "can_confirm": GUARD_DEVICE_CONFIRM in kinds}

    def submit_code(self, code: str) -> None:
        p = self._need_pending()
        kind = GUARD_DEVICE_CODE if GUARD_DEVICE_CODE in p.get("guards", []) else GUARD_EMAIL
        self._api("UpdateAuthSessionWithSteamGuardCode", [
            (1, "uint", p["client_id"]), (2, "fixed64", p["steamid"]), (3, "str", code.strip().upper()),
            (4, "uint", kind)])

    # ------------------------------------------------ sign-in: wait for result
    def poll(self) -> dict[str, Any]:
        p = self._need_pending()
        res = self._api("PollAuthSessionStatus", [(1, "uint", p["client_id"]), (2, "bytes", p["request_id"])])
        if res.get("new_client_id"):
            p["client_id"] = int(res["new_client_id"])
        if res.get("new_challenge_url"):
            p["challenge_url"] = res["new_challenge_url"]
        if not res.get("refresh_token"):
            return {"done": False, "challenge_url": p.get("challenge_url"),
                    "scanned": bool(res.get("had_remote_interaction"))}
        refresh = res["refresh_token"]
        steamid = str(jwt_claims(refresh).get("sub") or p.get("steamid") or "")
        self.pending = None
        self.store.put(LOST_KEY, None)
        self.store.put(KV_KEY, {"refresh": secret.protect(refresh), "steamid": steamid,
                                "account_name": res.get("account_name") or "",
                                "sessionid": secrets.token_hex(12), "since": int(time.time())})
        if res.get("access_token"):
            self._remember_cookie(f"{steamid}||{res['access_token']}")
        return {"done": True, "account_name": res.get("account_name") or ""}

    def _need_pending(self) -> dict[str, Any]:
        if not self.pending:
            raise SteamError("沒有進行中的登入，請重新開始")
        return self.pending

    # ------------------------------------------------ store cookies
    def _remember_cookie(self, value: str) -> None:
        token = value.split("||", 1)[-1]
        exp = int(jwt_claims(token).get("exp") or time.time() + 3600)
        self._save(cookie=secret.protect(value), cookie_exp=exp)

    def _cookie(self, force: bool = False) -> str:
        st = self._state()
        if not st.get("refresh"):
            raise SteamError("還沒登入 Steam")
        try:
            if not force and st.get("cookie") and st.get("cookie_exp", 0) > time.time() + 600:
                return secret.unprotect(st["cookie"])
            refresh = secret.unprotect(st["refresh"])
        except (OSError, ValueError):
            # Encrypted for another Windows account (or PC): this token can never be used here again.
            raise self._lose("讀不到 Steam 登入資料（可能換了電腦或 Windows 帳號）", st["refresh"]) from None
        if jwt_claims(refresh).get("exp", time.time() + 1) < time.time():
            raise self._lose("儲存的登入資料已過期", st["refresh"])   # shown after 「Steam 登入已失效：」, so no "Steam 登入" here
        value = self._finalize_login(refresh, st) or self._access_token_cookie(refresh, st)
        self._remember_cookie(value)
        return value

    def _finalize_login(self, refresh: str, st: dict[str, Any]) -> str | None:
        """The website's own way to turn a refresh token into store cookies."""
        try:
            r = self.send("POST", "https://login.steampowered.com/jwt/finalizelogin",
                          {"nonce": refresh, "sessionid": st["sessionid"],
                           "redir": STORE + "/login/home/?goto="},
                          {"Origin": STORE, "Referer": STORE + "/"})
            info = r.json() or {}
            for t in info.get("transfer_info") or []:
                u = urllib.parse.urlsplit(t.get("url", ""))
                if u.scheme != "https" or u.hostname != "store.steampowered.com":
                    continue
                tr = self.send("POST", t["url"], {**{k: str(v) for k, v in (t.get("params") or {}).items()},
                                                  "steamID": str(info.get("steamID") or st["steamid"])},
                               {"Origin": STORE, "Referer": STORE + "/"})
                for c in tr.headers.get("set-cookie", []):
                    name, _, rest = c.partition("=")
                    if name.strip() == "steamLoginSecure":
                        val = urllib.parse.unquote(rest.split(";", 1)[0])
                        if "||" in val:
                            return val
        except (SteamError, ValueError, KeyError) as e:
            log.info("finalizelogin failed, falling back: %s", e)
        return None

    def _access_token_cookie(self, refresh: str, st: dict[str, Any]) -> str:
        try:
            res = self._api("GenerateAccessTokenForApp", [(1, "str", refresh), (2, "fixed64", int(st["steamid"]))])
        except SteamRefused as e:
            if e.eresult in LOGIN_REFUSED:
                raise self._lose("Steam 不再接受這次登入（可能改了密碼、在 Steam 登出了所有裝置，或登入已到期）",
                                 st["refresh"]) from None
            log.info("Steam refused a new access token (EResult %s); keeping the sign-in, retry later", e.eresult)
            raise
        if not res.get("access_token"):
            log.info("Steam answered without an access token; keeping the sign-in, retry later")
            raise SteamError("Steam 暫時沒有給新的登入資料，稍後再試")
        return f"{st['steamid']}||{res['access_token']}"

    def _store_request(self, method: str, path: str, form: dict[str, str] | None = None) -> Response:
        if not self.logged_in:
            raise SteamError("還沒登入 Steam")
        st = self._state()
        for attempt in range(2):
            cookie = self._cookie(force=attempt == 1)
            headers = {"Cookie": f"sessionid={st['sessionid']}; steamLoginSecure={urllib.parse.quote(cookie)}; "
                                 f"Steam_Language=tchinese",
                       "Origin": STORE, "Referer": STORE + "/"}
            r = self.send(method, STORE + path, form, headers)
            if r.status in (401, 403) or (r.status == 302 and "login" in (r.header("location") or "")):
                continue  # cookie expired early: refresh once
            return r
        # A fresh cookie refused too. Could still be a hiccup on Steam's side, so this doesn't forget
        # the sign-in; check_login() (which asks for a new token) decides that.
        raise SteamError("Steam 登入失效，請重新登入")

    # ------------------------------------------------ library
    def owned(self, max_age: float = 1800, refresh: bool = False) -> dict[str, set[int]]:
        cached = self.store.get(OWNED_KEY) or {}
        if not refresh and cached.get("ts", 0) > time.time() - max_age:
            return {"apps": set(cached.get("apps", [])), "packages": set(cached.get("packages", []))}
        r = self._store_request("GET", f"/dynamicstore/userdata/?t={int(time.time())}")
        try:
            data = r.json() if r.status == 200 else None
        except ValueError:  # an HTML page, e.g. during Steam maintenance
            data = None
        if not isinstance(data, dict) or "rgOwnedApps" not in data:
            raise SteamError("讀不到 Steam 收藏庫")
        apps, packages = data.get("rgOwnedApps") or [], data.get("rgOwnedPackages") or []
        if not apps and not packages and cached.get("apps"):
            self._cookie(force=True)  # an empty library usually means the cookie stopped working
            raise SteamError("Steam 登入可能失效了，請稍後再試或重新登入")
        self.store.put(OWNED_KEY, {"apps": apps, "packages": packages, "ts": int(time.time())})
        return {"apps": set(apps), "packages": set(packages)}

    def cached_owned_apps(self) -> set[int] | None:
        if not self.logged_in:
            return None
        cached = self.store.get(OWNED_KEY) or {}
        return set(cached["apps"]) if "apps" in cached else None

    @staticmethod
    def _refusal(r: Response, body: Any) -> str:
        """Why Steam turned a free license down, in words, with what Steam itself said."""
        if isinstance(body, dict) and "purchaseresultdetail" in body:
            code = int(body.get("purchaseresultdetail") or 0)
            return PURCHASE_RESULT.get(code) or f"Steam 拒絕了這次領取（錯誤代碼 {code}）"
        text = re.sub(r"<(script|style)\b.*?</\1>", " ", r.body.decode("utf-8", "replace"), flags=re.S | re.I)
        text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))).strip()
        said = f"Steam 的回應：{text[:160]}" if text and not isinstance(body, list) else ""
        if r.status == 429:
            why = "Steam 暫時限制領取次數（HTTP 429），過一陣子再試"
        elif r.status in (401, 403) or r.status == 302:
            why = f"Steam 認為你沒有登入（HTTP {r.status}），請重新登入 Steam 後再試"
        elif r.status >= 500:
            why = f"Steam 伺服器暫時有問題（HTTP {r.status}），稍後再試"
        elif r.status == 200:
            why = ("Steam 回應了，但收藏庫裡沒有出現。常見原因：這是需要主程式的 DLC、"
                   "這個地區不能領、活動已經結束，或帳號受限（例如還沒消費過的受限帳號）")
        else:
            why = f"Steam 拒絕了這次領取（HTTP {r.status}）"
        return f"{why}。{said}" if said else why

    def claim(self, packageid: int, appid: int | None = None) -> bool:
        """Add a free license. True = it is in the library now."""
        if not self.logged_in:
            raise SteamError("還沒登入 Steam")
        st = self._state()
        r = self._store_request("POST", f"/freelicense/addfreelicense/{int(packageid)}",
                                {"ajax": "true", "sessionid": st["sessionid"]})
        try:
            body = r.json()
        except ValueError:
            body = None
        own = self.owned(refresh=True)
        if int(packageid) in own["packages"] or (appid is not None and int(appid) in own["apps"]):
            return True
        raise SteamError(self._refusal(r, body))
