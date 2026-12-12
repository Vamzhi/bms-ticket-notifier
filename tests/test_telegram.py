"""Telegram delivery: message format, button, silent heartbeat, failures, wiring."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import main
from config import Settings
from models import Event
from notifications.ntfy import NtfyNotifier
from notifications.telegram import TelegramSender
from tests.conftest import BMS_URL, ok_response

TOKEN = "123456:SECRET-bot-token"


def resp(status=200, body=None):
    r = MagicMock(status_code=status)
    r.json.return_value = body or {}
    return r


def sender(post=None):
    return TelegramSender(TOKEN, "@mychannel", post=post or MagicMock(return_value=resp()))


def test_build_bold_escaped_title_button_and_silence():
    data = sender().build({"title": "🔥 BACK <PCX>", "message": "Row F & J", "priority": 5,
                           "click": "https://in.bookmyshow.com/x"})
    assert data["chat_id"] == "@mychannel"
    assert data["parse_mode"] == "HTML"
    assert data["text"] == "<b>🔥 BACK &lt;PCX&gt;</b>\nRow F &amp; J"
    assert data["disable_notification"] is False
    assert data["reply_markup"]["inline_keyboard"][0][0]["url"] == "https://in.bookmyshow.com/x"
    quiet = sender().build({"title": "💚 running", "message": "", "priority": 2})
    assert quiet["disable_notification"] is True and "reply_markup" not in quiet


def test_send_posts_to_bot_api():
    post = MagicMock(return_value=resp())
    assert sender(post).send({"title": "t", "message": "m"}) is True
    assert post.call_args.args[0] == f"https://api.telegram.org/bot{TOKEN}/sendMessage"


def test_failure_logs_reason_but_never_token(caplog):
    post = MagicMock(return_value=resp(403, {"description": "Forbidden: bot is not a member"}))
    with caplog.at_level(logging.ERROR):
        assert sender(post).send({"title": "t", "message": "m"}) is False
    assert "not a member" in caplog.text and TOKEN not in caplog.text


def ev():
    return Event(kind="back", event_id="back|x", title="🔥 BACK", lines=["a"],
                 venue_code="TSTA", session_id="1001", date_code="20261217")


def test_notifier_sends_to_both_channels():
    ntfy_post = MagicMock(return_value=ok_response())
    tg_post = MagicMock(return_value=resp())
    n = NtfyNotifier(server="https://ntfy.example", topic="t", bms_url=BMS_URL,
                     region_slug="hyderabad", event_code="ET00000001", post=ntfy_post,
                     telegram=sender(tg_post))
    assert n.send([ev()]) == [ev()]
    assert ntfy_post.call_count == 1 and tg_post.call_count == 1
    assert "seat-layout" in tg_post.call_args.kwargs["json"]["reply_markup"][
        "inline_keyboard"][0][0]["url"]


def test_delivered_if_either_channel_works():
    n = NtfyNotifier(server="https://ntfy.example", topic="t",
                     post=MagicMock(return_value=resp(500)), telegram=sender())
    assert n.send([ev()]) == [ev()]
    # Telegram only (no ntfy topic).
    n2 = NtfyNotifier(server="https://ntfy.example", topic="", telegram=sender())
    assert n2.send([ev()]) == [ev()]
    # Both fail.
    bad = sender(MagicMock(return_value=resp(400)))
    n3 = NtfyNotifier(server="https://ntfy.example", topic="t",
                      post=MagicMock(return_value=resp(500)), telegram=bad)
    assert n3.send([ev()]) == []


def test_dry_run_sends_nothing():
    tg_post = MagicMock()
    n = NtfyNotifier(server="s", topic="t", dry_run=True, telegram=sender(tg_post))
    assert n.send([ev()]) == [ev()]
    tg_post.assert_not_called()


def test_settings_and_make_notifier_wiring():
    env = {"BMS_URL": BMS_URL, "TELEGRAM_BOT_TOKEN": f" {TOKEN} ",
           "TELEGRAM_CHAT_ID": "@mychannel"}
    s = Settings.from_env(env).movies()[0]
    n = main.make_notifier(s)
    assert n.telegram is not None and n.telegram.token == TOKEN
    assert n.telegram.chat_id == "@mychannel"
    assert main.make_notifier(Settings.from_env({"BMS_URL": BMS_URL}).movies()[0]).telegram is None
