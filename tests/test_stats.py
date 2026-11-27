import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from eyebreak_core import (Row, build_dashboard, day_color, day_stats,
                           format_summary, streaks, write_dashboard)

D = date(2026, 11, 27)


def at(day, h, m=0):
    return datetime(day.year, day.month, day.day, h, m)


def green_day(day):
    return [Row(at(day, 10), "Break", "clicked", 300, 20)]


def red_day(day):
    return [Row(at(day, 10), "Skip", "", 0, 20)]


class StatsTest(unittest.TestCase):
    def test_day_color_thresholds(self):
        cases = [(None, "grey"), (1.0, "dark_green"), (0.8, "dark_green"),
                 (0.79, "light_green"), (0.6, "light_green"),
                 (0.59, "light_red"), (0.4, "light_red"), (0.39, "dark_red")]
        for rate, color in cases:
            self.assertEqual(day_color(rate), color, rate)

    def test_day_stats_counts(self):
        rows = [
            Row(at(D, 8, 52), "DayStart"),
            Row(at(D, 9), "Snooze", "3"),
            Row(at(D, 9, 20), "Break", "clicked", 300, 20),
            Row(at(D, 10), "Skip", "", 0, 20),
            Row(at(D, 10, 20), "Overdue", "", 0, 40),
            Row(at(D, 11), "Break", "auto", 900, 40),
            Row(at(D, 12), "Pause", "Meeting 30", 1800, 10),
            Row(at(D, 13), "Away", "", 600, 5),
            Row(at(D, 18, 10), "DayEnd", "manual", 0, 7),
            Row(at(D - timedelta(days=1), 9), "Break", "clicked", 300, 99),
        ]
        s = day_stats(rows, D)
        self.assertEqual((s.breaks, s.skips, s.snoozes, s.overdue), (2, 1, 1, 1))
        self.assertAlmostEqual(s.rate, 2 / 3)
        self.assertEqual(s.color, "light_green")
        self.assertEqual((s.paused_min, s.away_min), (30, 10))
        self.assertEqual(s.screen_min, 82)
        self.assertEqual(s.longest_min, 40)
        self.assertEqual(s.start.strftime("%H:%M"), "08:52")
        self.assertEqual(s.end.strftime("%H:%M"), "18:10")
        self.assertEqual(day_stats(rows, D, live_screen_min=55).longest_min, 55)

    def test_day_without_prompts_is_grey(self):
        rows = [Row(at(D, 8), "DayStart"), Row(at(D, 9), "Pause", "Lunch 30", 1800, 5)]
        s = day_stats(rows, D)
        self.assertIsNone(s.rate)
        self.assertEqual(s.color, "grey")
        self.assertIsNone(s.end)

    def test_streaks_skip_grey_days(self):
        d = lambda n: D - timedelta(days=n)
        rows = green_day(d(5)) + green_day(d(4)) + green_day(d(2))
        self.assertEqual(streaks(rows, D), (3, 3))
        rows = red_day(d(6)) + rows
        self.assertEqual(streaks(rows, D), (3, 3))

    def test_streak_broken_by_red_and_best_kept(self):
        d = lambda n: D - timedelta(days=n)
        rows = (green_day(d(9)) + green_day(d(8)) + green_day(d(7))
                + red_day(d(3)) + green_day(d(1)))
        self.assertEqual(streaks(rows, D), (1, 3))
        self.assertEqual(streaks([], D), (0, 0))
        self.assertEqual(streaks(red_day(D), D), (0, 0))

    def test_dashboard_grid_and_offline(self):
        rows = [Row(at(D, 8, 52), "DayStart"), Row(at(D, 9), "Break", "clicked", 300, 20),
                Row(at(D, 10), "Skip", "", 0, 20)]
        html = build_dashboard(rows, D)
        self.assertEqual(html.count('class="day '), 52 * 7 + 5)
        for bad in ("http://", "https://", "src="):
            self.assertNotIn(bad, html)
        self.assertIn("<title>EyeBreak dashboard</title>", html)
        self.assertIn('class="day c-light_red" title="2026-11-27 · 08:52–', html)
        self.assertIn("1 break, 1 skip", html)

    def test_dashboard_with_empty_log(self):
        html = build_dashboard([], D)
        self.assertEqual(html.count('class="day c-grey"'), 52 * 7 + 5)

    def test_dashboard_streaks_match_streaks_over_long_history(self):
        rows = []
        for n in range(0, 500):
            rows += green_day(D - timedelta(days=n))
        cur, best = streaks(rows, D)
        self.assertEqual((cur, best), (500, 500))
        html = build_dashboard(rows, D)
        self.assertIn("<b>500</b>current streak", html)
        self.assertIn("<b>500</b>best streak", html)

    def test_write_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = write_dashboard(Path(tmp) / "d.html", [], D)
            self.assertIn("EyeBreak dashboard", p.read_text(encoding="utf-8"))

    def test_format_summary_mentions_key_numbers(self):
        rows = [Row(at(D, 8, 52), "DayStart"),
                Row(at(D, 9), "Break", "clicked", 300, 20),
                Row(at(D, 10), "Break", "clicked", 300, 20),
                Row(at(D, 11), "Skip", "", 0, 20)]
        text = format_summary(day_stats(rows, D))
        self.assertIn("08:52", text)
        self.assertIn("2 breaks", text)
        self.assertIn("\nSkipped: 1 skip\n", text)
        self.assertIn("still going", text)
        self.assertNotIn("Workday:", text)

    def test_workday_length_in_summary_and_tooltip(self):
        rows = [Row(at(D, 8, 52), "DayStart"),
                Row(at(D, 10), "Break", "clicked", 300, 20),
                Row(at(D, 18, 10), "DayEnd", "manual", 0, 5)]
        text = format_summary(day_stats(rows, D))
        self.assertIn("\nWorkday: 9 h 18 min\n", text)
        html = build_dashboard(rows, D)
        self.assertIn("08:52\u201318:10 (9 h 18 min)", html)
        rows[-1] = Row(at(D, 9, 0), "DayEnd", "manual", 0, 5)
        self.assertIn("Workday: 0 h 08 min", format_summary(day_stats(rows, D)))


if __name__ == "__main__":
    unittest.main()
