"""EyeBreak core logic: no UI, no Windows-only imports."""
import csv
from dataclasses import dataclass
from datetime import date, datetime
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
            with open(self.path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f, lineterminator="\n")
                if need_header:
                    w.writerow(HEADER)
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

    # -- public API ----------------------------------------------------
    def start_working(self, now: float) -> None:
        """Fresh WORK session with no screen time accumulated; logs nothing."""
        self.day = datetime.fromtimestamp(now).date()
        self.last_activity = now
        self._enter_work(now, reset_stretch=True)

    def begin(self, now: float, rows: "list[Row]") -> list[Effect]:
        """Called once per launch with the existing log (spec 5.4)."""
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
            self.log.append(Row(end, "DayEnd", "auto", 0, 0))
        self._log(now, "DayStart")
        self.start_working(now)
        return [Effect.HIDE_POPUP]

    def end_day(self, now: float) -> list[Effect]:
        self._require(Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED,
                      Mode.BREAK, Mode.PAUSED, Mode.AWAY)
        self._close_open(now, include_away=True)
        self._log(now, "DayEnd", "manual", 0, self._screen_min())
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
        if fresh and (dt < away_sec or self.mode in (Mode.BREAK, Mode.PAUSED)):
            self.last_activity = now - idle_sec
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
                self.away_from = now if locked else now - idle_sec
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
