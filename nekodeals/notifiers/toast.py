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

from .. import paths
from ..registry import notifier
from . import Notifier

APP_ID = "NekoDeals.App"
POWERSHELL_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
_registered: str | None = None


def _icon_png() -> Path | None:
    shipped = paths.CODE_ROOT / "nekodeals" / "gui" / "web" / "icon.png"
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
    """Register NekoDeals as a toast sender so notifications say "NekoDeals"
    with our icon instead of "Windows PowerShell". Falls back to PowerShell's id."""
    global _registered
    if _registered:
        return _registered
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{APP_ID}") as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "NekoDeals")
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
$json = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:NEKODEALS_TOAST))
$items = ConvertFrom-Json $json
$appId = $env:NEKODEALS_AUMID
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId)
foreach ($t in $items) {
  $e = { param($s) [Security.SecurityElement]::Escape([string]$s) }
  $img = ''
  if ($t.image) { $img = '<image placement="hero" src="' + (& $e $t.image) + '"/>' }
  $xml = '<toast activationType="protocol" launch="' + (& $e $t.url) + '"><visual><binding template="ToastGeneric">' +
         '<text>' + (& $e $t.title) + '</text><text>' + (& $e $t.body) + '</text>' + $img +
         '</binding></visual><audio src="ms-winsoundevent:Notification.Default"/></toast>'
  $doc = New-Object Windows.Data.Xml.Dom.XmlDocument
  $doc.LoadXml($xml)
  $notifier.Show([Windows.UI.Notifications.ToastNotification]::new($doc))
}
"""


def _powershell() -> str:
    """Full path, so a powershell.exe in the current folder or on PATH can't stand in for it."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    full = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(full) if full.exists() else "powershell.exe"


@notifier("windows_toast")
class WindowsToast(Notifier):
    label = "Windows 通知"
    schema = [
        {"key": "max_each", "label": "一次最多跳幾則通知", "type": "number", "help": "超過就合併成一則，列出所有遊戲名稱"},
        {"key": "show_image", "label": "顯示遊戲圖片", "type": "bool"},
        {"key": "toast_title", "label": "標題格式", "type": "text", "advanced": True},
        {"key": "template", "label": "內容格式", "type": "textarea", "advanced": True, "help": "可用 {title} 名稱、{off_text} 折扣或「免費」、{price_text} 價格、{original_text} 原價、{ends_hint} 結束時間、{url} 連結"},
    ]
    """max_each: up to this many deals get their own toast; more become one summary."""
    defaults = {"max_each": 3, "show_image": True,
                "toast_title": "{title}  {off_text}",
                "template": "{price_text}（原價 {original_text}）{ends_hint}"}

    def build(self, rule, items, template=""):
        if len(items) <= int(self.cfg["max_each"]):
            return [{"title": self.text(v, self.cfg["toast_title"]), "body": self.text(v, template),
                     "url": v.get("url") or "", "image": v.get("image", "") if self.cfg["show_image"] else ""}
                    for v in items]
        names = "、".join(v.get("title", "") for v in items[:5])
        more = f" 等 {len(items)} 款" if len(items) > 5 else ""
        return [{"title": f"NekoDeals：{rule}（{len(items)}）", "body": names + more,
                 "url": items[0].get("url") or "", "image": ""}]

    def send(self, rule, items, template=""):
        if sys.platform != "win32":
            raise RuntimeError("windows_toast 只能在 Windows 使用")
        toasts = self.build(rule, items, template)
        env = {**os.environ, "NEKODEALS_AUMID": app_id(), "NEKODEALS_TOAST": base64.b64encode(
            json.dumps(toasts, ensure_ascii=False).encode("utf-8")).decode("ascii")}
        result = subprocess.run(
            [_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", PS_SCRIPT],
            env=env, capture_output=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode(errors="replace")[:500])
