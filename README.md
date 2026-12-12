# BMS-Seat-Monitor

A free BookMyShow monitor for **ALLU Cinemas**, **Prasads**, **AMB Cinemas** and **ART Cinemas** (Hyderabad). It checks
**17 and 18 December 2026** across **morning, afternoon, evening and night** shows and
sends alerts to your phone through **ntfy**. It runs on **GitHub Actions** every 5 minutes
and saves its history in the repository (`data/bms_state.json`).

No paid APIs, hosting or databases are used. You need Python, `requests`, GitHub Actions and ntfy.sh.

## What it detects

| # | Alert | Example title | ntfy priority | Tags | Status |
|---|---|---|---|---|---|
| 1 | Individual seats unblocked | `🔥 3 SEATS UNBLOCKED: AMB CINEMAS` | 5 | fire, seat | **Ready, but inactive.** No authorized seat data source exists yet (see [Limitations](#known-limitations)) |
| 2 | New screen | `🆕 NEW SCREEN OPENED: PRASADS` | 4 | movie, new | Active. Works only when BMS exposes a screen name |
| 3 | New showtime | `🆕 NEW SHOW AVAILABLE` | 3 | movie | Active |
| 4 | Tickets back (sold out → available) | `🔥 TICKETS BACK: ALLU CINEMAS` | 5 | fire, seat | Active |
| 5 | Fast filling (available → filling fast / almost full) | `⚡ FAST FILLING: ALLU CINEMAS` | 3 | zap | Active |
| – | Shows back (a show missing for 15+ min is listed again, e.g. a theatre re-listing) | `🔁 3 SHOWS BACK: ALLU CINEMAS` | 5 | repeat, movie | Active |
| – | Shows removed (a theatre had shows for a future date and now lists none) | `🚫 SHOWS REMOVED: ALLU CINEMAS` | 3 | no_entry_sign | Active. Not sent for today's date, when shows drop off as they start |
| – | Bookings open for a date | `📅 BOOKINGS OPEN: Thu, 17 Dec 2026` | 5 | date | Active |
| – | Monitor not checking (every check failed for 15 min, e.g. BookMyShow blocking) | `⚠️ MONITOR NOT CHECKING: <movie>` | 5 | warning | Active. Repeats every 2 h while it lasts |
| – | Monitor working again | `✅ MONITOR BACK: <movie>` | 4 | white_check_mark | Active |
| – | Daily "still running" check-in (first check after 09:00 IST) | `💚 Monitor running: <movie>` | 2 | green_heart | Active. If it stops arriving, the schedule has stopped |
| – | Sold out / more availability | `🔴 SOLD OUT` / `🟢 MORE AVAILABILITY` | 3 / 4 | no_entry / green_circle | Active |

Each alert links to the show's BookMyShow seat-layout page. If the alert isn't tied to one show, it links to the movie page.

### Data source
The data comes from the BookMyShow showtimes API integration used and checked in the earlier
`bms-ticket-notifier` project. Its endpoint, headers and parameters were copied over unchanged into
`providers/bms_showtimes.py` (`fetch_bms`, `parse_shows`, `parse_dates`, `parse_movie_info`). For each
price category, that API reports `availStatus`:

| availStatus | Meaning |
|---|---|
| `0` | SOLD OUT |
| `1` | ALMOST FULL |
| `2` | FILLING FAST |
| `3` | AVAILABLE |
| anything else | UNKNOWN. **Never treated as available and never alerted on** |

The monitor does not request seat-layout pages, and it never tries to get around a CAPTCHA, login, anti-bot check or rate limit.
If BookMyShow refuses a request, the error is logged and that date is retried on the next run.

### Languages and formats
On BookMyShow every language+format of a movie (English 2D, English 3D, Telugu MS INFVSN 2D, 4DX, EPIQ, …)
has its own `ET…` code; the URL you configure is just one of them. Each check reads the movie's
"Select language and format" list from the first response and then fetches **every** format for
each date (or only those matching `BMS_FORMATS`). Alerts show a `Format:` line, and tapping one opens
that format's seat layout. If any format's request fails, the whole date is treated as failed and
its state is kept, so a partial response never looks like removed shows.

That means one request per format per date: Avengers: Doomsday (13 formats) plus Dune: Part Three
(5 formats) for 2 dates is 36 requests per check, about 75 seconds with the 2-second gap.

The first run after this was added records the shows that are already listed in the newly covered
formats without alerting. After that, new shows in any format, including formats BookMyShow adds
later, alert as usual.

Alerts also describe known screens, e.g. `Screen: PCX HDR by BARCO (Prasads Screen 4 · PCX HDR by Barco · 390 seats)`.
The list of ALLU (4), AMB (8) and Prasads (6) screens is in `monitors/screen_info.py`. BookMyShow
gives only a screen label, so a generic label such as ALLU's `LASER 4K ATMOS` names the group of
screens it could be (`ALLU Screens 2–4`), and labels that can't be pinned down (blank, `Infinity Vision 2D`) get no description.

---

## 1. Installation (local)

Requirements: Python **3.11+** and git.

```bash
git clone https://github.com/<you>/BMS-Seat-Monitor.git
cd BMS-Seat-Monitor
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
```

For local runs, create a `.env` file. It's git-ignored, and real environment variables override it:

```dotenv
BMS_URL=https://in.bookmyshow.com/movies/hyderabad/<movie-slug>/buytickets/ET00XXXXXX
NTFY_TOPIC=bms-yourname-8f3k2q
DRY_RUN=true
```

Run one pass:

```bash
python main.py          # exit 0 = ok or BookMyShow refused (warning), 1 = every check hit an error / state unreadable, 2 = config error
python -m pytest -v     # offline unit tests (no network)
```

With `DRY_RUN=true`, notifications are only printed, not sent.

## 2. GitHub repository setup

1. Create a new **private** repository on GitHub, e.g. `BMS-Seat-Monitor`.
2. Push this project:
   ```bash
   git add .
   git commit -m "Initial BMS-Seat-Monitor"
   git branch -M main
   git remote add origin https://github.com/<you>/BMS-Seat-Monitor.git
   git push -u origin main
   ```
3. Go to **Settings → Actions → General → Workflow permissions** and select **Read and write permissions**.
   The workflow needs this to commit `data/bms_state.json`.

## 3. ntfy on Android

1. Install **ntfy** from Google Play or F-Droid.
2. Pick a topic name that's hard to guess, e.g. `bms-yourname-8f3k2q`. Anyone who knows a public
   topic name can read it, so treat the name like a password.
3. In the app, tap **+**, enter the topic and leave the server as `https://ntfy.sh`, then tap **Subscribe**.
4. Optional: for priority-5 alerts, open the topic's settings and enable **Instant delivery** and the
   "max priority" sound or vibration.
5. Test it from any computer:
   ```bash
   curl -d "Hello from BMS-Seat-Monitor" ntfy.sh/bms-yourname-8f3k2q
   ```

For a protected topic (an ntfy.sh account or a self-hosted server), create an access token and
store it as the `NTFY_TOKEN` secret. It's sent as `Authorization: Bearer <token>`.

## 4. GitHub Secrets

Go to **Settings → Secrets and variables → Actions → Secrets → New repository secret**:

| Secret | Required | Example |
|---|---|---|
| `NTFY_TOPIC` | yes | `bms-yourname-8f3k2q` |
| `NTFY_TOKEN` | no | `tk_abc123...` (only for protected topics) |

## 5. GitHub Variables

Go to **Settings → Secrets and variables → Actions → Variables → New repository variable**:

| Variable | Required | Default | Example / notes |
|---|---|---|---|
| `BMS_URL` | **yes** | – | `https://in.bookmyshow.com/movies/hyderabad/<movie-slug>/buytickets/ET00XXXXXX`. Open the movie on BookMyShow, choose Hyderabad, click **Book tickets** and copy the URL. It must contain `/movies/hyderabad/` and the `ET…` code. |
| `BMS_URLS` | no | – | Several movies at once, comma- or newline-separated, e.g. `https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706,https://in.bookmyshow.com/movies/hyderabad/dune-part-three/ET00491771`. Overrides `BMS_URL`. Each movie gets its own state file `data/bms_state_<ET code>.json`, and alert titles end with ` · <movie name>`. A movie page URL works as well as a buytickets URL. |
| `BMS_DATES` | no | `20261217,20261218` | `YYYYMMDD`, comma-separated |
| `BMS_THEATRES` | no | `allu,prasads,amb,art` | `allu`, `prasad`/`prasads`, `amb` and `art` (matches "ART Cinema"/"ART Cinemas") are built-in aliases. Any other text is matched as a substring of the venue name. |
| `BMS_TIME` | no | `morning,afternoon,evening,night` | morning 06:00–12:00, afternoon 12:00–16:00, evening 16:00–19:00, night 19:00–06:00 (includes after-midnight shows). `all` disables the filter. |
| `BMS_FORMATS` | no | all | Limit the languages/formats checked, comma-separated. An item matches when all its words appear in "<language> <format>": `english,telugu`, `3d,4dx`, `telugu 3d`. `all` or empty checks every format. Use it to send fewer requests if BookMyShow starts refusing them. |
| `BMS_SCREEN_FILTER` | no | `off` | `on` keeps only the premium screens: ALLU Dolby Cinema (Screen 1), AMB HDR by Barco (Screen 1), VIP (Screen 5) and MB Luxe (Screen 8), Prasads PCX HDR by Barco (Screen 4) and PCX (Screen 6). Shows with a blank or generic screen label are dropped, since they can't be tied to a premium screen. The list is in `monitors/screen_info.py`. On its own this doesn't reduce requests; pair it with `BMS_FORMATS=english 2d,english hdr,english ms infvsn,english ms-infinity`, the formats the premium screens currently use. |
| `FAST_FILLING_LEVEL` | no | `2` | `2` alerts on a drop to FILLING FAST or ALMOST FULL. `1` alerts only on a drop to ALMOST FULL. |
| `AUTO_OPEN` | no | `false` | see [Auto-open](#auto-open) |
| `NTFY_SERVER` | no | `https://ntfy.sh` | for self-hosted ntfy |
| `LOOP_COUNT` | no | `1` (workflow) | Checks per GitHub run (1–10). Keep `1`. Several checks per run all come from one runner IP, and BookMyShow blocked that after about 3 one-minute checks. If every movie fails 2 checks in a row, the rest of the run is skipped. |
| `LOOP_INTERVAL` | no | `60` | Seconds between checks within one run (10–600) |
| `DRY_RUN` | no | `false` | `true` logs notifications without sending them |

## 6. Running the workflow

The workflow `.github/workflows/bms-monitor.yml`:
- runs on `*/5 * * * *` and also has a manual **Run workflow** button
- allows only one run at a time (`concurrency: bms-monitor`, no cancelling), so state updates never overlap
- commits `data/bms_state.json` only when it changed, with `pull --rebase` and up to 3 push retries
- carries on with the other date when one date's request fails

**Manual run:** open the **Actions** tab, choose **BMS Seat Monitor**, click **Run workflow** and pick `main`.

**First run:** the first successful run for each date only records a baseline, so no new-show or
new-screen alerts are sent for shows that already exist. From the second run on, every change triggers an alert.
To test notifications quickly, start with `DRY_RUN=true`, check the log, then remove the variable.

## 7. Run on Android (Termux), recommended

BookMyShow often refuses GitHub's servers (shared data-centre IPs), sometimes for hours. A phone on
home Wi-Fi or mobile data looks like a normal user, so the phone does the checking. GitHub becomes a watchdog:

- The phone checks every **3 minutes** and pushes its state plus `data/runner_heartbeat.json`.
- Each GitHub run (still triggered by cron-job.org) reads that heartbeat. If it's more than 15 minutes
  old you get **📵 PHONE MONITOR STOPPED**, repeated every 2 hours, and **✅ PHONE MONITOR BACK** when it returns.
- While the phone is down (or before it's set up), GitHub runs the normal check itself as a fallback.

**Setup (about 10 minutes):**

1. Install **Termux** and **Termux:Boot** from **F-Droid** (the Play Store Termux is outdated). Open Termux:Boot once.
2. Create a GitHub **fine-grained token**: Settings → Developer settings → Fine-grained tokens →
   only this repository → *Contents: Read and write*. Treat it like a password.
3. In Termux:
   ```bash
   pkg install -y git
   git config --global credential.helper store
   git clone https://github.com/Vamzhi/bms-ticket-notifier.git
   # username: your GitHub username, password: the token (stored in ~/.git-credentials)
   cd bms-ticket-notifier
   bash scripts/termux_setup.sh
   nano .env        # same values as your GitHub Secrets/Variables (see .env.example)
   bash scripts/termux_run.sh && tail -n 40 ~/bms.log
   ```
   The test check should list shows with no `HTTP 403`, and a state commit should appear on GitHub.
4. In Android settings, set **Battery → Unrestricted / Don't optimise** for Termux and Termux:Boot.
   Keep the phone plugged in. Termux's notification should say *wake lock held*.

**Networks:** any Wi-Fi or mobile data works, and switching mid-way just fails that one check.
Office or public Wi-Fi may block BookMyShow; you then get ⚠️ MONITOR NOT CHECKING after 15 minutes.
On mobile data, narrow `BMS_FORMATS` (in `.env.example`) to keep each check at a few requests.

**Useful commands:** `tail -f ~/bms.log` (live log), `crontab -l` (schedule),
`sv-enable crond` (restart cron after closing Termux), `git -C ~/bms-ticket-notifier pull` (update code).

## Auto-open

There are two different things this could mean:

- **Opening a URL when you tap the notification.** This always works. Every alert carries a `click`
  URL, so tapping it opens the BookMyShow page whether `AUTO_OPEN` is on or off.
- **Opening a browser on the phone automatically, with no tap.** A GitHub Actions runner cannot
  control your phone, and ntfy has no server-side "open now" command. With `AUTO_OPEN=true` the
  monitor adds an **Open BookMyShow** action button to each alert. If you really want it to open
  without a tap, set it up on the phone: the ntfy Android app broadcasts the
  `io.heckel.ntfy.MESSAGE_RECEIVED` intent, and an automation app (MacroDroid, Tasker) can catch it
  and open the URL from the message.

Notifications are delivered normally either way.

## State: `data/bms_state.json`

| Key | Contents |
|---|---|
| `venues` | each venue's name and full **screen history** (never erased) |
| `shows` | `venueCode|sessionId|date` → time, screen, per-category price, status and `since` |
| `dates` | date → `BOOKABLE` / `AVAILABLE` / `NOT_OPEN` |
| `seats` | per-show seat snapshots (only filled once a seat provider exists) |
| `notified` | event id → time sent (dedup; pruned after 7 days) |
| `last_success` | date → last successful fetch (UTC) |

With `BMS_URLS` (several movies) there is one such file per movie, `data/bms_state_<ET code>.json`, so dates, venues and baselines never mix between movies. If one movie's run fails, the others still run.

Safety rules:
- A date whose request fails is left untouched.
- A show that disappears is marked `missing_since` and pruned after 3 days. If a theatre's shows for a future date all disappear, you get `🚫 SHOWS REMOVED`. A show that comes back is not "new": after 15+ minutes missing it sends `🔁 SHOWS BACK`, and a shorter blip comes back silently.
- If every date fails, the file isn't written at all. If the file is unreadable, the run stops instead of overwriting it.
- The same alert id is not re-sent within 30 minutes. A transition that really happens again later (sold out → back → sold out → back) alerts each time.
- Alerts are capped at 15 per run (most important first), plus one "N more" summary.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Configuration error: BMS_URL is not set` | Add the `BMS_URL` variable (section 5). |
| `HTTP 403 for date …` | BookMyShow refused the automated request. The monitor does not bypass this. Earlier state is kept and the next run tries again. If it persists, GitHub's IP range may be blocked: run it from a phone instead (section 7). |
| `📵 PHONE MONITOR STOPPED` | Phone off, asleep, offline or Termux killed. Open Termux, check `tail ~/bms.log`, run `sv-enable crond`, and check battery settings. |
| Many `No data for … <format>` lines / HTTP 403 or 429 since all formats are checked | Too many requests per check. Set `BMS_FORMATS` to the languages/formats you care about (e.g. `english,telugu`). |
| `status=NOT_OPEN, 0 show(s)` | Bookings for that date haven't opened yet. You'll get `📅 BOOKINGS OPEN` and new-show alerts when they do. |
| `0 show(s) at target theatres` while the date is open | Check the venue/screen lines in the log. If the venue name doesn't contain "allu"/"prasad", set `BMS_THEATRES` to a substring that matches. |
| No new-screen alerts at Prasads | BMS often gives Prasads an empty `screenAttr` or only a format label. See the log line `screen='…'`. |
| No notifications | Check the `NTFY_TOPIC` secret, that `DRY_RUN` isn't `true`, and the phone subscription. Look for `ntfy returned HTTP …` in the log. |
| Push of state failed | Another commit landed at the same time. The next run retries. Check that workflow permissions are read/write. |
| Runs start late | GitHub's scheduled runs are best-effort and can be delayed or skipped when GitHub is busy. |

## Known limitations

1. **No individual seat data (Feature 1).** The verified showtimes API exposes no seat IDs, rows,
   numbers or seat counts. Automated requests to seat-layout pages returned **HTTP 403**, and this
   project will not get around that. `monitors/seat_monitor.py` is finished and unit-tested: it detects
   BLOCKED/UNAVAILABLE → AVAILABLE changes, groups seats by row (`Row D (11,12,13)`) and alerts again
   when a seat re-locks and unlocks. To turn it on, you need an **official or authorized** data source.
   Implement `SeatProvider.fetch(show) -> {seat_id: Seat(...)}` and pass it to `main.run(seat_provider=...)`.
   No seat data is ever simulated.
2. **Screens.** The only screen information is `screenAttr`/`attributes`. For some venues that's
   empty or a format label (e.g. "Infinity Vision 2D"), so a new format label can show up as a "new screen".
3. **Show-level status is coarse.** There are only four `availStatus` levels, so the monitor never claims an exact number of seats.
4. **API changes.** The integration relies on BookMyShow's current (undocumented) response shape. If it changes,
   the parser finds no shows and the log shows `0 show(s)`. Existing state is not erased.
5. **GitHub limits.** Free GitHub Actions minutes are unlimited for public repositories and capped for
   private ones (each run takes about 20–30 s). Every state change makes a commit.

## Project layout

```
main.py                     one monitoring pass (orchestration)
config.py                   settings from env / GitHub Variables
models.py                   dataclasses
providers/bms_showtimes.py  ported, verified BMS showtimes integration
monitors/show_monitor.py    filters + new showtimes
monitors/screen_monitor.py  new screens
monitors/availability_monitor.py  tickets back / sold out / fast filling / dates opening
monitors/seat_monitor.py    seat unlock engine + SeatProvider interface
notifications/ntfy.py       ntfy JSON publishing
storage/state_manager.py    persistent state
data/bms_state.json         state (committed by the workflow)
tests/                      offline tests; tests/fixtures/showtimes_sample.json is SYNTHETIC
```
