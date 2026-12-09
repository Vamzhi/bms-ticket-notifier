"""Show-level availability monitoring (Features 4 and 5).

Compares each price category's ``availStatus`` with the stored value:

* 0 -> 1/2/3           TICKETS BACK      (kind "back")
* 1/2/3 -> 0           SOLD OUT          (kind "sold_out")
* drop to <= level     FAST FILLING      (kind "filling"), never to 0
* rise, not from 0     MORE AVAILABILITY (kind "improved")

Any status outside 0..3 is UNKNOWN: it is stored but never produces an alert,
so an unknown value can never be reported as available.
No seat counts are claimed: the API exposes none.
"""

from __future__ import annotations

from models import Event, ShowInfo
from monitors.common import fmt_date, short_venue, show_lines
from providers.bms_showtimes import status_label
from storage.state_manager import State

KNOWN = {"0", "1", "2", "3"}

_TITLES = {
    "back": "🔥 TICKETS BACK: {venue}",
    "sold_out": "🔴 SOLD OUT: {venue}",
    "filling": "⚡ FAST FILLING: {venue}",
    "improved": "🟢 MORE AVAILABILITY: {venue}",
}


def classify(old: str | None, new: str | None, fast_filling_level: int = 2) -> str | None:
    if old not in KNOWN or new not in KNOWN or old == new:
        return None
    o, n = int(old), int(new)
    if o == 0:
        return "back"
    if n == 0:
        return "sold_out"
    if n < o:
        return "filling" if n <= fast_filling_level else None
    return "improved"


def detect_availability(state: State, shows: list[ShowInfo], movie: str,
                        fast_filling_level: int = 2) -> list[Event]:
    known = state.get("shows", {})
    events: list[Event] = []
    for s in shows:
        prev = known.get(s.key)
        if not prev:
            continue
        prev_cats = prev.get("categories", {})
        grouped: dict[str, list[tuple[str, str, str, str]]] = {}
        for c in s.categories:
            old = prev_cats.get(c.name, {}).get("status")
            kind = classify(old, c.status, fast_filling_level)
            if kind:
                grouped.setdefault(kind, []).append((c.name, c.price, old or "", c.status))
        for kind, cats in grouped.items():
            lines = show_lines(s, movie)
            lines.append(f"Status: {status_label(cats[0][3])}" if len(cats) == 1
                         else "Status: see categories")
            for name, price, old, new in cats:
                lines.append(f"🎟️ {name} ₹{price}: {status_label(old)} → {status_label(new)}")
            if kind == "back":
                lines.append("Seat counts are not exposed by BookMyShow.")
            transitions = ",".join(sorted(f"{n}:{o}>{w}" for n, _, o, w in cats))
            events.append(Event(
                kind=kind, event_id=f"{kind}|{s.key}|{transitions}",
                title=_TITLES[kind].format(venue=short_venue(s.venue_name)),
                lines=lines, venue_code=s.venue_code,
                session_id=s.session_id, date_code=s.date_code))
    return events


def detect_date_open(state: State, date_code: str, new_status: str | None,
                     movie: str) -> list[Event]:
    old = state.get("dates", {}).get(date_code)
    if old == "NOT_OPEN" and new_status in ("BOOKABLE", "AVAILABLE"):
        return [Event(
            kind="date_open", event_id=f"date_open|{date_code}",
            title=f"📅 BOOKINGS OPEN: {fmt_date(date_code)}",
            lines=[f"Movie: {movie or 'Unknown'}",
                   f"Date: {fmt_date(date_code)}",
                   "Bookings for this date are now open on BookMyShow."],
            date_code=date_code)]
    return []
