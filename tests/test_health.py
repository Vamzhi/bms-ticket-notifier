"""Health alerts (blocked / recovered / heartbeat) and back-off when refused."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import main
from config import Settings
from monitors.health import check_health, load_health, mark_sent, save_health
from notifications.ntfy import NtfyNotifier
from tests.conftest import ok_response

# 02:00 UTC = 07:30 IST, before the 09:00 IST heartbeat.
EARLY = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)


def kinds(events):
    return [e.kind for e in events]


def fail_for(health, start, minutes):
    out = []
    for m in range(minutes + 1):
        evs = check_health(health, "ET1", "Dune", False, start + m * MIN)
        mark_sent(health, "ET1", evs, start + m * MIN)
        out += evs
    return out


def test_blocked_only_after_10_minutes_then_reminds_every_30_minutes():
    h = {}
    assert fail_for(h, EARLY, 9) == []
    evs = fail_for(h, EARLY + 10 * MIN, 0)
    assert kinds(evs) == ["blocked"] and "Dune" in evs[0].title
    assert "(10 min)" in evs[0].message
    assert fail_for(h, EARLY + 11 * MIN, 28) == []  # no spam
    again = fail_for(h, EARLY + 40 * MIN, 0)
    assert kinds(again) == ["blocked"] and "(40 min)" in again[0].message


def test_recovered_after_blocked_and_brief_glitch_is_silent():
    h = {}
    fail_for(h, EARLY, 15)
    evs = check_health(h, "ET1", "Dune", True, EARLY + 20 * MIN)
    assert kinds(evs) == ["recovered"]
    mark_sent(h, "ET1", evs, EARLY + 20 * MIN)
    # A short failure (< 10 min) never alerts, and recovery from it is silent.
    assert fail_for(h, EARLY + 30 * MIN, 5) == []
    assert check_health(h, "ET1", "Dune", True, EARLY + 40 * MIN) == []


def test_unsent_blocked_alert_is_retried():
    h = {}
    fail_for(h, EARLY, 9)
    t = EARLY + 10 * MIN
    assert kinds(check_health(h, "ET1", "Dune", False, t)) == ["blocked"]
    # Not marked sent (ntfy failed) -> next check tries again.
    assert kinds(check_health(h, "ET1", "Dune", False, t + MIN)) == ["blocked"]


def test_heartbeat_once_per_day_after_9_ist():
    h = {}
    assert check_health(h, "ET1", "Dune", True, EARLY) == []  # 07:30 IST
    nine_thirty = EARLY + timedelta(hours=2)  # 09:30 IST
    evs = check_health(h, "ET1", "Dune", True, nine_thirty)
    assert kinds(evs) == ["heartbeat"]
    mark_sent(h, "ET1", evs, nine_thirty)
    assert check_health(h, "ET1", "Dune", True, nine_thirty + timedelta(hours=5)) == []
    assert kinds(check_health(h, "ET1", "Dune", True, nine_thirty + timedelta(days=1))) == [
        "heartbeat"]


def test_health_file_round_trip_and_corrupt_file(tmp_path):
    p = tmp_path / "bms_state_health.json"
    assert load_health(p) == {}
    save_health(p, {"ET1": {"failing_since": None}})
    assert load_health(p) == {"ET1": {"failing_since": None}}
    p.write_text("{nope", encoding="utf-8")
    assert load_health(p) == {}


def _movies(tmp_path):
    return Settings.from_env({
        "BMS_URLS": "https://in.bookmyshow.com/movies/hyderabad/a/ET00000011,"
                    "https://in.bookmyshow.com/movies/hyderabad/b/ET00000022",
        "STATE_FILE": str(tmp_path / "bms_state.json")}).movies()


def test_loop_backs_off_after_two_refused_checks_and_alerts(tmp_path):
    movies = _movies(tmp_path)
    fetches = []
    post = MagicMock(return_value=ok_response())

    def make_fetcher(s):
        def fetch(date_code):
            fetches.append(date_code)
            return None  # BookMyShow refusing every request
        return fetch

    def make_notifier(s):
        return NtfyNotifier(server="https://ntfy.example", topic="t", bms_url=s.bms_url,
                            event_code=s.event_code, movie_label=s.movie_slug, post=post)

    t = [0.0]
    code = main.run_loop(movies, 5, 60, sleep=lambda s: t.__setitem__(0, t[0] + s),
                         clock=lambda: t[0], make_fetcher=make_fetcher,
                         make_notifier=make_notifier, now=EARLY)
    assert code == 0  # refusals alone don't fail the GitHub run
    assert len(fetches) == 2 * 2 * 2  # 2 checks x 2 movies x 2 dates, then stopped
    health = load_health(tmp_path / "bms_state_health.json")
    assert set(health) == {"ET00000011", "ET00000022"}
    assert all(h["failing_since"] for h in health.values())
    # Show state is never written when every date failed.
    assert not list(tmp_path.glob("bms_state_ET*.json"))

    # 20 minutes later, still refused: one blocked alert per movie.
    post.reset_mock()
    main.run_loop(movies, 1, 60, make_fetcher=make_fetcher, make_notifier=make_notifier,
                  now=EARLY + 20 * MIN)
    titles = [c.kwargs["json"]["title"] for c in post.call_args_list]
    assert len(titles) == 2 and all(t.startswith("⚠️ MONITOR NOT CHECKING") for t in titles)
    assert all(" · " not in t for t in titles)  # movie name not appended twice


def test_loop_fails_when_every_check_hits_a_hard_error(tmp_path):
    movies = _movies(tmp_path)

    def make_fetcher(s):
        def fetch(date_code):
            return {"data": "not-a-dict"}  # unexpected response shape
        return fetch

    def make_notifier(s):
        return NtfyNotifier(server="https://ntfy.example", topic="t", bms_url=s.bms_url,
                            event_code=s.event_code, movie_label=s.movie_slug,
                            post=MagicMock(return_value=ok_response()))

    code = main.run_loop(movies, 1, 60, make_fetcher=make_fetcher,
                         make_notifier=make_notifier, now=EARLY)
    assert code == 1


def test_undelivered_blocked_alert_is_logged_and_retried(tmp_path, caplog):
    movies = _movies(tmp_path)
    post = MagicMock(return_value=MagicMock(status_code=500))  # ntfy failing

    def make_fetcher(s):
        return lambda date_code: None

    def make_notifier(s):
        return NtfyNotifier(server="https://ntfy.example", topic="t", bms_url=s.bms_url,
                            event_code=s.event_code, movie_label=s.movie_slug, post=post)

    kw = dict(make_fetcher=make_fetcher, make_notifier=make_notifier)
    main.run_loop(movies, 1, 60, now=EARLY, **kw)
    main.run_loop(movies, 1, 60, now=EARLY + 20 * MIN, **kw)
    assert "Health alert not delivered (blocked)" in caplog.text
    health = load_health(tmp_path / "bms_state_health.json")
    assert all(not h.get("blocked_at") for h in health.values())
