"""Formatting helpers shared by the monitors."""

from __future__ import annotations

from datetime import datetime

from models import ShowInfo


def fmt_date(date_code: str) -> str:
    """20261217 -> 'Thu, 17 Dec 2026'."""
    try:
        return datetime.strptime(date_code, "%Y%m%d").strftime("%a, %d %b %Y")
    except (TypeError, ValueError):
        return date_code or "-"


def short_venue(venue_name: str) -> str:
    """'Prasads Multiplex: Hyderabad' -> 'PRASADS MULTIPLEX' (title use)."""
    return (venue_name or "").split(":")[0].strip().upper() or "THEATRE"


def show_lines(show: ShowInfo, movie: str, *, screen: str | None = None) -> list[str]:
    return [
        f"Theatre: {show.venue_name}",
        f"Screen: {(screen if screen is not None else show.screen_attr) or 'Not specified'}",
        f"Movie: {movie or 'Unknown'}",
        f"Date: {fmt_date(show.date_code)}",
        f"Show Time: {show.time or '-'}",
    ]
