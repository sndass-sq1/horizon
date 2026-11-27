import unittest
from datetime import datetime, timedelta

from eyebreak_core import (Config, Effect, Engine, Mode, Row, day_stats,
                           default_pause_kind, parse_pause_minutes)

T0 = datetime(2026, 11, 27, 9, 0).timestamp()


def t(minutes):
    return T0 + minutes * 60


class FakeLog:
    def __init__(self):
        self.rows = []

    def append(self, row):
        self.rows.append(row)


def run(engine, start, end, step=1):
    """Tick from start (exclusive) to end (inclusive); return all effects."""
    effects = []
    now = start
    while now < end:
        now = min(now + step, end)
        effects += engine.tick(now)
    return effects


class EngineCycleTest(unittest.TestCase):
    def setUp(self):
        self.log = FakeLog()
        self.engine = Engine(Config(), self.log)
        self.engine.start_working(t(0))

    def to_due(self):
        run(self.engine, t(0), t(20), step=5)
        self.assertEqual(self.engine.mode, Mode.DUE)

    def test_work_counts_down_and_pops_up_at_20_min(self):
        self.assertAlmostEqual(self.engine.view().seconds_left, 1200)
        self.assertEqual(self.engine.view().color, "grey")
        effects = run(self.engine, t(0), t(20))
        self.assertEqual(self.engine.mode, Mode.DUE)
        self.assertIn(Effect.SHOW_POPUP, effects)
        self.assertIn(Effect.BEEP_NORMAL, effects)
        self.assertEqual(self.engine.view().color, "yellow")

    def test_work_label(self):
        run(self.engine, t(0), t(0) + 328)
        self.assertEqual(self.engine.view().label, "14:32")

    def test_take_break_starts_15_min_break(self):
        self.to_due()
        self.engine.take_break(t(20))
        v = self.engine.view()
        self.assertEqual(self.engine.mode, Mode.BREAK)
        self.assertEqual(v.seconds_left, 900)
        self.assertEqual(v.color, "green")
        self.assertEqual(self.engine.stretch, 0)

    def test_start_next_logs_clicked_break(self):
        self.to_due()
        self.engine.take_break(t(20))
        effects = self.engine.start_next(t(20) + 360)
        self.assertEqual(self.log.rows, [Row(
            datetime.fromtimestamp(t(20) + 360), "Break", "clicked", 360, 20)])
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertEqual(self.engine.view().seconds_left, 1200)
        self.assertEqual(self.engine.stretch, 0)
        self.assertIn(Effect.HIDE_POPUP, effects)

    def test_break_auto_ends_after_15_min(self):
        self.to_due()
        self.engine.take_break(t(20))
        effects = run(self.engine, t(20), t(35), step=5)
        self.assertEqual(self.log.rows, [Row(
            datetime.fromtimestamp(t(35)), "Break", "auto", 900, 20)])
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertEqual(self.engine.view().seconds_left, 1200)
        self.assertIn(Effect.BEEP_SOFT, effects)
        self.assertIn(Effect.HIDE_POPUP, effects)

    def test_snooze_3_and_5(self):
        now = t(20)
        self.to_due()
        for minutes in (5, 3):
            self.log.rows.clear()
            effects = self.engine.snooze(now, minutes)
            self.assertEqual(self.log.rows[0].event, "Snooze")
            self.assertEqual(self.log.rows[0].detail, str(minutes))
            self.assertEqual(self.engine.mode, Mode.SNOOZED)
            self.assertEqual(self.engine.view().seconds_left, minutes * 60)
            self.assertEqual(self.engine.view().color, "yellow")
            self.assertIn(Effect.HIDE_POPUP, effects)
            effects = run(self.engine, now, now + minutes * 60)
            now += minutes * 60
            self.assertEqual(self.engine.mode, Mode.DUE)
            self.assertIn(Effect.SHOW_POPUP, effects)
            self.assertIn(Effect.BEEP_NORMAL, effects)

    def test_snooze_label(self):
        self.to_due()
        self.engine.snooze(t(20), 3)
        run(self.engine, t(20), t(20) + 50)
        self.assertEqual(self.engine.view().label, "Snoozed 02:10")

    def test_snooze_bad_minutes_raises(self):
        self.to_due()
        with self.assertRaises(ValueError):
            self.engine.snooze(t(20), 4)

    def test_skip_starts_fresh_session_without_reset(self):
        self.to_due()
        effects = self.engine.skip(t(20))
        self.assertEqual(self.log.rows[0].event, "Skip")
        self.assertEqual(self.log.rows[0].screen_min, 20)
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertEqual(self.engine.view().seconds_left, 1200)
        self.assertEqual(self.engine.stretch, 1200)
        self.assertIn(Effect.HIDE_POPUP, effects)

    def test_take_break_from_work_is_break_now(self):
        run(self.engine, t(0), t(5), step=5)
        self.engine.take_break(t(5))
        self.assertEqual(self.engine.mode, Mode.BREAK)

    def test_stretch_keeps_counting_while_snoozed(self):
        self.to_due()
        self.engine.snooze(t(20), 5)
        run(self.engine, t(20), t(25), step=5)
        self.assertEqual(self.engine.stretch, 25 * 60)

    def test_labels(self):
        self.assertEqual(self.engine.view().label, "20:00")
        self.to_due()
        self.assertEqual(self.engine.view().label, "Break due")
        self.engine.take_break(t(20))
        run(self.engine, t(20), t(20) + 475, step=5)
        self.assertEqual(self.engine.view().label, "Break 07:05")

    def test_wrong_mode_raises(self):
        for call in (lambda: self.engine.start_next(t(0)),
                     lambda: self.engine.snooze(t(0), 5),
                     lambda: self.engine.skip(t(0))):
            with self.assertRaises(ValueError):
                call()
        self.engine.take_break(t(0))
        with self.assertRaises(ValueError):
            self.engine.take_break(t(0))


class EngineOverdueTest(unittest.TestCase):
    def setUp(self):
        self.log = FakeLog()
        self.engine = Engine(Config(), self.log)
        self.engine.start_working(t(0))

    def to_overdue(self):
        """20 min work, snooze 5, skip at 25, then overdue fires at 40."""
        run(self.engine, t(0), t(20), step=5)
        self.engine.snooze(t(20), 5)
        run(self.engine, t(20), t(25), step=5)
        self.assertEqual(self.engine.mode, Mode.DUE)
        self.engine.skip(t(25))
        self.assertEqual(self.engine.mode, Mode.WORK)
        return run(self.engine, t(25), t(40), step=5)

    def overdue_rows(self):
        return [r for r in self.log.rows if r.event == "Overdue"]

    def test_overdue_fires_mid_session(self):
        effects = self.to_overdue()
        self.assertEqual(self.engine.mode, Mode.OVERDUE)
        self.assertEqual(self.engine.stretch, 2400)
        self.assertIn(Effect.SHOW_POPUP, effects)
        self.assertIn(Effect.BEEP_OVERDUE, effects)
        rows = self.overdue_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].screen_min, 40)
        self.assertEqual(rows[0].seconds, 0)
        v = self.engine.view()
        self.assertAlmostEqual(v.skip_left, 300)
        self.assertEqual(v.color, "red")
        self.assertEqual(v.label, "Overdue 40m")

    def test_overdue_repeats_every_minute(self):
        self.to_overdue()
        effects = run(self.engine, t(40), t(40) + 59)
        self.assertNotIn(Effect.BEEP_OVERDUE, effects)
        self.assertNotIn(Effect.RAISE_POPUP, effects)
        effects = self.engine.tick(t(40) + 60)
        self.assertIn(Effect.BEEP_OVERDUE, effects)
        self.assertIn(Effect.RAISE_POPUP, effects)
        effects = run(self.engine, t(40) + 60, t(40) + 119)
        self.assertEqual(effects, [])
        self.assertIn(Effect.BEEP_OVERDUE, self.engine.tick(t(40) + 120))

    def test_overdue_has_no_snooze(self):
        self.to_overdue()
        with self.assertRaises(ValueError):
            self.engine.snooze(t(40), 5)

    def test_skip_while_overdue_finishes_remaining_minutes(self):
        self.to_overdue()
        self.log.rows.clear()
        effects = self.engine.skip(t(40))
        self.assertEqual([r.event for r in self.log.rows], ["Skip"])
        self.assertIn(Effect.HIDE_POPUP, effects)
        v = self.engine.view()
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertAlmostEqual(v.seconds_left, 300)
        self.assertEqual(v.color, "red")
        self.assertIsNone(v.skip_left)
        effects = run(self.engine, t(40), t(45), step=5)
        self.assertEqual(self.engine.mode, Mode.OVERDUE)
        self.assertIn(Effect.SHOW_POPUP, effects)
        self.assertIn(Effect.BEEP_OVERDUE, effects)
        self.assertEqual([r.event for r in self.log.rows], ["Skip"])

    def test_only_one_overdue_row_per_stretch(self):
        self.to_overdue()
        self.engine.skip(t(40))
        run(self.engine, t(40), t(45), step=5)
        self.assertEqual(len(self.overdue_rows()), 1)

    def test_overdue_from_open_popup_then_skip_starts_fresh(self):
        run(self.engine, t(0), t(20), step=5)
        self.assertEqual(self.engine.mode, Mode.DUE)
        run(self.engine, t(20), t(40), step=5)
        self.assertEqual(self.engine.mode, Mode.OVERDUE)
        self.assertIsNone(self.engine.view().skip_left)
        self.engine.skip(t(40))
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertEqual(self.engine.view().seconds_left, 1200)

    def test_break_clears_overdue(self):
        self.to_overdue()
        self.engine.take_break(t(40))
        self.engine.start_next(t(41))
        self.assertEqual(self.engine.stretch, 0)
        self.assertEqual(self.engine.view().color, "grey")
        effects = run(self.engine, t(41), t(61), step=5)
        self.assertEqual(self.engine.mode, Mode.DUE)
        self.assertNotIn(Effect.BEEP_OVERDUE, effects)
        self.assertEqual(len(self.overdue_rows()), 1)


class EnginePauseAwayTest(unittest.TestCase):
    def setUp(self):
        self.log = FakeLog()
        self.engine = Engine(Config(), self.log)
        self.engine.start_working(t(0))

    def rows(self, event):
        return [r for r in self.log.rows if r.event == event]

    def to_overdue(self):
        run(self.engine, t(0), t(20), step=5)
        self.engine.snooze(t(20), 5)
        run(self.engine, t(20), t(25), step=5)
        self.engine.skip(t(25))
        run(self.engine, t(25), t(40), step=5)
        self.assertEqual(self.engine.mode, Mode.OVERDUE)

    def test_pause_meeting_custom_minutes(self):
        run(self.engine, t(0), t(10), step=60)
        effects = self.engine.pause(t(10), "Meeting", 45)
        v = self.engine.view()
        self.assertEqual(self.engine.mode, Mode.PAUSED)
        self.assertEqual(v.seconds_left, 2700)
        self.assertEqual(v.color, "blue")
        self.assertTrue(v.label.startswith("Meeting"))
        self.assertEqual(v.pause_kind, "Meeting")
        self.assertEqual(self.engine.stretch, 0)
        self.assertIn(Effect.HIDE_POPUP, effects)
        effects = run(self.engine, t(10), t(10) + 2700, step=60)
        (row,) = self.rows("Pause")
        self.assertEqual((row.detail, row.seconds, row.screen_min),
                         ("Meeting 45", 2700, 10))
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertEqual(self.engine.view().seconds_left, 1200)
        self.assertIn(Effect.BEEP_SOFT, effects)

    def test_pause_bad_args_raise(self):
        for kind, minutes in (("Nap", 10), ("Lunch", 0), ("Lunch", 481)):
            with self.assertRaises(ValueError):
                self.engine.pause(t(0), kind, minutes)
        self.assertEqual(self.engine.mode, Mode.WORK)

    def test_resume_now_logs_actual_length(self):
        self.engine.pause(t(0), "Lunch", 60)
        run(self.engine, t(0), t(20), step=60)
        effects = self.engine.resume_now(t(20))
        (row,) = self.rows("Pause")
        self.assertEqual((row.detail, row.seconds), ("Lunch 60", 1200))
        self.assertNotIn(Effect.BEEP_SOFT, effects)
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertEqual(self.engine.view().seconds_left, 1200)

    def test_resume_now_wrong_mode_raises(self):
        with self.assertRaises(ValueError):
            self.engine.resume_now(t(0))

    def test_pause_from_overdue_popup(self):
        self.to_overdue()
        effects = self.engine.pause(t(40), "Meeting", 30)
        self.assertEqual(self.engine.mode, Mode.PAUSED)
        self.assertIn(Effect.HIDE_POPUP, effects)
        effects = run(self.engine, t(40), t(69), step=60)
        self.assertEqual(effects, [])
        self.assertEqual(self.engine.mode, Mode.PAUSED)

    def test_pause_during_break_logs_break_first(self):
        self.engine.take_break(t(0))
        self.engine.pause(t(3), "Lunch", 30)
        self.assertEqual([(r.event, r.detail) for r in self.log.rows],
                         [("Break", "clicked")])
        self.assertEqual(self.log.rows[0].seconds, 180)
        self.assertEqual(self.engine.mode, Mode.PAUSED)

    def test_parse_pause_minutes(self):
        self.assertEqual(parse_pause_minutes(" 30 "), 30)
        self.assertEqual(parse_pause_minutes("1"), 1)
        self.assertEqual(parse_pause_minutes("480"), 480)
        for bad in ("abc", "", "0", "481", "45.5", "-5"):
            with self.assertRaises(ValueError, msg=bad):
                parse_pause_minutes(bad)

    def test_default_pause_kind(self):
        d = lambda h, m: datetime(2026, 11, 27, h, m)
        self.assertEqual(default_pause_kind(d(11, 59)), "Meeting")
        self.assertEqual(default_pause_kind(d(12, 0)), "Lunch")
        self.assertEqual(default_pause_kind(d(14, 59)), "Lunch")
        self.assertEqual(default_pause_kind(d(15, 0)), "Meeting")

    def test_idle_threshold_is_not_screen_time(self):
        # 12 min active, then no input until idle hits 5 min at minute 17.
        run(self.engine, t(0), t(12))
        for s in range(1, 301):
            self.engine.tick(t(12) + s, idle_sec=s)
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.assertEqual(self.engine.away_screen_min, 12)
        self.engine.tick(t(20), idle_sec=0)
        (row,) = self.rows("Away")
        self.assertEqual(row.screen_min, 12)

    def test_idle_5_min_goes_away_then_back(self):
        run(self.engine, t(0), t(17), step=60)
        effects = self.engine.tick(t(17), idle_sec=300)
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.assertIn(Effect.HIDE_POPUP, effects)
        self.engine.tick(t(18), idle_sec=360)  # still away
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.engine.tick(t(22), idle_sec=0)
        (row,) = self.rows("Away")
        self.assertEqual((row.seconds, row.screen_min), (600, 12))
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertEqual(self.engine.view().seconds_left, 1200)
        self.assertEqual(self.engine.stretch, 0)

    def test_locked_goes_away_immediately(self):
        self.engine.tick(t(1), idle_sec=2, locked=True)
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.engine.tick(t(2), idle_sec=0, locked=True)  # still locked
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.engine.tick(t(3), idle_sec=0)
        self.assertEqual(self.engine.mode, Mode.WORK)

    def test_away_closes_overdue_popup(self):
        self.to_overdue()
        effects = self.engine.tick(t(41), idle_sec=300)
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.assertIn(Effect.HIDE_POPUP, effects)
        self.engine.tick(t(45), idle_sec=0)
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertIsNone(self.engine.interrupted)
        self.assertEqual(self.engine.view().seconds_left, 1200)

    def test_idle_during_break_is_ignored(self):
        self.engine.take_break(t(0))
        self.engine.tick(t(1), idle_sec=600)
        self.assertEqual(self.engine.mode, Mode.BREAK)
        self.engine.tick(t(2), idle_sec=0, locked=True)
        self.assertEqual(self.engine.mode, Mode.BREAK)

    def test_idle_during_pause_is_ignored(self):
        self.engine.pause(t(0), "Meeting", 30)
        self.engine.tick(t(1), idle_sec=600, locked=True)
        self.assertEqual(self.engine.mode, Mode.PAUSED)

    def test_sleep_gap_counts_as_away(self):
        run(self.engine, t(0), t(5), step=60)
        self.engine.tick(t(125))
        (row,) = self.rows("Away")
        self.assertEqual(row.seconds, 7200)
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertEqual(self.engine.view().seconds_left, 1200)
        self.assertEqual(self.engine.stretch, 0)

    def test_sleep_then_lockscreen_logs_one_away_row(self):
        run(self.engine, t(0), t(5), step=60)
        self.engine.tick(t(125), idle_sec=0, locked=True)  # wake at lock screen
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.assertEqual(self.rows("Away"), [])
        self.engine.tick(t(130), idle_sec=0, locked=True)
        self.engine.tick(t(135), idle_sec=0)  # unlock
        (row,) = self.rows("Away")
        self.assertEqual(row.seconds, (135 - 5) * 60)
        self.assertEqual(self.engine.mode, Mode.WORK)

    def test_sleep_gap_during_break_runs_countdown(self):
        self.engine.take_break(t(0))
        self.engine.tick(t(120))
        self.assertEqual(self.rows("Away"), [])
        self.assertEqual(self.rows("Break")[0].detail, "auto")
        self.assertEqual(self.engine.mode, Mode.WORK)

    def test_away_after_auto_break_does_not_overlap_break(self):
        run(self.engine, t(0), t(20), step=5)
        self.engine.take_break(t(20))  # user walks off right after the click
        now = t(20)
        while now < t(45):
            now += 5
            self.engine.tick(now, idle_sec=now - t(20))
        self.engine.tick(now + 1, idle_sec=0)  # back after 25 min
        (brk,) = self.rows("Break")
        self.assertEqual((brk.detail, brk.seconds), ("auto", 900))
        (away,) = self.rows("Away")
        self.assertAlmostEqual(away.seconds, 600, delta=10)
        self.assertGreaterEqual(away.time - timedelta(seconds=away.seconds),
                                brk.time)

    def test_away_after_auto_pause_does_not_overlap_pause(self):
        self.engine.pause(t(0), "Lunch", 60)
        now = t(0)
        while now < t(70):
            now += 5
            self.engine.tick(now, idle_sec=now - t(0))
        self.engine.tick(now + 1, idle_sec=0)  # back after 70 min
        (pause,) = self.rows("Pause")
        self.assertEqual(pause.seconds, 3600)
        (away,) = self.rows("Away")
        self.assertAlmostEqual(away.seconds, 600, delta=10)

    def test_clock_going_backwards_is_ignored(self):
        run(self.engine, t(0), t(10), step=60)
        self.engine.tick(t(10) - 3600)
        self.assertEqual(self.engine.view().seconds_left, 600)


def dt(day, h, m=0):
    return datetime(2026, 11, day, h, m)


def ts(day, h, m=0):
    return dt(day, h, m).timestamp()


class EngineDayTest(unittest.TestCase):
    def setUp(self):
        self.log = FakeLog()
        self.engine = Engine(Config(), self.log)

    def events(self):
        return [(r.event, r.detail) for r in self.log.rows]

    def test_first_launch_logs_daystart(self):
        self.engine.begin(ts(27, 8, 50), [])
        self.assertEqual(self.events(), [("Start", ""), ("DayStart", "")])
        self.assertEqual(self.log.rows[1].time, dt(27, 8, 50))
        self.assertEqual(self.engine.mode, Mode.WORK)

    def test_relaunch_same_day_no_second_daystart(self):
        rows = [Row(dt(27, 8, 55), "DayStart"), Row(dt(27, 10), "Quit")]
        self.engine.begin(ts(27, 10, 5), rows)
        self.assertEqual(self.events(), [("Start", "")])
        self.assertEqual(self.engine.mode, Mode.WORK)

    def test_relaunch_after_day_end_stays_ended(self):
        rows = [Row(dt(27, 9), "DayStart"), Row(dt(27, 18), "DayEnd", "manual")]
        self.engine.begin(ts(27, 19), rows)
        self.assertEqual(self.events(), [("Start", "")])
        self.assertEqual(self.engine.mode, Mode.DAY_ENDED)

    def test_launch_next_day_closes_open_previous_day(self):
        rows = [Row(dt(26, 9), "DayStart"), Row(dt(26, 17, 40), "Skip")]
        self.engine.begin(ts(27, 8, 50), rows)
        self.assertEqual(self.events(), [("Start", ""), ("DayEnd", "auto"),
                                         ("DayStart", "")])
        self.assertEqual(self.log.rows[1].time, dt(26, 17, 40))
        self.assertEqual(self.log.rows[2].time, dt(27, 8, 50))
        self.assertEqual(self.engine.mode, Mode.WORK)

    def open_day_rows(self):
        return [Row(dt(26, 9), "DayStart"), Row(dt(26, 15, 0), "Skip")]

    def test_begin_uses_last_seen_when_later_same_day(self):
        self.engine.begin(ts(27, 8, 50), self.open_day_rows(),
                          last_seen=ts(26, 18, 30), last_screen_min=7)
        end = self.log.rows[1]
        self.assertEqual((end.event, end.detail), ("DayEnd", "auto"))
        self.assertEqual((end.time, end.screen_min), (dt(26, 18, 30), 7))

    def test_begin_ignores_last_seen_from_another_day(self):
        self.engine.begin(ts(27, 8, 50), self.open_day_rows(),
                          last_seen=ts(25, 18, 30), last_screen_min=7)
        end = self.log.rows[1]
        self.assertEqual((end.time, end.screen_min), (dt(26, 15, 0), 0))

    def test_begin_keeps_last_row_when_later_than_last_seen(self):
        self.engine.begin(ts(27, 8, 50), self.open_day_rows(),
                          last_seen=ts(26, 14, 0), last_screen_min=7)
        end = self.log.rows[1]
        self.assertEqual((end.time, end.screen_min), (dt(26, 15, 0), 0))

    def test_begin_falls_back_to_last_row_without_last_seen(self):
        self.engine.begin(ts(27, 8, 50), self.open_day_rows(), last_seen=None)
        end = self.log.rows[1]
        self.assertEqual((end.time, end.screen_min), (dt(26, 15, 0), 0))

    def test_begin_tolerates_absurd_last_seen(self):
        for bad in (1e20, 1e12, -5.0):
            self.log.rows.clear()
            Engine(Config(), self.log).begin(ts(27, 8, 50), self.open_day_rows(),
                                             last_seen=bad, last_screen_min=7)
            end = self.log.rows[1]
            self.assertEqual((end.time, end.screen_min), (dt(26, 15, 0), 0))

    def test_snapshot(self):
        self.engine.begin(t(0), [])
        run(self.engine, t(0), t(5), step=60)
        self.assertEqual(self.engine.snapshot(),
                         {"last_activity": t(5), "screen_min": 5})

    def test_launch_next_day_after_closed_day_no_auto_dayend(self):
        rows = [Row(dt(26, 9), "DayStart"), Row(dt(26, 18), "DayEnd", "manual")]
        self.engine.begin(ts(27, 8, 50), rows)
        self.assertEqual(self.events(), [("Start", ""), ("DayStart", "")])

    def test_end_day_manual(self):
        self.engine.begin(t(0), [])
        run(self.engine, t(0), t(7), step=60)
        self.log.rows.clear()
        effects = self.engine.end_day(t(7))
        (row,) = self.log.rows
        self.assertEqual((row.event, row.detail, row.seconds, row.screen_min),
                         ("DayEnd", "manual", 0, 7))
        self.assertEqual(self.engine.mode, Mode.DAY_ENDED)
        self.assertIn(Effect.HIDE_POPUP, effects)
        v = self.engine.view()
        self.assertEqual((v.color, v.label), ("grey", "Day ended"))
        self.assertEqual(run(self.engine, t(7), t(67), step=60), [])
        self.assertEqual(self.engine.tick(t(70), idle_sec=900, locked=True), [])
        self.assertEqual(len(self.log.rows), 1)
        with self.assertRaises(ValueError):
            self.engine.end_day(t(71))

    def test_end_day_during_pause_logs_pause_first(self):
        self.engine.begin(t(0), [])
        self.engine.pause(t(1), "Lunch", 30)
        self.log.rows.clear()
        self.engine.end_day(t(11))
        self.assertEqual([r.event for r in self.log.rows], ["Pause", "DayEnd"])
        self.assertEqual(self.log.rows[0].seconds, 600)
        self.assertEqual(self.engine.mode, Mode.DAY_ENDED)

    def test_end_day_during_break_and_away(self):
        self.engine.begin(t(0), [])
        self.engine.take_break(t(1))
        self.log.rows.clear()
        self.engine.end_day(t(4))
        self.assertEqual([(r.event, r.detail) for r in self.log.rows],
                         [("Break", "clicked"), ("DayEnd", "manual")])
        self.engine.start_day(t(5))
        self.engine.tick(t(6), locked=True)
        self.log.rows.clear()
        self.engine.end_day(t(16))
        self.assertEqual([r.event for r in self.log.rows], ["Away", "DayEnd"])
        self.assertEqual(self.log.rows[0].seconds, 600)

    def test_start_new_day_same_evening(self):
        self.engine.begin(t(0), [])
        self.engine.end_day(t(5))
        self.log.rows.clear()
        self.engine.start_day(t(30))
        self.assertEqual(self.events(), [("DayStart", "")])
        self.assertEqual(self.engine.mode, Mode.WORK)
        with self.assertRaises(ValueError):
            self.engine.start_day(t(31))

    def test_overnight_rollover(self):
        self.engine.begin(ts(26, 17), [])
        self.engine.tick(ts(26, 18, 30), idle_sec=0)
        self.engine.tick(ts(26, 18, 31), idle_sec=0)
        for h in range(19, 24):
            self.engine.tick(ts(26, h), idle_sec=(h - 18) * 3600 - 1860)
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.log.rows.clear()
        effects = self.engine.tick(ts(27, 8, 45), idle_sec=0)
        self.assertEqual(self.events(), [("DayEnd", "auto"), ("DayStart", "")])
        self.assertEqual(self.log.rows[0].time, dt(26, 18, 31))
        self.assertEqual(self.log.rows[1].time, dt(27, 8, 45))
        self.assertEqual(self.engine.mode, Mode.WORK)
        self.assertIn(Effect.HIDE_POPUP, effects)

    def test_sleep_overnight_wake_at_lockscreen_dayend_at_last_activity(self):
        self.engine.begin(ts(26, 17), [])
        self.engine.tick(ts(26, 18, 30), idle_sec=0)
        self.engine.tick(ts(27, 8, 45), idle_sec=2, locked=True)
        self.assertEqual(self.engine.mode, Mode.AWAY)
        self.log.rows.clear()
        self.engine.tick(ts(27, 8, 46), idle_sec=0)
        self.assertEqual(self.events(), [("DayEnd", "auto"), ("DayStart", "")])
        self.assertEqual(self.log.rows[0].time, dt(26, 18, 30))
        self.assertEqual(self.log.rows[1].time, dt(27, 8, 46))
        self.assertEqual(self.engine.mode, Mode.WORK)

    def test_sleep_overnight_wake_at_desktop_dayend_at_last_activity(self):
        self.engine.begin(ts(26, 17), [])
        self.engine.tick(ts(26, 18, 30), idle_sec=0)
        self.log.rows.clear()
        self.engine.tick(ts(27, 8, 45), idle_sec=0)
        self.assertEqual(self.log.rows[0].time, dt(26, 18, 30))

    def test_rollover_closes_open_pause(self):
        self.engine.begin(ts(26, 23, 40), [])
        self.engine.pause(ts(26, 23, 50), "Meeting", 30)
        self.log.rows.clear()
        for m in range(51, 60):
            self.engine.tick(ts(26, 23, m), idle_sec=0)
        self.engine.tick(ts(27, 0, 0), idle_sec=0)
        self.assertEqual([(r.event, r.detail) for r in self.log.rows],
                         [("Pause", "Meeting 30"), ("DayEnd", "auto"),
                          ("DayStart", "")])
        self.assertEqual(self.log.rows[0].seconds, 600)
        self.assertEqual(self.engine.mode, Mode.WORK)

    def overnight(self, action, wake_locked):
        """Work 17:00-17:30, start a break/pause, walk off, lid closed after
        one more tick, machine wakes the next morning at 09:00."""
        self.engine.begin(ts(26, 17), [])
        for m in range(1, 31):
            self.engine.tick(ts(26, 17, m), idle_sec=0)
        if action == "break":
            self.engine.take_break(ts(26, 17, 30))
        else:
            self.engine.pause(ts(26, 17, 30), "Meeting", 60)
        self.engine.tick(ts(26, 17, 31), idle_sec=60)  # last tick before sleep
        self.log.rows.clear()
        if wake_locked:
            self.engine.tick(ts(27, 9), idle_sec=50000, locked=True)
            self.engine.tick(ts(27, 9) + 30, idle_sec=50000, locked=True)
            self.engine.tick(ts(27, 9) + 31, idle_sec=0)
            return dt(27, 9) + timedelta(seconds=31)
        self.engine.tick(ts(27, 9), idle_sec=0)
        return dt(27, 9)

    def test_overnight_sleep_during_break_or_pause(self):
        for action, event, detail in (("break", "Break", "auto"),
                                      ("pause", "Pause", "Meeting 60")):
            for wake_locked in (False, True):
                with self.subTest(action=action, wake_locked=wake_locked):
                    self.setUp()
                    woke = self.overnight(action, wake_locked)
                    rows = [(r.event, r.detail, r.time, r.seconds)
                            for r in self.log.rows]
                    self.assertEqual(rows, [
                        (event, detail, dt(26, 17, 31), 60),
                        ("DayEnd", "auto", dt(26, 17, 31), 0),
                        ("DayStart", "", woke, 0)])
                    self.assertEqual(self.engine.mode, Mode.WORK)
                    self.assertEqual(self.engine.view().seconds_left, 1200)

    def test_sleep_during_break_same_day_keeps_actual_length(self):
        self.engine.begin(ts(26, 9), [])
        self.engine.take_break(ts(26, 9))
        self.engine.tick(ts(26, 9, 1), idle_sec=60)
        self.log.rows.clear()
        self.engine.tick(ts(26, 11), idle_sec=0)  # slept 2 h, same day
        ((ev, detail, seconds),) = [(r.event, r.detail, r.seconds)
                                    for r in self.log.rows]
        self.assertEqual((ev, detail, seconds), ("Break", "auto", 7200))

    def test_tick_before_begin_does_not_roll_over(self):
        self.engine.tick(ts(27, 9), idle_sec=0)
        self.assertEqual([r.event for r in self.log.rows if r.event != "Away"], [])

    def test_rollover_waits_for_real_activity(self):
        self.engine.begin(ts(26, 23, 50), [])
        self.log.rows.clear()
        self.engine.tick(ts(26, 23, 55), idle_sec=0)
        self.engine.tick(ts(27, 0, 1), idle_sec=600)  # idle across midnight
        self.assertNotIn("DayStart", [r.event for r in self.log.rows])
        self.engine.tick(ts(27, 0, 2), idle_sec=0, locked=True)
        self.assertNotIn("DayStart", [r.event for r in self.log.rows])

    def test_rollover_from_day_ended_logs_only_daystart(self):
        self.engine.begin(ts(26, 9), [])
        self.engine.end_day(ts(26, 18))
        self.log.rows.clear()
        self.engine.tick(ts(27, 8, 45), idle_sec=0)
        self.assertEqual(self.events(), [("DayStart", "")])
        self.assertEqual(self.engine.mode, Mode.WORK)

    def test_end_day_then_quit_counts_screen_minutes_once(self):
        self.engine.begin(t(0), [])
        run(self.engine, t(0), t(10), step=60)
        self.engine.end_day(t(10))
        self.engine.quit(t(11))
        self.assertEqual(self.log.rows[-1].screen_min, 0)
        self.assertEqual(day_stats(self.log.rows, dt(27, 9).date()).screen_min, 10)

    def test_end_day_from_away_counts_screen_minutes_once(self):
        self.engine.begin(t(0), [])
        run(self.engine, t(0), t(5), step=60)
        self.engine.tick(t(5) + 1, locked=True)
        self.engine.end_day(t(15))
        self.engine.quit(t(16))
        self.assertEqual([(r.event, r.screen_min) for r in self.log.rows[-3:]],
                         [("Away", 5), ("DayEnd", 0), ("Quit", 0)])
        self.assertEqual(day_stats(self.log.rows, dt(27, 9).date()).screen_min, 5)

    def test_quit_logs_quit(self):
        self.engine.begin(t(0), [])
        run(self.engine, t(0), t(3), step=60)
        self.log.rows.clear()
        self.engine.quit(t(3))
        (row,) = self.log.rows
        self.assertEqual((row.event, row.seconds, row.screen_min), ("Quit", 0, 3))
        self.engine.end_day(t(4))
        self.engine.quit(t(5))
        self.assertEqual(self.log.rows[-1].event, "Quit")


if __name__ == "__main__":
    unittest.main()
