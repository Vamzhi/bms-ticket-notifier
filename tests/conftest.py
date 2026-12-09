"""Shared offline test helpers. No test performs a live network request."""

from __future__ import annotations

import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import Settings  # noqa: E402
from notifications.ntfy import NtfyNotifier  # noqa: E402
from storage.state_manager import StateManager  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "showtimes_sample.json"
BMS_URL = "https://in.bookmyshow.com/movies/hyderabad/sample-movie/buytickets/ET00000001"
T0 = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)


def load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def venue_cards(data: dict[str, Any]) -> list[dict[str, Any]]:
    return data["data"]["showtimeWidgets"][0]["data"][0]["data"]


def find_showtime(data: dict[str, Any], session_id: str) -> dict[str, Any]:
    for card in venue_cards(data):
        for st in card["showtimes"]:
            if st["additionalData"]["sessionId"] == session_id:
                return st
    raise KeyError(session_id)


def set_status(data: dict[str, Any], session_id: str, category: str, status: str) -> None:
    for cat in find_showtime(data, session_id)["additionalData"]["categories"]:
        if cat["priceDesc"] == category:
            cat["availStatus"] = status
            return
    raise KeyError(category)


def add_showtime(data: dict[str, Any], venue_code: str, session_id: str, title: str,
                 time_code: str, screen: str = "", date_code: str = "20261217",
                 status: str = "3") -> None:
    for card in venue_cards(data):
        if card["additionalData"]["venueCode"] == venue_code:
            card["showtimes"].append({
                "title": title, "screenAttr": screen,
                "additionalData": {
                    "sessionId": session_id, "showDateCode": date_code,
                    "showTimeCode": time_code,
                    "categories": [{"priceDesc": "PRIME", "curPrice": "250.00",
                                    "availStatus": status}]}})
            return
    raise KeyError(venue_code)


def for_date(data: dict[str, Any], date_code: str) -> dict[str, Any]:
    """Copy of the fixture re-dated to another date (and selected)."""
    d = copy.deepcopy(data)
    for card in venue_cards(d):
        for st in card["showtimes"]:
            st["additionalData"]["showDateCode"] = date_code
    for item in d["data"]["topStickyWidgets"][1]["data"]:
        item["styleId"] = "date-selected" if item["id"] == date_code else "date-default"
    return d


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    s = Settings(bms_url=BMS_URL, state_file=tmp_path / "bms_state.json")
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


def ok_response() -> MagicMock:
    r = MagicMock()
    r.status_code = 200
    return r


class Harness:
    """Runs main.run repeatedly against mutable fixture data."""

    def __init__(self, tmp_path: Path, **settings: Any) -> None:
        self.settings = make_settings(tmp_path, **settings)
        self.state_manager = StateManager(self.settings.state_file)
        self.post = MagicMock(return_value=ok_response())
        self.notifier = NtfyNotifier(
            server="https://ntfy.example", topic="test-topic", bms_url=BMS_URL,
            region_slug="hyderabad", event_code="ET00000001", post=self.post)
        self.data: dict[str, dict[str, Any] | None] = {
            "20261217": load_fixture(),
            "20261218": for_date(load_fixture(), "20261218"),
        }
        self.now = T0

    def fetch(self, date_code: str) -> dict[str, Any] | None:
        d = self.data.get(date_code)
        return copy.deepcopy(d) if d is not None else None

    def run(self, minutes: int = 5, seat_provider: Any = None):
        from main import run
        self.now = self.now + timedelta(minutes=minutes)
        self.post.reset_mock()
        return run(self.settings, fetcher=self.fetch, notifier=self.notifier,
                   state_manager=self.state_manager, seat_provider=seat_provider,
                   now=self.now)

    def state(self) -> dict[str, Any]:
        return self.state_manager.load()


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    return Harness(tmp_path)
