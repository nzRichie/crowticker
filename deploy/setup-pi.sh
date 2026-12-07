#!/usr/bin/env bash
# One-time setup on a Raspberry Pi 5 running Raspberry Pi OS (64-bit, with desktop).
# Run as the normal desktop user (not root) from the project folder:
#
#     bash deploy/setup-pi.sh
#
# Safe to run again after copying an updated version of the project.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user (it uses sudo where needed), not as root." >&2
  exit 1
fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(id -un)"
step() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }

step "Installing packages"
sudo apt-get update
if apt-cache show chromium >/dev/null 2>&1; then CHROMIUM_PKG=chromium; else CHROMIUM_PKG=chromium-browser; fi
sudo apt-get install -y python3 curl "$CHROMIUM_PKG"

step "Checking the fetcher can reach the news feeds"
python3 "$APP_DIR/cybernews.py" --fetch-once || echo "!! Fetch failed - check the network. Continuing; the service retries hourly."

step "Installing the cybernews background service"
sudo tee /etc/systemd/system/cybernews.service >/dev/null <<EOF
[Unit]
Description=CROW Ticker news display (feed fetcher + local web server)
Wants=network-online.target
After=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$APP_DIR
ExecStart=/usr/bin/python3 $APP_DIR/cybernews.py
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$APP_DIR/data
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now cybernews.service
sudo systemctl restart cybernews.service

step "Launching the kiosk browser at login"
chmod +x "$APP_DIR/deploy/kiosk.sh"
mkdir -p "$HOME/.config/autostart"
cat >"$HOME/.config/autostart/cybernews-kiosk.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=CROW Ticker Kiosk
Exec=$APP_DIR/deploy/kiosk.sh
X-GNOME-Autostart-enabled=true
EOF
# A personal labwc autostart file replaces the system one (which runs the XDG entry above),
# so if one exists, add the kiosk to it too. kiosk.sh ignores a second launch.
LABWC_AUTOSTART="$HOME/.config/labwc/autostart"
if [ -f "$LABWC_AUTOSTART" ] && ! grep -q "cybernews" "$LABWC_AUTOSTART"; then
  echo "$APP_DIR/deploy/kiosk.sh &" >>"$LABWC_AUTOSTART"
fi

step "Desktop auto-login, no screen blanking"
if command -v raspi-config >/dev/null; then
  sudo raspi-config nonint do_boot_behaviour B4   # boot to desktop, logged in automatically
  sudo raspi-config nonint do_blanking 1          # 1 = disable screen blanking
else
  echo "raspi-config not found; set desktop auto-login and disable screen blanking manually."
fi

step "Weekly reboot (Sunday 04:30) to keep a long-running kiosk fresh"
echo "30 4 * * 0 root /sbin/shutdown -r now" | sudo tee /etc/cron.d/cybernews-reboot >/dev/null

step "Done"
cat <<EOF
Service status:  systemctl status cybernews
Service logs:    journalctl -u cybernews -f
Preview locally: http://127.0.0.1:8080/

Reboot to start the kiosk:  sudo reboot
EOF
