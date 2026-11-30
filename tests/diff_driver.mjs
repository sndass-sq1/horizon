// Replays tests/diff_engine.py's scripts through core.js and compares.
// Usage: node tests/diff_driver.mjs CASES.json
import { readFileSync } from "node:fs";
import { Config, Engine } from "../core.js";

const NAMES = { take_break: "takeBreak", start_next: "startNext", skip: "skip",
  resume_now: "resumeNow", end_day: "endDay", start_day: "startDay" };
const toRow = (r) => ({ time: r[0], event: r[1], detail: r[2], seconds: r[3], screenMin: r[4] });
const close = (a, b) => (a === null || b === null ? a === b : Math.abs(a - b) < 1e-6);

const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
let failed = 0;
for (const { seed, script, expect } of cases) {
  const rows = [];
  const eng = new Engine(new Config(), { append: (r) => rows.push(r) });
  let now = script.start;
  eng.begin(now, script.prev.map(toRow), script.last_seen, script.last_screen_min);
  let problem = null;
  script.actions.forEach((a, i) => {
    if (problem) return;
    let err = false;
    now += a[1];
    try {
      if (a[0] === "tick") eng.tick(now, a[2], a[3]);
      else if (a[0] === "snooze") eng.snooze(now, a[2]);
      else if (a[0] === "pause") eng.pause(now, a[2][0], a[2][1]);
      else eng[NAMES[a[0]]](now);
    } catch { err = true; }
    const v = eng.view(), e = expect.trace[i];
    const got = { err, mode: v.mode, label: v.label, color: v.color, screen: v.screenMin, rows: rows.length };
    for (const k of Object.keys(got)) {
      if (got[k] !== e[k]) problem = `step ${i} ${JSON.stringify(a)}: ${k} ${got[k]} != ${e[k]}`;
    }
    if (!problem && !close(v.secondsLeft, e.left)) problem = `step ${i}: left ${v.secondsLeft} != ${e.left}`;
    if (!problem && !close(v.skipLeft, e.skip)) problem = `step ${i}: skip ${v.skipLeft} != ${e.skip}`;
  });
  const got = JSON.stringify(rows.map((r) => [r.time, r.event, r.detail, r.seconds, r.screenMin]));
  if (!problem && got !== JSON.stringify(expect.log)) problem = `log differs:\n${got}\n${JSON.stringify(expect.log)}`;
  if (problem) { failed++; if (failed <= 3) console.log(`seed ${seed}: ${problem}`); }
}
console.log(`${cases.length - failed}/${cases.length} scripts match`);
process.exit(failed ? 1 : 0);
