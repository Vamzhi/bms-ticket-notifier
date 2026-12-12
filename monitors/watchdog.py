"""Watchdog for the phone runner (Termux): alert when it stops checking.

The phone runs ``scripts/termux_run.sh`` every few minutes and pushes
``data/runner_heartbeat.json`` (``{"last_seen": "<UTC ISO>"}``) each time,
even when BookMyShow refuses its requests. GitHub Actions reads that file:

* ``runner_down``: heartbeat older than STALE_AFTER (phone off, asleep,
  offline, Termux killed). Repeated every REMIND_EVERY while it lasts.
* ``runner_back``: the first fresh heartbeat after a ``runner_down`` alert.

While the phone is down, the workflow also runs the normal check from GitHub
as a fallback. A missing heartbeat file means the phone was never set up:
no alert, and the GitHub fallback keeps running as before.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from models import Event
from monitors.health import IST, REMIND_EVERY
from storage.state_manager import iso, parse_iso

STALE_AFTER = timedelta(minutes=15)

Watch = dict[str, Any]


def _ist(ts: datetime) -> str:
    return ts.astimezone(IST).strftime("%d %b %H:%M IST")


def read_heartbeat(path: Path) -> datetime | None:
    """``last_seen`` from the heartbeat file, or None if missing/unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return parse_iso(data.get("last_seen")) if isinstance(data, dict) else None


def runner_ok(last_seen: datetime | None, now: datetime) -> bool:
    return last_seen is not None and now - last_seen < STALE_AFTER


def check_runner(watch: Watch, last_seen: datetime | None, now: datetime) -> list[Event]:
    """Return alerts to send. Call ``mark_sent`` with the delivered ones."""
    if last_seen is None:
        return []  # phone never set up
    if runner_ok(last_seen, now):
        if not watch.get("down_alerted"):
            return []
        return [Event(
            kind="recovered", event_id=f"runner_back|{iso(now)}",
            title="✅ PHONE MONITOR BACK",
            lines=["The phone is checking BookMyShow again.",
                   f"Down alert was sent at {_ist(parse_iso(watch.get('down_at')) or now)}.",
                   "Check BookMyShow once for anything missed while it was down."])]
    last_alert = parse_iso(watch.get("down_at"))
    if last_alert is not None and now - last_alert < REMIND_EVERY:
        return []
    return [Event(
        kind="blocked", event_id=f"runner_down|{iso(now)}",
        title="📵 PHONE MONITOR STOPPED",
        lines=[f"No check from the phone since {_ist(last_seen)}.",
               "Is it on, charged, online, with Termux running?",
               "GitHub is checking as a backup meanwhile, but BookMyShow often blocks it. "
               "Until you get ✅ PHONE MONITOR BACK, check BookMyShow yourself."])]


def mark_sent(watch: Watch, sent: list[Event], now: datetime) -> None:
    for ev in sent:
        if ev.kind == "blocked":
            watch["down_alerted"] = True
            watch["down_at"] = iso(now)
        elif ev.kind == "recovered":
            watch["down_alerted"] = False
            watch["down_at"] = None
