"""Telegram delivery (Bot API sendMessage), alongside ntfy.

Posts each alert to TELEGRAM_CHAT_ID: a channel (``@channelname`` or its
numeric ``-100…`` id; the bot must be a channel admin allowed to post) or a
private chat. The title is bold, followed by the message lines and an
"Open BookMyShow" button for the alert's link. Low-priority alerts (the daily
heartbeat) are sent silently.

The bot token is never written to logs.
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from typing import Any, Callable

import requests

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/sendMessage"
MAX_LEN = 4096  # Telegram's message length limit


@dataclass
class TelegramSender:
    token: str
    chat_id: str
    post: Callable[..., Any] = requests.post

    def build(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Turn an ntfy-style payload (title/message/priority/click) into sendMessage data."""
        text = f"<b>{html.escape(payload.get('title', ''))}</b>"
        message = payload.get("message", "")
        if message:
            text += "\n" + html.escape(message)
        data: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": text[:MAX_LEN],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "disable_notification": payload.get("priority", 3) <= 2,
        }
        click = payload.get("click")
        if click:
            data["reply_markup"] = {"inline_keyboard": [[
                {"text": "🎟 Open BookMyShow", "url": click}]]}
        return data

    def send(self, payload: dict[str, Any]) -> bool:
        try:
            resp = self.post(API.format(token=self.token), json=self.build(payload), timeout=15)
        except requests.RequestException as exc:
            log.error("Telegram request failed: %s", type(exc).__name__)
            return False
        if resp.status_code != 200:
            try:
                why = resp.json().get("description", "")
            except ValueError:
                why = ""
            log.error("Telegram returned HTTP %s %s", resp.status_code, why)
            return False
        return True
