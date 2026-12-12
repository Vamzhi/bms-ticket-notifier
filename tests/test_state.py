"""Features 4/5 (availability), failure handling, persistence and dedup."""

from __future__ import annotations

import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests

from monitors.availability_monitor import classify
from providers import bms_showtimes as bms
from storage.state_manager import StateManager, empty_state, prune, iso
from tests.conftest import T0, add_showtime, load_fixture, set_status


def kinds(result):
    return sorted(e.kind for e in result.events)


# ── availability transitions ──────────────────────────────────────────
def test_classify_rules():
    assert classify("0", "3") == "back"
    assert classify("0", "1") == "back"
    assert classify("3", "0") == "sold_out"
    assert classify("3", "2") == "filling"
    assert classify("3", "1") == "filling"
    assert classify("2", "1") == "filling"
    assert classify("3", "2", fast_filling_level=1) is None
    assert classify("1", "3") == "improved"
    assert classify("3", "3") is None
    for unknown in ("", None, "9", "AVAILABLE"):
        assert classify(unknown, "3") is None
        assert classify("0", unknown) is None


def test_tickets_back(harness):
    harness.run()
    set_status(harness.data["20261217"], "1001", "GOLD", "3")
    r = harness.run()
    [ev] = r.events
    assert ev.kind == "back"
    assert ev.title == "🔥 TICKETS BACK: ALLU CINEMAS"
    assert "Status: AVAILABLE" in ev.message
    assert "GOLD ₹300.00: SOLD OUT → AVAILABLE" in ev.message
    payload = harness.post.call_args.kwargs["json"]
    assert payload["priority"] == 5 and payload["tags"] == ["fire", "seat"]
    assert payload["click"].endswith("/TSTA/1001/20261217")
    assert harness.run().events == []  # unchanged -> no repeat


def test_fast_filling(harness):
    harness.run()
    set_status(harness.data["20261217"], "1002", "PLATINUM", "2")
    r = harness.run()
    assert kinds(r) == ["filling"]
    assert r.events[0].title == "⚡ FAST FILLING: ALLU CINEMAS"
    assert harness.run().events == []  # unchanged status not repeated
    set_status(harness.data["20261217"], "1002", "PLATINUM", "1")
    assert kinds(harness.run()) == ["filling"]


def test_sold_out_and_back_again(harness):
    harness.run()
    set_status(harness.data["20261217"], "2002", "PRIME", "0")
    assert kinds(harness.run()) == ["sold_out"]
    set_status(harness.data["20261217"], "2002", "PRIME", "3")
    assert kinds(harness.run(minutes=60)) == ["back"]


def test_unknown_status_never_alerts_as_available(harness):
    harness.run()
    set_status(harness.data["20261217"], "1001", "GOLD", "")
    assert harness.run().events == []
    set_status(harness.data["20261217"], "1001", "GOLD", "3")
    assert harness.run().events == []  # UNKNOWN -> 3 is not "back"
    assert harness.state()["shows"]["TSTA|1001|20261217"]["categories"]["GOLD"]["status"] == "3"


# ── failures ─────────────────────────────────────────────────────────
def test_failed_date_preserves_state_and_others_continue(harness):
    harness.run()
    before = harness.state()["shows"]
    harness.data["20261217"] = None
    set_status(harness.data["20261218"], "1001", "GOLD", "3")
    r = harness.run()
    assert r.failed_dates == ["20261217"] and r.ok_dates == ["20261218"]
    assert r.exit_code == 0
    assert kinds(r) == ["back"] and r.events[0].date_code == "20261218"
    after = harness.state()["shows"]
    for k, v in before.items():
        if v["date"] == "20261217":
            assert after[k] == v  # untouched


def test_all_dates_failed_does_not_write_state(harness):
    harness.run()
    raw = harness.state_manager.path.read_text(encoding="utf-8")
    harness.data = {"20261217": None, "20261218": None}
    r = harness.run()
    # BookMyShow refusing (fetch returns None) is not a failed run.
    assert r.exit_code == 0 and r.hard_errors == 0
    assert r.failed_dates == ["20261217", "20261218"]
    assert harness.state_manager.path.read_text(encoding="utf-8") == raw


def test_fetcher_exception_and_bad_shape_handled(harness):
    harness.run()

    def fetch(dc):
        if dc == "20261217":
            raise RuntimeError("boom")
        return {"data": "not-a-dict"}

    harness.fetch = fetch
    r = harness.run()
    assert r.failed_dates == ["20261217", "20261218"] and r.exit_code == 1


def test_fetch_bms_http_errors_mocked():
    resp403 = MagicMock(status_code=403)
    with patch.object(bms.requests, "get", return_value=resp403) as get:
        assert bms.fetch_bms("ET1", "20261217", "HYD", "hyderabad", "1", "2", "g") is None
        assert get.call_count == 1  # 403 is not retried
    resp503 = MagicMock(status_code=503)
    ok = MagicMock(status_code=200)
    ok.json.return_value = {"data": {}}
    with patch.object(bms.requests, "get", side_effect=[resp503, requests.Timeout(), ok]) as get, \
            patch.object(bms.time, "sleep") as sleep:
        assert bms.fetch_bms("ET1", "20261217", "HYD", "hyderabad", "1", "2", "g") == {"data": {}}
        assert get.call_count == 3 and sleep.call_count == 2
        params = get.call_args.kwargs["params"]
        assert params["eventCode"] == "ET1" and params["dateCode"] == "20261217"
        assert get.call_args.kwargs["headers"]["x-region-code"] == "HYD"


def test_missing_show_not_reported_as_new_when_it_returns(harness):
    harness.run()
    original = load_fixture()
    card = harness.data["20261217"]["data"]["showtimeWidgets"][0]["data"][0]["data"][0]
    card["showtimes"] = card["showtimes"][1:]  # session 1001 disappears
    harness.run()
    assert harness.state()["shows"]["TSTA|1001|20261217"]["missing_since"]
    harness.data["20261217"] = original
    r = harness.run()
    assert r.events == []
    assert harness.state()["shows"]["TSTA|1001|20261217"]["missing_since"] is None


# ── persistence ──────────────────────────────────────────────────────
def test_state_round_trip_and_contents(harness):
    harness.run()
    sm2 = StateManager(harness.state_manager.path)
    st = sm2.load()
    assert set(st["last_success"]) == {"20261217", "20261218"}
    assert st["dates"]["20261217"] == "BOOKABLE"
    assert st["shows"]["TSTA|1001|20261217"]["categories"]["GOLD"]["status"] == "0"
    assert len(st["shows"]) == 10  # 5 target shows x 2 dates
    sm2.save(st)
    assert sm2.load() == st


def test_corrupt_state_is_not_overwritten(harness):
    harness.state_manager.path.write_text("{not json", encoding="utf-8")
    r = harness.run()
    assert r.exit_code == 1
    assert harness.state_manager.path.read_text(encoding="utf-8") == "{not json"


def test_initial_repo_state_file_is_valid():
    from config import BASE_DIR
    data = json.loads((BASE_DIR / "data" / "bms_state.json").read_text(encoding="utf-8"))
    assert data == empty_state()


def test_prune_missing_shows_and_old_notifications():
    st = empty_state()
    st["shows"] = {"a": {"missing_since": iso(T0 - timedelta(days=4))},
                   "b": {"missing_since": iso(T0 - timedelta(days=1))},
                   "c": {"missing_since": None}}
    st["notified"] = {"old": iso(T0 - timedelta(days=8)), "new": iso(T0)}
    prune(st, T0, missing_prune_days=3, notified_retention_days=7)
    assert set(st["shows"]) == {"b", "c"} and set(st["notified"]) == {"new"}


# ── duplicate prevention ─────────────────────────────────────────────
def test_duplicate_suppressed_when_state_not_advanced(harness):
    """If the state commit was lost, the same alert is not re-sent within the window."""
    harness.run()
    set_status(harness.data["20261217"], "1001", "GOLD", "3")
    r1 = harness.run()
    assert len(r1.sent) == 1
    st = harness.state()
    st["shows"]["TSTA|1001|20261217"]["categories"]["GOLD"]["status"] = "0"  # simulate lost update
    harness.state_manager.save(st)
    r2 = harness.run()
    assert r2.events == [] and r2.suppressed == 1
    assert not harness.post.called


def test_new_show_flood_capped(harness):
    harness.settings.group_new_shows_over = 100
    harness.settings.push_limit = 3
    harness.notifier.limit = 3
    harness.run()
    for i in range(6):
        add_showtime(harness.data["20261217"], "TSTA", f"19{i}", "x", f"1{i}00")
    r = harness.run()
    assert len(r.events) == 6
    assert harness.post.call_count == 4  # 3 alerts + 1 summary
