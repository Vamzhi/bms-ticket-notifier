"""Configuration from environment variables (GitHub Variables / Secrets).

Every option has a safe default except ``BMS_URL``, which must point at the
movie's Hyderabad buytickets page so the event code is known.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlparse

from models import FormatInfo
from providers.bms_showtimes import parse_bms_url

BASE_DIR = Path(__file__).resolve().parent

DEFAULT_DATES = "20261217,20261218"
DEFAULT_THEATRES = "allu,prasads,amb,art"
DEFAULT_TIMES = "morning,afternoon,evening,night"

# HHMM half-open ranges. Night wraps past midnight so late shows are covered.
TIME_PERIODS: dict[str, list[tuple[int, int]]] = {
    "morning":   [(600, 1200)],
    "afternoon": [(1200, 1600)],
    "evening":   [(1600, 1900)],
    "night":     [(1900, 2400), (0, 600)],
}

# Known theatre aliases -> (display label, case-insensitive venue regex).
THEATRE_ALIASES: dict[str, tuple[str, str]] = {
    "allu":    ("ALLU Cinemas", r"\ballu\b"),
    "prasad":  ("Prasads", r"\bprasads?\b"),
    "prasads": ("Prasads", r"\bprasads?\b"),
    "amb":     ("AMB Cinemas", r"\bamb\b"),
    "art":     ("ART Cinemas", r"\bart\s*cinemas?\b"),
}


class ConfigError(ValueError):
    """Raised when configuration is missing or invalid."""


@dataclass(frozen=True)
class Theatre:
    label: str
    pattern: str

    def matches(self, venue_name: str) -> bool:
        return re.search(self.pattern, venue_name or "", re.IGNORECASE) is not None


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _list(value: str | None, default: str) -> list[str]:
    raw = value if value and value.strip() else default
    return [v.strip() for v in raw.split(",") if v.strip()]


def parse_theatres(value: str | None) -> list[Theatre]:
    theatres: list[Theatre] = []
    seen: set[str] = set()
    for item in _list(value, DEFAULT_THEATRES):
        key = item.lower()
        label, pattern = THEATRE_ALIASES.get(key, (item, re.escape(item)))
        if pattern not in seen:
            seen.add(pattern)
            theatres.append(Theatre(label, pattern))
    return theatres


def _int(value: str | None, default: int, name: str) -> int:
    if value is None or not value.strip():
        return default
    try:
        return int(value.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc


def parse_urls(value: str | None) -> list[str]:
    """Split BMS_URLS on commas, whitespace or newlines."""
    return [u for u in re.split(r"[\s,]+", value or "") if u]


def movie_slug(url: str) -> str:
    """'avengers-doomsday' from .../movies/<city>/avengers-doomsday/ET... ."""
    parts = [p for p in urlparse(url or "").path.strip("/").split("/") if p]
    if "movies" in parts:
        for p in parts[parts.index("movies") + 2:]:
            if p != "buytickets" and not re.match(r"^ET\d+$", p) and not p.isdigit():
                return p
    return ""


@dataclass
class Settings:
    bms_url: str = ""
    bms_urls: list[str] = field(default_factory=list)
    multi_movie: bool = False  # set by movies() when several movies share a topic
    dates: list[str] = field(default_factory=lambda: _list(None, DEFAULT_DATES))
    theatres: list[Theatre] = field(default_factory=lambda: parse_theatres(None))
    time_periods: list[str] = field(default_factory=lambda: _list(None, DEFAULT_TIMES))
    # BMS_FORMATS: empty = every language/format. Otherwise comma-separated
    # items; an item matches when all its words appear in "<language> <format>".
    formats: list[str] = field(default_factory=list)
    screen_filter: bool = False
    fast_filling_level: int = 2
    auto_open: bool = False
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    ntfy_token: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    dry_run: bool = False
    state_file: Path = BASE_DIR / "data" / "bms_state.json"
    dedup_window_minutes: int = 30
    push_limit: int = 15
    group_new_shows_over: int = 3
    missing_prune_days: int = 3
    notified_retention_days: int = 7

    @property
    def event_code(self) -> str:
        return parse_bms_url(self.bms_url).get("event_code") or ""

    @property
    def region_slug(self) -> str:
        return parse_bms_url(self.bms_url).get("region_slug") or ""

    @property
    def movie_slug(self) -> str:
        return movie_slug(self.bms_url)

    def wants_format(self, fmt: FormatInfo) -> bool:
        if not self.formats:
            return True
        text = fmt.label.casefold()
        return any(all(word in text for word in item.casefold().split())
                   for item in self.formats)

    def urls(self) -> list[str]:
        return list(self.bms_urls) or ([self.bms_url] if self.bms_url.strip() else [])

    def movies(self) -> list["Settings"]:
        """One validated Settings per movie.

        With several movies each gets its own state file
        (``bms_state_<ET…>.json`` next to the configured one) so dates, venues
        and baselines never mix. A single movie keeps the configured file.
        """
        urls = self.urls()
        if not urls:
            self.validate()  # raises the "not set" error
        multi = len(urls) > 1
        result: list[Settings] = []
        seen: set[str] = set()
        for url in urls:
            m = replace(self, bms_url=url, bms_urls=[url], multi_movie=multi)
            m.validate()
            if m.event_code in seen:
                raise ConfigError(f"BMS_URLS lists event {m.event_code} more than once")
            seen.add(m.event_code)
            if multi:
                m.state_file = self.state_file.parent / f"bms_state_{m.event_code}.json"
            result.append(m)
        return result

    def validate(self) -> None:
        if not self.bms_url.strip():
            raise ConfigError(
                "BMS_URL / BMS_URLS is not set. Set it to the movie's BookMyShow URL, e.g. "
                "https://in.bookmyshow.com/movies/hyderabad/<movie-slug>/buytickets/ET000XXXXX")
        if not self.event_code or not self.region_slug:
            raise ConfigError(
                "BMS_URL must contain /movies/<city>/.../ET<digits> "
                "(could not extract event code / city)")
        for d in self.dates:
            if not re.fullmatch(r"\d{8}", d):
                raise ConfigError(f"BMS_DATES entry {d!r} is not YYYYMMDD")
        unknown = [p for p in self.time_periods
                   if p.lower() not in TIME_PERIODS and p.lower() != "all"]
        if unknown:
            raise ConfigError(f"Unknown BMS_TIME period(s): {unknown}")
        if not 1 <= self.fast_filling_level <= 2:
            raise ConfigError("FAST_FILLING_LEVEL must be 1 or 2")
        if not self.theatres:
            raise ConfigError("BMS_THEATRES is empty")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env
        state_file = e.get("STATE_FILE", "").strip()
        urls = parse_urls(e.get("BMS_URLS")) or parse_urls(e.get("BMS_URL"))
        return cls(
            bms_url=urls[0] if urls else "",
            bms_urls=urls,
            dates=_list(e.get("BMS_DATES"), DEFAULT_DATES),
            theatres=parse_theatres(e.get("BMS_THEATRES")),
            time_periods=[p.lower() for p in _list(e.get("BMS_TIME"), DEFAULT_TIMES)],
            formats=[f for f in _list(e.get("BMS_FORMATS"), "") if f.lower() != "all"],
            screen_filter=_bool(e.get("BMS_SCREEN_FILTER"), False),
            fast_filling_level=_int(e.get("FAST_FILLING_LEVEL"), 2, "FAST_FILLING_LEVEL"),
            auto_open=_bool(e.get("AUTO_OPEN"), False),
            ntfy_server=(e.get("NTFY_SERVER", "").strip() or "https://ntfy.sh"),
            ntfy_topic=e.get("NTFY_TOPIC", "").strip(),
            ntfy_token=e.get("NTFY_TOKEN", "").strip(),
            telegram_bot_token=e.get("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=e.get("TELEGRAM_CHAT_ID", "").strip(),
            dry_run=_bool(e.get("DRY_RUN"), False),
            state_file=Path(state_file) if state_file else BASE_DIR / "data" / "bms_state.json",
        )


def load_dotenv(path: Path = BASE_DIR / ".env") -> None:
    """Load KEY=VALUE lines from .env for local runs. Real env vars win."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass
