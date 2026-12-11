"""Formatting helpers shared by the monitors."""

from __future__ import annotations

from datetime import datetime

from models import ShowInfo
from monitors.screen_info import describe_screen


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
    label = (screen if screen is not None else show.screen_attr) or "Not specified"
    info = describe_screen(show.venue_name, show.screen_attr)
    lines = [
        f"Theatre: {show.venue_name}",
        f"Screen: {label}" + (f" ({info})" if info else ""),
        f"Movie: {movie or 'Unknown'}",
        f"Date: {fmt_date(show.date_code)}",
        f"Show Time: {show.time or '-'}",
    ]
    if show.format_label:
        lines.insert(3, f"Format: {show.format_label}")
    return lines


def show_summary(show: ShowInfo) -> str:
    """'  07:30 PM | English 3D | PCX HDR by BARCO (Prasads Screen 4)' for grouped alerts."""
    screen = show.screen_attr or "Screen not specified"
    info = describe_screen(show.venue_name, show.screen_attr)
    if info:
        screen += f" ({info.split(' · ')[0]})"
    parts = [show.time, show.format_label, screen]
    return "  " + " | ".join(p for p in parts if p)
