#!/bin/bash
# Install systemd service and timer for Customs Export Tracker

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_FILE="$SCRIPT_DIR/customs-tracker.service"
TIMER_FILE="$SCRIPT_DIR/customs-tracker.timer"
ENV_TEMPLATE="$SCRIPT_DIR/customs-tracker.env.example"
ENV_TARGET="/etc/customs-tracker.env"

echo "Installing Customs Export Tracker systemd units..."

# Copy service and timer files
sudo cp "$SERVICE_FILE" /etc/systemd/system/
sudo cp "$TIMER_FILE" /etc/systemd/system/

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
echo "  sudo editor /etc/customs-tracker.env         # Set API key/mode/countries"
echo ""
echo "Timer schedule:"
echo "  - Every 6 hours from day 2 through day 15 (provisional polling window)"
echo "  - Day 16 at 9:00 AM (confirmed checkpoint)"
