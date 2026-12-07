# CROW Ticker: Windows kiosk deployment

CROW Ticker shows security news headlines full-screen on a lab TV. It has two parts, and both have to start without anyone logging in by hand:

1. **`cybernews.py`**, a Python process that fetches 10 RSS/Atom feeds and the CISA Known Exploited Vulnerabilities list every 60 minutes, writes the result to `data\news.json`, and serves the display page on `http://127.0.0.1:8080/`. It binds to localhost only.
2. **A full-screen browser** pointed at `http://127.0.0.1:8080/`. Edge works. Any Chromium-based browser does.

It was built and tested on a Raspberry Pi running Linux. The Python code uses only the standard library and has nothing Linux-specific in it, but it has not been run on Windows yet. Please check the items under "Testing it" before you lock the machine down.

## Package contents

```
crow-ticker\
  cybernews.py      fetcher + local web server
  config.json       feeds and display settings
  deployment.md     this file
  web\              the page: HTML, CSS, JS, logo, fonts, QR-code library (all local, no CDN)
  data\             created/updated by cybernews.py; news.json is written here
```

Put the folder anywhere, for example `C:\CrowTicker`. The script finds `config.json`, `web\` and `data\` relative to its own location, so the working directory does not matter.

## Requirements

| Item | Detail |
|---|---|
| Python | 3.8 or newer. Use the python.org installer with "Install for all users". The Microsoft Store build sets up an app alias per user, which a task running as another account or as SYSTEM can't see. No pip packages. |
| Browser | Edge (already installed) or Chrome. |
| Disk | Under 1 MB for the app. `news.json` is about 50 KB. |
| Permissions | The account running `cybernews.py` needs read access to the folder and write access to `data\`. Nothing needs admin rights at runtime. |
| Inbound network | None. The server listens on `127.0.0.1:8080` only, so Windows Firewall shouldn't prompt. |
| Display | Output 1920×1080, even on a 4K TV. The layout scales to any size, but the animations run smoother at 1080p. |

### Outbound network

The Python process makes HTTPS requests to:

```
feeds.feedburner.com      (The Hacker News)
www.bleepingcomputer.com
krebsonsecurity.com
www.securityweek.com
www.darkreading.com
therecord.media
isc.sans.edu
www.cisa.gov              (advisories feed + KEV JSON)
www.schneier.com
www.theregister.com
api.theregister.com       (www.theregister.com's feed redirects here)
```

That list was checked in December 2026. Outlets do move their feeds; when a feed starts failing, `/api/news` shows the error (see "Testing it").

The browser separately loads article thumbnail images straight from whatever host each feed links to (usually the outlet's CDN). If those are blocked, the briefs still display with a placeholder instead of the photo.

Proxy notes:

- Python's `urllib` picks up the proxy from the Windows Internet Settings of the account it runs as. A task running as SYSTEM or a service account has no such setting, so in that case set `HTTPS_PROXY` (and `HTTP_PROXY`) as environment variables for that account.
- Proxies that require NTLM/Kerberos authentication are not supported. Allow this machine through without authentication, or allowlist the hosts above.
- TLS inspection is fine as long as the inspecting CA is in the Windows certificate store. On Windows, Python uses that store.

## Starting the server at boot

Any method that keeps `python.exe C:\CrowTicker\cybernews.py` running works: a Task Scheduler task, NSSM, WinSW, or whatever you usually use.

With Task Scheduler:

- Trigger: **At startup**.
- Action: program `C:\Program Files\Python3xx\python.exe`, arguments `C:\CrowTicker\cybernews.py`.
- Run as a low-privilege local account (or SYSTEM). Select "Run whether user is logged on or not" so no console window appears.
- Settings: **uncheck "Stop the task if it runs longer than 3 days"**. This is on by default and will kill the server after 72 hours. Set "If the task fails, restart every 1 minute".

The process logs to the console only. To keep a log, run it through `cmd`:

```
cmd /c ""C:\Program Files\Python3xx\python.exe" C:\CrowTicker\cybernews.py >> C:\CrowTicker\data\server.log 2>&1"
```

That's about 12 lines per hourly fetch, roughly 7 MB a year. The file is never rotated.

If port 8080 is already taken, change `server.port` in `config.json` (or pass `--port 8090`) and change the browser URL to match.

## Starting the browser

Either set up Assigned Access (Settings > Accounts > Other users > Set up a kiosk) with Microsoft Edge as a digital sign, URL `http://127.0.0.1:8080/`, or auto-logon an account and start Edge in kiosk mode from its Startup folder or a logon task:

```
"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --kiosk http://127.0.0.1:8080/ --edge-kiosk-type=fullscreen --no-first-run
```

Two things to know:

- **Start order.** If the browser opens before the server is listening, it shows a connection error and stays on it. The server takes under 2 seconds to start listening, and a startup task normally runs before auto-logon finishes, but adding a delay of 30 seconds or so to the browser launch removes the race. The Pi version waits for the server before it opens the browser.
- **Idle restarts.** Assigned Access can restart Edge after a set idle time. Nobody interacts with this screen, so an idle restart only replays the 4-second boot animation. Set the idle timeout off or long.

The page polls `/api/news` every 5 minutes and reloads itself every 12 hours, so a browser that stays open for weeks is fine.

## Power and display settings

- Turn off display sleep, system sleep and the screen saver.
- Set Windows Update active hours to cover lab hours so restarts happen overnight. The Pi version rebooted every Sunday at 04:30. Weekly reboots from updates do the same job here.
- Hide or auto-hide the taskbar if you're not using Assigned Access.

## Testing it

Run these from a command prompt in `C:\CrowTicker` before setting up the tasks:

1. `python cybernews.py --fetch-once`
   This fetches every feed once, prints one line per source (item count, or `FAILED: <reason>`), writes `data\news.json` and exits. It's the quickest way to check the firewall and proxy. One or two failed feeds are fine; the display skips them.
2. `python cybernews.py`, then open `http://127.0.0.1:8080/` in a normal browser window. You should see a 4-second boot sequence and then the first brief. On a fresh install with no `news.json` yet, the page shows "AWAITING FIRST SYNC" and checks again every 15 seconds; the first fetch takes 5 to 20 seconds.
3. If the page stays blank, press F12 and look at the console. A "refused to execute script ... MIME type" error means the server sent the wrong content type. The server hard-codes types for every file it serves to prevent this, so report it if you see it.
4. `http://127.0.0.1:8080/api/news` returns the raw JSON. Its `sources` list shows which feeds worked on the last fetch and the error for any that failed.

On the screen itself:

- **`FEED OFFLINE`** in the header means the browser can't reach `cybernews.py`. The current briefs keep rotating.
- The sync time in the header shows how long ago the last fetch ran (it turns amber when stale). A fetch where every feed failed still counts, so check `/api/news` if headlines look old.
- If every feed fails, the last good data stays on screen.

Preview options you can add to the URL when testing: `?noboot` skips the boot animation, `?seconds=8` rotates every 8 seconds, `?slide=5` starts on brief 5. Example: `http://127.0.0.1:8080/?noboot&seconds=8`.

## Configuration: `config.json`

| Key | Default | Meaning |
|---|---|---|
| `server.host` / `server.port` | `127.0.0.1` / `8080` | Where the page is served. Keep `127.0.0.1`. |
| `display.title` / `subtitle` | `CROW TICKER` / `SECURITY OPERATIONS LAB` | Header text. The first word of the title is drawn in gold. |
| `display.slide_seconds` | `30` | Time each brief stays on screen. |
| `display.matrix_rain` | `true` | Background code-rain animation. Turn off if the machine's GPU struggles. |
| `fetch.interval_minutes` | `60` | How often feeds are re-fetched. |
| `fetch.timeout_seconds` | `20` | Per-feed request timeout. |
| `fetch.max_age_hours` | `72` | Articles older than this are skipped. |
| `fetch.max_articles` | `60` | Size of the rotation. |
| `fetch.max_per_source` | `10` | Cap per outlet. |
| `kev.count` | `8` | CISA KEV entries in the side panel. |
| `sources[]` | 10 feeds | Add or remove RSS/Atom feeds. Each new feed host also needs adding to the outbound allowlist. |

Display settings are picked up on the next page load. Changes to `fetch`, `sources` or `server` need a restart of the `cybernews.py` task. The file must stay valid JSON; if it doesn't parse, the server won't start.

## Security

The lab's students will try things on this machine, so:

- The web server listens on `127.0.0.1` only. Nothing is reachable from the network.
- Feed content is reduced to plain text in Python and inserted into the page as text, never as HTML, so a malicious feed can't inject script. The server sends a Content-Security-Policy that only allows scripts, styles and fonts from the server itself.
- Run `cybernews.py` as a non-admin account. The only place it writes is `data\`.
- QR codes on screen link to the original articles. Viewers scan them with their phones; the kiosk never opens those links.
- Kiosk lockdown (keyboard, Ctrl+Alt+Del, USB) is up to you; the app has no opinion on it.

## Updating

Stop the server task, copy the new files over the old ones (keep your `config.json` if you changed it), and start the task again. Refresh or restart the browser to load new page files.
