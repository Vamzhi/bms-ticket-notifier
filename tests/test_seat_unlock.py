"""Feature 1: individual seat unlock detection (diff engine, offline)."""

from __future__ import annotations

from datetime import timedelta

from models import ShowInfo
from monitors.seat_monitor import (
    Seat, UnavailableSeatProvider, diff_seats, format_rows, group_by_row,
    run_seat_monitor)
from storage.state_manager import empty_state, is_duplicate, record_notified
from tests.conftest import T0

SHOW = ShowInfo(venue_code="TSTA", venue_name="AMB Cinemas: Gachibowli", session_id="1001",
                date_code="20261217", time="04:35 PM", time_code="1635",
                screen_attr="HDR BY BARCO")


def snap(**statuses: str) -> dict[str, Seat]:
    """snap(D11="BLOCKED") -> {"D11": Seat("D11","D","11","BLOCKED")}"""
    return {sid: Seat(sid, sid[0], sid[1:], st) for sid, st in statuses.items()}


class ScriptedProvider:
    """Test double that replays hand-written seat snapshots in order."""

    name = "scripted"

    def __init__(self, snapshots):
        self.snapshots = list(snapshots)

    def fetch(self, show):
        return self.snapshots.pop(0) if self.snapshots else None


def run_sequence(*snapshots):
    state = empty_state()
    provider = ScriptedProvider(snapshots)
    out = []
    for i in range(len(snapshots)):
        out.append(run_seat_monitor(state, [SHOW], provider, "Movie", T0 + timedelta(minutes=5 * i)))
    return state, out


def test_single_seat_unlock():
    _, runs = run_sequence(snap(D11="BLOCKED"), snap(D11="AVAILABLE"))
    assert runs[0] == []
    [ev] = runs[1]
    assert ev.kind == "seat_unlock"
    assert ev.title.startswith("🔥 1 SEAT UNBLOCKED")
    assert "Seats: Row D (11)" in ev.message


def test_three_seats_in_one_row_grouped():
    _, runs = run_sequence(
        snap(D11="BLOCKED", D12="BLOCKED", D13="UNAVAILABLE", D14="BLOCKED"),
        snap(D13="AVAILABLE", D11="AVAILABLE", D12="AVAILABLE", D14="BLOCKED"))
    [ev] = runs[1]
    assert ev.title.startswith("🔥 3 SEATS UNBLOCKED")
    assert "Seats: Row D (11,12,13)" in ev.message
    assert "Theatre: AMB Cinemas: Gachibowli" in ev.message
    assert "Screen: HDR BY BARCO" in ev.message
    assert "Show Time: 04:35 PM" in ev.message
    assert "Date: Thu, 17 Dec 2026" in ev.message
    assert "Status: AVAILABLE" in ev.message


def test_multiple_rows_natural_sort():
    seats = [Seat("E2", "E", "2", "AVAILABLE"), Seat("D10", "D", "10", "AVAILABLE"),
             Seat("D9", "D", "9", "AVAILABLE")]
    assert format_rows(group_by_row(seats)) == "Row D (9,10); Row E (2)"


def test_seat_becomes_unavailable_then_available_again_realerts():
    state, runs = run_sequence(
        snap(D11="BLOCKED"), snap(D11="AVAILABLE"),
        snap(D11="BLOCKED"), snap(D11="AVAILABLE"))
    assert len(runs[1]) == 1 and runs[2] == [] and len(runs[3]) == 1
    # Different lock periods -> different event ids -> not deduplicated.
    assert runs[1][0].event_id != runs[3][0].event_id
    record_notified(state, runs[1][0].event_id, T0)
    assert not is_duplicate(state, runs[3][0].event_id, T0 + timedelta(minutes=15), 30)


def test_unchanged_available_seat_does_not_repeat():
    _, runs = run_sequence(snap(D11="BLOCKED"), snap(D11="AVAILABLE"), snap(D11="AVAILABLE"))
    assert len(runs[1]) == 1 and runs[2] == []


def test_duplicate_notification_prevention():
    state, runs = run_sequence(snap(D11="BLOCKED"), snap(D11="AVAILABLE"))
    eid = runs[1][0].event_id
    record_notified(state, eid, T0)
    assert is_duplicate(state, eid, T0 + timedelta(minutes=5), 30)


def test_unknown_or_new_seats_never_alert():
    assert diff_seats({}, snap(D11="AVAILABLE")) == []
    prev = {"D11": {"row": "D", "number": "11", "status": "UNKNOWN"}}
    assert diff_seats(prev, snap(D11="AVAILABLE")) == []
    prev = {"D11": {"row": "D", "number": "11", "status": "BLOCKED"}}
    assert diff_seats(prev, snap(D11="weird-status")) == []


def test_failed_seat_fetch_keeps_previous_snapshot():
    state, runs = run_sequence(snap(D11="BLOCKED"))
    before = dict(state["seats"][SHOW.key])

    class Boom:
        name = "boom"

        def fetch(self, show):
            raise ConnectionError("down")

    assert run_seat_monitor(state, [SHOW], Boom(), "Movie", T0) == []
    assert state["seats"][SHOW.key] == before


def test_default_provider_produces_no_seat_data():
    state = empty_state()
    provider = UnavailableSeatProvider()
    assert provider.fetch(SHOW) is None
    assert run_seat_monitor(state, [SHOW], provider, "Movie", T0) == []
    assert state["seats"] == {}
    assert "403" in provider.reason
