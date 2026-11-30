import { test } from "node:test";
import assert from "node:assert/strict";
import { Config, Engine, Mode, Effect, fmtTime, parsePauseMinutes, defaultPauseKind,
  dayColor, dayStats, streaks, summaryLines, dashboardModel, toCsv, parseCsv,
  mergeRows } from "../core.js";

const T0 = new Date(2026, 10, 27, 9, 0).getTime() / 1000; // local 09:00
const t = (min) => T0 + min * 60;

function make() {
  const rows = [];
  const e = new Engine(new Config(), { append: (r) => rows.push(r) });
  e.startWorking(t(0));
  return { e, rows };
}
function run(e, start, end, step = 1, idle = 0) {
  const effects = [];
  for (let now = start; now < end;) {
    now = Math.min(now + step, end);
    effects.push(...e.tick(now, idle));
  }
  return effects;
}

test("prompt at 20 min with beeps", () => {
  const { e } = make();
  assert.equal(e.view().secondsLeft, 1200);
  const fx = run(e, t(0), t(20), 5);
  assert.equal(e.mode, Mode.DUE);
  assert.ok(fx.includes(Effect.SHOW_POPUP) && fx.includes(Effect.BEEP_NORMAL));
  assert.equal(e.view().color, "yellow");
});

test("due prompt keeps beeping every 10 s until answered", () => {
  const { e } = make();
  run(e, t(0), t(20), 5);
  assert.deepEqual(run(e, t(20), t(20) + 9), []);
  const fx = run(e, t(20) + 9, t(20) + 30);
  assert.equal(fx.filter((x) => x === Effect.BEEP_NORMAL).length, 3); // +10, +20, +30
  e.takeBreak(t(20) + 30);
  assert.ok(!run(e, t(20) + 30, t(20) + 120).includes(Effect.BEEP_NORMAL));
});

test("throttled once-a-minute ticks still prompt and keep beeping", () => {
  const { e } = make();
  const fx = run(e, t(0), t(22), 60);
  assert.equal(e.mode, Mode.DUE);
  assert.equal(fx.filter((x) => x === Effect.BEEP_NORMAL).length, 3);
});

test("take break, start next logs clicked break", () => {
  const { e, rows } = make();
  run(e, t(0), t(20), 5);
  e.takeBreak(t(20));
  assert.equal(e.view().secondsLeft, 900);
  e.startNext(t(20) + 360);
  assert.deepEqual(rows, [{ time: fmtTime(t(20) + 360), event: "Break", detail: "clicked", seconds: 360, screenMin: 20 }]);
  assert.equal(e.mode, Mode.WORK);
});

test("break auto-ends after 15 min with a soft beep", () => {
  const { e, rows } = make();
  run(e, t(0), t(20), 5);
  e.takeBreak(t(20));
  const fx = run(e, t(20), t(35), 5);
  assert.equal(rows.at(-1).detail, "auto");
  assert.equal(rows.at(-1).seconds, 900);
  assert.ok(fx.includes(Effect.BEEP_SOFT));
});

test("snooze 3/5 and bad minutes", () => {
  const { e, rows } = make();
  run(e, t(0), t(20), 5);
  assert.throws(() => e.snooze(t(20), 4));
  e.snooze(t(20), 3);
  assert.equal(e.view().label, "Snoozed 03:00");
  run(e, t(20), t(23), 5);
  assert.equal(e.mode, Mode.DUE);
  assert.equal(rows[0].detail, "3");
});

test("overdue fires mid-session at 40 min, beeps every 10 s, skip finishes the session", () => {
  const { e, rows } = make();
  run(e, t(0), t(20), 5);
  e.skip(t(20));
  run(e, t(20), t(39) + 30, 5); // DUE at 40? no: second session ends at 40
  const fx = run(e, t(39) + 30, t(40), 5);
  assert.equal(e.mode, Mode.OVERDUE);
  assert.ok(fx.includes(Effect.BEEP_OVERDUE));
  assert.equal(rows.filter((r) => r.event === "Overdue").length, 1);
  const again = run(e, t(40), t(40) + 20, 1);
  assert.equal(again.filter((x) => x === Effect.BEEP_OVERDUE).length, 2);
  assert.throws(() => e.snooze(t(40) + 20, 3));
});

test("overdue interrupting a countdown; skip resumes its remaining time", () => {
  const { e } = make();
  run(e, t(0), t(20), 5);
  e.snooze(t(20), 5);
  run(e, t(20), t(25), 5);
  e.skip(t(25));               // fresh 20:00 from 25 -> due at 45
  run(e, t(25), t(40), 5);     // overdue at 40 with 5:00 left
  assert.equal(e.mode, Mode.OVERDUE);
  assert.equal(e.view().skipLeft, 300);
  e.skip(t(40));
  assert.equal(e.mode, Mode.WORK);
  assert.equal(e.view().secondsLeft, 300);
  assert.equal(e.view().color, "red");
});

test("pause with custom minutes resumes by itself", () => {
  const { e, rows } = make();
  e.pause(t(5), "Meeting", 45);
  assert.equal(e.view().label, "Meeting 45:00");
  const fx = run(e, t(5), t(50), 5);
  assert.equal(rows.at(-1).detail, "Meeting 45");
  assert.equal(e.mode, Mode.WORK);
  assert.ok(fx.includes(Effect.BEEP_SOFT));
  assert.throws(() => e.pause(t(50), "Nap", 5));
  assert.throws(() => e.pause(t(50), "Lunch", 481));
});

test("parse pause minutes and default kind", () => {
  assert.equal(parsePauseMinutes(" 30 "), 30);
  assert.throws(() => parsePauseMinutes("0"), /1 to 480/);
  assert.throws(() => parsePauseMinutes("1.5"), /whole minutes/);
  assert.equal(defaultPauseKind(new Date(2026, 0, 1, 12, 30).getTime() / 1000), "Lunch");
  assert.equal(defaultPauseKind(new Date(2026, 0, 1, 15, 0).getTime() / 1000), "Meeting");
});

test("5 min idle goes away; input back logs Away and fresh session", () => {
  const { e, rows } = make();
  run(e, t(0), t(10), 5);
  e.tick(t(15), 300);
  assert.equal(e.mode, Mode.AWAY);
  e.tick(t(30), 0);
  assert.equal(rows.at(-1).event, "Away");
  assert.equal(e.view().secondsLeft, 1200);
});

test("locked goes away at once", () => {
  const { e } = make();
  e.tick(t(1), 0, true);
  assert.equal(e.mode, Mode.AWAY);
});

test("begin: first launch, relaunch, previous open day closed at last seen", () => {
  const rows = [];
  const e = new Engine(new Config(), { append: (r) => rows.push(r) });
  const prev = [{ time: "2026-11-26 09:00:00", event: "DayStart", detail: "", seconds: 0, screenMin: 0 },
    { time: "2026-11-26 11:00:00", event: "Break", detail: "clicked", seconds: 60, screenMin: 20 }];
  e.begin(t(0), prev, new Date(2026, 10, 26, 18, 30).getTime() / 1000, 7);
  assert.deepEqual(rows.map((r) => [r.time, r.event, r.detail, r.screenMin]), [
    [fmtTime(t(0)), "Start", "", 0],
    ["2026-11-26 18:30:00", "DayEnd", "auto", 7],
    [fmtTime(t(0)), "DayStart", "", 0]]);
  const rows2 = [];
  const e2 = new Engine(new Config(), { append: (r) => rows2.push(r) });
  e2.begin(t(60), rows, null);
  assert.deepEqual(rows2.map((r) => r.event), ["Start"]);
});

test("end day then start a new day", () => {
  const { e, rows } = make();
  run(e, t(0), t(10), 5);
  e.endDay(t(10));
  assert.equal(e.view().label, "Day ended");
  assert.deepEqual(run(e, t(10), t(20), 5), []);
  e.startDay(t(20));
  assert.deepEqual(rows.map((r) => r.event), ["DayEnd", "DayStart"]);
});

test("toState/fromState round trip mid-break", () => {
  const { e, rows } = make();
  run(e, t(0), t(20), 5);
  e.takeBreak(t(20));
  run(e, t(20), t(25), 5);
  const saved = JSON.parse(JSON.stringify(e.toState()));
  const e2 = Engine.fromState(new Config(), { append: (r) => rows.push(r) }, saved);
  assert.equal(e2.view().label, "Break 10:00");
  run(e2, t(25), t(35), 5);
  assert.equal(rows.at(-1).seconds, 900);
  assert.equal(Engine.fromState(new Config(), { append() {} }, { mode: "NOPE" }), null);
  assert.equal(Engine.fromState(new Config(), { append() {} }, null), null);
});

// ---------------------------------------------------------------- stats

const R = (time, event, detail = "", seconds = 0, screenMin = 0) => ({ time, event, detail, seconds, screenMin });

test("day colour thresholds", () => {
  assert.equal(dayColor(null), "grey");
  assert.equal(dayColor(0.8), "dark_green");
  assert.equal(dayColor(0.79), "light_green");
  assert.equal(dayColor(0.6), "light_green");
  assert.equal(dayColor(0.59), "light_red");
  assert.equal(dayColor(0.4), "light_red");
  assert.equal(dayColor(0.39), "dark_red");
});

test("day stats counts and summary", () => {
  const rows = [R("2026-11-27 09:00:00", "DayStart"), R("2026-11-27 09:20:00", "Break", "clicked", 300, 20),
    R("2026-11-27 10:00:00", "Skip", "", 0, 20), R("2026-11-27 10:00:01", "Snooze", "3", 0, 20),
    R("2026-11-27 11:00:00", "Pause", "Meeting 30", 1800, 25), R("2026-11-27 12:00:00", "Away", "", 600, 30),
    R("2026-11-27 17:42:00", "DayEnd", "manual", 0, 10), R("2026-11-28 09:00:00", "Skip")];
  const s = dayStats(rows, "2026-11-27");
  assert.deepEqual([s.breaks, s.skips, s.snoozes, s.pausedMin, s.awayMin, s.screenMin, s.longestMin],
    [1, 1, 1, 30, 10, 85, 30]);
  assert.equal(s.color, "light_red");
  const lines = Object.fromEntries(summaryLines(s));
  assert.equal(lines["Started at"], "09:00");
  assert.equal(lines["Workday"], "8 h 42 min");
  assert.equal(dayStats(rows, "2026-11-26").color, "grey");
});

test("streaks skip grey days, red breaks them", () => {
  const day = (d, ev) => R(`2026-11-${d} 10:00:00`, ev);
  const rows = [day(20, "Break"), day(21, "Break"), day(22, "Skip"), day(23, "Break"), day(25, "Break")];
  assert.deepEqual(streaks(rows, "2026-11-30"), [2, 2]);
  assert.deepEqual(streaks(rows, "2026-11-22"), [0, 2]);
});

test("dashboard: 53 weeks ending today, starting on a Monday", () => {
  const m = dashboardModel([R("2026-11-30 10:00:00", "Break")], "2026-11-30"); // a Monday
  assert.equal(m.cells.length, 52 * 7 + 1);
  assert.equal(m.cells[0].day, "2025-12-01");
  assert.equal(m.cells.at(-1).color, "dark_green");
  assert.equal(m.rate, "100%");
  assert.equal(m.months[0].label, "Dec");
  assert.equal(dashboardModel([], "2026-11-29").rate, "n/a");
});

// ------------------------------------------------------------------ CSV

test("CSV round trip, quotes, bad lines, BOM and the Python app's file", () => {
  const rows = [R("2026-11-27 09:00:00", "Pause", 'Meeting, "x"', 60, 3), R("2026-11-27 09:01:00", "Break", "auto", 900, 20)];
  assert.deepEqual(parseCsv(toCsv(rows)), rows);
  const py = "﻿Time,Event,Detail,Seconds,ScreenMinutesBefore\r\n2026-11-27 18:02:24,Start,,0,0\r\n" +
    "garbage\r\n2026-11-27 18:16:45,Away,,861,0\r\nbad time,Skip,,0,0\r\n2026-11-27 18:20:00,Skip,,x,0";
  assert.deepEqual(parseCsv(py).map((r) => r.event), ["Start", "Away"]);
});

test("merge skips duplicates and keeps time order", () => {
  const a = [R("2026-11-27 09:00:00", "Start"), R("2026-11-27 10:00:00", "Skip")];
  const b = [R("2026-11-26 09:00:00", "DayStart"), R("2026-11-27 10:00:00", "Skip")];
  const m = mergeRows(a, b);
  assert.deepEqual(m.map((r) => r.event), ["DayStart", "Start", "Skip"]);
  assert.deepEqual(mergeRows(m, m), m);
});
