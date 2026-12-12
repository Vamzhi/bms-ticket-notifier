"""BMS-Seat-Monitor: monitoring passes (run by GitHub Actions every 5 min).

Each GitHub run does LOOP_COUNT passes (default 1) spaced LOOP_INTERVAL
seconds apart (default 60), so checks happen about every minute even though
GitHub's shortest schedule is 5 minutes.

Fetch each configured date → filter (theatre, time period, screen) → detect
changes against data/bms_state.json → notify via ntfy → save state.

Exit codes: 0 ok (some dates may have failed), 1 every date failed or state
file unreadable, 2 configuration error.
"""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from config import ConfigError, Settings, _int, load_dotenv
from models import Event, FormatInfo, ShowInfo
from monitors.health import IST, check_health, load_health, mark_sent, save_health
from monitors.availability_monitor import detect_availability, detect_date_open
from monitors.screen_monitor import detect_new_screens
from monitors.screen_info import is_premium
from monitors.seat_monitor import SeatProvider, UnavailableSeatProvider, run_seat_monitor
from monitors.show_monitor import (assign_date, detect_new_shows, detect_removed_venues,
                                   detect_returned_shows, filter_shows)
from notifications.ntfy import NtfyNotifier
from notifications.telegram import TelegramSender
from providers import bms_showtimes as bms
from storage.state_manager import (
    StateCorruptError, StateManager, apply_date_snapshot, is_baseline,
    is_duplicate, iso, prune, record_notified, seed_shows, utc_now)

log = logging.getLogger("bms_monitor")

# fetch(date_code, event_code=None): event_code defaults to the URL's code.
Fetcher = Callable[..., "dict[str, Any] | None"]


@dataclass
class RunResult:
    exit_code: int = 0
    ok_dates: list[str] = field(default_factory=list)
    failed_dates: list[str] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    sent: list[Event] = field(default_factory=list)
    suppressed: int = 0
    # Failures that are not BookMyShow refusing/unreachable (exceptions,
    # unexpected response shape, corrupt state). Only these fail the run.
    hard_errors: int = 0


# Minimum gap between BookMyShow requests, so a check is not a burst.
REQUEST_GAP_SECONDS = 2.0
_last_request = [0.0]


def make_fetcher(settings: Settings) -> Fetcher:
    region_code, region_slug, lat, lon, geohash = bms.resolve_region(settings.region_slug)

    def fetch(date_code: str, event_code: str | None = None) -> dict[str, Any] | None:
        wait = _last_request[0] + REQUEST_GAP_SECONDS - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            return bms.fetch_bms(event_code or settings.event_code, date_code, region_code,
                                 region_slug, lat, lon, geohash)
        finally:
            _last_request[0] = time.monotonic()
    return fetch


def make_notifier(settings: Settings) -> NtfyNotifier:
    return NtfyNotifier(
        server=settings.ntfy_server, topic=settings.ntfy_topic,
        token=settings.ntfy_token, auto_open=settings.auto_open,
        dry_run=settings.dry_run, bms_url=settings.bms_url,
        region_slug=settings.region_slug, event_code=settings.event_code,
        limit=settings.push_limit, label_titles=settings.multi_movie,
        movie_label=settings.movie_slug,
        telegram=(TelegramSender(settings.telegram_bot_token, settings.telegram_chat_id)
                  if settings.telegram_bot_token and settings.telegram_chat_id else None))


def run(settings: Settings, *, fetcher: Fetcher, notifier: NtfyNotifier,
        state_manager: StateManager, seat_provider: SeatProvider | None = None,
        now: datetime | None = None) -> RunResult:
    now = now or utc_now()
    seat_provider = seat_provider or UnavailableSeatProvider()
    result = RunResult()

    try:
        state = state_manager.load()
    except StateCorruptError as exc:
        log.error("%s. Refusing to overwrite it; fix or restore it from git history.", exc)
        result.exit_code = 1
        return result

    if settings.screen_filter:
        _forget_filtered_screens(state)

    movie = ""
    today = now.astimezone(IST).strftime("%Y%m%d")
    all_events: list[Event] = []
    for date_code in settings.dates:
        try:
            data = fetcher(date_code)
        except Exception as exc:  # one date must never stop the others
            log.error("Fetch for %s raised %s", date_code, type(exc).__name__)
            result.hard_errors += 1
            data = None
        if not data or not isinstance(data, dict):
            log.warning("No data for %s: previous state kept unchanged", date_code)
            result.failed_dates.append(date_code)
            continue
        try:
            info = bms.parse_movie_info(data)
            if not movie and info.get("name") != "Unknown Movie":
                movie = info["name"]
            date_status = {d.date_code: d.status for d in bms.parse_dates(data)}.get(date_code)
            formats = bms.parse_formats(data)
        except Exception as exc:  # unexpected response shape
            log.error("Could not parse response for %s (%s): previous state kept",
                      date_code, type(exc).__name__)
            result.hard_errors += 1
            result.failed_dates.append(date_code)
            continue

        shows, hard = _fetch_all_formats(settings, fetcher, data, formats, date_code,
                                         date_status)
        if shows is None:
            result.hard_errors += hard
            result.failed_dates.append(date_code)
            continue

        baseline = is_baseline(state, date_code)
        if not baseline and date_code not in state.get("format_dates", []):
            # First successful check of this date with every format: shows
            # already listed in the other formats are recorded silently, not
            # as new. Tracked per date, so a date that failed on the first
            # run is still absorbed when it later succeeds.
            seed_shows(state, [s for s in shows if s.event_code != settings.event_code], now)
        log.info("%s: status=%s, %d show(s) at target theatres%s", date_code,
                 date_status or "not listed", len(shows),
                 " (baseline run, no new-show/screen alerts)" if baseline else "")
        _log_screens(shows)

        events: list[Event] = []
        events += detect_date_open(state, date_code, date_status, movie)
        events += detect_new_screens(state, shows, date_code, movie)
        events += detect_new_shows(state, shows, date_code, movie, settings.group_new_shows_over)
        events += detect_returned_shows(state, shows, date_code, movie, now)
        events += detect_removed_venues(state, shows, date_code, movie, now, today)
        events += detect_availability(state, shows, movie, settings.fast_filling_level)
        events += run_seat_monitor(state, shows, seat_provider, movie, now)
        codes = {(s.venue_code, s.session_id): s.event_code for s in shows}
        for ev in events:
            if not ev.event_code and ev.session_id:
                ev.event_code = codes.get((ev.venue_code, ev.session_id), "")
        apply_date_snapshot(state, date_code, shows, date_status, now)
        format_dates = state.setdefault("format_dates", [])
        if date_code not in format_dates:
            format_dates.append(date_code)
        seen = state.setdefault("formats", {})
        for f in formats or [_primary_format(settings)]:
            if f.event_code not in seen and settings.wants_format(f):
                seen[f.event_code] = {"label": f.label, "first_seen": iso(now)}
        all_events += events
        result.ok_dates.append(date_code)

    if isinstance(seat_provider, UnavailableSeatProvider):
        log.info("Seat monitor: %s", seat_provider.reason)

    fresh = []
    for ev in all_events:
        if is_duplicate(state, ev.event_id, now, settings.dedup_window_minutes):
            result.suppressed += 1
        else:
            fresh.append(ev)
    result.events = fresh
    for ev in fresh:
        log.info("EVENT %s: %s", ev.kind, ev.title)

    if fresh:
        if movie:
            notifier.movie_label = movie
        result.sent = notifier.send(fresh)
        for ev in result.sent:
            record_notified(state, ev.event_id, now)

    if not result.ok_dates:
        if result.hard_errors:
            log.error("Every date failed (%s). State not modified.",
                      ", ".join(result.failed_dates))
            result.exit_code = 1
        else:
            # BookMyShow refused or was unreachable (e.g. HTTP 403 for this
            # runner's IP). Expected now and then: the next run retries, and
            # the health alert covers a lasting outage. Not a failed run.
            log.warning("Every date failed (%s): BookMyShow refused or unreachable. "
                        "State not modified; the next run retries.",
                        ", ".join(result.failed_dates))
        return result

    state["last_run"] = iso(now)
    prune(state, now, settings.missing_prune_days, settings.notified_retention_days)
    state_manager.save(state)
    log.info("Summary: dates ok=%s failed=%s | events=%d sent=%d suppressed=%d",
             result.ok_dates, result.failed_dates, len(fresh), len(result.sent),
             result.suppressed)
    return result


def _forget_filtered_screens(state: dict[str, Any]) -> None:
    """Drop saved shows the screen filter excludes.

    Otherwise turning BMS_SCREEN_FILTER on would make every non-premium show
    look removed (and a theatre with only regular screens "SHOWS REMOVED").
    """
    for key, entry in list(state.get("shows", {}).items()):
        if not is_premium(entry.get("venue"), entry.get("screen")):
            del state["shows"][key]
            state.get("seats", {}).pop(key, None)


def _primary_format(settings: Settings) -> FormatInfo:
    return FormatInfo("", "", settings.event_code)


def _fetch_all_formats(settings: Settings, fetcher: Fetcher, data: dict[str, Any],
                       formats: list[FormatInfo], date_code: str,
                       date_status: str | None) -> tuple[list[ShowInfo] | None, bool]:
    """Shows of every wanted language/format for one date, tagged by format.

    ``data`` is the already-fetched response for the URL's own code. Returns
    ``(None, hard)`` if any format fails, so a partial picture never looks like
    removed shows; ``hard`` is False when BookMyShow just returned no data
    (refused/unreachable) and True for exceptions or an unexpected shape.
    """
    primary = next((f for f in formats if f.event_code == settings.event_code),
                   _primary_format(settings))
    wanted = [f for f in formats if settings.wants_format(f)]
    if not formats:
        wanted = [primary]  # no format selector: just the URL's own code
    if formats:
        log.info("%s: %d of %d format(s) monitored: %s", date_code, len(wanted),
                 len(formats), ", ".join(f.label for f in wanted) or "none")

    shows: dict[str, ShowInfo] = {}
    for f in wanted:
        if f.event_code == settings.event_code:
            resp = data
        else:
            try:
                resp = fetcher(date_code, f.event_code)
            except Exception as exc:
                log.error("Fetch for %s %s raised %s", date_code, f.label,
                          type(exc).__name__)
                return None, True
            if not resp or not isinstance(resp, dict):
                log.warning("No data for %s %s (%s): previous state kept unchanged",
                            date_code, f.label, f.event_code)
                return None, False
        try:
            parsed = assign_date(bms.parse_shows(resp), date_code, date_status)
        except Exception as exc:
            log.error("Could not parse %s %s (%s): previous state kept",
                      date_code, f.label, type(exc).__name__)
            return None, True
        kept = filter_shows(parsed, settings)
        for s in kept:
            s.event_code, s.format_label = f.event_code, f.label
            shows.setdefault(s.key, s)
        if formats:
            log.info("   %s (%s): %d show(s) at target theatres", f.label or "-",
                     f.event_code, len(kept))
    return list(shows.values()), False


def _log_screens(shows: list[ShowInfo]) -> None:
    combos: dict[tuple[str, str], int] = {}
    for s in shows:
        k = (s.venue_name, s.screen_attr or "")
        combos[k] = combos.get(k, 0) + 1
    for (venue, screen), n in sorted(combos.items()):
        log.info("   %s | screen=%r | %d show(s)", venue, screen, n)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        stream=sys.stdout)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # emoji-safe on Windows consoles
        except (AttributeError, ValueError):
            pass
    load_dotenv()
    import os
    try:
        movies = Settings.from_env().movies()
        count = _int(os.environ.get("LOOP_COUNT"), 1, "LOOP_COUNT")
        interval = _int(os.environ.get("LOOP_INTERVAL"), 60, "LOOP_INTERVAL")
        if not 1 <= count <= 10 or not 10 <= interval <= 600:
            raise ConfigError("LOOP_COUNT must be 1-10 and LOOP_INTERVAL 10-600 seconds")
    except ConfigError as exc:
        log.error("Configuration error: %s", exc)
        return 2
    return run_loop(movies, count, interval)


def run_loop(movies: list[Settings], count: int, interval: int, *,
             sleep: Callable[[float], None] = time.sleep,
             clock: Callable[[], float] = time.monotonic,
             health_path: Path | None = None, **run_kwargs: Any) -> int:
    """Run ``count`` checks, starting ``interval`` seconds apart.

    Exit code 1 only when every check in the run failed for every movie (the
    monitor saw nothing at all) *and* something other than BookMyShow refusing
    requests went wrong (an exception, an unexpected response, corrupt state).
    Refusals (e.g. HTTP 403 for this runner's IP) and partial failures are
    logged, flagged with a GitHub warning annotation, and covered by the health
    alerts, so they don't mark the GitHub run as failed.

    If two checks in a row fail for every movie (BookMyShow refusing requests),
    the rest of this run is skipped instead of hammering the site; the next
    scheduled run tries again.
    """
    if health_path is None and movies:
        health_path = movies[0].state_file.parent / "bms_state_health.json"
    health = load_health(health_path) if health_path else {}
    start = clock()
    any_check_ok = False
    worst = 0
    refused_in_a_row = 0
    for i in range(count):
        if i:
            sleep(max(0.0, start + i * interval - clock()))
        if count > 1:
            log.info("── Check %d of %d ──", i + 1, count)
        check = run_movies(movies, health=health, **dict(run_kwargs))
        any_check_ok = any_check_ok or not check.all_failed
        worst = max(worst, check.code)
        if health_path:
            try:
                save_health(health_path, health)
            except OSError as exc:
                log.warning("Could not save health file: %s", type(exc).__name__)
        refused_in_a_row = refused_in_a_row + 1 if check.all_failed else 0
        if refused_in_a_row >= 2 and i + 1 < count:
            log.warning("Every movie failed %d checks in a row; skipping the remaining "
                        "checks in this run. The next scheduled run will try again.",
                        refused_in_a_row)
            break
    if any_check_ok:
        return 0
    if worst:
        return 1
    # GitHub Actions shows this as a yellow annotation on the run.
    print("::warning::BookMyShow refused every request this run (likely blocking this "
          "runner's IP). State kept; the next run retries.", flush=True)
    return 0


@dataclass
class CheckResult:
    code: int = 0
    all_failed: bool = False  # no movie got any date this check


def run_movies(movies: list[Settings], health: dict[str, Any] | None = None,
               **run_kwargs: Any) -> CheckResult:
    """Run one check per movie. A failing movie never stops the others.

    ``run_kwargs`` may hold ``make_fetcher`` / ``make_notifier`` factories
    (tests) plus extra keyword args for ``run`` (e.g. ``now``).
    """
    fetcher_factory = run_kwargs.pop("make_fetcher", make_fetcher)
    notifier_factory = run_kwargs.pop("make_notifier", make_notifier)
    now = run_kwargs.get("now") or utc_now()
    run_kwargs["now"] = now
    out = CheckResult(all_failed=bool(movies))
    for settings in movies:
        log.info("BMS-Seat-Monitor | movie=%s event=%s city=%s dates=%s theatres=%s "
                 "times=%s state=%s%s",
                 settings.movie_slug or "?", settings.event_code, settings.region_slug,
                 settings.dates, [t.label for t in settings.theatres],
                 settings.time_periods, settings.state_file.name,
                 " | DRY RUN" if settings.dry_run else "")
        notifier = notifier_factory(settings)
        ok = False
        try:
            result = run(settings, fetcher=fetcher_factory(settings), notifier=notifier,
                         state_manager=StateManager(settings.state_file), **run_kwargs)
            code, ok = result.exit_code, bool(result.ok_dates)
        except Exception:  # one movie must never stop the others
            log.exception("Monitoring %s failed", settings.event_code)
            code = 1
        out.code = max(out.code, code)
        out.all_failed = out.all_failed and not ok
        if health is not None:
            _health_alerts(health, settings, notifier, ok, now)
    return out


def _health_alerts(health: dict[str, Any], settings: Settings, notifier: NtfyNotifier,
                   ok: bool, now: datetime) -> None:
    movie = notifier.movie_label or settings.movie_slug or settings.event_code
    events = check_health(health, settings.event_code, movie, ok, now)
    if not events:
        return
    for ev in events:
        log.info("HEALTH %s: %s", ev.kind, ev.title)
    try:
        # Health titles already name the movie; don't append it twice.
        sent = replace(notifier, label_titles=False).send(events)
    except Exception:
        log.exception("Sending health alert failed")
        return
    for ev in events:
        if ev not in sent and ev.kind in ("blocked", "recovered"):
            log.error("Health alert not delivered (%s): %s. Retrying next run.",
                      ev.kind, ev.title)
    mark_sent(health, settings.event_code, sent, now)


if __name__ == "__main__":
    sys.exit(main())
