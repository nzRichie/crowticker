#!/usr/bin/env bash
# Opens the display full-screen in Chromium once the local server is answering,
# and relaunches it if Chromium ever exits or crashes.
set -u

# Only one kiosk at a time, even if more than one autostart mechanism fires.
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/cybernews-kiosk.lock"
flock -n 9 || exit 0

URL="${CYBERNEWS_URL:-http://127.0.0.1:8080/}"
PROFILE="$HOME/.cache/cybernews-kiosk"
BROWSER="$(command -v chromium || command -v chromium-browser || true)"
if [ -z "$BROWSER" ]; then
  echo "kiosk.sh: chromium not found" >&2
  exit 1
fi

for _ in $(seq 1 90); do
  curl -fs -o /dev/null "$URL" && break
  sleep 1
done

while true; do
  # After a power cut Chromium thinks it crashed and shows a "Restore pages?" bubble; clear that.
  prefs="$PROFILE/Default/Preferences"
  if [ -f "$prefs" ]; then
    sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"[^"]*"/"exit_type":"Normal"/' "$prefs"
  fi

  "$BROWSER" \
    --kiosk \
    --user-data-dir="$PROFILE" \
    --noerrdialogs \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --no-first-run \
    --no-default-browser-check \
    --password-store=basic \
    --check-for-update-interval=31536000 \
    --disable-features=Translate,TranslateUI,MediaRouter \
    --autoplay-policy=no-user-gesture-required \
    --ozone-platform-hint=auto \
    "$URL"
  sleep 5
done
