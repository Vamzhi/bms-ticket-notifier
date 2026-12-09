"""Individual seat unlock detection (Feature 1).

STATUS: inactive by default. The verified showtimes API exposes no seat IDs,
rows or counts, and BookMyShow's seat-layout pages answered automated
requests with HTTP 403. This module never fetches those pages and never
simulates seat data. Its diff engine is complete and tested; it runs as soon
as an *authorized* ``SeatProvider`` that returns real seat snapshots is plugged
into ``main.run``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from models import Event, ShowInfo
from monitors.common import short_venue, show_lines
from storage.state_manager import State, iso

log = logging.getLogger(__name__)

AVAILABLE = "AVAILABLE"
# Statuses that count as "locked" and can be unlocked. Anything else that is
# not AVAILABLE (e.g. UNKNOWN) never produces an alert.
LOCKED = {"BLOCKED", "UNAVAILABLE", "SOLD", "BOOKED", "RESERVED", "LOCKED"}

UNAVAILABLE_REASON = (
    "seat-level data unavailable: the showtimes API exposes no seat IDs, rows "
    "or counts, and seat-layout pages return HTTP 403 to automated clients. "
    "Plug in an authorized SeatProvider to enable seat unlock alerts.")


@dataclass(frozen=True)
class Seat:
    seat_id: str
    row: str
    number: str
    status: str


SeatSnapshot = dict[str, Seat]


class SeatProvider(Protocol):
    name: str

    def fetch(self, show: ShowInfo) -> SeatSnapshot | None:
        """Return the current seat map for a show, or None if unavailable."""
        ...


class UnavailableSeatProvider:
    """Default provider: no authorized seat-level source is configured."""

    name = "unavailable"
    reason = UNAVAILABLE_REASON

    def fetch(self, show: ShowInfo) -> SeatSnapshot | None:
        return None


def normalize_status(status: str | None) -> str:
    s = (status or "").strip().upper()
    if s in (AVAILABLE, "OPEN", "FREE"):
        return AVAILABLE
    if s in LOCKED:
        return s
    return "UNKNOWN"


def _natural_key(value: str) -> tuple:
    return tuple(int(p) if p.isdigit() else p for p in re.split(r"(\d+)", value or "") if p)


def diff_seats(previous: dict[str, dict], current: SeatSnapshot) -> list[Seat]:
    """Seats that went from a locked status to AVAILABLE.

    ``previous`` is the stored form ({seat_id: {row, number, status, since}}).
    Seats with no previous record are not reported (their prior state is
    unknown).
    """
    unlocked = []
    for seat_id, seat in current.items():
        prev = previous.get(seat_id)
        if not prev:
            continue
        if normalize_status(prev.get("status")) in LOCKED and normalize_status(seat.status) == AVAILABLE:
            unlocked.append(seat)
    return sorted(unlocked, key=lambda s: (_natural_key(s.row), _natural_key(s.number)))


def group_by_row(seats: list[Seat]) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    for seat in sorted(seats, key=lambda s: (_natural_key(s.row), _natural_key(s.number))):
        rows.setdefault(seat.row, []).append(seat.number)
    return rows


def format_rows(rows: dict[str, list[str]]) -> str:
    return "; ".join(f"Row {row} ({','.join(nums)})" for row, nums in rows.items())


def build_seat_event(show: ShowInfo, seats: list[Seat], previous: dict[str, dict],
                     movie: str) -> Event:
    n = len(seats)
    lines = show_lines(show, movie)
    lines.append(f"Seats: {format_rows(group_by_row(seats))}")
    lines.append("Status: AVAILABLE")
    # The "since" timestamp of each seat's locked state makes the id unique per
    # lock period, so a seat that re-locks and unlocks again alerts again.
    parts = sorted(f"{s.seat_id}@{previous.get(s.seat_id, {}).get('since', '')}" for s in seats)
    return Event(
        kind="seat_unlock",
        event_id=f"seat_unlock|{show.key}|{','.join(parts)}",
        title=f"🔥 {n} SEAT{'S' if n != 1 else ''} UNBLOCKED: {short_venue(show.venue_name)}",
        lines=lines, venue_code=show.venue_code, session_id=show.session_id,
        date_code=show.date_code)


def store_snapshot(previous: dict[str, dict], current: SeatSnapshot, now: datetime) -> dict[str, dict]:
    ts = iso(now)
    stored = dict(previous)  # seats missing from this snapshot keep their record
    for seat_id, seat in current.items():
        status = normalize_status(seat.status)
        prev = previous.get(seat_id, {})
        since = prev.get("since") if prev.get("status") == status and prev.get("since") else ts
        stored[seat_id] = {"row": seat.row, "number": seat.number, "status": status, "since": since}
    return stored


def run_seat_monitor(state: State, shows: list[ShowInfo], provider: SeatProvider,
                     movie: str, now: datetime) -> list[Event]:
    """Fetch, diff and store seat snapshots. Failed/None fetches keep state."""
    events: list[Event] = []
    seats_state = state.setdefault("seats", {})
    for show in shows:
        try:
            snapshot = provider.fetch(show)
        except Exception as exc:  # provider failure must not stop the run
            log.warning("Seat provider %s failed for %s: %s",
                        getattr(provider, "name", "?"), show.key, type(exc).__name__)
            continue
        if snapshot is None:
            continue
        previous = seats_state.get(show.key, {})
        unlocked = diff_seats(previous, snapshot)
        if unlocked:
            events.append(build_seat_event(show, unlocked, previous, movie))
        seats_state[show.key] = store_snapshot(previous, snapshot, now)
    return events
