# EyeBreak: a 20-20-20 break reminder for Windows (design)

Date: 2026-11-27
Status: approved by the user on 2026-11-27

## 1. Intent

The user has dry eyes from constant screen time. Their doctor told them to
follow the 20-20-20 rule. They tried the system clock's 20-minute timer, but
once it rings they forget to start it again, so the habit falls apart.

They want a small app on their own laptop that **keeps the cycle running by
itself**. It reminds them every 20 minutes, lets them confirm that they took
a break, steps aside for meetings and lunch, logs what happened, and shows
their history as a dashboard of colored squares, like GitHub's commit grid.

An old browser prototype (`index.html` in this folder, never tested) covers
part of this. It is reference material only. The new app replaces it.

## 2. Goals, non-goals, anti-goals

**Goals**
- A reminder every 20 minutes of screen time, in a pop-up above all other
  windows, with a sound.
- The user should never have to remember to restart anything. Every state
  either moves forward on its own or is waiting for a click on a pop-up
  that is on screen.
- Starts automatically when the user logs in to Windows.
- A full history in a CSV file, plus a dashboard of colored squares for the
  last 12 months.

**Non-goals (v1)**
- Docker, a web server, cloud sync, accounts, mobile or multiple devices.
- A system tray icon. That needs the extra `pystray` package, which is the
  part IT might block. It can come later.
- Setting changes from inside the app. Settings are constants at the top
  of the script.

**Anti-goals (a failure even if it technically works)**
- Any state that sits there forever, waiting for the user to remember it.
  That is the exact problem being solved.
- A reminder that is easy to miss, because it hides behind other windows
  or shows up only as a silent notification.
- Anything that needs admin rights, an installer, an `.exe`, PowerShell or
  packages that are not part of Python. The machine is a work laptop and
  IT may block these.
- Beeping during meetings the user has said they are in.

## 3. Constraints (checked on the user's machine on 2026-11-27)

- Windows laptop. Development happens in WSL2, and Windows programs can be
  launched from WSL for testing.
- Windows Python: `py` runs 3.14.0 and `python` runs 3.11.9. Both include
  tkinter (Tk 8.6) and `ctypes` access to `user32.GetLastInputInfo`.
- PowerShell: no machine or user policy is set by IT, and CurrentUser is
  RemoteSigned. The app must not depend on PowerShell anyway.
- Chrome and Edge are installed. They are used only to open the dashboard.
- Windows profile: `C:\Users\SanthoshNarayanadass`.
- **Standard library only:** tkinter, ctypes, winsound, csv, json, datetime
  and webbrowser.

## 4. Approaches considered

| Approach | Trade-off | Outcome |
|---|---|---|
| **A. Browser page served from Docker.** Rebuild `index.html`. A container serves it and saves the CSV to a mounted folder. | Uses Docker Desktop, which the user has, and builds on the old prototype. But the page needs Chrome or Edge and an open tab every morning. Closing the tab silently stops reminders. "On top" depends on Document Picture-in-Picture and notifications. | Not chosen |
| **B. Native Windows app in Python** (`.pyw`, tkinter). | A real always-on-top dialog, starts at login and sees keyboard and mouse input directly. No Docker. Needs Python on Windows, which is already installed. | **Chosen by the user** |
| C. A mix: Docker page plus a Windows helper | Twice the moving parts for a one-person tool. | Dropped |

The user picked B. Their only worry was IT restrictions on running scripts.
The checks in §3 address it: Python is already installed, no IT policy is
set, and B needs no PowerShell, no installs and no admin rights.

## 5. Behaviour (decided with the user)

### 5.1 Cycle

```
             ┌─────────── Skip ────────────┐
             v                             │
  ┌──► WORK (20:00) ──timer ends──► BREAK DUE pop-up ──Snooze 3/5──► SNOOZED (3:00 / 5:00)
  │                                   │   ^                                  │
  │                                   │   └─────────── timer ends ───────────┘
  │                            Take break
  │                                   v
  │                       BREAK (15:00 countdown)
  │                                   │
  └── "Start next session" clicked, ──┘
      or the 15:00 runs out (soft beep)
```

- **WORK**: counts down 20:00 of screen time.
- **Break due pop-up**, when WORK ends. It appears above all windows with
  a beep:

  ```
  ┌──────────────────────────────────────┐
  │  Time for an eye break               │
  │  You've been on screen for 20 min    │
  │                                      │
  │  [ Take break ]                      │
  │  [ Snooze 3 min ]  [ Snooze 5 min ]  │
  │  [ Skip, start next session ]        │
  │  [ Pause: meeting / lunch… ]         │
  └──────────────────────────────────────┘
  ```
- **Take break**: logs a confirmed break and starts a **15-minute** break,
  during which the user goes to drink water. The pop-up switches to a
  countdown with **[Start next session]**. A click starts a fresh 20:00.
  If nobody clicks, the next session starts by itself when the 15:00 run
  out, with a soft beep. Either way the actual break length is logged.
- **Snooze 3 / Snooze 5** (only on the normal, non-overdue pop-up): hides the pop-up and brings it back after 3 or
  5 minutes.
- **Skip**: logs a skip and starts a fresh 20:00 right away.
- **Pause: meeting / lunch…** opens the pause dialog (§5.3).

### 5.2 Overdue

- Continuous screen time is counted from the last confirmed break, away
  period or pause. Snoozes and skips do **not** reset it.
- **At 40 minutes of continuous screen time the red overdue pop-up
  appears at that moment**, even in the middle of a WORK or SNOOZED
  countdown. It says "No break for N min" and plays a stronger sound
  (several beeps). *(User's decision.)*

  ```
  ┌──────────────────────────────────────────┐
  │  No break for 40 min. Look away now!     │   (red)
  │                                          │
  │  [ Take break ]                          │
  │  [ Skip, finish this session (11:20) ]   │
  │  [ Pause: meeting / lunch… ]             │
  └──────────────────────────────────────────┘
  ```
- **Only Take break or Skip** (plus Pause) are offered. There is no
  snooze on the overdue pop-up. *(User's decision.)*
- **Take break**: the same 15-minute break as in §5.1.
- **Skip** (*user's decision*):
  - It closes the red pop-up and **lets the current session finish its
    remaining minutes**, instead of starting a fresh 20:00. The button shows
    how much is left.
  - If overdue fired during a snooze, the remaining snooze time is what's
    left.
  - Screen time is not reset, so when that countdown ends, the next
    prompt is red again.
- Until the user clicks something, the red pop-up stays in front and the
  stronger sound repeats every minute.
- Each overdue alert is logged once per stretch.

### 5.3 Meetings and lunch: a timed pause that asks for its length

- **Pause: meeting / lunch…** is on the mini window's menu and on every
  break pop-up. It opens a small dialog that asks how long. There are no
  preset 30/60 buttons. *(User's decision.)*

  ```
  ┌──────────────────────────────┐
  │  Pause reminders             │
  │  ( ) Meeting   ( ) Lunch     │
  │  For [    ] minutes          │
  │        [ Pause ]  [ Cancel ] │
  └──────────────────────────────┘
  ```
- Minutes must be a whole number from 1 to 480, and Enter confirms. The
  type is preselected: Lunch between 12:00 and 14:59, otherwise Meeting.
  *(These details are my calls.)*
- A pause is silent: no pop-ups and no beeps. It **resumes by itself**
  with a fresh 20:00 and a soft beep. There is no pause without an end.
- **Resume now** ends the pause early and starts a fresh 20:00.
- A pause resets continuous screen time. *(Builder's note: this is my
  call, made so that a meeting doesn't cause an overdue alarm right after
  it ends.)*

### 5.4 Start and end of the work day

- **Start of day**: the first launch of the day logs `DayStart`, for
  example when the app starts at login. *(User's decision.)*
- **End of day**: a **"End my day"** item on the mini window's menu, with
  a confirmation ("End your day at 18:42?").
  - It logs `DayEnd`, stops all reminders and shows the mini window as
    `Day ended` in grey.
  - The mini window's menu then offers **"Start a new day"**, which logs
    `DayStart` and begins a fresh 20:00. It's useful if the user comes
    back to work in the evening.
  - These decisions are my calls.
- **If the laptop stays on overnight:**
  - On the first input on a new calendar date, the app logs `DayStart`
    and starts fresh.
  - If the user never marked the end of the previous day, the app logs an
    automatic `DayEnd` at that day's last activity, with Detail = `auto`.
  - The same applies if the app was closed without "End my day".
- The workday (start to end, and its length) appears in today's summary
  and in each square's tooltip on the dashboard.

### 5.5 Away detection

- Away means 5 minutes with no keyboard or mouse input
  (`GetLastInputInfo`), the laptop sleeping (a jump of 5 minutes or more
  between ticks) or the screen being locked.
- Away applies during WORK, SNOOZED and the break-due pop-up. The pop-up
  closes. When input comes back, a fresh 20:00 starts and the Away period
  is logged with its length. Screen time resets.
- During BREAK, inactivity is the point: no away state, and the break goes
  on as normal.
- During PAUSED, away is ignored.
- Lock detection: if the input desktop can't be opened, or a similar
  signal, the screen counts as locked and the app goes away right away.
  The exact method is the builder's choice; if it turns out unreliable,
  falling back to "5 minutes without input" is acceptable.

## 6. Screens

### 6.1 Mini timer: always on top, in a corner

```
┌──────────────┐
│ 👁  14:32     │   colors: grey = working, yellow = break due,
└──────────────┘   red = overdue, green = on break, blue = paused
```
- A small borderless window, bottom right by default. It can be dragged,
  and its position is remembered.
- **Double-click**: today's summary.
- **Right-click menu**: Break now, Pause: meeting / lunch…, Resume now
  (while paused), Today's summary, Open dashboard, End my day (Start a new
  day after it), Start with Windows (on/off), Quit.

### 6.2 Today's summary: a small window

It shows the start of the day (and the end, if marked), breaks taken, skips, snoozes, overdue alerts, minutes away,
minutes paused, the longest stretch without a break, and today's square
color, matching the dashboard.

### 6.3 Dashboard: GitHub-style grid (the user's request)

```
        Dec  Jan  Feb  ...                        Nov
  Mon   ■ ■ ■ □ ■ ■ ■ ■ ...
  Wed   ■ ■ ■ □ ■ ■ ■ ■ ...
  Fri   ■ ■ ■ □ ■ ■ ■ ■ ...
        Less ■ ■ ■ ■ More      ■ ■ = poor days
```
- "Open dashboard" builds `dashboard.html` from the CSV and opens it in
  the default browser. It is one self-contained file with no internet
  access, no external scripts and no fonts to download.
- The grid has 53 weeks × 7 days, ending today, with one square per day.
  Hovering a square shows the date, the workday's start–end, breaks, skips, snoozes, overdue alerts
  and minutes on screen.
- Below the grid: totals for the period, the current streak of green
  days, and the best streak.
- **Day color rule.** *(This is my call, offered for the user to
  correct.)* Each break prompt that day ends as a Take break or a Skip,
  and snoozes delay it without counting against it. The break rate is
  breaks / (breaks + skips).
  - No prompts that day (day off, or all paused or away): grey.
  - 80% or more: dark green. 60–79%: light green.
  - 40–59%: light red. Below 40%: dark red.
  - The thresholds are constants that are easy to change.
  - Prompts that end some other way (away, a pause from the pop-up, Quit)
    don't count toward the rate. *(This is my call.)*
  - Grey days neither break nor extend the green streak. *(This is my
    call.)*

## 7. Data and files

Everything goes in `C:\Users\SanthoshNarayanadass\EyeBreak\`:

| File | Purpose |
|---|---|
| `eyebreak.pyw` | The app (UI) and entry point, run with `pythonw` so no console window appears |
| `eyebreak_core.py` | The state machine, logging and dashboard generation, with no UI, so it can be tested |
| `eye-breaks-log.csv` | Full history, appended to and never trimmed (it stays tiny) |
| `settings.json` | Mini window position and the Start-with-Windows flag |
| `dashboard.html` | Rebuilt every time the dashboard is opened |

The source of truth is `/root/workspace/eyebreak/` in WSL. An install step
copies the files to the Windows folder. The app must not run from a
`\\wsl$` path, because then it would only work while WSL is running.

**CSV columns:** `Time, Event, Detail, Seconds, ScreenMinutesBefore`
- `Time` is local time in ISO format (`2026-11-27 14:03:12`).
- Events: `Start`, `Break` (Seconds = actual break length, Detail = `clicked`
  or `auto`), `Snooze` (Detail = `3` or `5`), `Skip`, `Overdue`, `Pause`
  (Detail = `Meeting` or `Lunch` plus the minutes asked for, such as
  `Meeting 45`; Seconds = actual length), `Away` (Seconds = length),
  `DayStart`, `DayEnd` (Detail = `manual` or `auto`) and `Quit`.

**Start with Windows**: a one-line `EyeBreak.cmd` in the user's Startup
folder (`shell:startup`) that starts `pythonw` on `eyebreak.pyw`. The menu
toggle creates or deletes it. No admin rights and no `.lnk` or COM code.

**Only one copy at a time:** a second launch must not start a second timer.
For example, it can bind a localhost socket or take a lock file, and then
bring the running copy's mini window forward.

**Sounds:** `winsound`. The normal reminder is 2 short beeps. Overdue is 5
beeps at a higher pitch. The soft beep is 1 short, quiet tone.

## 8. Settings: constants at the top of `eyebreak_core.py`

`WORK_MIN=20`, `BREAK_MIN=15`, `SNOOZE_OPTIONS=(3,5)`, `OVERDUE_MIN=40`,
`OVERDUE_REPEAT_SEC=60`, `AWAY_MIN=5`,
`PAUSE_MAX_MIN=480`, `LUNCH_HOURS=(12,15)`,
`GREEN_DARK=0.8`, `GREEN_LIGHT=0.6`, `RED_LIGHT=0.4`.

## 9. Left to the builder

- How the code is structured inside the two files, and how the tkinter
  windows are styled. Keep it plain, readable and easy to read at a glance.
- Getting the pop-up to stay in front on Windows (topmost, lift, focus),
  so it shows above full-screen apps where possible.
- How lock detection works (see §5.5).
- How the dashboard HTML and CSS are written, within §6.3.
- Tests: the core takes an injectable clock and idle-time source. It gets
  unit tests for the cycle, snooze, skip, overdue (mid-session, and skip
  finishing the remaining minutes), pause with custom minutes, day start
  and end (manual, automatic and overnight), away and sleep,
  auto-start after the break, and the day color rule. They should run with
  `python3 -m unittest` in WSL and on Windows. The UI is checked by
  launching it on Windows from WSL.
