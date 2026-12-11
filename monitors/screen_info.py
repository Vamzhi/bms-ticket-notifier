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

# (venue regex, [(screen-label regex, description, premium), ...]); first
# match wins. "premium" screens are the ones BMS_SCREEN_FILTER=on keeps.
SCREENS: list[tuple[str, list[tuple[str, str, bool]]]] = [
    (r"\ballu\b", [
        # No Dolby shows listed yet, so the exact label is unknown: be lenient.
        # "Dolby Atmos" alone is a sound label used on regular laser screens.
        (r"dolby(?!\s*atmos)|screen\s*[-:#]?\s*0*1(?!\d)",
         "ALLU Screen 1 · Dolby Cinema · 75 ft · 644 seats", True),
        (r"laser|4k", "ALLU Screens 2–4 · 4K laser · 46 ft", False),
    ]),
    (r"\bamb\b", [
        (r"hdr", "AMB Screen 1 · HDR by Barco · 60.3 ft", True),
        (r"\bvip\b", "AMB Screen 5 · VIP · 33 ft", True),
        (r"luxe", "AMB Screen 8 · MB Luxe · 18 ft", True),
        (r"flagship|laser", "AMB Screens 2–4, 6–7 · 4K RGB laser · 33–40 ft", False),
    ]),
    (r"\bprasads?\b", [
        (r"hdr", "Prasads Screen 4 · PCX HDR by Barco · 390 seats", True),
        (r"\bpcx\b", "Prasads Screen 6 · PCX · 630 seats · India's largest screen", True),
    ]),
]


def _match(venue_name: str | None,
           screen_attr: str | None) -> tuple[str, str, bool] | None:
    screen = (screen_attr or "").strip()
    if not screen:
        return None
    for venue_re, rules in SCREENS:
        if re.search(venue_re, venue_name or "", re.IGNORECASE):
            for rule in rules:
                if re.search(rule[0], screen, re.IGNORECASE):
                    return rule
            return None
    return None


def describe_screen(venue_name: str | None, screen_attr: str | None) -> str | None:
    """'Prasads Screen 4 · PCX HDR by Barco · 390 seats', or None if unknown."""
    rule = _match(venue_name, screen_attr)
    return rule[1] if rule else None


def is_premium(venue_name: str | None, screen_attr: str | None) -> bool:
    """True for the premium screens listed above.

    A blank or unrecognised label is not premium: BookMyShow gives no way to
    tell which screen such a show is on.
    """
    rule = _match(venue_name, screen_attr)
    return bool(rule and rule[2])
