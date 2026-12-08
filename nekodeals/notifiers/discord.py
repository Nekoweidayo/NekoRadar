"""Discord webhook with one embed per deal (10 embeds per message)."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from .. import DOWNLOAD_URL
from ..models import format_price
from ..registry import notifier
from . import Notifier, PartialSend

STORE_NAMES = {"steam": "Steam", "epic": "Epic Games Store"}
OLD_TEMPLATE = "**{price_text}**  ~~{original_text}~~{ends_hint}\n{review_label} {tags_text}"
OLD_TITLE = "{title}  {off_text}"


def _color(v: dict[str, Any]) -> int:
    if v.get("price_final") == 0:
        return 0x3BA55D            # free: green
    pct = int(v.get("discount_pct") or 0)
    if pct >= 75:
        return 0xF0A020            # big discount: orange
    if pct >= 50:
        return 0xE8C547            # yellow
    return 0x5865F2                # Discord blurple


@notifier("discord_webhook")
class DiscordWebhook(Notifier):
    label = "Discord"
    schema = [
        {"key": "url", "label": "Webhook 網址", "type": "secret", "help": "在 Discord 伺服器設定裡建立 Webhook 後複製的網址", "guide": "discord"},
        {"key": "show_image", "label": "顯示遊戲圖片", "type": "bool"},
        {"key": "buttons", "label": "附上按鈕", "type": "bool", "help": "每款遊戲下面有「前往商店」和「價格紀錄」按鈕"},
        {"key": "username", "label": "顯示名稱", "type": "text", "advanced": True},
        {"key": "avatar_url", "label": "頭像圖片網址", "type": "text", "advanced": True},
        {"key": "mention", "label": "要提及的人", "type": "text", "advanced": True, "help": "例如 <@使用者ID> 或 <@&身分組ID>"},
        {"key": "embed_title", "label": "標題格式", "type": "text", "advanced": True},
        {"key": "template", "label": "內容格式", "type": "textarea", "advanced": True, "help": "留空使用內建排版。可用 {title} 名稱、{off_text} 折扣或「免費」、{price_text} 價格、{original_text} 原價、{ends_hint} 結束時間、{url} 連結"},
    ]
    defaults = {"url": "", "username": "NekoDeals", "avatar_url": "", "mention": "",
                "embed_title": "{title}", "show_image": True, "buttons": True, "template": ""}

    def send(self, rule, items, template=""):
        url = self.cfg["url"]
        if not url:
            raise ValueError(f"通知「{self.name}」沒有設定 url")
        # Discord allows 5 rows of buttons: one per game, plus one for 「下載 NekoDeals」
        download = self.cfg["buttons"] and DOWNLOAD_URL.startswith("https://")
        size = 4 if download else 5
        for i in range(0, len(items), size):
            embeds = []
            chunk = items[i:i + size]
            for v in chunk:
                embed = self.embed(rule, v, template)
                embeds.append(embed)
            body = {"username": self.cfg["username"], "embeds": embeds,
                    "allowed_mentions": {"parse": ["users", "roles"]}}
            if self.cfg["avatar_url"]:
                body["avatar_url"] = self.cfg["avatar_url"]
            if i == 0:
                head = f"**{rule}**" + (f" · {len(items)} 款" if len(items) > 1 else "")
                body["content"] = (self.cfg["mention"] + " " + head).strip() if self.cfg["mention"] else head
            rows = [r for r in (self.button_row(v, many=len(chunk) > 1) for v in chunk) if r] if self.cfg["buttons"] else []
            if download and i + size >= len(items):  # once, under the last message
                rows.append({"type": 1, "components": [
                    {"type": 2, "style": 5, "label": "下載 NekoDeals", "url": DOWNLOAD_URL}]})
            target = url
            if rows:
                body["components"] = rows
                target = url + ("&" if "?" in url else "?") + "with_components=true"  # link buttons on a plain webhook
            try:
                self.http.post_json(target, body)
            except Exception as e:
                if i == 0:
                    raise
                raise PartialSend(i, e) from e  # the first i already arrived

    def embed(self, rule: str, v: dict[str, Any], template: str = "") -> dict[str, Any]:
        title_fmt = self.cfg["embed_title"] if self.cfg["embed_title"] != OLD_TITLE else "{title}"
        custom = template or (self.cfg["template"] if self.cfg["template"] != OLD_TEMPLATE else "")
        cur = v.get("currency") or ""
        free = v.get("price_final") == 0
        if custom:
            desc = self.text(v, custom)
        else:
            price = ("**即將免費**" if v.get("upcoming") else "**免費領取**") if free else f"**{v.get('price_text', '?')}**"
            orig = v.get("original_text")
            if orig and orig not in ("?", "免費") and orig != v.get("price_text"):
                price += f"　~~{orig}~~"
            desc = "### " + price
        fields = []
        off = "免費" if free else (f"-{v['discount_pct']}%" if v.get("discount_pct") else "")
        if off:
            fields.append({"name": "折扣", "value": off, "inline": True})
        if v.get("upcoming") and v.get("starts_at"):
            fields.append({"name": "開始", "value": f"<t:{int(v['starts_at'])}:R>", "inline": True})
        elif v.get("ends_at"):
            e = int(v["ends_at"])
            fields.append({"name": "結束", "value": f"<t:{e}:R>\n<t:{e}:d>", "inline": True})
        if v.get("review_label"):
            pct = f"（{v['review_pct']}%）" if v.get("review_pct") else ""
            fields.append({"name": "評價", "value": f"{v['review_label']}{pct}", "inline": True})
        if v.get("at_history_low"):
            fields.append({"name": "價格紀錄", "value": "目前是史低", "inline": True})
        elif v.get("history_low") is not None and not free and v["history_low"] < (v.get("price_final") or 0):
            fields.append({"name": "史低", "value": format_price(v["history_low"], cur), "inline": True})
        if v.get("owned"):
            fields.append({"name": "收藏庫", "value": "已擁有", "inline": True})
        embed = {
            "author": {"name": STORE_NAMES.get(v.get("store"), v.get("store") or "")},
            "title": self.text(v, title_fmt)[:256],
            "url": v.get("url") or None,
            "description": desc[:4000],
            "color": _color(v),
            "fields": fields[:25],
            "footer": {"text": f"NekoDeals · {rule}"},
            "timestamp": datetime.fromtimestamp(time.time(), timezone.utc).isoformat(),
        }
        if self.cfg["show_image"] and v.get("image"):
            embed["image"] = {"url": v["image"]}
        return embed

    @staticmethod
    def button_row(v: dict[str, Any], many: bool) -> dict[str, Any] | None:
        """Link buttons for one game (Discord only allows http/https links)."""
        buttons = []
        url = v.get("url") or ""
        if url.startswith(("https://", "http://")):
            label = "免費領取" if v.get("price_final") == 0 and not v.get("upcoming") else "前往商店"
            if many:  # which row is which game: a short name is enough
                title = str(v.get("title") or "").strip()
                label = title[:12] + ("…" if len(title) > 12 else "") or label
            buttons.append({"type": 2, "style": 5, "label": label[:80], "url": url[:512]})
        appid = v.get("steam_appid")
        if v.get("store") == "steam" and appid:
            buttons.append({"type": 2, "style": 5, "label": "價格" if many else "價格紀錄", "url": f"https://steamdb.info/app/{int(appid)}/"})
        return {"type": 1, "components": buttons} if buttons else None
