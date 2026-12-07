# CROW Ticker

A cybersecurity news display for a lab TV. A Raspberry Pi 5 pulls headlines from security news feeds every hour and rotates them full-screen. Each brief has a summary, auto-generated tags, a priority rating and a QR code linking to the full article. A side panel shows the latest CISA Known Exploited Vulnerabilities, and a ticker scrolls along the bottom.

No API keys, no pip packages: Python 3 standard library + Chromium.

## Try it on your PC

```bash
python3 cybernews.py
```

Open <http://127.0.0.1:8080/> and press F11 for full screen. The first fetch takes a few seconds.

Preview flags (add to the URL):

| Flag | Effect |
|---|---|
| `?noboot` | Skip the boot sequence |
| `?seconds=8` | Rotate every 8 s instead of the configured time |
| `?slide=5` | Start on brief #5 |
| `?still` | No text animations (for screenshots) |

e.g. `http://127.0.0.1:8080/?noboot&seconds=8`

`python3 cybernews.py --fetch-once` fetches once and writes `data/news.json` without starting the server, which is handy for checking feeds.

## Install on the Pi

1. Flash **Raspberry Pi OS (64-bit)**, the desktop version, with Raspberry Pi Imager. Set the username, password and Wi-Fi in the Imager settings.
2. Copy this folder to the Pi (USB stick, `scp`, or `git clone`), e.g. to `/home/<user>/cybernews`.
3. On the Pi, from that folder:

   ```bash
   bash deploy/setup-pi.sh
   sudo reboot
   ```

After reboot the Pi logs in automatically and opens the display full-screen. The setup script:

- installs Chromium
- installs a `cybernews` systemd service (fetcher + local web server, restarts on failure)
- adds the kiosk browser to the desktop autostart
- turns off screen blanking
- adds a weekly reboot on Sunday at 04:30 (`/etc/cron.d/cybernews-reboot`; delete it if you don't want that)

**Resolution:** set the Pi to output 1920×1080 even on a 4K TV (Screen Configuration in the Pi menu). The layout scales to any size, but 1080p keeps animations smooth.

**Leaving kiosk mode** with a keyboard: `Alt+F4` closes Chromium, but `kiosk.sh` reopens it after 5 s. To stop it for maintenance, open a terminal (`Ctrl+Alt+T`) and run `pkill -f kiosk.sh; pkill chromium`.

## Configuration: `config.json`

| Key | Default | Meaning |
|---|---|---|
| `display.title` / `subtitle` | `CROW TICKER` / `SECURITY OPERATIONS LAB` | Header branding; the first word is drawn in the logo's gold |
| `display.slide_seconds` | `30` | Time each brief stays on screen |
| `display.matrix_rain` | `true` | Background code rain |
| `fetch.interval_minutes` | `60` | How often feeds are re-fetched |
| `fetch.max_age_hours` | `72` | Ignore articles older than this |
| `fetch.max_articles` | `60` | Size of the rotation |
| `fetch.max_per_source` | `10` | Cap per outlet so no one source dominates |
| `kev.count` | `8` | KEV entries in the side panel |
| `sources[]` | 10 feeds | Add or remove RSS/Atom feeds. Optional per-source keys: `enabled`, `max_items`, `exclude_titles` (regex list), `title_prefix`, `title_prefix_skip` (regex) |

Restart after editing: `sudo systemctl restart cybernews` (on the PC, just restart the script). The browser picks up new data within 5 minutes, at the next slide change.

## How it works

```
cybernews.py ── every hour ──> fetch 10 feeds + CISA KEV in parallel
                               clean HTML -> plain text, tag, score priority
                               merge duplicate stories across outlets
                               interleave by source -> data/news.json (atomic write)
             ── serves ──────> web/ and /api/news on 127.0.0.1:8080 only

Chromium (kiosk) ── web/index.html + app.js ── polls /api/news every 5 min
```

- **Duplicates:** when several outlets cover the same story, it's shown once with a "CORROBORATED ×N SOURCES" badge. Two articles count as the same story when their titles share a distinctive word (a product, vendor or place, not generic words like "critical" or "patch") and their text overlaps.
- **Priority** (GUARDED / ELEVATED / HIGH / CRITICAL) is a keyword heuristic (zero-day, actively exploited, ransomware, RCE…), not an official rating. It sets the card's accent colour.
- **Resilience:** one failed feed never breaks the display. If every feed fails, the last good data stays on screen. If the server is unreachable, the header shows `FEED OFFLINE` and the current briefs keep rotating. The page reloads itself every 12 h.
- **Burn-in:** the layout drifts a few pixels every 3 minutes, and every slide change moves the content.

## Security notes

This lives in a cyber lab, so assume students will poke at it.

- The web server binds to `127.0.0.1` only. Nothing on the Pi is reachable from the network unless you enable SSH.
- Feed content is reduced to plain text in Python and inserted with `textContent` in the browser, so a malicious feed can't inject HTML/JS. The server also sends a strict Content-Security-Policy (scripts only from the Pi itself).
- The service runs as your user with `ProtectSystem=strict` and can only write to `data/`.
- Change the Pi's default password, and leave SSH off unless you need it (and use keys if you do).

## Files

```
cybernews.py          fetcher + web server
config.json           sources and display settings
web/                  the display (HTML/CSS/JS, CROW logo, vendored fonts + QR library)
deploy/setup-pi.sh    one-time Pi setup
deploy/kiosk.sh       launches Chromium full-screen, relaunches if it exits
data/news.json        latest fetched data (generated)
```

Third-party: [qrcode-generator](https://github.com/kazuhikoarase/qrcode-generator) (MIT), Chakra Petch and JetBrains Mono fonts (SIL OFL).
