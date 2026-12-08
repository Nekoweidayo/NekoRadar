"""Discord webhook with one embed per deal (10 embeds per message)."""
from __future__ import annotations

from ..registry import notifier
from . import Notifier, PartialSend

COLORS = {"steam": 0x1B2838, "epic": 0x2A2A2A}


@notifier("discord_webhook")
class DiscordWebhook(Notifier):
    label = "Discord"
    schema = [
        {"key": "url", "label": "Webhook 網址", "type": "secret", "help": "在 Discord 伺服器設定裡建立 Webhook 後複製的網址", "guide": "discord"},
        {"key": "show_image", "label": "顯示遊戲圖片", "type": "bool"},
        {"key": "username", "label": "顯示名稱", "type": "text", "advanced": True},
        {"key": "avatar_url", "label": "頭像圖片網址", "type": "text", "advanced": True},
        {"key": "mention", "label": "要提及的人", "type": "text", "advanced": True, "help": "例如 <@使用者ID> 或 <@&身分組ID>"},
        {"key": "embed_title", "label": "標題格式", "type": "text", "advanced": True},
        {"key": "template", "label": "內容格式", "type": "textarea", "advanced": True, "help": "可用 {title} 名稱、{off_text} 折扣或「免費」、{price_text} 價格、{original_text} 原價、{ends_hint} 結束時間、{url} 連結"},
    ]
    defaults = {"url": "", "username": "NekoDeals", "avatar_url": "", "mention": "",
                "embed_title": "{title}  {off_text}", "show_image": True,
                "template": "**{price_text}**  ~~{original_text}~~{ends_hint}\n{review_label} {tags_text}"}

    def send(self, rule, items, template=""):
        url = self.cfg["url"]
        if not url:
            raise ValueError(f"通知「{self.name}」沒有設定 url")
        for i in range(0, len(items), 10):
            embeds = []
            for v in items[i:i + 10]:
                embed = {
                    "title": self.text(v, self.cfg["embed_title"])[:256],
                    "url": v.get("url") or None,
                    "description": self.text(v, template)[:4000],
                    "color": COLORS.get(v.get("store"), 0x5865F2),
                    "footer": {"text": f"{v.get('store', '')} · {rule}"},
                }
                if self.cfg["show_image"] and v.get("image"):
                    embed["image"] = {"url": v["image"]}
                embeds.append(embed)
            body = {"username": self.cfg["username"], "embeds": embeds,
                    "allowed_mentions": {"parse": ["users", "roles"]}}
            if self.cfg["avatar_url"]:
                body["avatar_url"] = self.cfg["avatar_url"]
            if self.cfg["mention"] and i == 0:
                body["content"] = self.cfg["mention"]
            try:
                self.http.post_json(url, body)
            except Exception as e:
                if i == 0:
                    raise
                raise PartialSend(i, e) from e  # the first i already arrived
