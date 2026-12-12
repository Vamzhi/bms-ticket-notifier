"""GitHub Actions step: is the phone runner still checking?

Reads data/runner_heartbeat.json, sends PHONE MONITOR STOPPED / BACK alerts
via ntfy, saves data/watchdog_state.json, and writes ``phone_ok=true|false``
to $GITHUB_OUTPUT so the workflow runs the GitHub fallback check only while
the phone is down (or not set up yet).

Needs only NTFY_TOPIC (and optional NTFY_TOKEN / NTFY_SERVER / DRY_RUN).
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime
from pathlib import Path

from config import load_dotenv
from monitors.health import load_health as load_json, save_health as save_json
from monitors.watchdog import check_runner, mark_sent, read_heartbeat, runner_ok
from notifications.ntfy import NtfyNotifier
from storage.state_manager import iso, utc_now

log = logging.getLogger("bms_watchdog")

DATA = Path(__file__).resolve().parent / "data"
HEARTBEAT = DATA / "runner_heartbeat.json"
WATCH_STATE = DATA / "watchdog_state.json"


def run(notifier: NtfyNotifier, now: datetime, heartbeat: Path = HEARTBEAT,
        state_path: Path = WATCH_STATE) -> bool:
    """Check the heartbeat, alert if needed. Returns True if the phone is OK."""
    last_seen = read_heartbeat(heartbeat)
    ok = runner_ok(last_seen, now)
    if last_seen is None:
        log.info("No phone heartbeat (%s); phone not set up. GitHub checks instead.",
                 heartbeat.name)
    else:
        log.info("Phone last checked %s (%s)", iso(last_seen), "OK" if ok else "STALE")
    watch = load_json(state_path)
    events = check_runner(watch, last_seen, now)
    if events:
        sent = notifier.send(events)
        mark_sent(watch, sent, now)
        save_json(state_path, watch)
    return ok


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        stream=sys.stdout)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    load_dotenv()
    e = os.environ
    notifier = NtfyNotifier(
        server=e.get("NTFY_SERVER", "").strip() or "https://ntfy.sh",
        topic=e.get("NTFY_TOPIC", "").strip(), token=e.get("NTFY_TOKEN", "").strip(),
        dry_run=e.get("DRY_RUN", "").strip().lower() in ("1", "true", "yes", "on"))
    ok = run(notifier, utc_now())
    out = e.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"phone_ok={'true' if ok else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
