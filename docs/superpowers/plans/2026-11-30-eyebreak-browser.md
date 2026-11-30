# EyeBreak browser version Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild EyeBreak as an installable web page on GitHub Pages, with the same rules as the Python app and no programs started outside the browser.

**Architecture:** `core.js` is a line-by-line port of `eyebreak_core.py` (engine, stats, CSV) with no browser APIs. `app.js` runs it on a 1-second timer and handles storage, the floating window, notifications, sound and idle detection. `sw.js` adds offline loading and notification buttons.

**Tech Stack:** Plain ES modules, HTML and CSS, no build step and no libraries. Node 22 `node --test` for tests. GitHub Pages and the `gh` CLI for hosting.

**Spec:** `docs/superpowers/specs/2026-11-30-eyebreak-browser-design.md` (and `2026-11-27-eyebreak-design.md` for behaviour)

## Global Constraints

- No outside scripts, fonts or network calls; the page works offline once loaded.
- Constants as in the original §8, plus `NAG_REPEAT_SEC = 10` (replaces `OVERDUE_REPEAT_SEC = 60`).
- CSV columns `Time,Event,Detail,Seconds,ScreenMinutesBefore`, time `YYYY-MM-DD HH:MM:SS` local.
- Nothing outside the browser: no scripts, `.cmd` files or PowerShell.
- `?fast` makes a "minute" 1 second.

## Review Focus

- Engine port drifting from the Python rules: pinned by a differential test that runs random action sequences through both engines and compares logs and views.
- The browser throttling timers in a background window: the engine works from wall-clock time; a test ticks with 60-second gaps and checks prompts still fire.
- Importing the Python CSV twice, or with bad lines: merge skips duplicates and bad rows (test in Task 2).
- Reloading the page mid-break or mid-pause: state is saved and restored (test in Task 1 for `toState`/`fromState`).
- A second tab: Web Locks keeps it idle (checked in the browser, Task 4).

---

### Task 1: Engine port (`core.js`)

**Files:** Create `core.js`, `tests/core.test.mjs`, `tests/diff_engine.py`, `tests/diff_driver.mjs`

**Interfaces — Produces:**
- `Config({minute=60})` with `workSec, breakSec, overdueSec, awaySec, nagRepeatSec` (`max(1, NAG_REPEAT_SEC*minute/60)`).
- `Engine(config, log)` where `log.append(row)`; methods named as in Python, camelCase: `startWorking, begin(now, rows, lastSeen, lastScreenMin), endDay, startDay, snapshot, quit, view, tick(now, idleSec, locked), takeBreak, startNext, snooze, skip, pause, resumeNow`. Times are epoch seconds. Returns arrays of effect strings (`SHOW_POPUP` and the rest, same names).
- Rows are `{time: "YYYY-MM-DD HH:MM:SS", event, detail, seconds, screenMin}`.
- `engine.toState()` / `Engine.fromState(config, log, obj)` for reloads.
- New rule: in `DUE`, every `nagRepeatSec` emits `BEEP_NORMAL, RAISE_POPUP`; `OVERDUE` repeats every `nagRepeatSec`.

- [ ] Port each Python test group's key cases to `tests/core.test.mjs`: cycle, snooze, skip, overdue mid-session plus skip finishing the remaining minutes, pause, away/sleep, begin/day rollover. Add `due beeps again after 10 s` and `overdue beeps again after 10 s`, and `toState round trip mid-break`.
- [ ] Differential test: `diff_engine.py` (Python) and `diff_driver.mjs` (JS) run the same seeded random action script; compare the log rows and view after each step, ignoring effect lists. Run under `TZ=Asia/Kolkata` and `TZ=America/New_York`.
- [ ] Run `node --test tests/` and the diff check; commit.

### Task 2: Stats and CSV (`core.js`)

**Produces:** `dayColor(rate)`, `dayStats(rows, "YYYY-MM-DD", liveScreenMin)`, `streaks(rows, today)`, `summaryLines(stats)`, `dashboardModel(rows, today)` → `{cells:[{day,color,title}], months:[{col,label}], totals, rate, current, best}`, `toCsv(rows)`, `parseCsv(text)` (skips bad lines), `mergeRows(a, b)` (dedupe by all columns, sorted by time).

- [ ] Tests: colour thresholds 0.8/0.6/0.4, the day counts from `test_stats.py`, grey days in streaks, a 53-week grid ending today, a CSV round trip, bad lines skipped, a merge of the same file twice giving no duplicates.
- [ ] Implement, run, commit.

### Task 3: Page (`index.html`, `app.js`, `style.css`)

- [ ] Main window: big timer in the mode colour, buttons for the current mode (as in original §5), menu (Break now, Pause…, Resume now, Today's summary, Dashboard, End my day / Start a new day, Export CSV, Import CSV), the pause dialog (Meeting/Lunch, 1–480 minutes, Enter confirms).
- [ ] Start gate: a **Start** click unlocks audio, asks for notification and idle permissions, and opens the floating window.
- [ ] Floating window (Document Picture-in-Picture) mirrors the timer and the pop-up buttons; a "Float" button reopens it.
- [ ] Sounds: normal 2 beeps at 880 Hz, overdue 5 beeps at 1320 Hz, soft 1 quiet beep.
- [ ] Idle: `IdleDetector` with a 60 s threshold; `idleSec = now - (idleSince)`, `locked = screenState === "locked"`.
- [ ] Storage: `localStorage` keys `eyebreak.rows`, `eyebreak.state`; save after every change; restore with `fromState`.
- [ ] Single copy via `navigator.locks`; "Leave site?" while the day runs; the install/auto-start hint.
- [ ] Check in Edge with `?fast`.

### Task 4: Installable and notifications (`sw.js`, `manifest.webmanifest`, `icon.svg`, icons)

- [ ] Service worker caches the files; notifications carry actions (`break`, `skip`, `snooze3`) handled by posting a message to the page.
- [ ] Manifest with `display: standalone`, icons at 192 and 512.
- [ ] README: how to use, install, turn on start at login; Python app marked retired; delete `install.sh` and the old prototype.

### Task 5: Publish

- [ ] Create public `sndass-sq1/eyebreak`, push `main`, turn on Pages from the `main` root, wait for the build, load the URL.
- [ ] Check on the laptop in Edge: loads, start, fast cycle, notification, install. Watch for CrowdStrike alerts.
- [ ] Copy the repo to `system-sudo/eyebreak` (push the same history, no Pages).
