"""Which Steam account is signed in to the Steam client on this computer.

Reads only account identity, never credentials:
  - HKCU\\Software\\Valve\\Steam: SteamPath (where Steam is installed),
    and ActiveProcess\\ActiveUser (the account id of the running client, 0 if none);
  - <SteamPath>\\config\\loginusers.vdf: SteamID64, AccountName and MostRecent
    of the accounts that have signed in to this client.
Files that hold sign-in tokens (config.vdf with ConnectCache, local.vdf, ssfn*)
are never opened. The result is not logged.

Any problem (no Steam, not Windows, unreadable or malformed file) gives None,
so callers simply behave as if there were no local account.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable

STEAM_KEY = r"Software\Valve\Steam"
ACTIVE_KEY = r"Software\Valve\Steam\ActiveProcess"
LOGINUSERS = ("config", "loginusers.vdf")
STEAMID64_BASE = 76561197960265728
MAX_BYTES = 1 << 20  # loginusers.vdf is a few hundred bytes per account

RegRead = Callable[[str, str], object]   # (subkey under HKCU, value name) -> value or None
FileRead = Callable[[Path], str]


class VdfError(ValueError):
    pass


def parse_vdf(text: str) -> dict:
    """Parse Valve's text KeyValues format (quoted keys and values, nested braces)."""
    tokens = _tokens(text)
    pos = 0

    def block(depth: int) -> dict:
        nonlocal pos
        out: dict = {}
        while pos < len(tokens):
            tok = tokens[pos]
            if tok == "}":
                if depth == 0:
                    raise VdfError("unexpected }")
                pos += 1
                return out
            if tok == "{":
                raise VdfError("unexpected {")
            pos += 1
            if pos >= len(tokens):
                raise VdfError("key without value")
            nxt = tokens[pos]
            if nxt == "{":
                pos += 1
                out[tok[1:]] = block(depth + 1)
            elif nxt == "}":
                raise VdfError("key without value")
            else:
                pos += 1
                out[tok[1:]] = nxt[1:]
        if depth:
            raise VdfError("missing }")
        return out

    return block(0)


def _tokens(text: str) -> list[str]:
    """Strings come back prefixed with a quote mark so they can't be confused with braces."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c in "{}":
            out.append(c)
            i += 1
        elif c == "/" and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c == '"':
            i += 1
            buf = []
            while True:
                if i >= n:
                    raise VdfError("unterminated string")
                c = text[i]
                if c == "\\" and i + 1 < n:
                    buf.append({"n": "\n", "t": "\t"}.get(text[i + 1], text[i + 1]))
                    i += 2
                elif c == '"':
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            out.append('"' + "".join(buf))
        else:  # unquoted token
            j = i
            while j < n and not text[j].isspace() and text[j] not in '{}"':
                j += 1
            out.append('"' + text[i:j])
            i = j
    return out


def _valid_steamid(s: str) -> bool:
    return len(s) == 17 and s.isdigit() and s.startswith("7656119")


def pick_account(users: dict, active_account_id: int = 0) -> dict | None:
    """Choose one account from loginusers.vdf's "users" block.

    The account the running client is signed in to wins; then the one marked
    MostRecent; then the newest Timestamp."""
    accounts = []
    for sid, info in users.items():
        sid = str(sid).strip()
        if not _valid_steamid(sid) or not isinstance(info, dict):
            continue
        name = str(info.get("AccountName") or "").strip()
        accounts.append({"steamid": sid, "account_name": name,
                         "_recent": str(info.get("MostRecent") or info.get("mostrecent") or "") == "1",
                         "_ts": int(info["Timestamp"]) if str(info.get("Timestamp", "")).isdigit() else 0})
    if active_account_id:
        active = str(STEAMID64_BASE + active_account_id)
        for a in accounts:
            if a["steamid"] == active:
                return _public(a)
        if _valid_steamid(active):  # running client, but not (yet) in loginusers.vdf
            return {"steamid": active, "account_name": ""}
    recent = [a for a in accounts if a["_recent"]] or accounts
    if not recent:
        return None
    return _public(max(recent, key=lambda a: a["_ts"]))


def _public(a: dict) -> dict:
    return {"steamid": a["steamid"], "account_name": a["account_name"]}


def detect(reg_read: RegRead | None = None, read_file: FileRead | None = None) -> dict | None:
    """{"steamid": "7656119…", "account_name": "…"} of this computer's Steam account, or None."""
    try:
        reg_read = reg_read or _reg_read
        read_file = read_file or _read_file
        steam_path = reg_read(STEAM_KEY, "SteamPath")
        active = reg_read(ACTIVE_KEY, "ActiveUser")
        active_id = active if isinstance(active, int) and 0 < active < 1 << 32 else 0
        users: dict = {}
        if isinstance(steam_path, str) and steam_path.strip():
            try:
                data = parse_vdf(read_file(Path(steam_path.strip()).joinpath(*LOGINUSERS)))
            except (OSError, UnicodeDecodeError, VdfError):
                data = {}
            found = data.get("users") if isinstance(data, dict) else None
            users = found if isinstance(found, dict) else {}
        return pick_account(users, active_id)
    except Exception:  # never let detection break a scan or the UI
        return None


def _reg_read(subkey: str, name: str) -> object:
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _read_file(path: Path) -> str:
    if path.name != LOGINUSERS[-1]:  # this module reads loginusers.vdf and nothing else
        raise OSError("not loginusers.vdf")
    with open(path, "rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise OSError("loginusers.vdf too large")
    return raw.decode("utf-8")
