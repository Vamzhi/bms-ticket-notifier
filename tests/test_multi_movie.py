"""Several movies via BMS_URLS: config parsing, separate state, isolation."""

from __future__ import annotations

import copy
import json
from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from config import ConfigError, Settings, movie_slug, parse_urls
from main import run_movies
from notifications.ntfy import NtfyNotifier
from tests.conftest import T0, for_date, load_fixture, ok_response

AVENGERS = "https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706"
DUNE = "https://in.bookmyshow.com/movies/hyderabad/dune-part-three/ET00491771"


def test_parse_urls_commas_and_newlines():
    assert parse_urls(f"{AVENGERS},{DUNE}") == [AVENGERS, DUNE]
    assert parse_urls(f" {AVENGERS}\n {DUNE}\n") == [AVENGERS, DUNE]
    assert parse_urls("") == []


def test_movie_slug():
    assert movie_slug(AVENGERS) == "avengers-doomsday"
    assert movie_slug("https://in.bookmyshow.com/movies/hyderabad/dune-part-three/"
                      "buytickets/ET00491771/20261218") == "dune-part-three"
    assert movie_slug("https://example.com/x") == ""


def test_from_env_prefers_bms_urls_and_falls_back_to_bms_url(tmp_path):
    s = Settings.from_env({"BMS_URLS": f"{AVENGERS},{DUNE}", "BMS_URL": "ignored"})
    assert s.urls() == [AVENGERS, DUNE]
    s = Settings.from_env({"BMS_URL": DUNE})
    assert s.urls() == [DUNE]


def test_movies_get_separate_state_files(tmp_path):
    s = Settings.from_env({"BMS_URLS": f"{AVENGERS},{DUNE}",
                           "STATE_FILE": str(tmp_path / "bms_state.json")})
    movies = s.movies()
    assert [m.event_code for m in movies] == ["ET00439706", "ET00491771"]
    assert [m.state_file.name for m in movies] == [
        "bms_state_ET00439706.json", "bms_state_ET00491771.json"]
    assert all(m.state_file.parent == tmp_path for m in movies)
    assert all(m.multi_movie for m in movies)


def test_single_movie_keeps_default_state_file(tmp_path):
    path = tmp_path / "bms_state.json"
    [m] = Settings.from_env({"BMS_URL": DUNE, "STATE_FILE": str(path)}).movies()
    assert m.state_file == path and not m.multi_movie


def test_duplicate_and_missing_urls_rejected():
    with pytest.raises(ConfigError, match="more than once"):
        Settings.from_env({"BMS_URLS": f"{DUNE},{DUNE}"}).movies()
    with pytest.raises(ConfigError, match="not set"):
        Settings.from_env({}).movies()
    with pytest.raises(ConfigError):
        Settings.from_env({"BMS_URLS": f"{DUNE},https://example.com/nope"}).movies()


def test_title_labelled_only_for_multi_movie():
    n = NtfyNotifier(server="s", topic="t", movie_label="Dune: Part Three")
    assert n.title("🔥 TICKETS BACK") == "🔥 TICKETS BACK"
    n.label_titles = True
    assert n.title("🔥 TICKETS BACK") == "🔥 TICKETS BACK · Dune: Part Three"


def _data() -> dict:
    return {"20261217": load_fixture(), "20261218": for_date(load_fixture(), "20261218")}


def test_run_movies_isolated_state_and_failures(tmp_path):
    movies = Settings.from_env({"BMS_URLS": f"{AVENGERS},{DUNE}",
                                "STATE_FILE": str(tmp_path / "bms_state.json")}).movies()
    data = {"ET00439706": _data(), "ET00491771": _data()}
    posts = MagicMock(return_value=ok_response())

    def make_fetcher(s):
        def fetch(date_code):
            if s.event_code == "ET00439706" and data.get("boom"):
                raise RuntimeError("boom")
            return copy.deepcopy(data[s.event_code][date_code])
        return fetch

    def make_notifier(s):
        return NtfyNotifier(server="https://ntfy.example", topic="t", bms_url=s.bms_url,
                            region_slug="hyderabad", event_code=s.event_code,
                            label_titles=True, movie_label=s.movie_slug, post=posts)

    kw = dict(make_fetcher=make_fetcher, make_notifier=make_notifier, now=T0)
    assert run_movies(movies, **kw).code == 0
    files = sorted(p.name for p in tmp_path.glob("bms_state*.json"))
    assert files == ["bms_state_ET00439706.json", "bms_state_ET00491771.json"]
    for m in movies:
        state = json.loads(m.state_file.read_text(encoding="utf-8"))
        assert set(state["last_success"]) == {"20261217", "20261218"}

    # Avengers fetches blow up: Dune still runs; exit code reflects the failure.
    data["boom"] = True
    dune_before = movies[1].state_file.read_text(encoding="utf-8")
    kw["now"] = T0 + timedelta(minutes=5)
    r = run_movies(movies, **kw)
    assert r.code == 1 and not r.all_failed
    assert movies[1].state_file.read_text(encoding="utf-8") != dune_before  # last_run moved


def test_run_loop_spaces_checks_and_reports_worst(monkeypatch):
    import main
    calls, sleeps, t = [], [], [0.0]
    codes = iter([0, 1, 0])

    def fake_run_movies(movies, health=None, **kw):
        calls.append(t[0])
        t[0] += 2  # each pass takes 2 s
        c = next(codes)
        return main.CheckResult(code=c, all_failed=bool(c))

    def fake_sleep(s):
        sleeps.append(s)
        t[0] += s

    monkeypatch.setattr(main, "run_movies", fake_run_movies)
    code = main.run_loop([], 3, 60, sleep=fake_sleep, clock=lambda: t[0], health_path=None)
    assert calls == [0, 60, 120]  # fixed 60 s spacing, no drift
    assert sleeps == [58, 58]
    assert code == 0  # one check failed, others worked: not a failed run
