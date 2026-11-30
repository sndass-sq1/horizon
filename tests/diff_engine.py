"""Differential check: run seeded random action scripts through the Python
engine and write the scripts plus the expected trace as JSON, for
tests/diff_driver.mjs to replay against core.js.

Usage: python3 tests/diff_engine.py OUT.json [N_SCRIPTS]
"""
import json
import random
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eyebreak_core import Config, Engine, Row  # noqa: E402

FMT = "%Y-%m-%d %H:%M:%S"


class Log:
    def __init__(self):
        self.rows = []

    def append(self, row):
        self.rows.append(row)


def row_json(r):
    return [r.time.strftime(FMT), r.event, r.detail, r.seconds, r.screen_min]


def random_script(rng):
    start = datetime(2026, rng.choice([3, 6, 11]), rng.randint(1, 27),
                     rng.choice([8, 12, 17, 23]), rng.randint(0, 59)).timestamp()
    actions = []
    act_rate = rng.choice([0.25, 0.08, 0.03])  # some users rarely click
    for _ in range(rng.randint(80, 300)):
        k = rng.random()
        if k >= act_rate:
            if rng.random() < 0.85:  # steady screen time, mostly active
                dt = rng.choice([1, 5, 30, 60, 60, 61, 120, 250])
                idle = rng.choice([0] * 12 + [10, 59, 299, 300])
            else:  # gaps: sleep, long idle, overnight
                dt = rng.choice([299, 300, 301, 900, 3600, 8 * 3600, 30000])
                idle = rng.choice([0, 0, 300, 900])
            locked = rng.random() < 0.02
            actions.append(["tick", dt, idle, locked])
        else:
            name = rng.choice(["take_break", "start_next", "snooze", "snooze",
                               "skip", "skip", "pause", "resume_now",
                               "end_day", "start_day"] if rng.random() < 0.9
                              else ["end_day"])
            arg = None
            if name == "snooze":
                arg = rng.choice([3, 5, 4])
            elif name == "pause":
                arg = [rng.choice(["Meeting", "Lunch"]), rng.choice([1, 30, 90])]
            if name == "end_day" and rng.random() < 0.7:
                name = "start_next"
            actions.append([name, rng.choice([0, 1, 3]), arg])
    prev = []
    if rng.random() < 0.5:  # a previous, unfinished day in the log
        d = datetime.fromtimestamp(start - 86400 * rng.choice([1, 3]))
        prev = [[d.strftime(FMT), "DayStart", "", 0, 0],
                [d.replace(hour=min(d.hour + 2, 23)).strftime(FMT), "Break",
                 "clicked", 60, 20]]
    last_seen = rng.choice([None, start - 7200, start - 86400 - 3600, 1e13])
    return {"start": start, "prev": prev, "last_seen": last_seen,
            "last_screen_min": 7, "actions": actions}


def run(script):
    log = Log()
    eng = Engine(Config(), log)
    rows = [Row(datetime.strptime(r[0], FMT), r[1], r[2], r[3], r[4])
            for r in script["prev"]]
    now = script["start"]
    eng.begin(now, rows, script["last_seen"], script["last_screen_min"])
    trace = []
    for a in script["actions"]:
        err = False
        try:
            if a[0] == "tick":
                now += a[1]
                eng.tick(now, a[2], a[3])
            else:
                now += a[1]
                name, arg = a[0], a[2]
                if name == "snooze":
                    eng.snooze(now, arg)
                elif name == "pause":
                    eng.pause(now, arg[0], arg[1])
                else:
                    getattr(eng, name)(now)
        except ValueError:
            err = True
        v = eng.view()
        trace.append({"err": err, "mode": v.mode.value, "label": v.label,
                      "color": v.color, "left": v.seconds_left,
                      "screen": v.screen_min, "skip": v.skip_left,
                      "rows": len(log.rows)})
    return {"trace": trace, "log": [row_json(r) for r in log.rows]}


def main():
    out = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    cases = []
    for seed in range(n):
        script = random_script(random.Random(seed))
        cases.append({"seed": seed, "script": script, "expect": run(script)})
    Path(out).write_text(json.dumps(cases))


if __name__ == "__main__":
    main()
