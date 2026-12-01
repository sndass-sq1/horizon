# EyeBreak in the browser (design)

Date: 2026-11-30
Status: approved by the user on 2026-11-30
Builds on: `2026-11-27-eyebreak-design.md` (the "original design")

**Renamed to Horizon on 2026-12-01** *(user's decision: the name should
say what to do, look at the horizon, without saying what the app is)*. The
repo and URL became `sndass-sq1/horizon` and
`https://sndass-sq1.github.io/horizon/`. A sunset icon was tried and
dropped: the user prefers the eye icon, which stays. Internal storage keys keep "eyebreak" so logs
carry over.

## 1. Why this exists

The Python app from the original design works, but every launch raises a
High CrowdStrike alert on the user's work laptop: *"Suspicious Executable
Dropped in Temp/AppData - Office/Browser Parent"* (T1204.002). Python is a
per-user install, so `pyw.exe` and `pythonw.exe` live under
`%LOCALAPPDATA%\Programs\Python\`, and the auto-start file sat in the
AppData Startup folder. The code can't change that, and moving Python just
to slip past the rule would be dodging the company's monitoring.

The user chose to rebuild EyeBreak as a web page that runs inside Edge or
Chrome, which IT already allows. The Python app was stopped and its Startup
entry removed on 2026-11-30.

## 2. Goals, non-goals, anti-goals

**Goals**
- Keep the behaviour of the original design, §5 (cycle, overdue, pause,
  start/end of day, away), and its screens, §6 (mini timer, today's
  summary, dashboard), as closely as the browser allows.
- A hosted page that Edge can install as an app with its own window, and
  that Edge can start at login (user's choice, approach A).
- Carry over the history already in `eye-breaks-log.csv`.

**Non-goals**
- Server, accounts, sync, mobile.
- Changing the rules themselves (timings, colours, overdue behaviour).

**Anti-goals (a failure even if it works)**
- Anything that starts a program outside the browser: no scripts, no
  `.cmd`, no PowerShell, no Python. That's what set off the alert.
- Reminders that stop silently. Closing the window must at least warn.
- Sending the user's data anywhere. The log stays in their browser.

## 3. Constraints

- Windows work laptop, Edge 158 installed (Chrome too). CrowdStrike Falcon
  is watching.
- Browser features used: Notifications (with action buttons through a
  service worker), Document Picture-in-Picture, Idle Detection, Web Audio,
  Web Locks, localStorage. All need a secure (https) page, which is
  why it's hosted.
- Browsers delay timers in background windows (down to about once a
  minute). The engine already works from wall-clock time, so a late
  tick catches up; prompts can arrive up to about a minute late in the
  worst case.
- Sound and the floating window need one click from the user after the
  page opens (browser rules). The page asks for that click.

## 4. Approaches

| Approach | Trade-off | Outcome |
|---|---|---|
| **A. Hosted page on GitHub Pages, installable as an app** | https, so every browser feature works. Edge can install it and start it at login. Code is public; data is not. | **Chosen by the user** |
| B. Local `index.html` opened as a file | Nothing online, but can't be installed or start at login, and idle detection and notifications are unreliable on `file://`. | Not chosen |
| C. Keep the Python app and ask the SOC to allow it | Strongest behaviour, but depends on the SOC. | Not chosen for now |

## 5. Hosting (user's decisions)

- Public repo `eyebreak` (now `horizon`) on the **sndass-sq1** GitHub account, served by
  GitHub Pages at `https://sndass-sq1.github.io/eyebreak/`.
- Once it's live and checked working, a copy of the repo goes to the
  **system-sudo** account. *(My call: a plain copy of the repo, without
  Pages turned on, so there's one live address.)*
- The user said nothing in the repo is sensitive. The whole repo goes up,
  including the retired Python app and the docs.

## 6. How the browser version behaves

Same as the original design §5 unless stated. Changes:

- **Opening the app.** The page shows the mini timer and a single
  **Start** button the first time it opens each session. That click
  unlocks sound, asks once for notification and idle-detection
  permissions, and opens the floating mini timer. *(My call; browsers
  require a click for these.)* On the first open of the day it logs
  `DayStart`, as before.
- **Mini timer on top.** A Document Picture-in-Picture window, which
  stays above other windows. It shows the timer in the same colours and
  holds the break pop-up buttons. If it's closed, the main window shows
  the same things and a button to float it again.
- **Break pop-up.** When a prompt is due, three things happen: the
  floating window switches to the pop-up (Take break, Snooze 3, Snooze 5,
  Skip, Pause…), a Windows notification appears with the main actions as
  buttons and stays until clicked, and the beeps play (Web Audio, same
  patterns as before).
- **Beeps keep going until the user responds** *(user's decision,
  2026-11-30)*. The normal prompt's 2 beeps repeat every 10 seconds, and
  the overdue prompt's 5 stronger beeps repeat every 10 seconds, until a
  button is clicked or the user goes Away. This replaces the original
  once-a-minute overdue repeat. *(The 10-second interval is my call; it's
  a constant, `NAG_REPEAT_SEC`.)*
- **Away.** Idle Detection reports "idle" after 5 minutes without input
  and "locked" when the screen locks, matching original §5.5. A gap of 5
  minutes or more between ticks counts as sleep. If the permission is
  refused, only the sleep rule applies, and the page says so.
- **Auto-start.** The page explains once how to install it as an app in
  Edge and turn on **Start on device login** (edge://apps). *(This is an
  Edge setting; I can't switch it on from the page.)* Risk: we check that
  this doesn't trip CrowdStrike before calling it done.
- **Closing.** While the day is running, closing the window asks "Leave
  site?". On the next open, the missed time is handled the way the
  Python app handled a restart (automatic `DayEnd` at last activity,
  etc.).
- **One copy at a time.** A second tab or window says EyeBreak is
  already running and stays idle (Web Locks).
- **Menu.** The right-click menu becomes a small menu button: Break now,
  Pause…, Resume now, Today's summary, Dashboard, End my day / Start a
  new day, Export CSV, Import CSV. "Start with Windows" and Quit go away.
- **Summary and dashboard.** Shown as panels in the page, with the same
  content and colour rules as original §6.2 and §6.3.

## 7. Data

- The log keeps the same CSV columns and events (original §7), stored in
  localStorage in that browser profile. It is never trimmed.
- **Export CSV** downloads `eye-breaks-log.csv` in the old format.
  **Import CSV** reads one in and merges it with what's there, skipping
  duplicate rows. The user imports the Python app's log once to keep
  their history. *(My call.)*
- Engine state (mode, deadlines, screen time) and the floating window's
  size are saved the same way, so a reload carries on where it was.

## 8. Code

- Plain HTML, CSS and JavaScript modules with no build step and no
  outside libraries or fonts.
- `core.js`: a port of `eyebreak_core.py` (engine, stats, colours,
  streaks, CSV), with no browser APIs, so it can be tested in Node.
- `app.js`: the page, floating window, notifications, sound and idle
  detection. `sw.js`: the service worker for notification buttons and
  offline loading. `manifest.webmanifest` and an icon make it
  installable.
- Tests: the Python unit tests for the engine and stats are ported to
  Node's built-in test runner (`node --test`). The page itself is
  checked by opening it in Edge on the laptop.
- The old `index.html` prototype is replaced. The Python app stays in the
  repo, marked retired in the README. `install.sh` is removed, since it
  launched PowerShell.
- A `?fast` URL option shortens the timings for testing, as `--fast` did.

## 9. Left to the builder

Layout and styling of the page, the floating window and the dashboard;
how the notification buttons talk to the page; how the engine port is
split into functions; the icon.
