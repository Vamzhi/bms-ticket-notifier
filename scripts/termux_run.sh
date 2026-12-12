#!/data/data/com.termux/files/usr/bin/bash
# One check from the phone: pull state, run main.py, push state + heartbeat.
# Run by cron every 3 minutes (see scripts/termux_setup.sh). Output: ~/bms.log
set -u
export PATH="/data/data/com.termux/files/usr/bin:$PATH"

REPO="$(cd "$(dirname "$0")/.." && pwd)"
LOG="$HOME/bms.log"

# Never overlap: if the previous check is still running, skip this one.
exec 9>"$HOME/.bms.lock"
flock -n 9 || { echo "$(date '+%F %T') previous run still going; skipped" >>"$LOG"; exit 0; }

# On a rebase conflict in a state file keep the phone's (local, newer) copy:
# during a rebase "theirs" is the commit being replayed, i.e. ours.
pull() { git pull --rebase -X theirs -q origin main; }

{
  echo "=== $(date '+%F %T') ==="
  cd "$REPO" || exit 1

  pull || { git rebase --abort 2>/dev/null; echo "git pull failed (offline?); using local state"; }

  LOOP_COUNT=1 python main.py
  code=$?

  # Heartbeat for the GitHub watchdog: written every run, even when
  # BookMyShow refused us (that case has its own MONITOR NOT CHECKING alert).
  printf '{\n  "last_seen": "%s",\n  "runner": "termux"\n}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > data/runner_heartbeat.json

  git add data/bms_state*.json data/runner_heartbeat.json
  if ! git diff --cached --quiet; then
    git commit -q -m "chore: update bms_state.json [skip ci]"
    for attempt in 1 2 3; do
      if pull && git push -q origin HEAD:main; then
        echo "State pushed."
        break
      fi
      echo "Push attempt $attempt failed; retrying..."
      git rebase --abort 2>/dev/null || true
      sleep $((attempt * 5))
    done
  fi
  echo "main.py exit $code"
} >>"$LOG" 2>&1

# Keep the log small.
tail -n 2000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
