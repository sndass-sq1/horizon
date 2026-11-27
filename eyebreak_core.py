"""EyeBreak core logic: no UI, no Windows-only imports."""
import csv
from dataclasses import dataclass
from datetime import datetime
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
