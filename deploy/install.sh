#!/usr/bin/env bash
# Sets up the Matsedel poster on a Linux server with systemd (Ubuntu, Debian, ...).
#
#   bash deploy/install.sh           install, or update after a "git pull"
#   bash deploy/install.sh --print   only show the systemd files it would install
#
# Run it as your normal user (not root); it asks for sudo when it needs it.
# It creates .venv, installs the Python packages, and installs a systemd timer
# that runs post_menu.py on weekdays at 07:00, 09:00, 11:00 and 13:00 Swedish time.
set -euo pipefail

cd "$(dirname "$0")/.."
DIR="$(pwd)"
RUN_AS="$(id -un)"
SERVICE=matsedel

service_unit() {
cat <<EOF
[Unit]
Description=Post the weekly SchoolSoft lunch menu to Discord
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User=$RUN_AS
WorkingDirectory=$DIR
ExecStart="$DIR/.venv/bin/python" "$DIR/post_menu.py"
EOF
}

timer_unit() {
cat <<EOF
[Unit]
Description=Run the Matsedel poster on weekday mornings

[Timer]
# Swedish time, whatever timezone the server itself uses.
OnCalendar=Mon..Fri *-*-* 07,09,11,13:00:00 Europe/Stockholm
# If the server was off at a scheduled time, run once as soon as it's back.
Persistent=true

[Install]
WantedBy=timers.target
EOF
}

if [ "${1:-}" = "--print" ]; then
    echo "# /etc/systemd/system/$SERVICE.service"; service_unit
    echo; echo "# /etc/systemd/system/$SERVICE.timer"; timer_unit
    exit 0
fi

if [ "$(id -u)" -eq 0 ]; then
    echo "Run this as your normal user, not root (it uses sudo where needed)." >&2
    exit 1
fi

# 1. Python
if ! command -v python3 >/dev/null; then
    echo "python3 is missing. Install it with:  sudo apt install python3 python3-venv" >&2
    exit 1
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
    echo "Python 3.9 or newer is needed (found $(python3 --version))." >&2
    exit 1
fi
if [ ! -x .venv/bin/python ]; then
    echo "==> Creating .venv"
    if ! python3 -m venv .venv; then
        rm -rf .venv
        echo "Could not create the virtual environment. Install venv with:  sudo apt install python3-venv" >&2
        exit 1
    fi
fi
echo "==> Installing Python packages"
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements.txt

# 2. Settings
if [ ! -f .env ]; then
    cp .env.example .env
    chmod 600 .env
    echo
    echo "Created .env. Fill in your login and webhook URL(s):"
    echo "    nano $DIR/.env"
    echo "then run this script again."
    exit 0
fi
chmod 600 .env  # only you can read your password

# 3. systemd timer
echo "==> Installing the systemd timer (needs sudo)"
service_unit | sudo tee "/etc/systemd/system/$SERVICE.service" >/dev/null
timer_unit | sudo tee "/etc/systemd/system/$SERVICE.timer" >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now "$SERVICE.timer"

echo
echo "Done. Next scheduled run:"
systemctl list-timers "$SERVICE.timer" --no-pager | head -2
echo
echo "Test it:      .venv/bin/python post_menu.py --test"
echo "Run it now:   sudo systemctl start $SERVICE.service"
echo "Logs:         tail $DIR/post_menu.log    or    journalctl -u $SERVICE"
