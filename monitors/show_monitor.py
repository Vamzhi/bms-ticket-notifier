"""Show filtering, new-showtime detection (Feature 3) and removed/returned shows."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta

from config import TIME_PERIODS, Settings, Theatre
from models import Event, ShowInfo
from monitors.common import fmt_date, short_venue, show_lines
from storage.state_manager import State, is_baseline, iso, parse_iso

# Optional screen filter (BMS_SCREEN_FILTER=on), ported from the old project.
# BMS gives no screen number for Prasads (only "" or a format label such as
# "Infinity Vision 2D"), so every Prasads screen is accepted.
SCREEN_RULES: list[dict] = [
    {"venue": r"\ballu\b",
     "screens": [r"\bdolby\s*cinema\b", r"\bscreen\s*[-:#]?\s*0*1(?!\d)"]},
    {"venue": r"\bprasads?\b", "any_screen": True, "screens": []},
]

# A show missing for less than this is a listing blip, not a re-listing:
# it comes back silently, as it always did.
RETURN_AFTER = timedelta(minutes=15)


def match_theatre(venue_name: str, theatres: list[Theatre]) -> Theatre | None:
    for t in theatres:
        if t.matches(venue_name):
            return t
    return None


def time_in_periods(time_code: str, periods: list[str]) -> bool:
    """True if HHMM time_code falls in any period. Unparsable codes are kept."""
    names = [p.lower() for p in periods]
    if not names or "all" in names:
        return True
    try:
        tc = int(str(time_code).strip())
    except (TypeError, ValueError):
        return True
    for name in names:
        for lo, hi in TIME_PERIODS.get(name, []):
            if lo <= tc < hi:
                return True
    return False


def passes_screen_rule(show: ShowInfo) -> bool:
    for rule in SCREEN_RULES:
        if re.search(rule["venue"], show.venue_name or "", re.IGNORECASE):
            if rule.get("any_screen"):
                return True
            screen = (show.screen_attr or "").strip()
            return bool(screen) and any(
                re.search(p, screen, re.IGNORECASE) for p in rule["screens"])
    return True  # venues without a rule are not screen-filtered


def assign_date(shows: list[ShowInfo], date_code: str,
                date_status: str | None) -> list[ShowInfo]:
    """Keep only shows that belong to the requested date.

    If the requested date is not open, BMS may answer with another date's
    shows. A show without its own date code is attributed to the requested
    date only when the response marks that date as the selected one.
    """
    kept: list[ShowInfo] = []
    for s in shows:
        if s.date_code == date_code:
            kept.append(s)
        elif not s.date_code and date_status == "BOOKABLE":
            s.date_code = date_code
            kept.append(s)
    return kept


def filter_shows(shows: list[ShowInfo], settings: Settings) -> list[ShowInfo]:
    result = []
    for s in shows:
        if not match_theatre(s.venue_name, settings.theatres):
            continue
        if not time_in_periods(s.time_code, settings.time_periods):
            continue
        if settings.screen_filter and not passes_screen_rule(s):
            continue
        result.append(s)
    return result


def detect_new_shows(state: State, shows: list[ShowInfo], date_code: str,
                     movie: str, group_over: int = 3) -> list[Event]:
    """New show keys for an already-baselined date.

    The first successful fetch of a date only records a baseline so the
    first run does not flood the phone.
    """
    if is_baseline(state, date_code):
        return []
    known = state.get("shows", {})
    new = [s for s in shows if s.key not in known]
    by_venue: dict[str, list[ShowInfo]] = defaultdict(list)
    for s in new:
        by_venue[s.venue_code].append(s)

    events: list[Event] = []
    for venue_code, vshows in by_venue.items():
        vshows.sort(key=lambda s: (s.time_code, s.session_id))
        if len(vshows) > group_over:
            first = vshows[0]
            lines = [
                f"Theatre: {first.venue_name}",
                f"Movie: {movie or 'Unknown'}",
                f"Date: {fmt_date(date_code)}",
                "Shows:",
            ] + [f"  {s.time} | {s.screen_attr or 'Screen not specified'}" for s in vshows]
            events.append(Event(
                kind="new_show",
                event_id="new_show|" + ",".join(sorted(s.key for s in vshows)),
                title=f"🆕 {len(vshows)} NEW SHOWS: {short_venue(first.venue_name)}",
                # Tap opens the seat layout of the earliest new show.
                lines=lines, venue_code=venue_code, session_id=first.session_id,
                date_code=date_code))
            continue
        for s in vshows:
            events.append(Event(
                kind="new_show", event_id=f"new_show|{s.key}",
                title="🆕 NEW SHOW AVAILABLE",
                lines=show_lines(s, movie),
                venue_code=s.venue_code, session_id=s.session_id,
                date_code=s.date_code))
    return events


def detect_removed_venues(state: State, shows: list[ShowInfo], date_code: str,
                          movie: str, now: datetime, today: str) -> list[Event]:
    """A theatre that had shows for this date and now lists none.

    Run before the snapshot is applied, so ``state`` still holds the previous
    check. Skipped for today and past dates (``today`` is YYYYMMDD in IST):
    on show day, shows drop off the listing once they start.
    """
    if is_baseline(state, date_code) or date_code <= today:
        return []
    current_venues = {s.venue_code for s in shows}
    listed: dict[str, list[dict]] = defaultdict(list)
    for entry in state.get("shows", {}).values():
        if entry.get("date") == date_code and not entry.get("missing_since"):
            listed[entry.get("venue_code", "")].append(entry)

    events: list[Event] = []
    for venue_code, entries in listed.items():
        if not venue_code or venue_code in current_venues:
            continue
        entries.sort(key=lambda e: (e.get("time_code", ""), e.get("session_id", "")))
        venue = entries[0].get("venue", "")
        events.append(Event(
            kind="venue_removed",
            event_id=f"venue_removed|{venue_code}|{date_code}|{iso(now)}",
            title=f"🚫 SHOWS REMOVED: {short_venue(venue)}",
            lines=[f"Theatre: {venue or venue_code}",
                   f"Movie: {movie or 'Unknown'}",
                   f"Date: {fmt_date(date_code)}",
                   "No longer listed:"]
                  + [f"  {e.get('time') or '-'} | {e.get('screen') or 'Screen not specified'}"
                     for e in entries]
                  + ["You'll get 🔁 SHOWS BACK if they return."],
            date_code=date_code))
    return events


def detect_returned_shows(state: State, shows: list[ShowInfo], date_code: str,
                          movie: str, now: datetime) -> list[Event]:
    """Shows missing for at least RETURN_AFTER that are listed again (e.g. a theatre re-listing)."""
    if is_baseline(state, date_code):
        return []
    known = state.get("shows", {})
    by_venue: dict[str, list[ShowInfo]] = defaultdict(list)
    for s in shows:
        entry = known.get(s.key)
        missing = parse_iso(entry.get("missing_since")) if entry else None
        if missing and now - missing >= RETURN_AFTER:
            by_venue[s.venue_code].append(s)

    events: list[Event] = []
    for venue_code, vshows in by_venue.items():
        vshows.sort(key=lambda s: (s.time_code, s.session_id))
        first = vshows[0]
        since = min(known[s.key]["missing_since"] for s in vshows)
        if len(vshows) == 1:
            title, lines = "🔁 SHOW BACK", show_lines(first, movie)
        else:
            title = f"🔁 {len(vshows)} SHOWS BACK"
            lines = [f"Theatre: {first.venue_name}",
                     f"Movie: {movie or 'Unknown'}",
                     f"Date: {fmt_date(date_code)}",
                     "Shows:"] + [f"  {s.time} | {s.screen_attr or 'Screen not specified'}"
                                  for s in vshows]
        events.append(Event(
            kind="returned",
            event_id="returned|" + ",".join(sorted(s.key for s in vshows)) + f"|{since}",
            title=f"{title}: {short_venue(first.venue_name)}",
            lines=lines, venue_code=venue_code, session_id=first.session_id,
            date_code=date_code))
    return events
