import unittest
from datetime import datetime

from eyebreak_core import Config, Effect, Engine, Mode, Row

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


if __name__ == "__main__":
    unittest.main()
