"""Windows toast notifications through PowerShell (no extra packages).

Clicking a toast opens the deal page. Data reaches PowerShell through an
environment variable as base64 JSON, so titles never touch the command line.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

from .. import paths, protocol
from ..registry import notifier
from . import Notifier

APP_ID = "NekoRadar.App"
POWERSHELL_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
_registered: str | None = None


def _icon_png() -> Path | None:
    shipped = paths.CODE_ROOT / "nekoradar" / "gui" / "web" / "icon.png"
    if shipped.exists():
        return shipped
    out = paths.home() / "data" / "icon.png"
    if out.exists():
        return out
    try:
        from ..gui.icon import make_icon
        out.parent.mkdir(parents=True, exist_ok=True)
        make_icon(128).save(out)
        return out
    except Exception:  # Pillow missing (stdlib-only CLI): no icon
        return None


def app_id() -> str:
    """Register NekoRadar as a toast sender so notifications say "NekoRadar"
    with our icon instead of "Windows PowerShell". Falls back to PowerShell's id."""
    global _registered
    if _registered:
        return _registered
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{APP_ID}") as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "NekoRadar")
            icon = _icon_png()
            if icon:
                winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, str(icon))
        _registered = APP_ID
    except (OSError, ImportError):
        _registered = POWERSHELL_ID
    return _registered

PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$json = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:NEKORADAR_TOAST))
$items = ConvertFrom-Json $json
$appId = $env:NEKORADAR_AUMID
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId)
foreach ($t in $items) {
  $e = { param($s) [Security.SecurityElement]::Escape([string]$s) }
  $img = ''
  if ($t.image) { $img = '<image placement="hero" src="' + (& $e $t.image) + '"/>' }
  $acts = ''
  foreach ($a in @($t.actions)) {
    if ($a) { $acts += '<action activationType="protocol" content="' + (& $e $a.label) + '" arguments="' + (& $e $a.url) + '"/>' }
  }
  if ($acts) { $acts = '<actions>' + $acts + '</actions>' }
  $launch = ''
  if ($t.url) { $launch = ' activationType="protocol" launch="' + (& $e $t.url) + '"' }
  $xml = '<toast' + $launch + '><visual><binding template="ToastGeneric">' +
         '<text>' + (& $e $t.title) + '</text><text>' + (& $e $t.body) + '</text>' + $img +
         '</binding></visual>' + $acts + '<audio src="ms-winsoundevent:Notification.Default"/></toast>'
  $doc = New-Object Windows.Data.Xml.Dom.XmlDocument
  $doc.LoadXml($xml)
  $notifier.Show([Windows.UI.Notifications.ToastNotification]::new($doc))
}
"""


MAX_ACTIONS = 3   # Windows shows at most five buttons; long names need the room
MORE_IN_APP = "其他的請在程式裡標記"


def mark_link(v: dict) -> str | None:
    """The 「我已經有了」 link for one item, or None: only for an Epic giveaway that can be marked
    (engine.values says epic_markable), isn't owned yet, and only while a nekoradar: link would
    actually reach this copy of NekoRadar. Built here, from the ids, never taken from the values."""
    if not (v.get("epic_markable") and v.get("free_to_keep") and v.get("owned") is not True):
        return None
    url = protocol.mark_url(str(v.get("epic_namespace") or ""), str(v.get("epic_offer_id") or ""))
    if protocol.parse(url) is None or not protocol.registered():
        return None
    return url


def _short(title: str, n: int = 14) -> str:
    """At most n characters; a cut title ends in 「…」 so it doesn't look like the whole name."""
    return title if len(title) <= n else title[:n - 1] + "…"


def _with_actions(toast: dict, items: list[dict]) -> dict:
    """Add 「我已經有了」 buttons for the Epic giveaways in this notification. One game: the plain
    words; several: each button names its game, at most MAX_ACTIONS, and the text says the rest
    are marked in the app. No button, no "actions" key."""
    marks = [(v.get("title") or "", url) for v in items if (url := mark_link(v))]
    if len(marks) == 1 and len(items) == 1:
        toast["actions"] = [{"label": "我已經有了", "url": marks[0][1]}]
    elif marks:
        toast["actions"] = [{"label": f"已有：{_short(title)}", "url": url} for title, url in marks[:MAX_ACTIONS]]
        if len(marks) > MAX_ACTIONS:
            toast["body"] = f"{toast['body']}\n{MORE_IN_APP}"
    return toast


def _powershell() -> str:
    """Full path, so a powershell.exe in the current folder or on PATH can't stand in for it."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    full = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(full) if full.exists() else "powershell.exe"


@notifier("windows_toast")
class WindowsToast(Notifier):
    label = "Windows 通知"
    batch = True
    schema = [
        {"key": "show_image", "label": "顯示遊戲圖片", "type": "bool", "help": "每次檢查最多只跳一則通知：一款就顯示詳細資料，多款就列出名稱"},
        {"key": "toast_title", "label": "標題格式", "type": "text", "advanced": True},
        {"key": "template", "label": "內容格式", "type": "textarea", "advanced": True, "help": "可用 {title} 名稱、{off_text} 折扣或「免費」、{price_text} 價格、{original_text} 原價、{ends_hint} 結束時間、{url} 連結"},
    ]
    defaults = {"max_each": 1, "show_image": True,
                "toast_title": "{title}  {off_text}",
                "template": "{price_text}（原價 {original_text}）{ends_hint}"}

    def build(self, rule, items, template=""):
        if len(items) <= int(self.cfg["max_each"]):
            return [_with_actions({"title": self.text(v, self.cfg["toast_title"]),
                                   "body": self.text(v, template) + ("\n可能已擁有" if v.get("owned_maybe") else ""),
                                   "url": v.get("url") or "",
                                   "image": v.get("image", "") if self.cfg["show_image"] else ""}, [v])
                    for v in items]
        names = "、".join(v.get("title", "") for v in items[:5])
        more = f" 等 {len(items)} 款" if len(items) > 5 else ""
        return [_with_actions({"title": f"NekoRadar：{rule}（{len(items)}）", "body": names + more,
                               "url": items[0].get("url") or "", "image": ""}, items)]

    def build_batch(self, groups):
        """Everything from one check as a single toast."""
        seen, flat = set(), []
        for rule, items, template in groups:
            for v in items:
                if v.get("key") not in seen:
                    seen.add(v.get("key"))
                    flat.append((rule, v, template))
        if not flat:
            return []
        if len(flat) == 1:
            rule, v, template = flat[0]
            return self.build(rule, [v], template)
        rules = list(dict.fromkeys(r for r, _, _ in flat))
        head = rules[0] if len(rules) == 1 else "、".join(rules[:3])
        names = "、".join(v.get("title", "") for _, v, _ in flat[:5])
        more = f" 等 {len(flat)} 款" if len(flat) > 5 else ""
        return [_with_actions({"title": f"NekoRadar：{head}（{len(flat)} 款）", "body": names + more,
                               "url": flat[0][1].get("url") or "", "image": ""}, [v for _, v, _ in flat])]

    def show_plain(self, title: str, body: str) -> None:
        """A notification that is only words (no link, no picture)."""
        self._show([{"title": title, "body": body, "url": "", "image": ""}])

    def send_batch(self, groups):
        self._show(self.build_batch(groups))

    def send(self, rule, items, template=""):
        self._show(self.build(rule, items, template))

    def _show(self, toasts):
        if not toasts:
            return
        if sys.platform != "win32":
            raise RuntimeError("windows_toast 只能在 Windows 使用")
        env = {**os.environ, "NEKORADAR_AUMID": app_id(), "NEKORADAR_TOAST": base64.b64encode(
            json.dumps(toasts, ensure_ascii=False).encode("utf-8")).decode("ascii")}
        result = subprocess.run(
            [_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", PS_SCRIPT],
            env=env, capture_output=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode(errors="replace")[:500])
