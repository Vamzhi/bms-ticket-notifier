"""ntfy notification engine (JSON publishing API, https://docs.ntfy.sh/publish/).

POSTs ``{"topic", "title", "message", "priority", "tags", "click"}`` to the
server root. ``NTFY_TOKEN`` (optional) is sent as a Bearer token. Neither the
token nor the full topic name is ever written to logs.

AUTO_OPEN: tapping any notification opens its ``click`` URL whether AUTO_OPEN
is on or off. With AUTO_OPEN=true an extra "Open BookMyShow" action button is
added. A GitHub Actions runner cannot open a browser on your phone; see the
README for the on-device automation option.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable

import requests

from models import Event
from notifications.telegram import TelegramSender
from providers.bms_showtimes import seat_layout_url

log = logging.getLogger(__name__)

PRIORITY: dict[str, int] = {
    "seat_unlock": 5,
    "back": 5,
    "returned": 5,
    "date_open": 5,
    "new_screen": 4,
    "improved": 4,
    "new_show": 3,
    "filling": 3,
    "sold_out": 3,
    "venue_removed": 3,
    "blocked": 5,
    "recovered": 4,
    "heartbeat": 2,
}

TAGS: dict[str, list[str]] = {
    "seat_unlock": ["fire", "seat"],
    "back": ["fire", "seat"],
    "returned": ["repeat", "movie"],
    "new_screen": ["movie", "new"],
    "new_show": ["movie"],
    "filling": ["zap"],
    "sold_out": ["no_entry"],
    "venue_removed": ["no_entry_sign"],
    "improved": ["green_circle"],
    "date_open": ["date"],
    "blocked": ["warning"],
    "recovered": ["white_check_mark"],
    "heartbeat": ["green_heart"],
}

# Higher-value alerts are sent first when the per-run limit is reached.
ORDER = ["blocked", "seat_unlock", "back", "returned", "date_open", "new_screen", "improved",
         "new_show", "filling", "venue_removed", "sold_out", "recovered", "heartbeat"]


def mask(value: str) -> str:
    return (value[:2] + "***") if value else "(unset)"


@dataclass
class NtfyNotifier:
    server: str
    topic: str
    token: str = ""
    auto_open: bool = False
    dry_run: bool = False
    bms_url: str = ""
    region_slug: str = ""
    event_code: str = ""
    limit: int = 15
    # When several movies share one topic, titles get " · <movie>" appended.
    label_titles: bool = False
    movie_label: str = ""
    post: Callable[..., Any] = requests.post
    # Optional second channel (Telegram). Gets every alert ntfy gets.
    telegram: TelegramSender | None = None

    def title(self, title: str) -> str:
        if self.label_titles and self.movie_label:
            return f"{title} · {self.movie_label}"
        return title

    def click_url(self, event: Event) -> str:
        if event.session_id:
            url = seat_layout_url(self.region_slug, event.event_code or self.event_code,
                                  event.venue_code,
                                  event.session_id, event.date_code)
            if url:
                return url
        return self.bms_url

    def build_payload(self, event: Event) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "topic": self.topic,
            "title": self.title(event.title),
            "message": event.message,
            "priority": PRIORITY.get(event.kind, 3),
            "tags": TAGS.get(event.kind, []),
        }
        click = self.click_url(event)
        if click:
            payload["click"] = click
            if self.auto_open:
                payload["actions"] = [{"action": "view", "label": "Open BookMyShow",
                                       "url": click, "clear": True}]
        return payload

    def headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def publish(self, payload: dict[str, Any]) -> bool:
        if self.dry_run:
            log.info("[DRY RUN] would notify: %s | priority=%s | click=%s\n%s",
                     payload["title"], payload["priority"], payload.get("click"),
                     payload["message"])
            return True
        ok = False
        if self.telegram is not None:
            ok = self.telegram.send(payload)
        if not self.topic:
            if self.telegram is None:
                log.warning("NTFY_TOPIC not set; skipping notification %r", payload["title"])
            return ok
        return self._publish_ntfy(payload) or ok

    def _publish_ntfy(self, payload: dict[str, Any]) -> bool:
        try:
            resp = self.post(self.server.rstrip("/"), json=payload,
                             headers=self.headers(), timeout=15)
        except requests.RequestException as exc:
            log.error("ntfy request failed: %s", type(exc).__name__)
            return False
        if resp.status_code != 200:
            log.error("ntfy returned HTTP %s for topic %s", resp.status_code, mask(self.topic))
            return False
        return True

    def send(self, events: list[Event]) -> list[Event]:
        """Send events (highest value first). Returns the events delivered."""
        ordered = sorted(events, key=lambda e: ORDER.index(e.kind) if e.kind in ORDER else 99)
        delivered: list[Event] = []
        for event in ordered[: self.limit]:
            if self.publish(self.build_payload(event)):
                delivered.append(event)
        extra = len(ordered) - self.limit
        if extra > 0:
            summary = {
                "topic": self.topic,
                "title": self.title(f"➕ {extra} more change(s)"),
                "message": "Too many changes for individual alerts. Open BookMyShow for details.",
                "priority": 3, "tags": ["information_source"],
            }
            if self.bms_url:
                summary["click"] = self.bms_url
            if self.publish(summary):
                # Overflow events are covered by the summary.
                delivered.extend(ordered[self.limit:])
        if self.dry_run:
            log.info("[DRY RUN] %d notification(s) would be sent", len(delivered))
        else:
            log.info("%d notification(s) sent to topic %s", len(delivered), mask(self.topic))
        return delivered
