// EyeBreak core logic: a port of eyebreak_core.py. No browser APIs, so it
// runs (and is tested) in Node too. Times are epoch seconds; dates are local
// "YYYY-MM-DD" strings and log times local "YYYY-MM-DD HH:MM:SS" strings.

export const WORK_MIN = 20;
export const BREAK_MIN = 15;
export const SNOOZE_OPTIONS = [3, 5];
export const OVERDUE_MIN = 40;
export const NAG_REPEAT_SEC = 10; // beeps repeat until the user responds
export const AWAY_MIN = 5;
export const PAUSE_MAX_MIN = 480;
export const LUNCH_HOURS = [12, 15];
export const GREEN_DARK = 0.8;
export const GREEN_LIGHT = 0.6;
export const RED_LIGHT = 0.4;

export const HEADER = ["Time", "Event", "Detail", "Seconds", "ScreenMinutesBefore"];
const MAX_EPOCH = 4102444800; // year 2100: later saved times are junk

// ------------------------------------------------------------------ time

const pad = (n, w = 2) => String(n).padStart(w, "0");

/** Local "YYYY-MM-DD HH:MM:SS" for epoch seconds (fraction truncated). */
export function fmtTime(epoch) {
  const d = new Date(Math.floor(epoch * 1000));
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ` +
    `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

/** Local "YYYY-MM-DD" for epoch seconds. */
export const dateOf = (epoch) => fmtTime(epoch).slice(0, 10);

const validEpoch = (v) => typeof v === "number" && Number.isFinite(v) &&
  v > 0 && v < MAX_EPOCH;

// Pure calendar arithmetic on "YYYY-MM-DD" (UTC under the hood, no DST).
const toUtc = (day) => Date.UTC(+day.slice(0, 4), +day.slice(5, 7) - 1, +day.slice(8, 10));
const fromUtc = (ms) => new Date(ms).toISOString().slice(0, 10);
export const addDays = (day, n) => fromUtc(toUtc(day) + n * 86400000);
export const weekday = (day) => (new Date(toUtc(day)).getUTCDay() + 6) % 7; // Mon=0
const daysBetween = (a, b) => Math.round((toUtc(b) - toUtc(a)) / 86400000);

/** Python's round(): halves go to the even neighbour. */
function pyRound(x) {
  const f = Math.floor(x), d = x - f;
  if (d > 0.5) return f + 1;
  if (d < 0.5) return f;
  return f % 2 === 0 ? f : f + 1;
}

function mmss(seconds) {
  const s = Math.max(0, Math.trunc(seconds));
  return `${pad(Math.floor(s / 60))}:${pad(s % 60)}`;
}

// ---------------------------------------------------------------- config

export class Config {
  constructor({ minute = 60 } = {}) { this.minute = minute; }
  get workSec() { return WORK_MIN * this.minute; }
  get breakSec() { return BREAK_MIN * this.minute; }
  get overdueSec() { return OVERDUE_MIN * this.minute; }
  get awaySec() { return AWAY_MIN * this.minute; }
  get nagRepeatSec() { return Math.max(1, Math.floor(NAG_REPEAT_SEC * this.minute / 60)); }
  static fast() { return new Config({ minute: 1 }); }
}

export const Mode = Object.freeze({
  WORK: "WORK", DUE: "DUE", OVERDUE: "OVERDUE", SNOOZED: "SNOOZED",
  BREAK: "BREAK", PAUSED: "PAUSED", AWAY: "AWAY", DAY_ENDED: "DAY_ENDED",
});

export const Effect = Object.freeze({
  SHOW_POPUP: "SHOW_POPUP", RAISE_POPUP: "RAISE_POPUP", HIDE_POPUP: "HIDE_POPUP",
  BEEP_NORMAL: "BEEP_NORMAL", BEEP_OVERDUE: "BEEP_OVERDUE", BEEP_SOFT: "BEEP_SOFT",
});

const COUNTDOWN = [Mode.WORK, Mode.SNOOZED, Mode.BREAK, Mode.PAUSED];
const SCREEN = [Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED];
const COLORS = {
  WORK: "grey", DUE: "yellow", SNOOZED: "yellow", OVERDUE: "red",
  BREAK: "green", PAUSED: "blue", AWAY: "grey", DAY_ENDED: "grey",
};

export function parsePauseMinutes(text, maxMin = PAUSE_MAX_MIN) {
  const s = String(text).trim();
  if (!/^[0-9]+$/.test(s)) throw new Error("Enter whole minutes, e.g. 30");
  const n = parseInt(s, 10);
  if (n < 1 || n > maxMin) throw new Error(`Enter 1 to ${maxMin} minutes`);
  return n;
}

export function defaultPauseKind(epoch) {
  const h = new Date(epoch * 1000).getHours();
  return h >= LUNCH_HOURS[0] && h < LUNCH_HOURS[1] ? "Lunch" : "Meeting";
}

// ---------------------------------------------------------------- engine

// Fields saved by toState(); everything the engine needs to carry on.
const STATE_FIELDS = ["mode", "left", "stretch", "lastTick", "breakStarted",
  "breakScreenMin", "overdueLogged", "nagNext", "interrupted", "awayFrom",
  "workSince", "awayScreenMin", "pauseKind", "pauseMinutes", "pauseStarted",
  "pauseScreenMin", "day", "lastActivity"];

/** Pure state machine. Side effects for the UI are returned as arrays of
 * Effect; rows are appended to `log` (anything with append(row)). */
export class Engine {
  constructor(config, log) {
    this.config = config;
    this.log = log;
    this.mode = Mode.WORK;
    this.left = config.workSec;
    this.stretch = 0;            // continuous screen seconds
    this.lastTick = 0;
    this.breakStarted = 0;
    this.breakScreenMin = 0;     // screen minutes when the break began
    this.overdueLogged = false;  // one Overdue row per stretch
    this.nagNext = 0;            // when the next repeat beep is due
    this.interrupted = null;     // [mode, left] the overdue alert interrupted
    this.awayFrom = 0;
    this.workSince = 0;          // when the current WORK stretch began
    this.awayScreenMin = 0;
    this.pauseKind = null;
    this.pauseMinutes = 0;
    this.pauseStarted = 0;
    this.pauseScreenMin = 0;
    this.day = null;             // local date of the current work day
    this.lastActivity = 0;
  }

  toState() {
    const o = {};
    for (const k of STATE_FIELDS) o[k] = this[k];
    return o;
  }

  /** Rebuild from toState(); returns null when the object is unusable. */
  static fromState(config, log, obj) {
    if (!obj || typeof obj !== "object" || !(obj.mode in Mode)) return null;
    const e = new Engine(config, log);
    for (const k of STATE_FIELDS) {
      if (!(k in obj)) return null;
      e[k] = obj[k];
    }
    for (const k of ["left", "stretch", "lastTick", "lastActivity"]) {
      if (typeof e[k] !== "number" || !Number.isFinite(e[k])) return null;
    }
    return e;
  }

  // -- helpers -------------------------------------------------------
  screenMin() { return Math.floor(this.stretch / this.config.minute); }

  _log(now, event, detail = "", seconds = 0, screenMin = 0) {
    this.log.append({ time: fmtTime(now), event, detail,
      seconds: pyRound(seconds), screenMin });
  }

  _require(...modes) {
    if (!modes.includes(this.mode)) throw new Error(`not allowed in mode ${this.mode}`);
  }

  _enterWork(now, resetStretch) {
    this.mode = Mode.WORK;
    this.left = this.config.workSec;
    if (resetStretch) {
      this.stretch = 0;
      this.overdueLogged = false;
    }
    this.interrupted = null;
    this.lastTick = now;
    this.workSince = now;
  }

  // -- public API ----------------------------------------------------
  /** Fresh WORK session with no screen time accumulated; logs nothing. */
  startWorking(now) {
    this.day = dateOf(now);
    this.lastActivity = now;
    this._enterWork(now, true);
  }

  /** Called once per launch with the existing log (original spec 5.4). */
  begin(now, rows, lastSeen = null, lastScreenMin = 0) {
    this._log(now, "Start");
    const today = dateOf(now);
    let lastIdx = -1;
    rows.forEach((r, i) => { if (r.event === "DayStart" || r.event === "DayEnd") lastIdx = i; });
    const last = lastIdx >= 0 ? rows[lastIdx] : null;
    if (last && last.time.slice(0, 10) === today) {
      if (last.event === "DayEnd") {
        this.day = today;
        this.lastActivity = now;
        this.mode = Mode.DAY_ENDED;
        this.lastTick = now;
        return [Effect.HIDE_POPUP];
      }
      this.startWorking(now);
      return [Effect.HIDE_POPUP];
    }
    if (last && last.event === "DayStart") {
      let end = rows.slice(lastIdx).reduce((m, r) => (r.time > m ? r.time : m), last.time);
      let screenMin = 0;
      if (lastSeen !== null && lastSeen !== undefined && validEpoch(lastSeen)) {
        const seen = fmtTime(lastSeen);
        if (seen.slice(0, 10) === last.time.slice(0, 10) && seen > end) {
          end = seen;
          screenMin = lastScreenMin;
        }
      }
      this.log.append({ time: end, event: "DayEnd", detail: "auto", seconds: 0, screenMin });
    }
    this._log(now, "DayStart");
    this.startWorking(now);
    return [Effect.HIDE_POPUP];
  }

  endDay(now) {
    this._require(Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED,
      Mode.BREAK, Mode.PAUSED, Mode.AWAY);
    // An Away row already carries the screen minutes before it.
    const screenMin = this.mode === Mode.AWAY ? 0 : this.screenMin();
    this._closeOpen(now, true);
    this._log(now, "DayEnd", "manual", 0, screenMin);
    this.stretch = 0; // counted once; Quit must not log it again
    this.mode = Mode.DAY_ENDED;
    this.interrupted = null;
    this.lastTick = now;
    return [Effect.HIDE_POPUP];
  }

  /** Log the Break/Pause (and optionally Away) row that is still open. */
  _closeOpen(now, includeAway) {
    if (this.mode === Mode.BREAK) {
      this._log(now, "Break", "clicked", Math.max(0, now - this.breakStarted),
        this.breakScreenMin);
    } else if (this.mode === Mode.PAUSED) {
      this._endPause(now);
    } else if (this.mode === Mode.AWAY && includeAway) {
      this._log(now, "Away", "", Math.max(0, now - this.awayFrom), this.awayScreenMin);
    }
  }

  startDay(now) {
    this._require(Mode.DAY_ENDED);
    this._log(now, "DayStart");
    this.startWorking(now);
    return [Effect.HIDE_POPUP];
  }

  /** Saved alongside the state so a closed window can be closed out well. */
  snapshot() {
    return { lastActivity: this.lastActivity, screenMin: this.screenMin() };
  }

  quit(now) { this._log(now, "Quit", "", 0, this.screenMin()); }

  view() {
    const m = this.mode;
    const left = COUNTDOWN.includes(m) ? this.left : null;
    let label;
    if (m === Mode.WORK) label = mmss(this.left);
    else if (m === Mode.SNOOZED) label = `Snoozed ${mmss(this.left)}`;
    else if (m === Mode.DUE) label = "Break due";
    else if (m === Mode.OVERDUE) label = `Overdue ${this.screenMin()}m`;
    else if (m === Mode.BREAK) label = `Break ${mmss(this.left)}`;
    else if (m === Mode.AWAY) label = "Away";
    else if (m === Mode.DAY_ENDED) label = "Day ended";
    else label = `${this.pauseKind} ${mmss(this.left)}`;
    let color = COLORS[m];
    if ([Mode.WORK, Mode.SNOOZED, Mode.DUE].includes(m) &&
        this.stretch >= this.config.overdueSec) color = "red";
    const skipLeft = m === Mode.OVERDUE && this.interrupted ? this.interrupted[1] : null;
    return { mode: m, secondsLeft: left, screenMin: this.screenMin(), color, label,
      skipLeft, pauseKind: m === Mode.PAUSED ? this.pauseKind : null };
  }

  tick(now, idleSec = 0, locked = false) {
    const dt = Math.max(0, now - this.lastTick);
    this.lastTick = now;
    const awaySec = this.config.awaySec;
    const active = idleSec < awaySec && !locked;
    const fresh = active && this.mode !== Mode.AWAY && this.mode !== Mode.DAY_ENDED;
    if (fresh && dt < awaySec) this.lastActivity = now - idleSec;
    const before = now - dt; // the last tick before a sleep
    if (dt >= awaySec && (this.mode === Mode.BREAK || this.mode === Mode.PAUSED) &&
        dateOf(before) !== dateOf(now)) {
      // Slept overnight during a break or pause: it ended when the machine
      // went to sleep, on the previous day.
      if (this.mode === Mode.BREAK) {
        this._log(before, "Break", "auto", before - this.breakStarted, this.breakScreenMin);
        this._enterWork(before, true);
      } else {
        this._endPause(before);
      }
      this.lastTick = now;
      this.lastActivity = Math.max(this.lastActivity, before);
    }
    if (active && this.day !== null && this.day !== dateOf(now)) {
      const effects = [Effect.HIDE_POPUP];
      if (this.mode !== Mode.DAY_ENDED) {
        this._closeOpen(this.lastActivity, false);
        this._log(this.lastActivity, "DayEnd", "auto", 0, this.screenMin());
      }
      this._log(now, "DayStart");
      this.startWorking(now);
      return effects;
    }
    if (this.mode === Mode.DAY_ENDED) return [];
    if (fresh) this.lastActivity = now - idleSec;
    if (SCREEN.includes(this.mode)) {
      if (dt >= awaySec) { // machine slept: the gap was time away
        if (locked || idleSec >= awaySec) {
          // Still at the lock screen: one Away row on return.
          this.awayFrom = now - dt;
          this.awayScreenMin = this.screenMin();
          this.mode = Mode.AWAY;
          this.interrupted = null;
          return [Effect.HIDE_POPUP];
        }
        this._log(now, "Away", "", dt, this.screenMin());
        this._enterWork(now, true);
        return [Effect.HIDE_POPUP];
      }
      if (idleSec >= awaySec || locked) {
        // Idle time may date from a click before a break or pause that has
        // since ended: never back-date into it.
        this.awayFrom = locked ? now : Math.max(now - idleSec, this.workSince);
        if (!locked) {
          // The idle wait was not screen time: count this tick, then take
          // the idle portion back off.
          this.stretch = Math.max(0, this.stretch + dt - (now - this.awayFrom));
        }
        this.awayScreenMin = this.screenMin();
        this.mode = Mode.AWAY;
        this.interrupted = null;
        return [Effect.HIDE_POPUP];
      }
    } else if (this.mode === Mode.AWAY) {
      if (idleSec < awaySec && !locked) {
        this._log(now, "Away", "", Math.max(0, now - this.awayFrom), this.awayScreenMin);
        this._enterWork(now, true);
      }
      return [];
    }
    if (SCREEN.includes(this.mode)) this.stretch += dt;
    if (COUNTDOWN.includes(this.mode)) this.left -= dt;
    const effects = [];
    const overdue = this.stretch >= this.config.overdueSec;
    const nag = this.config.nagRepeatSec;
    if ([Mode.WORK, Mode.SNOOZED, Mode.DUE].includes(this.mode)) {
      const ended = this.mode === Mode.DUE || this.left <= 0;
      if (overdue && (ended || !this.overdueLogged)) {
        // Fires mid-countdown (remember it) or when a countdown ends.
        if (!ended) this.interrupted = [this.mode, this.left];
        if (!this.overdueLogged) {
          this._log(now, "Overdue", "", 0, this.screenMin());
          this.overdueLogged = true;
        }
        this.mode = Mode.OVERDUE;
        this.nagNext = now + nag;
        effects.push(Effect.SHOW_POPUP, Effect.BEEP_OVERDUE);
      } else if (this.mode !== Mode.DUE && this.left <= 0) {
        this.mode = Mode.DUE;
        this.nagNext = now + nag;
        effects.push(Effect.SHOW_POPUP, Effect.BEEP_NORMAL);
      } else if (this.mode === Mode.DUE && now >= this.nagNext) {
        // Keep beeping until the user responds (browser spec, 2026-11-30).
        this.nagNext = now + nag;
        effects.push(Effect.BEEP_NORMAL, Effect.RAISE_POPUP);
      }
    } else if (this.mode === Mode.OVERDUE && now >= this.nagNext) {
      this.nagNext = now + nag;
      effects.push(Effect.BEEP_OVERDUE, Effect.RAISE_POPUP);
    } else if (this.mode === Mode.PAUSED && this.left <= 0) {
      this._endPause(now);
      effects.push(Effect.BEEP_SOFT);
    } else if (this.mode === Mode.BREAK && this.left <= 0) {
      this._log(now, "Break", "auto", now - this.breakStarted, this.breakScreenMin);
      this._enterWork(now, true);
      effects.push(Effect.BEEP_SOFT, Effect.HIDE_POPUP);
    }
    return effects;
  }

  takeBreak(now) {
    this._require(Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED);
    this.breakScreenMin = this.screenMin();
    this.breakStarted = now;
    this.mode = Mode.BREAK;
    this.left = this.config.breakSec;
    this.stretch = 0;
    this.overdueLogged = false;
    this.interrupted = null;
    this.lastTick = now;
    return [Effect.HIDE_POPUP];
  }

  startNext(now) {
    this._require(Mode.BREAK);
    this._log(now, "Break", "clicked", now - this.breakStarted, this.breakScreenMin);
    this._enterWork(now, true);
    return [Effect.HIDE_POPUP];
  }

  snooze(now, minutes) {
    this._require(Mode.DUE);
    if (!SNOOZE_OPTIONS.includes(minutes)) {
      throw new Error(`snooze must be one of ${SNOOZE_OPTIONS.join(", ")}`);
    }
    this._log(now, "Snooze", String(minutes), 0, this.screenMin());
    this.mode = Mode.SNOOZED;
    this.left = minutes * this.config.minute;
    this.lastTick = now;
    return [Effect.HIDE_POPUP];
  }

  skip(now) {
    this._require(Mode.DUE, Mode.OVERDUE);
    this._log(now, "Skip", "", 0, this.screenMin());
    const resume = this.mode === Mode.OVERDUE ? this.interrupted : null;
    this._enterWork(now, false); // screen time carries on
    if (resume) [this.mode, this.left] = resume; // finish the remaining minutes
    return [Effect.HIDE_POPUP];
  }

  pause(now, kind, minutes) {
    this._require(Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED, Mode.BREAK);
    if (kind !== "Meeting" && kind !== "Lunch") throw new Error("kind must be Meeting or Lunch");
    if (!Number.isInteger(minutes) || minutes < 1 || minutes > PAUSE_MAX_MIN) {
      throw new Error(`minutes must be 1 to ${PAUSE_MAX_MIN}`);
    }
    if (this.mode === Mode.BREAK) {
      this._log(now, "Break", "clicked", now - this.breakStarted, this.breakScreenMin);
    }
    this.pauseScreenMin = this.screenMin();
    this.pauseKind = kind;
    this.pauseMinutes = minutes;
    this.pauseStarted = now;
    this.mode = Mode.PAUSED;
    this.left = minutes * this.config.minute;
    this.stretch = 0;
    this.overdueLogged = false;
    this.interrupted = null;
    this.lastTick = now;
    return [Effect.HIDE_POPUP];
  }

  resumeNow(now) {
    this._require(Mode.PAUSED);
    this._endPause(now);
    return [];
  }

  _endPause(now) {
    this._log(now, "Pause", `${this.pauseKind} ${this.pauseMinutes}`,
      Math.max(0, now - this.pauseStarted), this.pauseScreenMin);
    this._enterWork(now, true);
  }
}

// ------------------------------------------------------------ statistics

export const COLOR_HEX = { grey: "#ebedf0", light_green: "#9be9a8", dark_green: "#30a14e",
  light_red: "#ffb3b3", dark_red: "#d73a49" };
export const COLOR_WORDS = { grey: "no data (grey)", dark_green: "dark green (great)",
  light_green: "light green (good)", light_red: "light red (could be better)",
  dark_red: "dark red (many skipped breaks)" };
const GREEN_COLORS = ["dark_green", "light_green"];

export function dayColor(rate) {
  if (rate === null) return "grey";
  if (rate >= GREEN_DARK) return "dark_green";
  if (rate >= GREEN_LIGHT) return "light_green";
  if (rate >= RED_LIGHT) return "light_red";
  return "dark_red";
}

function statsForDayRows(dayRows, liveScreenMin = 0) {
  const s = { breaks: 0, skips: 0, snoozes: 0, overdue: 0, awayMin: 0, pausedMin: 0,
    screenMin: 0, longestMin: liveScreenMin, start: null, end: null, rate: null, color: "grey" };
  let pausedSec = 0, awaySec = 0;
  for (const r of dayRows) {
    const ev = r.event;
    if (ev === "Break") s.breaks++;
    else if (ev === "Skip") s.skips++;
    else if (ev === "Snooze") s.snoozes++;
    else if (ev === "Overdue") s.overdue++;
    else if (ev === "DayStart" && s.start === null) s.start = r.time.slice(11);
    else if (ev === "DayEnd") s.end = r.time.slice(11);
    if (ev === "Pause") pausedSec += r.seconds;
    else if (ev === "Away") awaySec += r.seconds;
    if (["Break", "Pause", "Away", "DayEnd", "Quit"].includes(ev)) s.screenMin += r.screenMin;
    s.longestMin = Math.max(s.longestMin, r.screenMin);
  }
  s.pausedMin = Math.floor(pausedSec / 60);
  s.awayMin = Math.floor(awaySec / 60);
  const total = s.breaks + s.skips;
  s.rate = total ? s.breaks / total : null;
  s.color = dayColor(s.rate);
  return s;
}

export const dayStats = (rows, day, liveScreenMin = 0) =>
  statsForDayRows(rows.filter((r) => r.time.slice(0, 10) === day), liveScreenMin);

function groupByDay(rows) {
  const by = new Map();
  for (const r of rows) {
    const d = r.time.slice(0, 10);
    if (!by.has(d)) by.set(d, []);
    by.get(d).push(r);
  }
  return by;
}

/** [current, best] green-day streaks; grey days neither break nor extend
 * a streak, red days break it. */
export function streaks(rows, today) {
  const by = groupByDay(rows);
  let best = 0, run = 0;
  for (const d of [...by.keys()].sort()) {
    if (d > today) continue;
    const c = statsForDayRows(by.get(d)).color;
    if (c === "grey") continue;
    run = GREEN_COLORS.includes(c) ? run + 1 : 0;
    best = Math.max(best, run);
  }
  return [run, best];
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const countsText = (s) => `${plural(s.breaks, "break")}, ${plural(s.skips, "skip")}, ` +
  `${plural(s.snoozes, "snooze")}, ${s.overdue} overdue`;

/** "H h MM min" from start to end, or null when either is unknown. */
export function workdayLength(s) {
  if (s.start === null || s.end === null) return null;
  const mins = (t) => +t.slice(0, 2) * 60 + +t.slice(3, 5);
  const m = Math.max(0, mins(s.end) - mins(s.start));
  return `${Math.floor(m / 60)} h ${pad(m % 60)} min`;
}

/** [label, value] pairs for today's summary. */
export function summaryLines(s) {
  const length = workdayLength(s);
  return [
    ["Started at", s.start ? s.start.slice(0, 5) : "unknown"],
    ["Ended at", s.end ? s.end.slice(0, 5) : "still going"],
    ...(length ? [["Workday", length]] : []),
    ["Breaks", plural(s.breaks, "break")],
    ["Skipped", plural(s.skips, "skip")],
    ["Snoozed", plural(s.snoozes, "snooze")],
    ["Overdue alerts", String(s.overdue)],
    ["Away from the computer", `${s.awayMin} min`],
    ["Paused", `${s.pausedMin} min`],
    ["Longest stretch without a break", `${s.longestMin} min`],
    ["Today", COLOR_WORDS[s.color]],
  ];
}

function dayTitle(day, s) {
  const start = s.start ? s.start.slice(0, 5) : "";
  let end = s.end ? s.end.slice(0, 5) : "";
  const length = workdayLength(s);
  if (length) end += ` (${length})`;
  return `${day} · ${start}–${end} · ${countsText(s)} · ${s.screenMin} min on screen`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Everything the dashboard draws: 53 weeks of cells ending today. */
export function dashboardModel(rows, today) {
  const by = groupByDay(rows);
  const first = addDays(today, -(weekday(today) + 52 * 7));
  const nDays = daysBetween(first, today) + 1;
  const cells = [], months = [];
  const totals = { breaks: 0, skips: 0, snoozes: 0, overdue: 0 };
  let lastMonth = null;
  for (let i = 0; i < nDays; i++) {
    const day = addDays(first, i);
    const s = statsForDayRows(by.get(day) || []);
    for (const f of Object.keys(totals)) totals[f] += s[f];
    const month = +day.slice(5, 7);
    if (i % 7 === 0 && month !== lastMonth) {
      months.push({ col: Math.floor(i / 7) + 1, label: MONTHS[month - 1] });
      lastMonth = month;
    }
    cells.push({ day, color: s.color, title: dayTitle(day, s) });
  }
  const [current, best] = streaks(rows, today);
  const n = totals.breaks + totals.skips;
  const rate = n ? `${Math.floor(100 * totals.breaks / n)}%` : "n/a";
  return { cells, months, totals, rate, current, best };
}

// ------------------------------------------------------------------- CSV

const TIME_RE = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/;
const INT_RE = /^-?\d+$/;

function csvField(v) {
  const s = String(v);
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

export function toCsv(rows) {
  const lines = [HEADER.join(",")];
  for (const r of rows) {
    lines.push([r.time, r.event, r.detail, r.seconds, r.screenMin].map(csvField).join(","));
  }
  return lines.join("\n") + "\n";
}

function splitCsv(text) {
  const records = [];
  let rec = [], field = "", quoted = false, i = 0;
  while (i < text.length) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { field += '"'; i += 2; continue; }
      if (c === '"') { quoted = false; i++; continue; }
      field += c; i++; continue;
    }
    if (c === '"') { quoted = true; i++; continue; }
    if (c === ",") { rec.push(field); field = ""; i++; continue; }
    if (c === "\r" || c === "\n") {
      rec.push(field); records.push(rec); rec = []; field = "";
      i += c === "\r" && text[i + 1] === "\n" ? 2 : 1;
      continue;
    }
    field += c; i++;
  }
  if (field !== "" || rec.length) { rec.push(field); records.push(rec); }
  return records;
}

/** Rows from CSV text; the header and any malformed line are skipped. */
export function parseCsv(text) {
  const rows = [];
  for (const cols of splitCsv(String(text).replace(/^﻿/, ""))) {
    if (cols.length < 5) continue;
    const [time, event, detail, seconds, screenMin] = cols.map((c) => c.trim());
    if (!TIME_RE.test(time) || !event || !INT_RE.test(seconds) || !INT_RE.test(screenMin)) continue;
    rows.push({ time, event, detail, seconds: +seconds, screenMin: +screenMin });
  }
  return rows;
}

const rowKey = (r) => [r.time, r.event, r.detail, r.seconds, r.screenMin].join("\u0001");

/** Rows of `existing` plus those of `incoming` not already present, in time
 * order (stable, so rows with the same second keep their order). */
export function mergeRows(existing, incoming) {
  const seen = new Set(existing.map(rowKey));
  const out = [...existing];
  for (const r of incoming) {
    const k = rowKey(r);
    if (!seen.has(k)) { seen.add(k); out.push(r); }
  }
  return out.map((r, i) => [r, i])
    .sort((a, b) => (a[0].time < b[0].time ? -1 : a[0].time > b[0].time ? 1 : a[1] - b[1]))
    .map(([r]) => r);
}
