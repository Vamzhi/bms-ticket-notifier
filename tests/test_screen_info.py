"""Known-screen descriptions for alert text, using real BookMyShow labels."""

from __future__ import annotations

import pytest

from models import ShowInfo
from monitors.common import show_lines, show_summary
from monitors.screen_info import describe_screen

ALLU, AMB, PRASADS = ("ALLU Cinemas: Kokapet", "AMB Cinemas: Gachibowli",
                      "Prasads Multiplex: Hyderabad")


@pytest.mark.parametrize("venue, label, expected", [
    (ALLU, "Dolby Cinema", "ALLU Screen 1 · Dolby Cinema · 75 ft · 644 seats"),
    (ALLU, "LASER 4K ATMOS", "ALLU Screens 2–4 · 4K laser · 46 ft"),
    (ALLU, "LASER 4K DOLBY ATMOS", "ALLU Screens 2–4 · 4K laser · 46 ft"),
    (AMB, "HDR BY BARCO", "AMB Screen 1 · HDR by Barco · 60.3 ft"),
    (AMB, "VIP SCREEN", "AMB Screen 5 · VIP · 33 ft"),
    (AMB, "MB LUXE", "AMB Screen 8 · MB Luxe · 18 ft"),
    (AMB, "BARCO FLAGSHIP LASER DOLBY ATMOS", "AMB Screens 2–4, 6–7 · 4K RGB laser · 33–40 ft"),
    (PRASADS, "PCX HDR by BARCO", "Prasads Screen 4 · PCX HDR by Barco · 390 seats"),
    (PRASADS, "PCX Screen", "Prasads Screen 6 · PCX · 630 seats · India's largest screen"),
])
def test_known_screens(venue, label, expected):
    assert describe_screen(venue, label) == expected


@pytest.mark.parametrize("venue, label", [
    (PRASADS, "Infinity Vision 2D"),  # could be Screen 1 or the PCX: not guessed
    (PRASADS, ""),
    (AMB, None),
    ("Some Other Cinema", "Dolby Cinema"),
])
def test_unknown_screens_get_no_description(venue, label):
    assert describe_screen(venue, label) is None


def show(venue: str, screen: str) -> ShowInfo:
    return ShowInfo(venue_code="PRHN", venue_name=venue, session_id="1", date_code="20261218",
                    time="07:30 PM", time_code="1930", screen_attr=screen,
                    format_label="English HDR By Barco")


def test_alert_lines_include_screen_description():
    lines = show_lines(show(PRASADS, "PCX HDR by BARCO"), "Dune: Part Three")
    assert ("Screen: PCX HDR by BARCO (Prasads Screen 4 · PCX HDR by Barco · 390 seats)"
            in lines)
    assert show_lines(show(PRASADS, ""), "Dune")[1] == "Screen: Not specified"


def test_grouped_line_includes_screen_number():
    assert show_summary(show(PRASADS, "PCX HDR by BARCO")) == (
        "  07:30 PM | English HDR By Barco | PCX HDR by BARCO (Prasads Screen 4)")


@pytest.mark.parametrize("venue, label, premium", [
    (ALLU, "Dolby Cinema", True),
    (ALLU, "DOLBY VISION + ATMOS", True),
    (ALLU, "Screen 1", True),
    (ALLU, "LASER 4K ATMOS", False),
    (ALLU, "LASER 4K DOLBY ATMOS", False),
    (ALLU, "Dolby Atmos", False),
    (ALLU, "Screen 10", False),
    (AMB, "HDR BY BARCO", True),
    (AMB, "VIP SCREEN", True),
    (AMB, "MB LUXE", True),
    (AMB, "BARCO FLAGSHIP LASER DOLBY ATMOS", False),
    (PRASADS, "PCX HDR by BARCO", True),
    (PRASADS, "PCX Screen", True),
    (PRASADS, "Infinity Vision 3D", False),
    (PRASADS, "", False),
])
def test_premium_screens(venue, label, premium):
    from monitors.screen_info import is_premium
    assert is_premium(venue, label) is premium


def test_turning_filter_on_forgets_regular_screens_without_alerts(tmp_path):
    from tests.conftest import Harness
    h = Harness(tmp_path)
    h.run()
    assert any(e["screen"] == "Infinity Vision 2D" for e in h.state()["shows"].values())
    h.settings.screen_filter = True
    r = h.run()
    assert r.events == []  # no "SHOWS REMOVED" for Prasads
    screens = {e["screen"] for e in h.state()["shows"].values()}
    assert screens == {"Dolby Cinema", "Screen 1"}
