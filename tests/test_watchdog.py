"""Phone-runner watchdog: stale heartbeat alerts, reminders, recovery."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import watchdog
from monitors.watchdog import check_runner, mark_sent, read_heartbeat, runner_ok
from notifications.ntfy import NtfyNotifier
from storage.state_manager import iso

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)


def kinds(events):
    return [e.kind for e in events]


def step(watch, last_seen, now):
    evs = check_runner(watch, last_seen, now)
    mark_sent(watch, evs, now)
    return evs


def test_fresh_heartbeat_is_quiet():
    assert runner_ok(NOW - 3 * MIN, NOW)
    assert step({}, NOW - 3 * MIN, NOW) == []


def test_missing_heartbeat_never_alerts_but_is_not_ok():
    assert not runner_ok(None, NOW)
    assert step({}, None, NOW) == []


def test_stale_alerts_then_reminds_every_2_hours_then_back():
    w = {}
    seen = NOW - 20 * MIN
    evs = step(w, seen, NOW)
    assert kinds(evs) == ["blocked"] and "PHONE MONITOR STOPPED" in evs[0].title
    assert step(w, seen, NOW + 30 * MIN) == []  # no spam
    assert kinds(step(w, seen, NOW + 121 * MIN)) == ["blocked"]
    back = step(w, NOW + 130 * MIN, NOW + 131 * MIN)
    assert kinds(back) == ["recovered"] and "BACK" in back[0].title
    assert step(w, NOW + 140 * MIN, NOW + 141 * MIN) == []


def test_just_under_15_minutes_is_still_ok():
    assert step({}, NOW - 14 * MIN, NOW) == []


def test_undelivered_alert_is_retried():
    w = {}
    assert kinds(check_runner(w, NOW - 20 * MIN, NOW)) == ["blocked"]
    mark_sent(w, [], NOW)  # ntfy failed
    assert kinds(check_runner(w, NOW - 20 * MIN, NOW + MIN)) == ["blocked"]


def test_read_heartbeat_handles_missing_and_bad_files(tmp_path):
    p = tmp_path / "hb.json"
    assert read_heartbeat(p) is None
    p.write_text("not json", encoding="utf-8")
    assert read_heartbeat(p) is None
    p.write_text(json.dumps({"last_seen": iso(NOW)}), encoding="utf-8")
    assert read_heartbeat(p) == NOW


def test_run_sends_and_saves_state(tmp_path):
    hb, st = tmp_path / "hb.json", tmp_path / "watch.json"
    hb.write_text(json.dumps({"last_seen": iso(NOW - 30 * MIN)}), encoding="utf-8")
    post = MagicMock(return_value=MagicMock(status_code=200))
    n = NtfyNotifier(server="https://ntfy.sh", topic="t", post=post)
    assert watchdog.run(n, NOW, hb, st) is False
    assert post.call_count == 1
    assert post.call_args.kwargs["json"]["priority"] == 5
    assert json.loads(st.read_text(encoding="utf-8"))["down_alerted"] is True
    # Second run within 2 h: no new alert.
    assert watchdog.run(n, NOW + 5 * MIN, hb, st) is False
    assert post.call_count == 1
    # Phone back.
    hb.write_text(json.dumps({"last_seen": iso(NOW + 9 * MIN)}), encoding="utf-8")
    assert watchdog.run(n, NOW + 10 * MIN, hb, st) is True
    assert post.call_count == 2
    assert json.loads(st.read_text(encoding="utf-8"))["down_alerted"] is False
