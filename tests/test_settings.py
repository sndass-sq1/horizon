import json
import tempfile
import unittest
from pathlib import Path

import eyebreak_core as core


class SettingsTests(unittest.TestCase):
    def test_load_settings_missing(self):
        with tempfile.TemporaryDirectory() as d:
            s = core.load_settings(Path(d) / "nope.json")
        self.assertEqual(s, core.DEFAULT_SETTINGS)
        self.assertIsNot(s, core.DEFAULT_SETTINGS)

    def test_load_settings_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            for text in ("{not json", "[1,2]"):
                p.write_text(text, encoding="utf-8")
                self.assertEqual(core.load_settings(p), core.DEFAULT_SETTINGS)

    def test_load_settings_wrong_types(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text('{"x":"abc","y":5,"startup":"false"}', encoding="utf-8")
            self.assertEqual(core.load_settings(p),
                             {"x": None, "y": 5, "startup": True})
            for text in ('{"x":[1]}', '{"x":12.5}', '{"x":1.5e999}', '{"x":true}'):
                p.write_text(text, encoding="utf-8")
                self.assertIsNone(core.load_settings(p)["x"])

    def test_clamp_default_when_window_larger_than_screen(self):
        self.assertEqual(core.clamp_position(None, None, 2000, 1200, 1920, 1080), (0, 0))

    def test_clamp_into_monitor_left_of_primary(self):
        area = dict(left=-1920, top=0)
        self.assertEqual(core.clamp_position(-1500, 100, 160, 40, 0, 1080, **area),
                         (-1500, 100))
        self.assertEqual(core.clamp_position(-2500, 100, 160, 40, 0, 1080, **area),
                         (-1920, 100))
        self.assertEqual(core.clamp_position(-50, 2000, 160, 40, 0, 1080, **area),
                         (-160, 1040))

    def test_clamp_monitor_with_offset_top_and_default(self):
        self.assertEqual(core.clamp_position(2000, 10, 160, 40, 3840, 1080,
                                             left=1920, top=100),
                         (2000, 100))
        self.assertEqual(core.clamp_position(None, None, 160, 40, 0, 1080,
                                             left=-1920, top=0),
                         (-160 - 16, 1080 - 40 - 16 - 40))

    def test_load_state_missing_or_damaged(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            self.assertEqual(core.load_state(p), {})
            for text in ("{not json", "[1,2]", '{"last_activity":"x","screen_min":1.5}',
                         '{"last_activity":true,"screen_min":true}'):
                p.write_text(text, encoding="utf-8")
                self.assertEqual(core.load_state(p), {})

    def test_load_state_out_of_range_values(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            for v in ("1e20", "1e12", "-5", "0"):
                p.write_text('{"last_activity":%s,"screen_min":5}' % v, encoding="utf-8")
                self.assertEqual(core.load_state(p), {"screen_min": 5})
            for v in ("-3", "1441"):
                p.write_text('{"last_activity":1000,"screen_min":%s}' % v, encoding="utf-8")
                self.assertEqual(core.load_state(p), {"last_activity": 1000.0})

    def test_load_state_partial_types(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            p.write_text('{"last_activity":5,"screen_min":"x"}', encoding="utf-8")
            self.assertEqual(core.load_state(p), {"last_activity": 5.0})

    def test_save_state_round_trip_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            core.save_state(p, {"last_activity": 1234.5, "screen_min": 7})
            self.assertEqual(core.load_state(p),
                             {"last_activity": 1234.5, "screen_min": 7})
            self.assertEqual([f.name for f in Path(d).iterdir()], ["state.json"])

    def test_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            core.save_settings(p, {"x": 10, "y": 20, "startup": False})
            self.assertEqual(core.load_settings(p),
                             {"x": 10, "y": 20, "startup": False})
            self.assertEqual(list(Path(d).iterdir()), [p])

    def test_clamp_position_off_screen(self):
        self.assertEqual(core.clamp_position(3000, 900, 160, 40, 1920, 1080), (1760, 900))
        self.assertEqual(core.clamp_position(-500, -20, 160, 40, 1920, 1080), (0, 0))
        self.assertEqual(core.clamp_position(None, None, 160, 40, 1920, 1080), (1744, 984))

    def test_startup_cmd_text(self):
        self.assertEqual(core.startup_cmd_text("C:\\Py\\pythonw.exe", "C:\\a\\app.py"),
                         '@start "" "C:\\Py\\pythonw.exe" "C:\\a\\app.py"\r\n')

    def test_set_startup_writes_and_removes(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "EyeBreak.cmd"
            core.set_startup(True, Path(d), "pw.exe", "app.py")
            self.assertEqual(f.read_bytes(), core.startup_cmd_text("pw.exe", "app.py").encode())
            core.set_startup(False, Path(d), "pw.exe", "app.py")
            self.assertFalse(f.exists())
            core.set_startup(False, Path(d), "pw.exe", "app.py")


if __name__ == "__main__":
    unittest.main()
