"""Monitor health: tell the user when checks stop working, so silence is never ambiguous.

* ``blocked``: every date of a movie has failed for BLOCKED_AFTER minutes
  (e.g. BookMyShow refusing requests). Repeated every REMIND_EVERY while it lasts.
* ``recovered``: the first successful check after a ``blocked`` alert.
* ``heartbeat``: one quiet "still running" note per movie per day, after
  HEARTBEAT_HOUR (IST). If it doesn't arrive, the schedule has stopped.

Health lives in its own file (data/bms_state_health.json), so show state is
never written when every date failed.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from models import Event
from storage.state_manager import iso, parse_iso

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
# Short on purpose: seats can open and sell out within minutes while the
# monitor is blind (12 Dec: blocked 16:31, PCX seats opened 17:37, one alert
# at 16:50 and then silence for 2 h). Two failed 5-minute runs alert, and the
# alert repeats every 30 minutes until checks work again.
BLOCKED_AFTER = timedelta(minutes=10)
REMIND_EVERY = timedelta(minutes=30)
HEARTBEAT_HOUR = 9

Health = dict[str, Any]


def load_health(path: Path) -> Health:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:  # health is advisory: start fresh
        log.warning("Health file %s unreadable (%s); starting fresh", path.name,
                    type(exc).__name__)
        return {}


def save_health(path: Path, health: Health) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(health, indent=2, sort_keys=True) + "\n", encoding="utf-8",
                   newline="\n")
    tmp.replace(path)


def _ist(ts: datetime) -> str:
    return ts.astimezone(IST).strftime("%d %b %H:%M IST")


def check_health(health: Health, key: str, movie: str, ok: bool,
                 now: datetime) -> list[Event]:
    """Update one movie's health entry and return alerts to send.

    Entries are only marked as alerted by ``mark_sent`` once delivery succeeds,
    so a failed ntfy push is retried on the next check.
    """
    h = health.setdefault(key, {})
    movie = movie or key
    if ok:
        events: list[Event] = []
        if h.get("blocked_alerted"):
            since = parse_iso(h.get("failing_since"))
            events.append(Event(
                kind="recovered", event_id=f"recovered|{key}|{iso(now)}",
                title=f"✅ MONITOR BACK: {movie}",
                lines=[line for line in (
                    f"Checks are working again for {movie}.",
                    f"They were failing since {_ist(since)}." if since else "",
                    "Check BookMyShow once for anything missed while it was down.") if line]))
        h["failing_since"] = None
        h["last_ok"] = iso(now)
        local = now.astimezone(IST)
        if local.hour >= HEARTBEAT_HOUR and h.get("heartbeat") != local.date().isoformat():
            events.append(Event(
                kind="heartbeat", event_id=f"heartbeat|{key}|{local.date().isoformat()}",
                title=f"💚 Monitor running: {movie}",
                lines=[f"Daily check-in: still watching {movie}.",
                       f"Last successful check {_ist(now)}.",
                       "If this stops arriving each morning, the monitor has stopped."]))
        return events

    since = parse_iso(h.get("failing_since"))
    if since is None:
        h["failing_since"] = iso(now)
        return []
    last_alert = parse_iso(h.get("blocked_at"))
    if now - since >= BLOCKED_AFTER and (last_alert is None or now - last_alert >= REMIND_EVERY):
        last_ok = parse_iso(h.get("last_ok"))
        return [Event(
            kind="blocked", event_id=f"blocked|{key}|{iso(now)}",
            title=f"⚠️ MONITOR NOT CHECKING: {movie}",
            lines=[f"Every check for {movie} has failed since {_ist(since)} "
                   f"({int((now - since).total_seconds() // 60)} min).",
                   f"Last successful check: {_ist(last_ok)}." if last_ok else
                   "No successful check yet.",
                   "BookMyShow may be blocking GitHub. Until you get ✅ MONITOR BACK, "
                   "check BookMyShow yourself. This repeats every 30 min."])]
    return []


def mark_sent(health: Health, key: str, sent: list[Event], now: datetime) -> None:
    h = health.setdefault(key, {})
    for ev in sent:
        if ev.kind == "blocked":
            h["blocked_alerted"] = True
            h["blocked_at"] = iso(now)
        elif ev.kind == "recovered":
            h["blocked_alerted"] = False
            h["blocked_at"] = None
        elif ev.kind == "heartbeat":
            h["heartbeat"] = now.astimezone(IST).date().isoformat()
