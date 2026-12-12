#!/data/data/com.termux/files/usr/bin/bash
# One-time setup of the BMS monitor on an Android phone (Termux).
# Run from inside the cloned repo:  bash scripts/termux_setup.sh
# Safe to run again.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
RUN="$REPO/scripts/termux_run.sh"

echo "==> Installing packages"
pkg update -y
pkg install -y python git cronie termux-services util-linux nano

echo "==> Installing Python dependency"
pip install --quiet "requests>=2.31,<3"

echo "==> Git identity for state commits"
cd "$REPO"
git config user.name  >/dev/null || git config user.name "bms-phone"
git config user.email >/dev/null || git config user.email "bms-phone@users.noreply.github.com"
git config credential.helper store

if [ ! -f "$REPO/.env" ]; then
  cp "$REPO/.env.example" "$REPO/.env"
  echo "==> Created .env from .env.example. Fill it in next:  nano $REPO/.env"
fi
chmod 600 "$REPO/.env"
chmod +x "$RUN"

echo "==> Cron: check every 3 minutes"
( crontab -l 2>/dev/null | grep -v "termux_run.sh" || true
  echo "*/3 * * * * bash $RUN" ) | crontab -

echo "==> Start cron at boot (needs the Termux:Boot app, opened once)"
mkdir -p "$HOME/.termux/boot"
cat > "$HOME/.termux/boot/start-bms" <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
. /data/data/com.termux/files/usr/etc/profile
sv-enable crond
EOF
chmod +x "$HOME/.termux/boot/start-bms"

termux-wake-lock || true
if sv-enable crond 2>/dev/null; then
  echo "==> crond running"
else
  echo "!!  crond not started yet: fully close Termux (Exit in its notification),"
  echo "    reopen it, then run:  sv-enable crond"
fi

cat <<EOF

Done. Next:
  1. nano $REPO/.env          (copy the values from your GitHub Secrets/Variables)
  2. bash $RUN && tail -n 40 ~/bms.log   (one test check)
  3. Android settings: Battery -> Termux and Termux:Boot -> Unrestricted / Don't optimise.
EOF
