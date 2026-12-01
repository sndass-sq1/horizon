# Horizon

A gentle reminder to look up from the screen: a 20-20-20 eye break
reminder that keeps the cycle running by itself.
Every 20 minutes of screen time it asks you to look away, keeps beeping
until you answer, steps aside for meetings and lunch, logs what happened
and shows your history as a GitHub-style grid.

**Open it:** https://sndass-sq1.github.io/horizon/

It runs entirely in your browser (Edge or Chrome). Nothing is installed on
the computer and nothing is sent anywhere: the log stays in your browser.

## Daily use

1. Open the page (or the installed app) and click **Start**. That one click
   turns on sound, asks for notification and away-detection permission the
   first time, and opens the small floating timer that stays on top.
2. When a break is due you get the pop-up in the floating timer, a Windows
   notification and beeps every 10 seconds until you choose:
   **Take break** (15 minutes), **Snooze 3 / 5**, **Skip**, or
   **Pause: meeting / lunch…** for a set number of minutes.
3. After 40 minutes without a break the pop-up turns red, with stronger
   beeps, and only Take break, Skip or Pause are offered.
4. **End my day** stops the reminders. **Start a new day** brings them back.

5 minutes without keyboard or mouse input, or a locked screen, counts as
being away: a fresh 20 minutes starts when you're back.

## Start it with Windows

1. In Edge, click **App available** in the address bar (or
   **⋯ → Apps → Install this site as an app**).
2. Open `edge://apps`, find Horizon, open its details and turn on
   **Start on device login**.

## Your data

- **Export CSV** downloads the log as `horizon-log.csv` (`Time, Event, Detail, Seconds,
  ScreenMinutesBefore`). Export it now and then: clearing the browser's
  site data deletes the log.
- **Import CSV** merges a log in, skipping rows that are already there.
  Use it once to bring over `eye-breaks-log.csv` from the old Python app.

## Testing

- `?fast` makes every "minute" one second, with a separate log:
  https://sndass-sq1.github.io/horizon/?fast
- `node --test` runs the unit tests for `core.js`.
- `tests/diff_engine.py` and `tests/diff_driver.mjs` check that `core.js`
  behaves exactly like the Python engine on random scripts:
  `python3 tests/diff_engine.py /tmp/c.json && node tests/diff_driver.mjs /tmp/c.json`

## Files

| File | Purpose |
|---|---|
| `index.html`, `style.css`, `app.js` | The page |
| `core.js` | Timer rules, stats and CSV, with no browser code (tested in Node) |
| `sw.js`, `manifest.webmanifest`, `icon*` | Offline loading, notification buttons, installing as an app |
| `eyebreak.pyw`, `eyebreak_core.py`, `tests/test_*.py` | The retired Python app (see below) |

## Earlier name and the retired Python app

Horizon was called EyeBreak until 2026-12-01; the storage keys inside
the page still use that name so older logs carry over. The first version was a Python/tkinter app. It worked, but each launch set
off a CrowdStrike alert on a work laptop, because a per-user Python install
lives in AppData. It's kept for reference; `core.js` is a port of
`eyebreak_core.py`. Design notes are in `docs/superpowers/specs/`.
