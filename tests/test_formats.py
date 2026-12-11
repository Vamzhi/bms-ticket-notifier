"""Every language/format of a movie (each has its own ET code) is monitored."""

from __future__ import annotations

import copy
import json
from typing import Any

from config import Settings
from models import FormatInfo
from providers import bms_showtimes as bms
from tests.conftest import BMS_URL, Harness, add_showtime, load_fixture, venue_cards

PRIMARY, EN3D, TE3D = "ET00000001", "ET00000002", "ET00000003"


def chip(title: str, code: str, language: str) -> dict[str, Any]:
    return {"type": "chip", "title": title, "cta": {
        "type": "formatSelector",
        "additionalData": {"eventCode": code, "language": language}}}


def with_formats(data: dict[str, Any]) -> dict[str, Any]:
    widgets = data["data"]["bottomSheetData"]["format-selector"]["widgets"]
    widgets += [
        {"type": "chip-list", "text": "English",
         "data": [chip("2D", PRIMARY, "English"), chip("3D", EN3D, "English"),
                  {"type": "chip", "title": "No code", "cta": {}}]},
        {"type": "chip-list", "text": "Telugu", "data": [chip("3D", TE3D, "Telugu")]},
    ]
    return data


def format_variant(data: dict[str, Any], prefix: str) -> dict[str, Any]:
    """The same venues and times under another format, with its own sessions."""
    d = copy.deepcopy(data)
    for card in venue_cards(d):
        for st in card["showtimes"]:
            st["additionalData"]["sessionId"] = prefix + st["additionalData"]["sessionId"]
    return d


class FormatHarness(Harness):
    def __init__(self, tmp_path, **settings: Any) -> None:
        super().__init__(tmp_path, **settings)
        self.data = {d: with_formats(v) for d, v in self.data.items()}
        self.variants: dict[tuple[str, str], dict[str, Any] | None] = {
            (d, code): format_variant(v, prefix)
            for d, v in self.data.items()
            for code, prefix in ((EN3D, "3"), (TE3D, "7"))}
        self.calls: list[tuple[str, str | None]] = []

    def fetch(self, date_code: str, event_code: str | None = None):
        self.calls.append((date_code, event_code))
        if event_code in (None, PRIMARY):
            return super().fetch(date_code)
        d = self.variants.get((date_code, event_code))
        return copy.deepcopy(d) if d is not None else None


def kinds(result) -> list[str]:
    return [e.kind for e in result.events]


def test_parse_formats_reads_chip_lists():
    formats = bms.parse_formats(with_formats(load_fixture()))
    assert [(f.language, f.format, f.event_code) for f in formats] == [
        ("English", "2D", PRIMARY), ("English", "3D", EN3D), ("Telugu", "3D", TE3D)]
    assert formats[2].label == "Telugu 3D"
    assert bms.parse_formats(load_fixture()) == []


def test_bms_formats_matching():
    en2d, te3d = FormatInfo("English", "2D", "A"), FormatInfo("Telugu", "MS-Infinity Vsn 3d", "B")
    assert Settings.from_env({"BMS_URL": BMS_URL}).wants_format(te3d)
    assert Settings.from_env({"BMS_URL": BMS_URL, "BMS_FORMATS": "all"}).wants_format(en2d)
    s = Settings.from_env({"BMS_URL": BMS_URL, "BMS_FORMATS": "english, 3d"})
    assert s.wants_format(en2d) and s.wants_format(te3d)
    s = Settings.from_env({"BMS_URL": BMS_URL, "BMS_FORMATS": "telugu 3d"})
    assert s.wants_format(te3d) and not s.wants_format(en2d)


def test_all_formats_are_fetched_merged_and_tagged(tmp_path):
    h = FormatHarness(tmp_path)
    r = h.run()
    assert r.ok_dates == ["20261217", "20261218"]
    assert set(h.calls) == {(d, c) for d in h.data for c in (None, EN3D, TE3D)}
    shows = h.state()["shows"]
    assert len(shows) == 5 * 2 * 3  # 5 target shows x 2 dates x 3 formats
    entry = shows["TSTA|31001|20261217"]
    assert (entry["format"], entry["event_code"]) == ("English 3D", EN3D)
    assert set(h.state()["formats"]) == {PRIMARY, EN3D, TE3D}


def test_new_show_in_other_format_alerts_with_its_format_and_link(tmp_path):
    h = FormatHarness(tmp_path)
    h.run()
    add_showtime(h.variants[("20261217", TE3D)], "TSTP", "79001", "09:00 PM", "2100",
                 screen="Infinity Vision 2D")
    r = h.run()
    [ev] = r.events
    assert ev.kind == "new_show" and ev.event_code == TE3D
    assert "Format: Telugu 3D" in ev.lines
    payload = h.post.call_args.kwargs.get("json") or json.loads(h.post.call_args.kwargs["data"])
    assert f"/{TE3D}/TSTP/79001/20261217" in payload["click"]


def test_one_format_failing_fails_the_date(tmp_path):
    h = FormatHarness(tmp_path)
    h.run()
    before = h.state()
    h.variants[("20261218", EN3D)] = None
    r = h.run()
    assert r.ok_dates == ["20261217"] and r.failed_dates == ["20261218"]
    assert kinds(r) == []
    after = h.state()
    assert after["last_success"]["20261218"] == before["last_success"]["20261218"]
    assert not any(e.get("missing_since") for e in after["shows"].values())


def test_bms_formats_filter_limits_fetches(tmp_path):
    h = FormatHarness(tmp_path, formats=["telugu"])
    h.run()
    assert {c for _, c in h.calls} == {None, TE3D}
    assert {e["format"] for e in h.state()["shows"].values()} == {"Telugu 3D"}


def test_upgrade_absorbs_existing_shows_of_new_formats_silently(tmp_path):
    # State written before formats were monitored: English 2D only.
    h = Harness(tmp_path)
    h.run()
    old = h.state()
    del old["formats"], old["format_dates"]  # as written before formats were tracked
    h.state_manager.save(old)

    fh = FormatHarness(tmp_path)
    fh.now = h.now
    r = fh.run()
    assert kinds(r) == [] and r.sent == []
    state = fh.state()
    assert set(state["formats"]) == {PRIMARY, EN3D, TE3D}
    assert len(state["shows"]) == 30

    # After the upgrade, a new show in another format does alert.
    add_showtime(fh.variants[("20261218", EN3D)], "TSTA", "39999", "11:00 PM", "2300",
                 date_code="20261218")
    assert kinds(fh.run()) == ["new_show"]


def test_upgrade_still_alerts_new_shows_in_the_url_format(tmp_path):
    h = Harness(tmp_path)
    h.run()
    old = h.state()
    del old["formats"], old["format_dates"]
    h.state_manager.save(old)
    fh = FormatHarness(tmp_path)
    fh.now = h.now
    add_showtime(fh.data["20261217"], "TSTA", "1999", "11:00 PM", "2300")
    r = fh.run()
    assert [(e.kind, e.event_code) for e in r.events] == [("new_show", PRIMARY)]


def test_movie_without_format_selector_still_works(tmp_path):
    h = Harness(tmp_path)
    r = h.run()
    assert r.ok_dates == ["20261217", "20261218"]
    assert list(h.state()["formats"]) == [PRIMARY]


def test_date_failing_on_upgrade_run_is_absorbed_when_it_succeeds(tmp_path):
    # Seen live: the first all-formats run got 20261217 but was rate-limited
    # on 20261218. When 20261218 later succeeds it must still be silent.
    h = Harness(tmp_path)
    h.run()
    old = h.state()
    del old["formats"], old["format_dates"]
    h.state_manager.save(old)

    fh = FormatHarness(tmp_path)
    fh.now = h.now
    fh.variants[("20261218", TE3D)] = None
    r = fh.run()
    assert r.failed_dates == ["20261218"] and kinds(r) == []
    assert fh.state()["format_dates"] == ["20261217"]

    fh.variants[("20261218", TE3D)] = format_variant(fh.data["20261218"], "7")
    r = fh.run()
    assert r.ok_dates == ["20261217", "20261218"] and kinds(r) == []
    assert sorted(fh.state()["format_dates"]) == ["20261217", "20261218"]


def test_seeding_never_changes_known_shows(tmp_path):
    from storage.state_manager import seed_shows
    h = FormatHarness(tmp_path)
    h.run()
    state = h.state()
    before = copy.deepcopy(state["shows"])
    shows = [s for s in bms.parse_shows(h.variants[("20261217", EN3D)]) if s.key in before]
    assert shows
    for s in shows:
        s.categories = []
    seed_shows(state, shows, h.now)
    assert state["shows"] == before
