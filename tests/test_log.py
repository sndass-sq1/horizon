import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from eyebreak_core import Config, CsvLog, Row

HEADER_LINE = "Time,Event,Detail,Seconds,ScreenMinutesBefore"


def row(n=0):
    return Row(datetime(2026, 11, 27, 9, 0, n), "Snooze", "5", 0, 20)


class CsvLogTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "log.csv"
        self.log = CsvLog(self.path)

    def lines(self):
        return self.path.read_text(encoding="utf-8").splitlines()

    def test_creates_file_with_header(self):
        self.log.append(row())
        self.assertEqual(self.lines()[0], HEADER_LINE)

    def test_round_trip(self):
        r = Row(datetime(2026, 11, 27, 9, 0, 5), "Snooze", "5", 0, 20)
        self.log.append(r)
        self.assertEqual(self.log.read_all(), [r])
        self.assertEqual(self.lines()[1], "2026-11-27 09:00:05,Snooze,5,0,20")

    def test_append_does_not_rewrite_header(self):
        for n in range(3):
            self.log.append(row(n))
        lines = self.lines()
        self.assertEqual(lines.count(HEADER_LINE), 1)
        self.assertEqual(len(lines), 4)

    def test_append_retries_when_file_locked(self):
        calls = []

        def locked_open(*a, **kw):
            calls.append(a)
            raise PermissionError("locked")

        with mock.patch("builtins.open", locked_open):
            self.log.append(row(1))  # must not raise
        self.assertTrue(calls)
        self.log.append(row(2))
        self.assertEqual(self.log.read_all(), [row(1), row(2)])

    def test_read_skips_bad_lines(self):
        self.path.write_text(
            HEADER_LINE + "\n"
            "2026-11-27 09:00:05,Snooze,5,0,20\n"
            "\n"
            "not-a-date,Break,,1,2\n"
            "2026-11-27 10:00:00,Break\n"
            "2026-11-27 10:00:00,Break,clicked,abc,0\n",
            encoding="utf-8",
        )
        self.assertEqual(self.log.read_all(), [row(5)])

    def test_read_survives_undecodable_bytes(self):
        self.path.write_bytes(
            (HEADER_LINE + "\n2026-11-27 09:00:05,Snooze,5,0,20\n").encode()
            + b"2026-11-27 10:00:00,Break,\xff\xfe,1,2\n"
            + b"2026-11-27 10:01:00,Br\x00eak,x,1,2\n"
            + b"\xff\xfe garbage\n"
            + "2026-11-27 11:00:00,Break,ok,1,2\n".encode())
        got = self.log.read_all()
        self.assertEqual(got[0], row(5))
        self.assertEqual(got[-1].detail, "ok")

    def test_append_adds_missing_trailing_newline(self):
        self.path.write_text(HEADER_LINE + "\n2026-11-27 09:00:05,Snooze,5,0,20",
                             encoding="utf-8")
        self.log.append(row(6))
        self.assertEqual(self.lines()[1:], ["2026-11-27 09:00:05,Snooze,5,0,20",
                                            "2026-11-27 09:00:06,Snooze,5,0,20"])
        self.assertEqual(self.log.read_all(), [row(5), row(6)])

    def test_read_missing_file_is_empty(self):
        self.assertEqual(self.log.read_all(), [])


class ConfigTests(unittest.TestCase):
    def test_config_fast(self):
        self.assertEqual(Config().work_sec, 1200)
        self.assertEqual(Config.fast().work_sec, 20)
        self.assertEqual(Config.fast().overdue_repeat_sec, 1)


if __name__ == "__main__":
    unittest.main()
