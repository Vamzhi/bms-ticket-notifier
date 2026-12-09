"""Feature 2: new screen detection."""

from __future__ import annotations

from tests.conftest import add_showtime, for_date, load_fixture


def kinds(result, kind):
    return [e for e in result.events if e.kind == kind]


def test_no_alerts_on_baseline_run(harness):
    r = harness.run()
    assert r.events == []
    venues = harness.state()["venues"]
    assert set(venues["TSTA"]["screens"]) == {"dolby cinema", "screen 1"}
    assert set(venues["TSTP"]["screens"]) == {"infinity vision 2d"}
    assert "TSTO" not in venues  # non-target theatre filtered out


def test_new_screen_detected(harness):
    harness.run()
    add_showtime(harness.data["20261217"], "TSTP", "2003", "10:30 AM", "1030", screen="Screen 4")
    r = harness.run()
    [ev] = kinds(r, "new_screen")
    assert ev.title == "🆕 NEW SCREEN OPENED: PRASADS MULTIPLEX"
    assert "Screen: Screen 4" in ev.message
    assert "Show Time: 10:30 AM" in ev.message
    assert "Date: Thu, 17 Dec 2026" in ev.message
    # Also reported as a new show, but the screen alert is separate.
    assert len(kinds(r, "new_show")) == 1


def test_new_screen_not_repeated(harness):
    harness.run()
    add_showtime(harness.data["20261217"], "TSTP", "2003", "10:30 AM", "1030", screen="Screen 4")
    harness.run()
    add_showtime(harness.data["20261217"], "TSTP", "2004", "09:30 PM", "2130", screen="screen  4")
    r = harness.run()
    assert kinds(r, "new_screen") == []
    assert len(kinds(r, "new_show")) == 1


def test_new_showtime_on_known_screen_is_not_new_screen(harness):
    harness.run()
    add_showtime(harness.data["20261217"], "TSTA", "1004", "01:00 PM", "1300", screen="Dolby Cinema")
    r = harness.run()
    assert kinds(r, "new_screen") == []
    assert len(kinds(r, "new_show")) == 1


def test_empty_screen_attr_is_never_a_new_screen(harness):
    harness.run()
    add_showtime(harness.data["20261217"], "TSTP", "2005", "11:00 AM", "1100", screen="")
    r = harness.run()
    assert kinds(r, "new_screen") == []


def test_screens_tracked_per_theatre(harness):
    harness.run()
    # "Screen 1" is known at ALLU but new at Prasads.
    add_showtime(harness.data["20261217"], "TSTP", "2006", "11:00 AM", "1100", screen="Screen 1")
    r = harness.run()
    [ev] = kinds(r, "new_screen")
    assert ev.venue_code == "TSTP"


def test_screen_history_survives_missing_data(harness):
    harness.run()
    harness.data["20261217"] = None  # API failure
    harness.data["20261218"] = None
    harness.run()
    assert "dolby cinema" in harness.state()["venues"]["TSTA"]["screens"]
    # Screen temporarily absent from a successful response is kept too.
    harness.data["20261217"] = load_fixture()
    harness.data["20261218"] = for_date(load_fixture(), "20261218")
    card = harness.data["20261217"]["data"]["showtimeWidgets"][0]["data"][0]["data"][0]
    card["showtimes"] = [st for st in card["showtimes"] if st["screenAttr"] != "Screen 1"]
    harness.run()
    assert "screen 1" in harness.state()["venues"]["TSTA"]["screens"]
