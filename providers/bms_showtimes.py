"""BookMyShow showtimes data source.

PORTED from the previous, verified project (bms-ticket-notifier/main.py):
``API_URL``, ``fetch_bms`` (headers, params, retry policy), ``parse_movie_info``,
``parse_dates``, ``parse_shows``, ``parse_bms_url``, ``resolve_region`` and the
status/region maps. Only type hints and logging were added; endpoint,
parameters, headers and response paths are unchanged.

This module never requests seat-layout pages, and makes no attempt to get
around CAPTCHA, authentication, anti-bot controls or rate limits. A non-200
response is logged and returned as ``None``.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

import requests

from models import CatInfo, DateInfo, FormatInfo, ShowInfo

log = logging.getLogger(__name__)

AVAIL_STATUS_MAP: dict[str, tuple[str, str]] = {
    "0": ("SOLD OUT", "🔴"),
    "1": ("ALMOST FULL", "🟡"),
    "2": ("FILLING FAST", "🟠"),
    "3": ("AVAILABLE", "🟢"),
}

DATE_STYLE_MAP: dict[str, str] = {
    "date-selected": "BOOKABLE",
    "date-disabled": "NOT_OPEN",
    "date-default": "AVAILABLE",
}

REGION_MAP: dict[str, tuple[str, str, str, str, str]] = {
    "chennai":    ("CHEN",   "chennai",    "13.056", "80.206", "tf3"),
    "mumbai":     ("MUMBAI", "mumbai",     "19.076", "72.878", "te7"),
    "delhi-ncr":  ("NCR",    "delhi-ncr",  "28.613", "77.209", "ttn"),
    "delhi":      ("NCR",    "delhi-ncr",  "28.613", "77.209", "ttn"),
    "bengaluru":  ("BANG",   "bengaluru",  "12.972", "77.594", "tdr"),
    "bangalore":  ("BANG",   "bengaluru",  "12.972", "77.594", "tdr"),
    "hyderabad":  ("HYD",    "hyderabad",  "17.385", "78.487", "tep"),
    "kolkata":    ("KOLK",   "kolkata",    "22.573", "88.364", "tun"),
    "pune":       ("PUNE",   "pune",       "18.520", "73.856", "te2"),
    "kochi":      ("KOCH",   "kochi",      "9.932",  "76.267", "t9z"),
}

API_URL = (
    "https://in.bookmyshow.com/api/movies-data/v4/"
    "showtimes-by-event/primary-dynamic"
)

FETCH_RETRY_DELAYS: tuple[int, ...] = (2, 5)


def status_label(status: str | None) -> str:
    return AVAIL_STATUS_MAP.get(str(status), ("UNKNOWN", ""))[0]


# ──────────────────────────────────────────────────────────────────────
# URL PARSER + REGION RESOLVER (ported)
# ──────────────────────────────────────────────────────────────────────
def parse_bms_url(url: str) -> dict[str, str | None]:
    path = urlparse(url or "").path.strip("/")
    parts = path.split("/")
    result: dict[str, str | None] = {
        "event_code": None, "date_code": None, "region_slug": None}
    for p in parts:
        if re.match(r"^ET\d{8,}$", p):
            result["event_code"] = p
        elif re.match(r"^\d{8}$", p):
            result["date_code"] = p
    if "movies" in parts:
        idx = parts.index("movies")
        if idx + 1 < len(parts):
            result["region_slug"] = parts[idx + 1]
    return result


def resolve_region(slug: str | None) -> tuple[str, str, str, str, str]:
    key = (slug or "").lower().strip()
    if key in REGION_MAP:
        return REGION_MAP[key]
    return (key.upper()[:6], key, "0", "0", "")


# ──────────────────────────────────────────────────────────────────────
# BMS API (ported verbatim: endpoint, headers, params, retry policy)
# ──────────────────────────────────────────────────────────────────────
def fetch_bms(event_code: str, date_code: str, region_code: str,
              region_slug: str, lat: str, lon: str,
              geohash: str) -> dict[str, Any] | None:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/145.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": (
            f"https://in.bookmyshow.com/movies/"
            f"{region_slug}/buytickets/{event_code}/"
        ),
        "sec-ch-ua": '"Chromium";v="145", "Not:A-Brand";v="99"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
        "x-app-code": "WEB",
        "x-region-code": region_code,
        "x-region-slug": region_slug,
        "x-geohash": geohash,
        "x-latitude": lat,
        "x-longitude": lon,
        "x-location-selection": "manual",
        "x-lsid": "",
    }
    params = {
        "eventCode": event_code,
        "dateCode": date_code or "",
        "isDesktop": "true",
        "regionCode": region_code,
        "xLocationShared": "false",
        "memberId": "", "lsId": "", "subCode": "",
        "lat": lat, "lon": lon,
    }
    delays = FETCH_RETRY_DELAYS
    for attempt in range(1, len(delays) + 2):
        retryable = False
        try:
            resp = requests.get(API_URL, headers=headers,
                                params=params, timeout=15)
            if resp.status_code == 200:
                return resp.json()
            log.warning("HTTP %s for date %s (attempt %d)",
                        resp.status_code, date_code or "(default)", attempt)
            retryable = resp.status_code == 429 or resp.status_code >= 500
        except (requests.RequestException, ValueError) as e:
            log.warning("Request failed for date %s (attempt %d): %s",
                        date_code or "(default)", attempt,
                        type(e).__name__)
            retryable = True
        if not retryable or attempt > len(delays):
            break
        time.sleep(delays[attempt - 1])
    return None


# ──────────────────────────────────────────────────────────────────────
# PARSERS (ported)
# ──────────────────────────────────────────────────────────────────────
def parse_movie_info(data: dict[str, Any]) -> dict[str, str]:
    info = {"name": "Unknown Movie", "language": ""}
    for w in data.get("data", {}).get("topStickyWidgets", []):
        if w.get("type") == "horizontal-text-list":
            for item in w.get("data", []):
                for row in item.get("leftText", {}).get("data", []):
                    for c in row.get("components", []):
                        if "•" in c.get("text", ""):
                            info["language"] = c["text"].strip()
    bs = data.get("data", {}).get("bottomSheetData", {})
    for w in bs.get("format-selector", {}).get("widgets", []):
        if w.get("type") == "vertical-text-list":
            for d in w.get("data", []):
                if d.get("styleId") == "bottomsheet-subtitle":
                    info["name"] = d.get("text", info["name"])
    return info


def parse_formats(data: dict[str, Any]) -> list[FormatInfo]:
    """Every language/format offered for the movie, from the format selector.

    Each chip-list is one language; each chip one format with its own event
    code (e.g. English 3D -> ET00526289).
    """
    formats: list[FormatInfo] = []
    seen: set[str] = set()
    bs = data.get("data", {}).get("bottomSheetData", {})
    for w in bs.get("format-selector", {}).get("widgets", []):
        if w.get("type") != "chip-list":
            continue
        language = str(w.get("text", "")).strip()
        for chip in w.get("data", []):
            addl = (chip.get("cta") or {}).get("additionalData") or {}
            code = str(addl.get("eventCode", "")).strip()
            if not re.match(r"^ET\d+$", code) or code in seen:
                continue
            seen.add(code)
            formats.append(FormatInfo(
                language=str(addl.get("language") or language).strip(),
                format=str(chip.get("title", "")).strip(),
                event_code=code))
    return formats


def parse_dates(data: dict[str, Any]) -> list[DateInfo]:
    dates: list[DateInfo] = []
    for w in data.get("data", {}).get("topStickyWidgets", []):
        if w.get("type") != "horizontal-block-list":
            continue
        for item in w.get("data", []):
            texts = item.get("data", [])
            if len(texts) >= 3:
                style = item.get("styleId", "")
                dates.append(DateInfo(
                    date_code=item.get("id", ""),
                    status=DATE_STYLE_MAP.get(style, "UNKNOWN"),
                ))
    return dates


def parse_shows(data: dict[str, Any]) -> list[ShowInfo]:
    shows: list[ShowInfo] = []
    for w in data.get("data", {}).get("showtimeWidgets", []):
        if w.get("type") != "groupList":
            continue
        for g in w.get("data", []):
            if g.get("type") != "venueGroup":
                continue
            for card in g.get("data", []):
                if card.get("type") != "venue-card":
                    continue
                addl = card.get("additionalData", {})
                vname = addl.get("venueName", "Unknown")
                vcode = addl.get("venueCode", "")

                for st in card.get("showtimes", []):
                    sa = st.get("additionalData", {})
                    date_code = str(
                        sa.get("showDateCode", "")
                        or sa.get("dateCode", "")
                    ).strip()
                    if not date_code and re.match(
                            r"^\d{8}", sa.get("cutOffDateTime", "")):
                        date_code = sa["cutOffDateTime"][:8]

                    show = ShowInfo(
                        venue_code=vcode,
                        venue_name=vname,
                        session_id=str(sa.get("sessionId", "")),
                        date_code=date_code,
                        time=st.get("title", ""),
                        time_code=str(sa.get("showTimeCode", "")),
                        screen_attr=(st.get("screenAttr", "")
                                     or sa.get("attributes", "")),
                    )
                    for cat in sa.get("categories", []):
                        show.categories.append(CatInfo(
                            name=cat.get("priceDesc", ""),
                            price=str(cat.get("curPrice", "0")),
                            status=str(cat.get("availStatus", "")),
                        ))
                    shows.append(show)
    return shows


def seat_layout_url(region_slug: str, event_code: str, venue_code: str,
                    session_id: str, date_code: str) -> str | None:
    """Seat-layout page for one show, for the user to tap. Never fetched."""
    city = resolve_region(region_slug)[1] if region_slug else ""
    parts = [city, event_code, venue_code, session_id, date_code]
    if not all(parts):
        return None
    return ("https://in.bookmyshow.com/movies/{}/seat-layout/"
            "{}/{}/{}/{}".format(*parts))
