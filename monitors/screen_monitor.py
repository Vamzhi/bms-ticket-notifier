"""New-screen detection (Feature 2).

The showtimes API exposes a screen only through ``screenAttr`` (or
``additionalData.attributes``). For some venues (e.g. Prasads) that value is
empty or a format label such as "Infinity Vision 2D", not a screen number.
Only non-empty values are tracked; an empty value is never a "new screen".
"""

from __future__ import annotations

from models import Event, ShowInfo
from monitors.common import short_venue, show_lines
from storage.state_manager import State, is_baseline, normalize_screen


def detect_new_screens(state: State, shows: list[ShowInfo], date_code: str,
                       movie: str) -> list[Event]:
    """Screens not yet in a known venue's persistent screen history.

    A venue seen for the first time has its screens recorded silently (its
    shows are reported by the new-show monitor). During a date's baseline
    run nothing is reported.
    """
    if is_baseline(state, date_code):
        return []
    venues = state.get("venues", {})
    events: list[Event] = []
    reported: set[tuple[str, str]] = set()
    for s in sorted(shows, key=lambda x: (x.venue_code, x.time_code)):
        norm = normalize_screen(s.screen_attr)
        if not norm:
            continue
        venue = venues.get(s.venue_code)
        if venue is None:
            continue
        if norm in venue.get("screens", {}) or (s.venue_code, norm) in reported:
            continue
        reported.add((s.venue_code, norm))
        events.append(Event(
            kind="new_screen",
            event_id=f"new_screen|{s.venue_code}|{norm}",
            title=f"🆕 NEW SCREEN OPENED: {short_venue(s.venue_name)}",
            lines=show_lines(s, movie, screen=s.screen_attr.strip()),
            venue_code=s.venue_code, session_id=s.session_id,
            date_code=s.date_code))
    return events
