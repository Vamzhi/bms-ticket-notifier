"""Typed data models shared across the monitor."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CatInfo:
    """One price category of a show, as returned by the showtimes API."""

    name: str
    price: str
    status: str  # raw availStatus: "0".."3", anything else is UNKNOWN


@dataclass
class ShowInfo:
    """One showtime at one venue (fields ported from the old project)."""

    venue_code: str
    venue_name: str
    session_id: str
    date_code: str
    time: str
    time_code: str
    screen_attr: str
    categories: list[CatInfo] = field(default_factory=list)
    # The language/format this show was fetched under (each has its own ET code).
    event_code: str = ""
    format_label: str = ""

    @property
    def key(self) -> str:
        return f"{self.venue_code}|{self.session_id}|{self.date_code}"


@dataclass(frozen=True)
class FormatInfo:
    """One language+format of a movie; BMS gives each its own event code."""

    language: str
    format: str
    event_code: str

    @property
    def label(self) -> str:
        return " ".join(p for p in (self.language, self.format) if p)


@dataclass
class DateInfo:
    date_code: str
    status: str  # BOOKABLE | AVAILABLE | NOT_OPEN | UNKNOWN


@dataclass
class Event:
    """A notification-worthy change.

    kind is one of: seat_unlock, back, returned, new_screen, new_show, filling,
    sold_out, improved, date_open, venue_removed (plus health kinds).
    """

    kind: str
    event_id: str
    title: str
    lines: list[str]
    venue_code: str = ""
    session_id: str = ""
    date_code: str = ""
    event_code: str = ""  # the show's format code, for the seat-layout link

    @property
    def message(self) -> str:
        return "\n".join(self.lines)
