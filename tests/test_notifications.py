"""ntfy payload, authentication, click URLs, AUTO_OPEN and secret hygiene."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest
import requests

from config import Settings
from models import Event
from notifications.ntfy import NtfyNotifier
from tests.conftest import BMS_URL, ok_response

SHOW_EVENT = dict(venue_code="TSTA", session_id="1001", date_code="20261217")


def notifier(**kw) -> NtfyNotifier:
    base = dict(server="https://ntfy.example/", topic="secret-topic-123", bms_url=BMS_URL,
                region_slug="hyderabad", event_code="ET00000001",
                post=MagicMock(return_value=ok_response()))
    base.update(kw)
    return NtfyNotifier(**base)


def ev(kind: str, **kw) -> Event:
    fields = dict(SHOW_EVENT)
    fields.update(kw)
    return Event(kind=kind, event_id=f"{kind}|x", title=f"T {kind}", lines=["a", "b"], **fields)


@pytest.mark.parametrize("kind,priority,tags", [
    ("seat_unlock", 5, ["fire", "seat"]),
    ("back", 5, ["fire", "seat"]),
    ("new_screen", 4, ["movie", "new"]),
    ("new_show", 3, ["movie"]),
    ("filling", 3, ["zap"]),
])
def test_payload_priority_and_tags(kind, priority, tags):
    p = notifier().build_payload(ev(kind))
    assert p["topic"] == "secret-topic-123"
    assert p["title"] == f"T {kind}"
    assert p["message"] == "a\nb"
    assert p["priority"] == priority
    assert p["tags"] == tags
    assert "actions" not in p  # AUTO_OPEN off by default


def test_click_url_is_seat_layout_for_a_show():
    p = notifier().build_payload(ev("back"))
    assert p["click"] == ("https://in.bookmyshow.com/movies/hyderabad/seat-layout/"
                          "ET00000001/TSTA/1001/20261217")


def test_click_url_falls_back_to_movie_page():
    p = notifier().build_payload(ev("date_open", venue_code="", session_id=""))
    assert p["click"] == BMS_URL
    p = notifier().build_payload(ev("new_show", session_id=""))
    assert p["click"] == BMS_URL


def test_json_post_without_token():
    n = notifier()
    assert n.publish(n.build_payload(ev("back")))
    args, kwargs = n.post.call_args
    assert args[0] == "https://ntfy.example"
    assert kwargs["json"]["topic"] == "secret-topic-123"
    assert "Authorization" not in kwargs["headers"]


def test_bearer_token_authentication():
    n = notifier(token="tk_secret")
    n.publish(n.build_payload(ev("back")))
    assert n.post.call_args.kwargs["headers"]["Authorization"] == "Bearer tk_secret"


def test_auto_open_adds_view_action():
    p = notifier(auto_open=True).build_payload(ev("back"))
    assert p["actions"][0]["action"] == "view"
    assert p["actions"][0]["url"] == p["click"]


def test_failure_logged_without_secrets(caplog):
    caplog.set_level(logging.DEBUG)
    n = notifier(token="tk_secret", post=MagicMock(return_value=MagicMock(status_code=403)))
    assert not n.publish(n.build_payload(ev("back")))
    n = notifier(token="tk_secret", post=MagicMock(side_effect=requests.ConnectionError(
        "https://ntfy.example/secret-topic-123 tk_secret")))
    assert not n.publish(n.build_payload(ev("back")))
    n.send([ev("back")])
    assert "tk_secret" not in caplog.text
    assert "secret-topic-123" not in caplog.text


def test_dry_run_does_not_post():
    n = notifier(dry_run=True)
    assert n.send([ev("back")]) and not n.post.called


def test_missing_topic_skips():
    n = notifier(topic="")
    assert n.send([ev("back")]) == [] and not n.post.called


def test_limit_orders_by_importance_and_summarises():
    n = notifier(limit=2)
    events = [ev("filling"), ev("new_show"), ev("back"), ev("seat_unlock")]
    delivered = n.send(events)
    titles = [c.kwargs["json"]["title"] for c in n.post.call_args_list]
    assert titles == ["T seat_unlock", "T back", "➕ 2 more change(s)"]
    assert len(delivered) == 4


def test_settings_from_env_defaults_and_secrets():
    s = Settings.from_env({"BMS_URL": BMS_URL, "NTFY_TOPIC": "t", "NTFY_TOKEN": "x"})
    s.validate()
    assert s.dates == ["20261217", "20261218"]
    assert [t.label for t in s.theatres] == ["ALLU Cinemas", "Prasads", "AMB Cinemas", "ART Cinemas"]
    assert s.time_periods == ["morning", "afternoon", "evening", "night"]
    assert s.auto_open is False and s.ntfy_server == "https://ntfy.sh"
    assert (s.event_code, s.region_slug) == ("ET00000001", "hyderabad")
    assert Settings.from_env({"BMS_URL": BMS_URL, "AUTO_OPEN": "true"}).auto_open is True


def test_missing_bms_url_is_config_error():
    from config import ConfigError
    with pytest.raises(ConfigError):
        Settings.from_env({}).validate()
    with pytest.raises(ConfigError):
        Settings.from_env({"BMS_URL": BMS_URL, "BMS_DATES": "17-12-2026"}).validate()
