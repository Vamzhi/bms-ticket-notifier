"""Known screens at the monitored theatres, for richer alert text.

BookMyShow only gives a screen label (``screenAttr``), not a screen number.
These rules map a (venue, label) pair to what we know about that screen.
Sources (checked 2026-12-11): hyderabadtheatres.com theatre pages and news
reports (Telangana Today, Siasat). Where a label could be several screens
(e.g. ALLU's "LASER 4K ATMOS"), the description names the group rather than
guessing one. Labels not matched here (blank, "Infinity Vision 2D", ...) get
no description.

Theatre line-ups:
  ALLU Cinemas, Kokapet (4): 1 Dolby Cinema 75 ft/644 seats; 2-4 4K laser 46 ft.
  AMB Cinemas, Gachibowli (8): 1 HDR by Barco 60.3 ft; 2,3,6 4K RGB laser
    40 ft; 4,7 4K RGB laser 33 ft; 5 VIP 33 ft; 8 MB Luxe 18 ft.
  Prasads Multiplex (6): 1 4K Xenon Infinity Vision 55 ft; 2 4K Xenon 55 ft;
    3 4K laser 59.2 ft; 4 PCX HDR by Barco 390 seats; 5 4K Xenon 38 ft
    224 seats; 6 PCX (ex-IMAX) 630 seats, India's largest screen.
"""

from __future__ import annotations

import re

# (venue regex, [(screen-label regex, description), ...]); first match wins.
SCREENS: list[tuple[str, list[tuple[str, str]]]] = [
    (r"\ballu\b", [
        (r"dolby\s*cinema", "ALLU Screen 1 · Dolby Cinema · 75 ft · 644 seats"),
        (r"laser|4k", "ALLU Screens 2–4 · 4K laser · 46 ft"),
    ]),
    (r"\bamb\b", [
        (r"hdr", "AMB Screen 1 · HDR by Barco · 60.3 ft"),
        (r"\bvip\b", "AMB Screen 5 · VIP · 33 ft"),
        (r"luxe", "AMB Screen 8 · MB Luxe · 18 ft"),
        (r"flagship|laser", "AMB Screens 2–4, 6–7 · 4K RGB laser · 33–40 ft"),
    ]),
    (r"\bprasads?\b", [
        (r"hdr", "Prasads Screen 4 · PCX HDR by Barco · 390 seats"),
        (r"\bpcx\b", "Prasads Screen 6 · PCX · 630 seats · India's largest screen"),
    ]),
]


def describe_screen(venue_name: str | None, screen_attr: str | None) -> str | None:
    """'Prasads Screen 4 · PCX HDR by Barco · 390 seats', or None if unknown."""
    screen = (screen_attr or "").strip()
    if not screen:
        return None
    for venue_re, rules in SCREENS:
        if re.search(venue_re, venue_name or "", re.IGNORECASE):
            for screen_re, description in rules:
                if re.search(screen_re, screen, re.IGNORECASE):
                    return description
            return None
    return None
