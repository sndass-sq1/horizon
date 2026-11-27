"""EyeBreak core logic: no UI, no Windows-only imports."""
import csv
import html
import json
import math
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from pathlib import Path

WORK_MIN = 20
BREAK_MIN = 15
SNOOZE_OPTIONS = (3, 5)
OVERDUE_MIN = 40
OVERDUE_REPEAT_SEC = 60
AWAY_MIN = 5
PAUSE_MAX_MIN = 480
LUNCH_HOURS = (12, 15)
GREEN_DARK = 0.8
GREEN_LIGHT = 0.6
RED_LIGHT = 0.4

TIME_FMT = "%Y-%m-%d %H:%M:%S"
HEADER = ["Time", "Event", "Detail", "Seconds", "ScreenMinutesBefore"]


@dataclass(frozen=True)
class Config:
    minute: int = 60  # seconds per "minute"; 1 in fast/test mode

    @property
    def work_sec(self) -> int:
        return WORK_MIN * self.minute

    @property
    def break_sec(self) -> int:
        return BREAK_MIN * self.minute

    @property
    def overdue_sec(self) -> int:
        return OVERDUE_MIN * self.minute

    @property
    def away_sec(self) -> int:
        return AWAY_MIN * self.minute

    @property
    def overdue_repeat_sec(self) -> int:
        return OVERDUE_REPEAT_SEC * self.minute // 60

    @classmethod
    def fast(cls) -> "Config":
        return cls(minute=1)


@dataclass
class Row:
    time: datetime
    event: str
    detail: str = ""
    seconds: int = 0
    screen_min: int = 0


class CsvLog:
    """Append-only CSV log. Rows that cannot be written (e.g. file locked by
    Excel) are kept in memory and written on the next successful append."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._pending: list[Row] = []

    def append(self, row: Row) -> None:
        self._pending.append(row)
        try:
            need_header = not self.path.exists() or self.path.stat().st_size == 0
            need_newline = False
            if not need_header:
                with open(self.path, "rb") as f:
                    f.seek(-1, os.SEEK_END)
                    need_newline = f.read(1) not in (b"\n", b"\r")
            with open(self.path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f, lineterminator="\n")
                if need_header:
                    w.writerow(HEADER)
                if need_newline:
                    f.write("\n")
                for r in self._pending:
                    w.writerow([r.time.strftime(TIME_FMT), r.event, r.detail,
                                r.seconds, r.screen_min])
        except OSError:
            return
        self._pending.clear()

    def read_all(self) -> list[Row]:
        try:
            with open(self.path, newline="", encoding="utf-8",
                      errors="replace") as f:
                reader = csv.reader(f)
                next(reader, None)  # header
                rows = []
                while True:
                    try:
                        cols = next(reader)
                        rows.append(Row(datetime.strptime(cols[0], TIME_FMT),
                                        cols[1], cols[2], int(cols[3]),
                                        int(cols[4])))
                    except StopIteration:
                        break
                    except (ValueError, IndexError, csv.Error):
                        continue
                return rows
        except OSError:
            return []


class Mode(str, Enum):
    WORK = "WORK"
    DUE = "DUE"
    OVERDUE = "OVERDUE"
    SNOOZED = "SNOOZED"
    BREAK = "BREAK"
    PAUSED = "PAUSED"
    AWAY = "AWAY"
    DAY_ENDED = "DAY_ENDED"


class Effect(str, Enum):
    SHOW_POPUP = "SHOW_POPUP"
    RAISE_POPUP = "RAISE_POPUP"
    HIDE_POPUP = "HIDE_POPUP"
    BEEP_NORMAL = "BEEP_NORMAL"
    BEEP_OVERDUE = "BEEP_OVERDUE"
    BEEP_SOFT = "BEEP_SOFT"


@dataclass
class View:
    mode: Mode
    seconds_left: "float | None"
    screen_min: int
    color: str  # grey | yellow | red | green | blue
    label: str
    skip_left: "float | None" = None
    pause_kind: "str | None" = None


# Modes in which `left` counts down / `stretch` accumulates.
_COUNTDOWN = (Mode.WORK, Mode.SNOOZED, Mode.BREAK, Mode.PAUSED)
_SCREEN = (Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED)
_COLORS = {
    Mode.WORK: "grey", Mode.DUE: "yellow", Mode.SNOOZED: "yellow",
    Mode.OVERDUE: "red", Mode.BREAK: "green", Mode.PAUSED: "blue",
    Mode.AWAY: "grey", Mode.DAY_ENDED: "grey",
}


def parse_pause_minutes(text: str, max_min: int = PAUSE_MAX_MIN) -> int:
    """Parse user-typed pause minutes; ValueError message is user-facing."""
    s = text.strip()
    if not (s.isascii() and s.isdigit()):
        raise ValueError("Enter whole minutes, e.g. 30")
    n = int(s)
    if not 1 <= n <= max_min:
        raise ValueError(f"Enter 1 to {max_min} minutes")
    return n


def default_pause_kind(now: datetime) -> str:
    return "Lunch" if LUNCH_HOURS[0] <= now.hour < LUNCH_HOURS[1] else "Meeting"


def _mmss(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 60:02d}:{s % 60:02d}"


class Engine:
    """Pure state machine. Times are epoch seconds; side effects for the UI
    are returned as lists of Effect, rows are appended to `log`."""

    def __init__(self, config: Config, log):
        self.config = config
        self.log = log
        self.mode = Mode.WORK
        self.left: float = float(config.work_sec)
        self.stretch: float = 0.0  # continuous screen seconds
        self.last_tick: float = 0.0
        self.break_started: float = 0.0
        self.break_screen_min: int = 0  # screen minutes when the break began
        self.overdue_logged = False  # one Overdue row per stretch
        self.overdue_next: float = 0.0  # when the next repeat alert is due
        # (mode, left) of the countdown the overdue alert interrupted
        self.interrupted: "tuple[Mode, float] | None" = None
        self.away_from: float = 0.0
        self.work_since: float = 0.0  # when the current WORK stretch began
        self.away_screen_min: int = 0
        self.pause_kind: "str | None" = None
        self.pause_minutes: int = 0
        self.pause_started: float = 0.0
        self.pause_screen_min: int = 0
        self.day: "date | None" = None  # local date of the current work day
        self.last_activity: float = 0.0

    # -- helpers -------------------------------------------------------
    def _screen_min(self) -> int:
        return int(self.stretch // self.config.minute)

    def _log(self, now: float, event: str, detail: str = "",
             seconds: int = 0, screen_min: int = 0) -> None:
        self.log.append(Row(datetime.fromtimestamp(now), event, detail,
                            int(round(seconds)), screen_min))

    def _require(self, *modes: Mode) -> None:
        if self.mode not in modes:
            raise ValueError(f"not allowed in mode {self.mode.value}")

    def _enter_work(self, now: float, reset_stretch: bool) -> None:
        self.mode = Mode.WORK
        self.left = float(self.config.work_sec)
        if reset_stretch:
            self.stretch = 0.0
            self.overdue_logged = False
        self.interrupted = None
        self.last_tick = now
        self.work_since = now

    # -- public API ----------------------------------------------------
    def start_working(self, now: float) -> None:
        """Fresh WORK session with no screen time accumulated; logs nothing."""
        self.day = datetime.fromtimestamp(now).date()
        self.last_activity = now
        self._enter_work(now, reset_stretch=True)

    def begin(self, now: float, rows: "list[Row]",
              last_seen: "float | None" = None,
              last_screen_min: int = 0) -> list[Effect]:
        """Called once per launch with the existing log (spec 5.4).
        `last_seen` / `last_screen_min` come from the saved state and give a
        better auto DayEnd after a shutdown."""
        self._log(now, "Start")
        today = datetime.fromtimestamp(now).date()
        markers = [(i, r) for i, r in enumerate(rows)
                   if r.event in ("DayStart", "DayEnd")]
        last = markers[-1] if markers else None
        if last and last[1].time.date() == today:
            if last[1].event == "DayEnd":
                self.day = today
                self.last_activity = now
                self.mode = Mode.DAY_ENDED
                self.last_tick = now
                return [Effect.HIDE_POPUP]
            self.start_working(now)
            return [Effect.HIDE_POPUP]
        if last and last[1].event == "DayStart":
            end = max(r.time for r in rows[last[0]:])
            screen_min = 0
            if last_seen is not None:
                try:
                    seen = datetime.fromtimestamp(last_seen)
                except (OverflowError, ValueError, OSError):
                    seen = None
                if seen is not None and seen.date() == last[1].time.date() and seen > end:
                    end, screen_min = seen, last_screen_min
            self.log.append(Row(end, "DayEnd", "auto", 0, screen_min))
        self._log(now, "DayStart")
        self.start_working(now)
        return [Effect.HIDE_POPUP]

    def end_day(self, now: float) -> list[Effect]:
        self._require(Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED,
                      Mode.BREAK, Mode.PAUSED, Mode.AWAY)
        # An Away row already carries the screen minutes before it.
        screen_min = 0 if self.mode == Mode.AWAY else self._screen_min()
        self._close_open(now, include_away=True)
        self._log(now, "DayEnd", "manual", 0, screen_min)
        self.stretch = 0.0  # counted once; Quit must not log it again
        self.mode = Mode.DAY_ENDED
        self.interrupted = None
        self.last_tick = now
        return [Effect.HIDE_POPUP]

    def _close_open(self, now: float, include_away: bool) -> None:
        """Log the Break/Pause (and optionally Away) row that is still open."""
        if self.mode == Mode.BREAK:
            self._log(now, "Break", "clicked", max(0, now - self.break_started),
                      self.break_screen_min)
        elif self.mode == Mode.PAUSED:
            self._end_pause(now)
        elif self.mode == Mode.AWAY and include_away:
            self._log(now, "Away", "", max(0, now - self.away_from),
                      self.away_screen_min)

    def start_day(self, now: float) -> list[Effect]:
        self._require(Mode.DAY_ENDED)
        self._log(now, "DayStart")
        self.start_working(now)
        return [Effect.HIDE_POPUP]

    def snapshot(self) -> dict:
        """What the UI saves to state.json so a shutdown can be closed well."""
        return {"last_activity": self.last_activity,
                "screen_min": self._screen_min()}

    def quit(self, now: float) -> None:
        self._log(now, "Quit", "", 0, self._screen_min())

    def view(self) -> View:
        m = self.mode
        left = self.left if m in _COUNTDOWN else None
        if m == Mode.WORK:
            label = _mmss(self.left)
        elif m == Mode.SNOOZED:
            label = f"Snoozed {_mmss(self.left)}"
        elif m == Mode.DUE:
            label = "Break due"
        elif m == Mode.OVERDUE:
            label = f"Overdue {self._screen_min()}m"
        elif m == Mode.BREAK:
            label = f"Break {_mmss(self.left)}"
        elif m == Mode.AWAY:
            label = "Away"
        elif m == Mode.DAY_ENDED:
            label = "Day ended"
        else:  # PAUSED
            label = f"{self.pause_kind} {_mmss(self.left)}"
        color = _COLORS[m]
        if (m in (Mode.WORK, Mode.SNOOZED, Mode.DUE)
                and self.stretch >= self.config.overdue_sec):
            color = "red"
        skip_left = self.interrupted[1] if (
            m == Mode.OVERDUE and self.interrupted) else None
        return View(m, left, self._screen_min(), color, label, skip_left,
                    self.pause_kind if m == Mode.PAUSED else None)

    def tick(self, now: float, idle_sec: float = 0.0,
             locked: bool = False) -> list[Effect]:
        dt = max(0.0, now - self.last_tick)
        self.last_tick = now
        away_sec = self.config.away_sec
        active = idle_sec < away_sec and not locked
        fresh = active and self.mode not in (Mode.AWAY, Mode.DAY_ENDED)
        if fresh and dt < away_sec:
            self.last_activity = now - idle_sec
        before = now - dt  # the last tick before a sleep
        if (dt >= away_sec and self.mode in (Mode.BREAK, Mode.PAUSED)
                and datetime.fromtimestamp(before).date()
                != datetime.fromtimestamp(now).date()):
            # Slept overnight during a break or pause: it ended when the
            # machine went to sleep, on the previous day.
            if self.mode == Mode.BREAK:
                self._log(before, "Break", "auto", before - self.break_started,
                          self.break_screen_min)
                self._enter_work(before, reset_stretch=True)
            else:
                self._end_pause(before)
            self.last_tick = now
            self.last_activity = max(self.last_activity, before)
        if (active and self.day is not None
                and self.day != datetime.fromtimestamp(now).date()):
            effects = [Effect.HIDE_POPUP]
            if self.mode != Mode.DAY_ENDED:
                self._close_open(self.last_activity, include_away=False)
                self._log(self.last_activity, "DayEnd", "auto", 0,
                          self._screen_min())
            self._log(now, "DayStart")
            self.start_working(now)
            return effects
        if self.mode == Mode.DAY_ENDED:
            return []
        if fresh:
            self.last_activity = now - idle_sec
        if self.mode in _SCREEN:
            if dt >= away_sec:  # machine slept: the gap was time away
                if locked or idle_sec >= away_sec:
                    # Still at the lock screen: one Away row on return.
                    self.away_from = now - dt
                    self.away_screen_min = self._screen_min()
                    self.mode = Mode.AWAY
                    self.interrupted = None
                    return [Effect.HIDE_POPUP]
                self._log(now, "Away", "", dt, self._screen_min())
                self._enter_work(now, reset_stretch=True)
                return [Effect.HIDE_POPUP]
            if idle_sec >= away_sec or locked:
                # Idle time may date from a click before a break or pause
                # that has since ended: never back-date into it.
                self.away_from = now if locked else max(now - idle_sec,
                                                        self.work_since)
                if not locked:
                    # The idle wait was not screen time: count this tick,
                    # then take the idle portion back off.
                    self.stretch = max(0.0, self.stretch + dt
                                       - (now - self.away_from))
                self.away_screen_min = self._screen_min()
                self.mode = Mode.AWAY
                self.interrupted = None
                return [Effect.HIDE_POPUP]
        elif self.mode == Mode.AWAY:
            if idle_sec < away_sec and not locked:
                self._log(now, "Away", "", max(0, now - self.away_from),
                          self.away_screen_min)
                self._enter_work(now, reset_stretch=True)
            return []
        if self.mode in _SCREEN:
            self.stretch += dt
        if self.mode in _COUNTDOWN:
            self.left -= dt
        effects: list[Effect] = []
        overdue = self.stretch >= self.config.overdue_sec
        if self.mode in (Mode.WORK, Mode.SNOOZED, Mode.DUE):
            ended = self.mode == Mode.DUE or self.left <= 0
            if overdue and (ended or not self.overdue_logged):
                # Fires mid-countdown (remember it) or when a countdown ends.
                if not ended:
                    self.interrupted = (self.mode, self.left)
                if not self.overdue_logged:
                    self._log(now, "Overdue", "", 0, self._screen_min())
                    self.overdue_logged = True
                self.mode = Mode.OVERDUE
                self.overdue_next = now + self.config.overdue_repeat_sec
                effects += [Effect.SHOW_POPUP, Effect.BEEP_OVERDUE]
            elif self.mode != Mode.DUE and self.left <= 0:
                self.mode = Mode.DUE
                effects += [Effect.SHOW_POPUP, Effect.BEEP_NORMAL]
        elif self.mode == Mode.OVERDUE and now >= self.overdue_next:
            self.overdue_next = now + self.config.overdue_repeat_sec
            effects += [Effect.BEEP_OVERDUE, Effect.RAISE_POPUP]
        elif self.mode == Mode.PAUSED and self.left <= 0:
            self._end_pause(now)
            effects += [Effect.BEEP_SOFT]
        elif self.mode == Mode.BREAK and self.left <= 0:
            self._log(now, "Break", "auto", now - self.break_started,
                      self.break_screen_min)
            self._enter_work(now, reset_stretch=True)
            effects += [Effect.BEEP_SOFT, Effect.HIDE_POPUP]
        return effects

    def take_break(self, now: float) -> list[Effect]:
        self._require(Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED)
        self.break_screen_min = self._screen_min()
        self.break_started = now
        self.mode = Mode.BREAK
        self.left = float(self.config.break_sec)
        self.stretch = 0.0
        self.overdue_logged = False
        self.interrupted = None
        self.last_tick = now
        return [Effect.HIDE_POPUP]

    def start_next(self, now: float) -> list[Effect]:
        self._require(Mode.BREAK)
        self._log(now, "Break", "clicked", now - self.break_started,
                  self.break_screen_min)
        self._enter_work(now, reset_stretch=True)
        return [Effect.HIDE_POPUP]

    def snooze(self, now: float, minutes: int) -> list[Effect]:
        self._require(Mode.DUE)
        if minutes not in SNOOZE_OPTIONS:
            raise ValueError(f"snooze must be one of {SNOOZE_OPTIONS}")
        self._log(now, "Snooze", str(minutes), 0, self._screen_min())
        self.mode = Mode.SNOOZED
        self.left = float(minutes * self.config.minute)
        self.last_tick = now
        return [Effect.HIDE_POPUP]

    def skip(self, now: float) -> list[Effect]:
        self._require(Mode.DUE, Mode.OVERDUE)
        self._log(now, "Skip", "", 0, self._screen_min())
        resume = self.interrupted if self.mode == Mode.OVERDUE else None
        self._enter_work(now, reset_stretch=False)  # screen time carries on
        if resume:
            self.mode, self.left = resume  # finish the remaining minutes
        return [Effect.HIDE_POPUP]

    def pause(self, now: float, kind: str, minutes: int) -> list[Effect]:
        self._require(Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED,
                      Mode.BREAK)
        if kind not in ("Meeting", "Lunch"):
            raise ValueError("kind must be Meeting or Lunch")
        if not 1 <= minutes <= PAUSE_MAX_MIN:
            raise ValueError(f"minutes must be 1 to {PAUSE_MAX_MIN}")
        if self.mode == Mode.BREAK:
            self._log(now, "Break", "clicked", now - self.break_started,
                      self.break_screen_min)
        self.pause_screen_min = self._screen_min()
        self.pause_kind = kind
        self.pause_minutes = minutes
        self.pause_started = now
        self.mode = Mode.PAUSED
        self.left = float(minutes * self.config.minute)
        self.stretch = 0.0
        self.overdue_logged = False
        self.interrupted = None
        self.last_tick = now
        return [Effect.HIDE_POPUP]

    def resume_now(self, now: float) -> list[Effect]:
        self._require(Mode.PAUSED)
        self._end_pause(now)
        return []

    def _end_pause(self, now: float) -> None:
        self._log(now, "Pause", f"{self.pause_kind} {self.pause_minutes}",
                  max(0, now - self.pause_started), self.pause_screen_min)
        self._enter_work(now, reset_stretch=True)


# ---------------------------------------------------------------- statistics

COLOR_HEX = {"grey": "#ebedf0", "light_green": "#9be9a8", "dark_green": "#30a14e",
             "light_red": "#ffb3b3", "dark_red": "#d73a49"}
COLOR_WORDS = {"grey": "no data (grey)", "dark_green": "dark green (great)",
               "light_green": "light green (good)", "light_red": "light red (could be better)",
               "dark_red": "dark red (many skipped breaks)"}
GREEN_COLORS = ("dark_green", "light_green")


@dataclass
class DayStats:
    breaks: int = 0
    skips: int = 0
    snoozes: int = 0
    overdue: int = 0
    away_min: int = 0
    paused_min: int = 0
    screen_min: int = 0
    longest_min: int = 0
    start: "time | None" = None
    end: "time | None" = None
    rate: "float | None" = None
    color: str = "grey"


def day_color(rate: "float | None") -> str:
    if rate is None:
        return "grey"
    if rate >= GREEN_DARK:
        return "dark_green"
    if rate >= GREEN_LIGHT:
        return "light_green"
    if rate >= RED_LIGHT:
        return "light_red"
    return "dark_red"


def _stats_for_day_rows(day_rows: list, live_screen_min: int = 0) -> DayStats:
    s = DayStats(longest_min=live_screen_min)
    paused_sec = away_sec = 0
    for r in day_rows:
        ev = r.event
        if ev == "Break":
            s.breaks += 1
        elif ev == "Skip":
            s.skips += 1
        elif ev == "Snooze":
            s.snoozes += 1
        elif ev == "Overdue":
            s.overdue += 1
        elif ev == "DayStart" and s.start is None:
            s.start = r.time.time()
        elif ev == "DayEnd":
            s.end = r.time.time()
        if ev == "Pause":
            paused_sec += r.seconds
        elif ev == "Away":
            away_sec += r.seconds
        if ev in ("Break", "Pause", "Away", "DayEnd", "Quit"):
            s.screen_min += r.screen_min
        s.longest_min = max(s.longest_min, r.screen_min)
    s.paused_min = paused_sec // 60
    s.away_min = away_sec // 60
    total = s.breaks + s.skips
    s.rate = s.breaks / total if total else None
    s.color = day_color(s.rate)
    return s


def day_stats(rows: list, day: date, live_screen_min: int = 0) -> DayStats:
    return _stats_for_day_rows([r for r in rows if r.time.date() == day],
                               live_screen_min)


def _group_by_day(rows: list) -> dict:
    by_day: dict = {}
    for r in rows:
        by_day.setdefault(r.time.date(), []).append(r)
    return by_day


def _streaks_from_colors(colors: list) -> tuple:
    """colors: day colors in date order; grey days are ignored entirely."""
    best = run = 0
    for c in colors:
        if c == "grey":
            continue
        run = run + 1 if c in GREEN_COLORS else 0
        best = max(best, run)
    return run, best


def streaks(rows: list, today: date) -> tuple:
    """Return (current, best) green-day streaks; grey days neither break nor
    extend a streak, red days break it."""
    by_day = _group_by_day(rows)
    colors = [_stats_for_day_rows(by_day[d]).color
              for d in sorted(by_day) if d <= today]
    return _streaks_from_colors(colors)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _counts_text(s: DayStats) -> str:
    return (f"{_plural(s.breaks, 'break')}, {_plural(s.skips, 'skip')}, "
            f"{_plural(s.snoozes, 'snooze')}, {s.overdue} overdue")


def _workday_length(s: DayStats) -> "str | None":
    """'H h MM min' from start to end, or None when either is unknown."""
    if s.start is None or s.end is None:
        return None
    minutes = max(0, (s.end.hour * 60 + s.end.minute)
                  - (s.start.hour * 60 + s.start.minute))
    return f"{minutes // 60} h {minutes % 60:02d} min"


def format_summary(stats: DayStats) -> str:
    start = stats.start.strftime("%H:%M") if stats.start else "unknown"
    end = stats.end.strftime("%H:%M") if stats.end else "still going"
    length = _workday_length(stats)
    return "\n".join([
        f"Started at: {start}",
        f"Ended at: {end}",
        *([f"Workday: {length}"] if length else []),
        f"Breaks: {_plural(stats.breaks, 'break')}",
        f"Skipped: {_plural(stats.skips, 'skip')}",
        f"Snoozed: {_plural(stats.snoozes, 'snooze')}",
        f"Overdue alerts: {stats.overdue}",
        f"Away from the computer: {stats.away_min} min",
        f"Paused: {stats.paused_min} min",
        f"Longest stretch without a break: {stats.longest_min} min",
        f"Today: {COLOR_WORDS[stats.color]}",
    ])


def _day_title(day: date, s: DayStats) -> str:
    start = s.start.strftime("%H:%M") if s.start else ""
    end = s.end.strftime("%H:%M") if s.end else ""
    length = _workday_length(s)
    if length:
        end += f" ({length})"
    return (f"{day.isoformat()} \u00b7 {start}\u2013{end} \u00b7 {_counts_text(s)} "
            f"\u00b7 {s.screen_min} min on screen")


def build_dashboard(rows: list, today: date) -> str:
    by_day = _group_by_day(rows)
    first = today - timedelta(days=today.weekday() + 52 * 7)
    n_days = (today - first).days + 1
    cells, labels = [], []
    totals = DayStats()
    last_month = None
    for i in range(n_days):
        day = first + timedelta(days=i)
        s = _stats_for_day_rows(by_day.get(day, []))
        for f in ("breaks", "skips", "snoozes", "overdue"):
            setattr(totals, f, getattr(totals, f) + getattr(s, f))
        if day.weekday() == 0 and day.month != last_month:
            labels.append(f'<span style="grid-column:{i // 7 + 1}">'
                          f'{day.strftime("%b")}</span>')
            last_month = day.month
        title = html.escape(_day_title(day, s), quote=True)
        cells.append(f'<div class="day c-{s.color}" title="{title}"></div>')
    cur, best = streaks(rows, today)
    legend = "".join(f'<div class="sw c-{c}"></div>'
                     for c in ("grey", "dark_red", "light_red", "light_green", "dark_green"))
    css_colors = "\n".join(f".c-{k}{{background:{v}}}" for k, v in COLOR_HEX.items())
    total_rate = (f"{100 * totals.breaks // (totals.breaks + totals.skips)}%"
                  if totals.breaks + totals.skips else "n/a")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>EyeBreak dashboard</title>
<style>
body{{background:#fff;color:#24292f;font-family:-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;margin:24px;font-size:14px}}
h1{{font-size:20px;margin:0 0 16px}}
.card{{border:1px solid #d0d7de;border-radius:6px;padding:16px;display:inline-block;max-width:100%;overflow-x:auto}}
.wrap{{display:grid;grid-template-columns:30px auto;column-gap:4px}}
.months{{display:grid;grid-template-columns:repeat(53,12px);column-gap:3px;font-size:11px;height:16px;color:#57606a}}
.rows{{display:grid;grid-template-rows:repeat(7,12px);row-gap:3px;font-size:10px;color:#57606a;line-height:12px}}
.grid{{display:grid;grid-template-rows:repeat(7,12px);grid-auto-flow:column;grid-auto-columns:12px;gap:3px}}
.day,.sw{{width:12px;height:12px;border-radius:2px}}
{css_colors}
.legend{{display:flex;align-items:center;gap:3px;margin-top:12px;font-size:11px;color:#57606a;justify-content:flex-end}}
.legend span{{margin:0 4px}}
.stats{{margin-top:16px;display:flex;flex-wrap:wrap;gap:24px}}
.stats div b{{display:block;font-size:20px}}
</style></head><body>
<h1>EyeBreak dashboard</h1>
<div class="card">
<div class="wrap">
<div></div><div class="months">{"".join(labels)}</div>
<div class="rows"><span style="grid-row:1">Mon</span><span style="grid-row:3">Wed</span><span style="grid-row:5">Fri</span></div>
<div class="grid">{"".join(cells)}</div>
</div>
<div class="legend"><span>Skipped</span>{legend}<span>Took breaks</span></div>
</div>
<div class="stats">
<div><b>{totals.breaks}</b>breaks taken</div>
<div><b>{totals.skips}</b>skipped</div>
<div><b>{totals.snoozes}</b>snoozed</div>
<div><b>{totals.overdue}</b>overdue alerts</div>
<div><b>{total_rate}</b>break rate</div>
<div><b>{cur}</b>current streak (days)</div>
<div><b>{best}</b>best streak (days)</div>
</div>
</body></html>
"""


def write_dashboard(path: Path, rows: list, today: date) -> Path:
    path = Path(path)
    path.write_text(build_dashboard(rows, today), encoding="utf-8")
    return path


# ---------------------------------------------------------------- settings

DEFAULT_SETTINGS = {"x": None, "y": None, "startup": True}
STARTUP_FILENAME = "EyeBreak.cmd"


def load_settings(path: Path) -> dict:
    """Defaults merged with the file; any problem gives the defaults."""
    settings = dict(DEFAULT_SETTINGS)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if not isinstance(data, dict):
        return settings
    for key, value in data.items():
        if key in ("x", "y"):
            if value is None or (isinstance(value, int) and not isinstance(value, bool)):
                settings[key] = value
        elif key == "startup":
            if isinstance(value, bool):
                settings[key] = value
        else:
            settings[key] = value
    return settings


def save_settings(path: Path, settings: dict) -> None:
    """Atomic write: temp file in the same folder, then os.replace."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(settings), encoding="utf-8")
    os.replace(tmp, path)


MAX_EPOCH = 4102444800  # year 2100: later saved times are junk


def load_state(path: Path) -> dict:
    """Saved last_activity (float) and screen_min (int); {} on any problem,
    and any key of the wrong type is left out."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    state = {}
    v = data.get("last_activity")
    if (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) and 0 < v < MAX_EPOCH):
        state["last_activity"] = float(v)
    v = data.get("screen_min")
    if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 1440:
        state["screen_min"] = v
    return state


def save_state(path: Path, state: dict) -> None:
    """Atomic write, like save_settings."""
    save_settings(path, state)


def clamp_position(x, y, win_w, win_h, screen_w, screen_h, margin=16,
                   left=0, top=0):
    """Keep the whole window inside the area (left, top)-(screen_w, screen_h)
    (right and bottom edges, so a monitor left of the primary has negative
    left); None gives the bottom-right default of that area."""
    if x is None or y is None:
        return (max(left, screen_w - win_w - margin),
                max(top, screen_h - win_h - margin - 40))
    x = max(left, min(int(x), screen_w - win_w))
    y = max(top, min(int(y), screen_h - win_h))
    return (x, y)


def startup_cmd_text(pythonw: str, script: str) -> str:
    return '@start "" "' + pythonw + '" "' + script + '"\r\n'


def set_startup(enabled: bool, startup_dir: Path, pythonw: str, script: str) -> None:
    target = Path(startup_dir) / STARTUP_FILENAME
    if enabled:
        with open(target, "w", encoding="utf-8", newline="") as f:
            f.write(startup_cmd_text(pythonw, script))
    else:
        try:
            target.unlink()
        except FileNotFoundError:
            pass
