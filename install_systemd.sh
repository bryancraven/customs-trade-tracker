#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_FILE="$SCRIPT_DIR/customs-tracker.service"
TIMER_FILE="$SCRIPT_DIR/customs-tracker.timer"
ENV_TEMPLATE="$SCRIPT_DIR/.env.example"
INSTALL_DIR="${INSTALL_DIR:-$SCRIPT_DIR}"
RUN_AS_USER="${RUN_AS_USER:-${SUDO_USER:-$USER}}"
RUN_AS_GROUP="${RUN_AS_GROUP:-$RUN_AS_USER}"
PYTHON_BIN="${PYTHON_BIN:-$INSTALL_DIR/venv/bin/python}"
ENV_TARGET="${ENV_FILE:-/etc/customs-tracker.env}"
SYSTEMD_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"

render_service() {
  sed \
    -e "s|__INSTALL_DIR__|$INSTALL_DIR|g" \
    -e "s|__RUN_AS_USER__|$RUN_AS_USER|g" \
    -e "s|__RUN_AS_GROUP__|$RUN_AS_GROUP|g" \
    -e "s|__PYTHON_BIN__|$PYTHON_BIN|g" \
    -e "s|__ENV_FILE__|$ENV_TARGET|g" \
    "$SERVICE_FILE" | sudo tee "$SYSTEMD_DIR/customs-tracker.service" >/dev/null
}

echo "Installing Customs Export Tracker systemd units..."

# Render and copy service/timer files
render_service
sudo cp "$TIMER_FILE" "$SYSTEMD_DIR/customs-tracker.timer"

# Install environment file template once (keeps existing key/config on re-install)
if [ ! -f "$ENV_TARGET" ]; then
  sudo cp "$ENV_TEMPLATE" "$ENV_TARGET"
  sudo chmod 600 "$ENV_TARGET"
  sudo chown root:root "$ENV_TARGET"
  echo "Created $ENV_TARGET from template. Edit it with your real API key."
else
  echo "Keeping existing $ENV_TARGET"
fi

# Reload systemd
sudo systemctl daemon-reload

# Enable timer (not the service directly - timer triggers service)
sudo systemctl enable customs-tracker.timer

# Restart timer to ensure latest unit changes are active
sudo systemctl restart customs-tracker.timer

echo ""
echo "Installation complete!"
echo ""
echo "Commands:"
echo "  sudo systemctl status customs-tracker.timer   # Check timer status"
echo "  sudo systemctl list-timers                    # List all timers"
echo "  sudo systemctl start customs-tracker.service  # Run manually now"
echo "  journalctl -u customs-tracker -f             # View logs"
echo "  sudo editor $ENV_TARGET         # Set API key/mode/countries"
echo ""
echo "Timer schedule:"
echo "  - Every 6 hours from day 2 through day 15 (provisional polling window)"
echo "  - Day 16 at 9:00 AM (confirmed checkpoint)"
