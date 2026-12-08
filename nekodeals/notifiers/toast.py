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

from ..registry import notifier
from . import Notifier

PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$json = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:NEKODEALS_TOAST))
$items = ConvertFrom-Json $json
$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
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


@notifier("windows_toast")
class WindowsToast(Notifier):
    label = "Windows 通知"
    schema = [
        {"key": "max_each", "label": "最多幾則個別通知", "type": "number", "help": "超過就合併成一則摘要"},
        {"key": "show_image", "label": "顯示圖片", "type": "bool"},
        {"key": "toast_title", "label": "標題模板", "type": "text"},
        {"key": "template", "label": "內容模板", "type": "textarea"},
    ]
    """max_each: up to this many deals get their own toast; more become one summary."""
    defaults = {"max_each": 3, "show_image": True,
                "toast_title": "{title}  -{discount_pct}%",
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
        env = {**os.environ, "NEKODEALS_TOAST": base64.b64encode(
            json.dumps(toasts, ensure_ascii=False).encode("utf-8")).decode("ascii")}
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", PS_SCRIPT],
            env=env, capture_output=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode(errors="replace")[:500])
