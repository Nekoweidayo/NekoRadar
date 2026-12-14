"""Methods the web UI calls through pywebview (window.pywebview.api.*).

Every method returns plain JSON data. Errors come back as {"error": "..."}
so the UI can show them instead of failing silently.
"""
from __future__ import annotations

import copy
import functools
import logging
import shutil
import tempfile
import threading
import time
import tomllib
import traceback
import webbrowser
from pathlib import Path
from typing import Any

from .. import AUTHOR, HOMEPAGE, __version__, autostart, epic_owned, local_steam, qr, registry, selfupdate, tomlw
from ..config import DEFAULT_SETTINGS, ConfigError, builtin_about, builtin_sources, load
from ..engine import App
from ..epic_account import RISKS, EpicError
from ..models import Deal
from ..rules import OPS, Rule, RuleError, sort_values
from ..steam_account import NeedsBaseGame, SteamError

log = logging.getLogger("nekoradar.gui")

UI_DEFAULTS = {"theme": "system", "accent": "", "close_to_tray": True, "start_minimized": False,
               "card_size": "normal", "check_updates": True}

FIELD_LABELS = {
    "discount_pct": "折扣", "price_final": "售價", "price_original": "原價", "review_pct": "好評率",
    "review_count": "評論數", "tags": "標籤", "title": "名稱", "free_to_keep": "限時免費",
    "upcoming": "還沒開始", "owned": "已擁有", "store": "商店", "kind": "類型", "hours_left": "剩餘時間",
    "at_history_low": "目前是記錄中最低價", "saving": "省下金額", "developers": "開發商",
    "publishers": "發行商", "review_label": "評價文字", "history_low": "記錄中最低價",
    "history_points": "價格記錄筆數", "is_free": "目前價格是 0", "source": "資料來源",
    "currency": "幣別", "key": "識別碼",
}
OP_LABELS = {
    "==": "等於", "!=": "不等於", ">": "大於", ">=": "大於等於", "<": "小於", "<=": "小於等於",
    "in": "是其中之一", "not_in": "不是其中之一", "contains": "包含", "not_contains": "不包含",
    "contains_any": "包含任一", "contains_all": "全部包含", "contains_none": "都不包含",
    "regex": "符合正規表示式", "not_regex": "不符合正規表示式", "exists": "有資料",
}


def _matches(rule, deal, values) -> bool:
    try:
        return rule.matches(deal, values)
    except Exception as e:  # a broken rule must not hide every deal
        log.warning("rule %s: %s", rule.name, e)
        return False


def safe(fn):
    @functools.wraps(fn)
    def run(*a, **kw):
        try:
            return fn(*a, **kw)
        except (ConfigError, RuleError, SteamError, EpicError, ValueError) as e:
            return {"error": str(e)}
        except Exception as e:
            log.exception("api %s", fn.__name__)
            return {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]}
    return run


class Api:
    def __init__(self, controller):
        self._c = controller   # nekoradar.gui.app.Controller
        self._update = selfupdate.Job(self._install_and_quit)
        from .epic_login import SignIn
        self._epic_sign_in = SignIn(lambda: self._c.require_app().epic_account, on_done=self._epic_signed_in)

    # ------------------------------------------------------------ meta
    @safe
    def info(self) -> dict[str, Any]:
        log.info("介面已載入")
        registry.load_builtins()
        return {
            "version": __version__,
            "homepage": HOMEPAGE,
            "author": AUTHOR,
            "config_path": str(self._c.config_path),
            "fields": [{"key": k, "label": v} for k, v in FIELD_LABELS.items()],
            "ops": [{"key": k, "label": OP_LABELS.get(k, k)} for k in OPS],
            "source_types": {k: {"label": c.label or k, "description": c.description,
                                 "schema": c.schema, "defaults": c.defaults}
                             for k, c in registry.SOURCES.items()},
            "notifier_types": {k: {"label": c.label or k, "schema": c.schema, "defaults": c.defaults,
                                   "advanced": c.advanced}
                               for k, c in registry.NOTIFIERS.items()},
            "autostart": autostart.enabled(),
            "autostart_supported": autostart.supported(),
            "system_accent": _system_accent(),
        }

    @safe
    def state(self) -> dict[str, Any]:
        c = self._c
        app = c.app
        now = time.time()
        sources = []
        settings = {**DEFAULT_SETTINGS, **(c.raw.get("settings") or {})}
        listed = builtin_sources(settings, c.raw.get("rules"))
        for name, cfg in (c.raw.get("sources") or {}).items():
            if name not in listed:
                listed[name] = cfg
        for name, cfg in listed.items():
            last = app.store.get(f"last_run:{name}") if app else None
            src = app.sources.get(name) if app else None
            fail = app.store.get(f"fail:{name}") if app else None
            sources.append({"name": name, "type": cfg.get("type"), "enabled": cfg.get("enabled", True),
                            "builtin": bool(cfg.get("builtin")),
                            "about": builtin_about(name, settings),
                            "terms": cfg.get("terms"),
                            "last_run": last, "failing": bool(fail and fail.get("ts", 0) > (last or 0)),
                            "count": app.store.count_active(name) if app else 0,
                            "next_run": app.due_at(name) if src else None,
                            "account": _wishlist_account(cfg, c.store) if cfg.get("type") == "steam_wishlist" else None})
        return {"scanning": c.scanning, "progress": c.progress, "last_scan": c.last_scan,
                "config_error": c.config_error, "sources": sources, "now": now,
                # changes when a notification's 「我已經有了」 button marked something meanwhile
                "epic_owned_rev": app.epic_owned.rev() if app else None,
                "next_scan": (now + app.next_due_in(now)) if app and app.sources else None}

    # ------------------------------------------------------------ deals
    @safe
    def deals(self, opts: dict[str, Any] | None = None) -> dict[str, Any]:
        opts = opts or {}
        app = self._c.require_app()
        notified = app.store.notified_keys()
        meta = app.store.deal_meta()
        rules = [r for r in app.config.rules if r.enabled]
        rows = []
        q = (opts.get("q") or "").casefold().strip()
        for d in app.store.active_deals(app.sources):
            if app.ignored(d):
                continue
            v = app.values(d)
            if q and q not in d.title.casefold() and not any(q in t.casefold() for t in d.tags):
                continue
            v["matched_rules"] = [r.name for r in rules if _matches(r, d, v)]
            v["notified_rules"] = notified.get(d.key, [])
            v["first_seen"] = meta.get(d.key, {}).get("first_seen")
            rows.append(v)
        rows = sort_values(rows, opts.get("sort") or "-discount_pct")
        return {"deals": rows, "count": len(rows)}

    @safe
    def history(self, key: str) -> list[dict[str, Any]]:
        app = self._c.require_app()
        local = app.store.price_history(key)
        deal = app.store.deal(key)
        return app.history.merged(deal, local) if deal else local

    @safe
    def itad_status(self) -> dict[str, Any]:
        return {"has_key": bool(self._c.require_app().history.itad_key())}

    @safe
    def set_itad_key(self, key: str) -> dict[str, Any]:
        hist = self._c.require_app().history
        if (key or "").strip():
            hist.check_itad_key(key)
        hist.set_itad_key(key)
        return {"has_key": bool(key and key.strip())}

    @safe
    def check_update(self, force: bool = False) -> dict[str, Any]:
        from .. import changelog, updates
        try:
            r = updates.check(force=bool(force))
        except Exception as e:
            log.info("update check failed: %s", e)
            raise ValueError("連不上 GitHub，稍後再試") from None
        r["notes_blocks"] = changelog.for_app(changelog.blocks(r.get("notes") or ""))
        r["can_install"] = selfupdate.can_install()
        return r

    # ------------------------------------------------------------ 下載並安裝 (selfupdate)
    @safe
    def start_update(self) -> dict[str, Any]:
        """Read the latest release again, then download, check and install it in the background.

        The job is taken (stage "preparing") before GitHub is asked, so a cancel from the window
        while that runs is not lost."""
        if not selfupdate.can_install():
            raise ValueError("這份 NekoRadar 不是用安裝檔裝的，請按「前往下載」自己更新")
        from .. import updates
        busy = self._update.prepare()
        if busy:
            return busy
        try:
            updates.check(force=True)   # never an old answer: the release may have been replaced
        except Exception as e:
            self._update.abandon()
            log.info("update check failed: %s", e)
            raise ValueError("連不上 GitHub，稍後再試") from None
        try:
            return self._update.start(updates.latest_release(), prepared=True)
        except selfupdate.UpdateError as e:
            raise ValueError(str(e)) from None
        except Exception:
            self._update.abandon()
            log.exception("start_update")   # no English exception text in the window
            raise ValueError("沒辦法開始下載，詳細情形記在 NekoRadar 的紀錄檔裡") from None

    @safe
    def update_status(self) -> dict[str, Any]:
        return self._update.state()

    @safe
    def cancel_update(self) -> dict[str, Any]:
        return self._update.cancel()

    @safe
    def update_notice(self) -> str | None:
        """Once: the last automatic install did not finish (selfupdate.startup)."""
        notice, selfupdate.NOTICE = selfupdate.NOTICE, None
        return notice

    def _install_and_quit(self, installer: Path, version: str) -> None:
        """The installer is checked: start it, and once it is still running a few seconds later,
        close NekoRadar so it can replace the files (installer.iss waits for the mutex to go away)."""
        log.info("starting installer %s", installer.name)
        selfupdate.launch(installer, version)
        threading.Timer(1.0, self._c.quit).start()  # time for the window to say what happens

    @safe
    def whats_new(self) -> dict[str, Any]:
        """This version's notes from README.md, and whether to open them by themselves now."""
        from .. import changelog
        blocks = changelog.notes(__version__)
        return {"version": __version__, "blocks": blocks,
                "auto": bool(blocks) and changelog.should_show(self._c.ui, __version__)}

    @safe
    def open_url(self, url: str) -> bool:
        if url.startswith(("https://", "http://")):
            webbrowser.open(url)
            return True
        return False

    @safe
    def ignore_deal(self, key: str) -> dict[str, Any]:
        raw = copy.deepcopy(self._c.raw)
        ignore = list(raw.setdefault("settings", {}).get("ignore", []))
        if key not in ignore:
            ignore.append(key)
        raw["settings"]["ignore"] = ignore
        return self._c.save_raw(raw)

    # ------------------------------------------------------------ Steam account
    @safe
    def steam_status(self) -> dict[str, Any]:
        st = self._c.steam().status()
        st["auto_claim"] = bool((self._c.raw.get("settings") or {}).get("auto_claim_steam", False))
        return st

    @safe
    def local_steam_account(self) -> dict[str, Any]:
        """The account name the Steam client on this computer uses, to prefill the sign-in form."""
        found = local_steam.detect() or {}
        return {"account_name": found["account_name"]} if found.get("account_name") else {}

    @safe
    def steam_login_qr(self) -> dict[str, Any]:
        r = self._c.steam().begin_qr()
        return {**r, "qr": qr.svg(r["challenge_url"])}

    @safe
    def steam_login_password(self, account: str, password: str) -> dict[str, Any]:
        return self._c.steam().begin_password(account, password)

    @safe
    def steam_login_code(self, code: str) -> dict[str, Any]:
        self._c.steam().submit_code(code)
        return {"ok": True}

    @safe
    def steam_login_poll(self) -> dict[str, Any]:
        steam = self._c.steam()
        before = (steam.pending or {}).get("challenge_url")
        r = steam.poll()
        if r.get("done"):
            try:
                steam.owned(refresh=True)
            except SteamError as e:
                log.warning("owned after login: %s", e)
            if self._c.store:
                self._c.store.log_event("info", "steam", f"已登入 Steam：{r.get('account_name', '')}")
        elif r.get("challenge_url") and r["challenge_url"] != before:
            r["qr"] = qr.svg(r["challenge_url"])
        return r

    @safe
    def steam_login_cancel(self) -> bool:
        self._c.steam().pending = None
        return True

    @safe
    def steam_logout(self) -> bool:
        self._c.steam().logout()
        return True

    @safe
    def steam_dismiss_lost(self) -> bool:
        self._c.steam().dismiss_lost()
        return True

    @safe
    def steam_refresh_owned(self) -> dict[str, Any]:
        return {"apps": len(self._c.steam().owned(refresh=True)["apps"])}

    @safe
    def steam_claim(self, key: str) -> dict[str, Any]:
        app = self._c.require_app()
        deal = next((d for d in app.store.active_deals() if d.key == key), None)
        if deal is None:
            raise ValueError("找不到這款遊戲，請重新檢查特價")
        def done() -> None:  # as if auto-claim had done it: it won't log it again as 「已經擁有」
            app.store.put(f"claim:{deal.key}", {"done": True, "ts": time.time(), "ends_at": deal.ends_at})

        try:
            # Steam's claim answers "yes" for something already in the library: tell that apart first.
            own = app.steam.owned(refresh=True)
            appid, pkg = deal.extra.get("steam_appid"), deal.extra.get("steam_packageid")
            if (appid and int(appid) in own["apps"]) or (pkg and int(pkg) in own["packages"]):
                done()
                app.log_claim(deal, "owned", manual=True)
                return {"ok": True, "owned": True}
            app.claim_one(deal)
        except NeedsBaseGame as e:
            app.log_claim(deal, "skipped", str(e), manual=True)
            raise
        except SteamError as e:
            app.log_claim(deal, "failed", str(e) or "Steam 沒有說明原因", manual=True)
            raise
        except Exception as e:
            log.warning("claim %s: %s", key, e)
            app.log_claim(deal, "failed", app.claim_error(e), manual=True)
            raise ValueError(app.claim_error(e)) from None
        done()
        app.log_claim(deal, "claimed", manual=True)
        return {"ok": True}

    @safe
    def steam_base_game(self, key: str) -> dict[str, Any] | None:
        """The base game a DLC giveaway needs: {appid, name, free, url}."""
        app = self._c.require_app()
        deal = next((d for d in app.store.active_deals() if d.key == key), None)
        return app.base_game(deal) if deal else None

    @safe
    def steam_open_base_game(self, key: str) -> bool:
        """Ask the Steam client to add the free base game of a DLC giveaway (its own "Play Game"
        button does the same). The page only names the giveaway; which app Steam opens comes from
        the saved deal, so a page can't make this start any other game."""
        app = self._c.require_app()
        deal = next((d for d in app.store.active_deals() if d.key == key), None)
        giveaway = deal is not None and deal.store == "steam" and deal.free_to_keep and deal.price_final == 0
        parent = deal.extra.get("steam_parent_appid") if giveaway else None
        if not str(parent or "").isdigit() or int(parent) <= 0:
            raise ValueError("這不是需要主程式的 Steam DLC")
        import os
        os.startfile(f"steam://run/{int(parent)}")  # type: ignore[attr-defined]
        return True

    # ------------------------------------------------------------ Epic: 我已經有了
    @safe
    def epic_set_owned(self, key: str, owned: bool = True) -> dict[str, Any]:
        """Mark an Epic offer as already owned, or take the mark off. Which offer comes from the
        saved deal, never from the page. rev: the list's new revision, for the window to keep."""
        app = self._c.require_app()
        deal = app.store.deal(str(key))
        if deal is None or deal.store != "epic":
            raise ValueError("找不到這款 Epic 遊戲，請重新檢查特價")
        epic_owned.set_owned(app.store, deal, bool(owned), app.epic_owned)
        return {"ok": True, "owned": bool(owned), "rev": app.epic_owned.rev()}

    @safe
    def epic_owned_status(self) -> dict[str, Any]:
        book = self._c.require_app().epic_owned
        return {"manual": book.manual(), "library": book.library_info(), "rev": book.rev()}

    @safe
    def epic_owned_remove(self, key: str) -> dict[str, Any]:
        """Take one mark off from the 設定 page's list ("<namespace>:<offer id>"); the deal it
        was made on may be gone by now."""
        app = self._c.require_app()
        pair = epic_owned.split_key(key)
        if pair is None:
            raise ValueError("這筆紀錄的格式不對")
        title = next((m["title"] for m in app.epic_owned.manual() if m["key"] == key), key)
        if app.epic_owned.unmark_ids(*pair):
            app.store.log_event("info", "epic", f"《{title}》（Epic）：取消已擁有的標記")
        return {"ok": True, "rev": app.epic_owned.rev()}

    @safe
    def epic_owned_clear(self) -> dict[str, Any]:
        """Forget every 「我已經有了」 mark."""
        app = self._c.require_app()
        n = app.epic_owned.clear_manual()
        if n:
            app.store.log_event("info", "epic", f"清除了 {n} 筆 Epic 已擁有紀錄")
        return {"removed": n, "rev": app.epic_owned.rev()}

    # ------------------------------------------------------------ Epic: sign in to read the library (optional)
    def _epic_signed_in(self, result: dict[str, Any]) -> None:
        self._c.require_app().store.log_event(
            "info", "epic", f"已登入 Epic（只用來讀收藏庫）：收藏庫 {result.get('library_count', 0)} 項")

    @safe
    def epic_library_status(self) -> dict[str, Any]:
        return {**self._c.require_app().epic_account.status(), "risks": RISKS,
                "sign_in": self._epic_sign_in.status()}

    @safe
    def epic_library_agree(self, agreed: bool = False) -> dict[str, Any]:
        """The user ticked the box under the risks. Kept apart from the Steam sign-in."""
        if agreed is not True:
            raise ValueError("要勾選同意才能繼續")
        app = self._c.require_app()
        if not app.epic_account.consented():
            app.epic_account.agree()
            app.store.log_event("info", "epic", "已同意「登入 Epic 讀收藏庫」的風險說明")
        return {"ok": True}

    @safe
    def epic_library_sign_in(self) -> dict[str, Any]:
        """Open Epic's sign-in page in a NekoRadar window."""
        return self._epic_sign_in.open_window()

    @safe
    def epic_library_sign_in_browser(self) -> dict[str, Any]:
        """Open Epic's sign-in page in the user's browser; they paste the code back."""
        return self._epic_sign_in.open_browser()

    @safe
    def epic_library_sign_in_code(self, text: str) -> dict[str, Any]:
        return self._epic_sign_in.submit(text)

    @safe
    def epic_library_sign_in_state(self) -> dict[str, Any]:
        return self._epic_sign_in.status()

    @safe
    def epic_library_sign_in_cancel(self) -> bool:
        self._epic_sign_in.cancel()
        return True

    @safe
    def epic_library_sign_out(self) -> bool:
        """登出並刪除: the saved sign-in, the library read with it and the agreement."""
        self._epic_sign_in.cancel()
        app = self._c.require_app()
        app.epic_account.logout()
        app.store.log_event("info", "epic", "已登出 Epic，並刪除保存的登入和收藏庫資料")
        return True

    @safe
    def epic_library_dismiss_lost(self) -> bool:
        self._c.require_app().epic_account.dismiss_lost()
        return True

    @safe
    def rename_rule(self, old: str, new: str) -> bool:
        """Keep a renamed rule's "already notified" memory."""
        self._c.require_app().store.rename_rule(old, new)
        return True

    @safe
    def ignored_list(self) -> list[dict[str, str]]:
        keys = list((self._c.raw.get("settings") or {}).get("ignore", []))
        titles = self._c.store.titles(keys) if self._c.store else {}
        return [{"key": k, "title": titles.get(k) or k} for k in keys]

    # ------------------------------------------------------------ scanning
    @safe
    def scan_now(self, sources: list[str] | None = None) -> dict[str, Any]:
        return {"started": self._c.request_scan(sources or None)}

    @safe
    def preview_rule(self, rule: dict[str, Any]) -> dict[str, Any]:
        """How many stored deals a (possibly unsaved) rule matches right now."""
        app = self._c.require_app()
        r = Rule.from_config({**rule, "enabled": True, "name": rule.get("name") or "preview"})
        hits = []
        for d in app.store.active_deals(app.sources):
            if app.ignored(d):
                continue
            v = app.values(d)
            if r.matches(d, v):  # errors here are shown to the person editing the rule
                hits.append(v)
        hits = sort_values(hits, r.sort)
        return {"count": len(hits), "limit": r.limit, "sample": [{"title": h["title"], "discount_pct": h["discount_pct"],
                                                "price_text": h["price_text"], "store": h["store"]}
                                               for h in hits[:8]]}

    # ------------------------------------------------------------ config
    @safe
    def get_config(self) -> dict[str, Any]:
        return {"config": self._c.raw, "ui": self._c.ui}

    @safe
    def save_config(self, raw: dict[str, Any]) -> dict[str, Any]:
        return self._c.save_raw(raw)

    @safe
    def get_config_text(self) -> str:
        return self._c.config_path.read_text(encoding="utf-8-sig")

    @safe
    def save_config_text(self, text: str) -> dict[str, Any]:
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            return {"error": f"TOML 語法錯誤：{e}"}
        return self._c.save_text(text)

    @safe
    def save_ui(self, ui: dict[str, Any]) -> dict[str, Any]:
        self._c.save_ui(ui)
        return {"ok": True}

    @safe
    def set_autostart(self, on: bool) -> dict[str, Any]:
        autostart.set_enabled(bool(on))
        return {"ok": True, "autostart": autostart.enabled()}

    @safe
    def test_notifier(self, name: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        app = self._c.require_app()
        if cfg:
            if cfg.get("type") in ("command", "file"):  # these run programs / write files: test saved ones only
                saved = (self._c.raw.get("notifiers") or {}).get(name)
                if saved != cfg:
                    raise ValueError("這種通知方式要先儲存，才能傳送測試")
            cls = registry.NOTIFIERS[cfg["type"]]
            notifier = cls(name, cfg, app.http, app.config.base)
        else:
            notifier = app.notifiers[name]
        sample = Deal(store="steam", id="0", title="NekoRadar 測試通知", url="https://store.steampowered.com/",
                      currency="TWD", price_final=0, price_original=299, discount_pct=100, free_to_keep=True,
                      ends_at=int(time.time()) + 86400 * 3, tags=["測試"], source="test")
        notifier.send("測試", [{**sample.fields(), "rule": "測試"}])
        return {"ok": True}

    @safe
    def events(self, limit: int = 200) -> list[dict[str, Any]]:
        return self._c.require_app().store.events(limit)

    @safe
    def forget_notified(self, rule: str | None = None) -> dict[str, Any]:
        return {"removed": self._c.require_app().store.forget(rule)}

    @safe
    def open_folder(self) -> bool:
        import os
        os.startfile(str(self._c.config_path.parent))  # type: ignore[attr-defined]
        return True

    @safe
    def window_action(self, action: str) -> bool:
        self._c.window_action(action)
        return True


def _wishlist_account(cfg: dict[str, Any], store) -> dict[str, str] | None:
    """Whose public wishlist this source reads, as the scan will: {via, name}; None = nobody."""
    from ..sources.steam import wishlist_account
    if store is None:
        return None
    try:
        who = wishlist_account(cfg.get("steamid", ""), store)
    except Exception:  # never let detection break the source list
        log.debug("wishlist account", exc_info=True)
        return None
    return {"via": who["via"], "name": who["name"]} if who else None


def _system_accent() -> dict[str, str] | None:
    """Windows accent colour, in the shades Windows itself uses for each theme."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Accent") as k:
            pal = winreg.QueryValueEx(k, "AccentPalette")[0]
    except (OSError, ImportError):
        return None
    if len(pal) < 32:
        return None
    shade = lambda i: "#" + pal[i * 4:i * 4 + 3].hex()  # noqa: E731  (light3, light2, light1, base, dark1, dark2, dark3)
    return {"light": shade(4), "dark": shade(1)}


def validate_text(text: str) -> None:
    """Write to a temp file next to nothing and load it, to reuse every check."""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "config.toml"
        p.write_text(text, encoding="utf-8")
        load(p)


def backup(path: Path) -> None:
    if path.exists():
        shutil.copyfile(path, path.with_suffix(".toml.bak"))


def dump(raw: dict[str, Any]) -> str:
    return tomlw.dumps(raw, header="# NekoRadar 設定檔（由程式寫入；也可以手動編輯）")

