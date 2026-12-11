"""Feature 3: parsing, filtering and new-showtime detection."""

from __future__ import annotations

import copy
from datetime import datetime, timezone

from config import Settings, parse_theatres
from monitors.show_monitor import assign_date, filter_shows, time_in_periods
from providers import bms_showtimes as bms
from tests.conftest import BMS_URL, add_showtime, load_fixture, venue_cards


def test_parser_reads_fixture():
    data = load_fixture()
    shows = bms.parse_shows(data)
    assert len(shows) == 6
    s = shows[0]
    assert (s.venue_code, s.session_id, s.date_code, s.time, s.time_code, s.screen_attr) == (
        "TSTA", "1001", "20261217", "10:15 AM", "1015", "Dolby Cinema")
    assert [(c.name, c.price, c.status) for c in s.categories] == [
        ("PLATINUM", "450.00", "3"), ("GOLD", "300.00", "0")]
    # screen falls back to additionalData.attributes
    assert shows[4].screen_attr == "Infinity Vision 2D"
    assert bms.parse_movie_info(data) == {"name": "Sample Movie", "language": "Telugu • UA"}
    assert {d.date_code: d.status for d in bms.parse_dates(data)} == {
        "20261217": "BOOKABLE", "20261218": "AVAILABLE"}


def test_theatre_filter_targets_allu_and_prasads():
    settings = Settings(bms_url=BMS_URL)
    venues = {s.venue_code for s in filter_shows(bms.parse_shows(load_fixture()), settings)}
    assert venues == {"TSTA", "TSTP"}
    assert [t.label for t in settings.theatres] == [
        "ALLU Cinemas", "Prasads", "AMB Cinemas", "ART Cinemas"]


def test_art_cinemas_alias_matching():
    [art] = [t for t in Settings(bms_url=BMS_URL).theatres if t.label == "ART Cinemas"]
    for name in ("ART Cinemas: Test Location", "Art Cinema Test", "ARTCINEMAS: X"):
        assert art.matches(name), name
    for name in ("Smart Cinemas", "Heart Cinemas", "Art House Films", "Startup Cinemas"):
        assert not art.matches(name), name


def test_amb_cinemas_is_monitored():
    data = load_fixture()
    venue_cards(data).append({
        "type": "venue-card",
        "additionalData": {"venueName": "AMB Cinemas: Test Location", "venueCode": "TSTB"},
        "showtimes": [{"title": "04:35 PM", "screenAttr": "HDR BY BARCO",
                       "additionalData": {"sessionId": "4001", "showDateCode": "20261217",
                                          "showTimeCode": "1635", "categories": [
                                              {"priceDesc": "RECLINER", "curPrice": "500.00",
                                               "availStatus": "3"}]}}]})
    # A venue merely starting with "Amb" (e.g. "Ambience") must not match.
    venue_cards(data).append({
        "type": "venue-card",
        "additionalData": {"venueName": "Ambience Talkies: Test", "venueCode": "TSTX"},
        "showtimes": [{"title": "04:35 PM", "additionalData": {
            "sessionId": "5001", "showDateCode": "20261217", "showTimeCode": "1635",
            "categories": []}}]})
    shows = filter_shows(bms.parse_shows(data), Settings(bms_url=BMS_URL))
    assert {s.venue_code for s in shows} == {"TSTA", "TSTP", "TSTB"}
    assert [t.label for t in parse_theatres("allu,prasad")] == ["ALLU Cinemas", "Prasads"]


def test_time_periods_cover_whole_day_including_after_midnight():
    allp = ["morning", "afternoon", "evening", "night"]
    for tc in ("0600", "1159", "1200", "1559", "1600", "1859", "1900", "2359", "0000", "0130", "0559"):
        assert time_in_periods(tc, allp), tc
    assert time_in_periods("2345", ["night"]) and time_in_periods("0130", ["night"])
    assert not time_in_periods("1015", ["night"])
    assert time_in_periods("1430", ["afternoon"]) and not time_in_periods("1430", ["morning"])
    assert time_in_periods("", ["morning"])  # unparsable kept, as before


def test_time_filter_applied():
    settings = Settings(bms_url=BMS_URL, time_periods=["morning"])
    shows = filter_shows(bms.parse_shows(load_fixture()), settings)
    assert [s.session_id for s in shows] == ["1001"]


def test_screen_filter_keeps_only_premium_screens():
    settings = Settings(bms_url=BMS_URL, screen_filter=True)
    ids = {s.session_id for s in filter_shows(bms.parse_shows(load_fixture()), settings)}
    # ALLU Dolby Cinema / "Screen 1" are kept; Prasads' blank and
    # "Infinity Vision 2D" labels can't be tied to a premium screen.
    assert ids == {"1001", "1002", "1003"}
    data = load_fixture()
    add_showtime(data, "TSTA", "1009", "09:00 AM", "0900", screen="Screen 10")
    ids = {s.session_id for s in filter_shows(bms.parse_shows(data), settings)}
    assert "1009" not in ids


def test_assign_date_drops_other_dates():
    shows = bms.parse_shows(load_fixture())
    assert assign_date(shows, "20261218", "AVAILABLE") == []
    shows[0].date_code = ""
    assert [s.session_id for s in assign_date(shows, "20261218", "NOT_OPEN")] == []
    assert [s.session_id for s in assign_date(shows, "20261218", "BOOKABLE")] == ["1001"]


def test_new_showtime_detected(harness):
    assert harness.run().events == []  # baseline
    add_showtime(harness.data["20261217"], "TSTA", "1004", "11:30 AM", "1130", screen="Dolby Cinema")
    r = harness.run()
    [ev] = [e for e in r.events if e.kind == "new_show"]
    assert ev.title == "🆕 NEW SHOW AVAILABLE"
    for line in ("Theatre: ALLU Cinemas: Test Location", "Screen: Dolby Cinema",
                 "Movie: Sample Movie", "Date: Thu, 17 Dec 2026", "Show Time: 11:30 AM"):
        assert line in ev.message
    assert harness.run().events == []  # not repeated


def test_new_show_at_non_target_theatre_ignored(harness):
    harness.run()
    add_showtime(harness.data["20261217"], "TSTO", "3002", "11:30 AM", "1130")
    assert harness.run().events == []


def test_many_new_shows_grouped_into_one_alert(harness):
    harness.run()
    for i, tc in enumerate(("0900", "1200", "1500", "1800", "2100")):
        add_showtime(harness.data["20261217"], "TSTP", f"25{i}", f"{tc[:2]}:00", tc)
    r = harness.run()
    [ev] = [e for e in r.events if e.kind == "new_show"]
    assert ev.title == "🆕 5 NEW SHOWS: PRASADS MULTIPLEX"
    # Tapping opens the seat layout of the earliest new show, not the movie page.
    click = harness.post.call_args_list[0].kwargs["json"]["click"]
    assert click == ("https://in.bookmyshow.com/movies/hyderabad/seat-layout/"
                     "ET00000001/TSTP/250/20261217")


def test_date_opening_then_shows_appear(harness):
    # 18 Dec not open yet: the API answers with 17 Dec shows and marks 18 disabled.
    closed = load_fixture()
    for item in closed["data"]["topStickyWidgets"][1]["data"]:
        if item["id"] == "20261218":
            item["styleId"] = "date-disabled"
    harness.data["20261218"] = closed
    harness.run()
    st = harness.state()
    assert st["dates"]["20261218"] == "NOT_OPEN"
    assert not any(v["date"] == "20261218" for v in st["shows"].values())

    from tests.conftest import for_date
    harness.data["20261218"] = for_date(load_fixture(), "20261218")
    r = harness.run()
    assert [e.kind for e in r.events if e.kind == "date_open"] == ["date_open"]
    assert any(e.kind == "new_show" for e in r.events)


# ── Removed / returned shows ──────────────────────────────────────────────
def _drop_venue(data, venue_code):
    """Remove a venue's card from the response, as BMS does when it delists a theatre."""
    widgets = data["data"]
    def walk(node):
        if isinstance(node, list):
            node[:] = [n for n in node if not (
                isinstance(n, dict) and n.get("additionalData", {}).get("venueCode") == venue_code
                and "showtimes" in n)]
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            for v in node.values():
                walk(v)
    walk(widgets)
    assert all(c["additionalData"]["venueCode"] != venue_code for c in venue_cards(data))


def _kinds(result):
    return [e.kind for e in result.events]


def test_venue_removed_alerts_once(harness):
    harness.run()  # baseline
    saved = copy.deepcopy(harness.data["20261217"])
    _drop_venue(harness.data["20261217"], "TSTA")
    r = harness.run()
    assert _kinds(r) == ["venue_removed"]
    ev = r.events[0]
    assert ev.title == "🚫 SHOWS REMOVED: ALLU CINEMAS"
    assert ev.date_code == "20261217" and "Thu, 17 Dec 2026" in ev.message
    assert harness.run().events == []  # not repeated while still missing
    harness.data["20261217"] = saved


def test_single_show_disappearing_is_not_venue_removed(harness):
    harness.run()
    cards = venue_cards(harness.data["20261217"])
    [allu] = [c for c in cards if c["additionalData"]["venueCode"] == "TSTA"]
    allu["showtimes"].pop()
    assert harness.run().events == []


def test_removed_shows_coming_back_alert(harness):
    harness.run()
    saved = copy.deepcopy(harness.data["20261217"])
    _drop_venue(harness.data["20261217"], "TSTA")
    harness.run()
    harness.run(minutes=20)  # still missing, now past RETURN_AFTER
    harness.data["20261217"] = saved
    r = harness.run()
    assert _kinds(r) == ["returned"]
    ev = r.events[0]
    assert ev.title.startswith("🔁 ") and ev.title.endswith("SHOWS BACK: ALLU CINEMAS")
    assert ev.venue_code == "TSTA" and ev.session_id
    payload = harness.post.call_args_list[0].kwargs["json"]
    assert payload["priority"] == 5
    st = harness.state()["shows"]
    assert all(not v.get("missing_since") for k, v in st.items()
               if k.startswith("TSTA|") and k.endswith("|20261217"))
    assert harness.run().events == []


def test_baseline_run_has_no_removed_or_returned(harness):
    _drop_venue(harness.data["20261217"], "TSTA")
    assert harness.run().events == []


def test_no_removed_alert_on_show_day(harness):
    harness.run()
    harness.now = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)  # 11:30 IST on the 17th
    _drop_venue(harness.data["20261217"], "TSTA")
    assert "venue_removed" not in _kinds(harness.run())


def test_brief_blip_does_not_alert_returned(harness):
    harness.run()
    saved = copy.deepcopy(harness.data["20261217"])
    _drop_venue(harness.data["20261217"], "TSTA")
    harness.run()
    harness.data["20261217"] = saved
    assert harness.run().events == []  # missing only 5 min
