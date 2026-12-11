"""Persistent monitoring state stored in data/bms_state.json.

Rules:
* A date whose fetch failed is never touched (its history is preserved).
* A show that disappears from a successful fetch is only marked
  ``missing_since``; it is pruned after ``missing_prune_days``.
* Venue screen history is never erased.
* Unknown status is stored as-is and never treated as AVAILABLE.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from models import ShowInfo

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

State = dict[str, Any]


class StateCorruptError(RuntimeError):
    """The state file exists but cannot be parsed. Never overwritten silently."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def empty_state() -> State:
    return {
        "version": SCHEMA_VERSION,
        "venues": {},
        "shows": {},
        "dates": {},
        "seats": {},
        "notified": {},
        "last_success": {},
        "last_run": None,
    }


def normalize_screen(screen_attr: str | None) -> str:
    return " ".join((screen_attr or "").split()).casefold()


class StateManager:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> State:
        if not self.path.exists():
            return empty_state()
        try:
            text = self.path.read_text(encoding="utf-8")
            data = json.loads(text) if text.strip() else {}
        except (OSError, json.JSONDecodeError) as exc:
            raise StateCorruptError(f"Cannot read state file {self.path}: {exc}") from exc
        if not isinstance(data, dict):
            raise StateCorruptError(f"State file {self.path} is not a JSON object")
        state = empty_state()
        for k, v in data.items():
            if k in state and isinstance(state[k], dict) and not isinstance(v, dict):
                continue  # ignore malformed sections, keep defaults
            state[k] = v
        state["version"] = SCHEMA_VERSION
        return state

    def save(self, state: State) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".bms_state.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                json.dump(state, f, indent=2, sort_keys=True, ensure_ascii=False)
                f.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


# ──────────────────────────────────────────────────────────────────────
# Snapshot application
# ──────────────────────────────────────────────────────────────────────
def is_baseline(state: State, date_code: str) -> bool:
    """True if this date has never been fetched successfully before."""
    return date_code not in state.get("last_success", {})


def apply_date_snapshot(state: State, date_code: str, shows: list[ShowInfo],
                        date_status: str | None, now: datetime) -> None:
    """Merge one successfully fetched date into the state."""
    ts = iso(now)
    if date_status:
        state["dates"][date_code] = date_status

    current_keys = set()
    for s in shows:
        current_keys.add(s.key)
        _record_show(state, s, ts)

    for key, entry in state["shows"].items():
        if entry.get("date") == date_code and key not in current_keys:
            if not entry.get("missing_since"):
                entry["missing_since"] = ts

    state["last_success"][date_code] = ts


def seed_shows(state: State, shows: list[ShowInfo], now: datetime) -> None:
    """Record shows as already known, without marking any other show missing.

    Used when a run starts covering a format for the first time, so its
    already-listed shows don't all alert as new.
    """
    ts = iso(now)
    for s in shows:
        if s.key not in state["shows"]:  # never touch what's already tracked
            _record_show(state, s, ts)


def _record_show(state: State, s: ShowInfo, ts: str) -> None:
    venue = state["venues"].setdefault(
        s.venue_code, {"name": s.venue_name, "first_seen": ts, "screens": {}})
    venue["name"] = s.venue_name or venue.get("name", "")
    norm = normalize_screen(s.screen_attr)
    if norm and norm not in venue["screens"]:
        venue["screens"][norm] = {"label": s.screen_attr.strip(), "first_seen": ts}

    entry = state["shows"].get(s.key)
    if entry is None:
        entry = {"first_seen": ts, "categories": {}}
        state["shows"][s.key] = entry
    entry.update({
        "venue_code": s.venue_code,
        "venue": s.venue_name,
        "session_id": s.session_id,
        "date": s.date_code,
        "time": s.time,
        "time_code": s.time_code,
        "screen": s.screen_attr,
        "last_seen": ts,
        "missing_since": None,
    })
    if s.format_label:
        entry["format"] = s.format_label
    if s.event_code:
        entry["event_code"] = s.event_code
    cats = entry.setdefault("categories", {})
    for c in s.categories:
        prev = cats.get(c.name, {})
        changed = prev.get("status") != c.status
        cats[c.name] = {
            "price": c.price,
            "status": c.status,
            "since": ts if changed or "since" not in prev else prev["since"],
        }


def prune(state: State, now: datetime, missing_prune_days: int,
          notified_retention_days: int) -> None:
    show_cutoff = now - timedelta(days=missing_prune_days)
    for key in list(state["shows"]):
        missing = parse_iso(state["shows"][key].get("missing_since"))
        if missing and missing < show_cutoff:
            del state["shows"][key]
            state["seats"].pop(key, None)
    notif_cutoff = now - timedelta(days=notified_retention_days)
    for eid in list(state["notified"]):
        ts = parse_iso(state["notified"][eid])
        if ts is None or ts < notif_cutoff:
            del state["notified"][eid]


# ──────────────────────────────────────────────────────────────────────
# Duplicate-notification guard
# ──────────────────────────────────────────────────────────────────────
def is_duplicate(state: State, event_id: str, now: datetime, window_minutes: int) -> bool:
    ts = parse_iso(state.get("notified", {}).get(event_id))
    return ts is not None and now - ts < timedelta(minutes=window_minutes)


def record_notified(state: State, event_id: str, now: datetime) -> None:
    state.setdefault("notified", {})[event_id] = iso(now)
