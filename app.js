// Horizon page: runs core.js's engine every second and handles storage,
// the floating window, notifications, sound and idle detection.
import { Config, Engine, Mode, Effect, dateOf, fmtTime, parsePauseMinutes,
  defaultPauseKind, dayStats, summaryLines, dashboardModel, toCsv, parseCsv,
  mergeRows, SNOOZE_OPTIONS } from "./core.js";

const FAST = new URLSearchParams(location.search).has("fast");
const config = FAST ? Config.fast() : new Config();
// Storage, lock and notification names keep the app's first name, "eyebreak",
// so logs saved before the rename carry over.
const KEY = FAST ? "eyebreak-fast." : "eyebreak.";
const TICK_MS = 1000;
const IDLE_THRESHOLD_MS = 60000; // the smallest IdleDetector allows
const RENOTIFY_SEC = 60;         // re-show the Windows notification this often

const $ = (id) => document.getElementById(id);
const nowSec = () => Date.now() / 1000;

// ---------------------------------------------------------------- storage

function load(name, fallback) {
  try {
    const v = JSON.parse(localStorage.getItem(KEY + name));
    return v ?? fallback;
  } catch { return fallback; }
}
function store(name, value) {
  try { localStorage.setItem(KEY + name, JSON.stringify(value)); return true; }
  catch { return false; }
}

let rows = load("rows", []);
if (!Array.isArray(rows)) rows = [];
let storageOk = true;
const log = { append(row) { rows.push(row); saveRows(); } };
function saveRows() { storageOk = store("rows", rows) && storageOk; }

let engine;
function saveState() {
  storageOk = store("state", { engine: engine.toState(), snapshot: engine.snapshot(),
    savedAt: nowSec() }) && storageOk;
}

// ------------------------------------------------------------------ sound

let audio = null;
function unlockAudio() {
  if (!audio) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx) audio = new Ctx();
  }
  audio?.resume?.();
}
const soundOn = () => audio?.state === "running";

function beep(times, freq, gain, gap = 0.3, len = 0.18) {
  if (!audio) return;
  audio.resume();
  for (let i = 0; i < times; i++) {
    const o = audio.createOscillator(), g = audio.createGain();
    const at = audio.currentTime + 0.02 + i * gap;
    o.frequency.value = freq;
    g.gain.setValueAtTime(gain, at);
    g.gain.exponentialRampToValueAtTime(0.0001, at + len);
    o.connect(g).connect(audio.destination);
    o.start(at);
    o.stop(at + len + 0.02);
  }
}
const SOUNDS = {
  [Effect.BEEP_NORMAL]: () => beep(2, 880, 0.3),
  [Effect.BEEP_OVERDUE]: () => beep(5, 1320, 0.4, 0.22),
  [Effect.BEEP_SOFT]: () => beep(1, 660, 0.08),
};

// ---------------------------------------------------------- notifications

let swReg = null;
let lastNotified = 0;
const canNotify = () => "Notification" in window && Notification.permission === "granted";

async function notify(view) {
  if (!canNotify()) return;
  const overdue = view.mode === Mode.OVERDUE;
  const title = overdue ? `No break for ${view.screenMin} min. Look away now!` : "Time for an eye break";
  const body = overdue ? "Take a break, or skip to finish this session."
    : `You've been on screen for ${view.screenMin} min. Look 20 feet away for 20 seconds.`;
  const opts = { body, tag: "eyebreak", renotify: true, requireInteraction: true,
    silent: soundOn(), icon: "icon-192.png",
    actions: [{ action: "break", title: "Take break" },
      { action: overdue ? "skip" : "snooze5", title: overdue ? "Skip" : "Snooze 5 min" }] };
  lastNotified = nowSec();
  try {
    if (swReg) await swReg.showNotification(title, opts);
    else new Notification(title, { body, tag: "eyebreak", requireInteraction: true });
  } catch { /* notifications are a bonus; the page still shows the prompt */ }
}
async function closeNotification() {
  try {
    for (const n of (await swReg?.getNotifications({ tag: "eyebreak" })) || []) n.close();
  } catch { /* ignore */ }
}

// --------------------------------------------------------- idle detection

let idleDetector = null, idleSince = null, screenLocked = false, idleState = "off";

async function startIdle() {
  if (idleDetector || !("IdleDetector" in window)) {
    if (!("IdleDetector" in window)) idleState = "unsupported";
    return;
  }
  try {
    const d = new IdleDetector();
    d.addEventListener("change", () => {
      if (d.userState === "idle") idleSince ??= nowSec() - IDLE_THRESHOLD_MS / 1000;
      else idleSince = null;
      screenLocked = d.screenState === "locked";
      tick();
    });
    await d.start({ threshold: IDLE_THRESHOLD_MS });
    idleDetector = d;
    idleState = "on";
  } catch {
    idleState = "denied";
  }
}
async function idleAllowedWithoutClick() {
  try {
    return (await navigator.permissions.query({ name: "idle-detection" })).state === "granted";
  } catch { return false; }
}

// ------------------------------------------------------- floating window

let pip = null;
let pipError = ""; // why the floating window last failed to open
async function openFloat() {
  if (!("documentPictureInPicture" in window)) return;
  if (pip && !pip.closed) { pip.focus(); return; }
  try {
    pip = await documentPictureInPicture.requestWindow({ width: 300, height: 190 });
    pipError = "";
  } catch (err) {
    pip = null;
    pipError = err?.message || String(err);
    render();
    return;
  }
  const link = pip.document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("style.css", location.href).href;
  pip.document.head.append(link);
  pip.document.title = "Horizon";
  pip.document.body.className = "pip";
  pip.document.body.innerHTML = `<section class="card c-grey"><div class="title"></div>
    <div class="timer"></div><div class="subtitle"></div><div class="actions"></div></section>`;
  pip.addEventListener("pagehide", () => { pip = null; render(); });
  render();
}

// ------------------------------------------------------------- the engine

function handle(effects) {
  const v = engine.view();
  for (const fx of effects) {
    if (SOUNDS[fx]) SOUNDS[fx]();
    if (fx === Effect.SHOW_POPUP) notify(v);
    else if (fx === Effect.RAISE_POPUP && nowSec() - lastNotified >= RENOTIFY_SEC) notify(v);
    else if (fx === Effect.HIDE_POPUP) closeNotification();
  }
  // A prompt closed some other way (away, day rollover): clear its toast.
  const prompting = [Mode.DUE, Mode.OVERDUE].includes(engine.mode);
  if (wasPrompting && !prompting) closeNotification();
  wasPrompting = prompting;
}
let wasPrompting = false;

function tick() {
  const now = nowSec();
  const idleSec = idleSince === null ? 0 : Math.max(0, now - idleSince);
  let effects = [];
  try {
    effects = engine.tick(now, idleSec, screenLocked);
  } catch (err) {
    console.error("tick failed", err);
  }
  handle(effects);
  saveState();
  render();
}

/** Run a user action; actions not allowed in the current mode do nothing. */
function act(fn) {
  try {
    handle(fn(nowSec()) || []);
  } catch (err) {
    console.warn(err.message);
  }
  saveState();
  render();
}

const ACTIONS = {
  takeBreak: () => act((t) => engine.takeBreak(t)),
  startNext: () => act((t) => engine.startNext(t)),
  skip: () => act((t) => engine.skip(t)),
  resume: () => act((t) => engine.resumeNow(t)),
  pause: () => openPauseDialog(),
  startDay: () => act((t) => engine.startDay(t)),
  endDay: () => {
    if (confirm(`End your day at ${fmtTime(nowSec()).slice(11, 16)}?`)) act((t) => engine.endDay(t));
  },
};
for (const m of SNOOZE_OPTIONS) ACTIONS[`snooze${m}`] = () => act((t) => engine.snooze(t, m));

// --------------------------------------------------------------- rendering

function cardContent(v) {
  const mmss = (s) => {
    const n = Math.max(0, Math.trunc(s));
    return `${String(Math.floor(n / 60)).padStart(2, "0")}:${String(n % 60).padStart(2, "0")}`;
  };
  const time = v.secondsLeft === null ? "" : mmss(v.secondsLeft);
  switch (v.mode) {
    case Mode.WORK: return { title: "Working", timer: time,
      subtitle: v.screenMin ? `${v.screenMin} min on screen since your last break` : "Next eye break in",
      buttons: [["Break now", "takeBreak"], ["Pause: meeting / lunch…", "pause"]] };
    case Mode.SNOOZED: return { title: "Snoozed", timer: time, subtitle: "The reminder comes back when this runs out",
      buttons: [["Take break", "takeBreak"], ["Pause: meeting / lunch…", "pause"]] };
    case Mode.DUE: return { title: "Time for an eye break", timer: "🌅",
      subtitle: `You've been on screen for ${v.screenMin} min`,
      buttons: [["Take break", "takeBreak", "primary"], ...SNOOZE_OPTIONS.map((m) => [`Snooze ${m} min`, `snooze${m}`]),
        ["Skip, start next session", "skip"], ["Pause: meeting / lunch…", "pause"]] };
    case Mode.OVERDUE: return { title: `No break for ${v.screenMin} min. Look away now!`, timer: "🌅",
      subtitle: "",
      buttons: [["Take break", "takeBreak", "danger"],
        [v.skipLeft === null ? "Skip, start next session" : `Skip, finish this session (${mmss(v.skipLeft)})`, "skip"],
        ["Pause: meeting / lunch…", "pause"]] };
    case Mode.BREAK: return { title: "On a break", timer: time,
      subtitle: "Look 20 feet away and drink some water",
      buttons: [["Start next session", "startNext", "primary"], ["Pause: meeting / lunch…", "pause"]] };
    case Mode.PAUSED: return { title: `Paused: ${v.pauseKind}`, timer: time,
      subtitle: "Reminders come back by themselves", buttons: [["Resume now", "resume"]] };
    case Mode.AWAY: return { title: "Away", timer: "–", subtitle: "A fresh session starts when you're back",
      buttons: [] };
    default: return { title: "Day ended", timer: "–", subtitle: "Reminders are off until you start a new day",
      buttons: [["Start a new day", "startDay"]] };
  }
}

function fillCard(root, v, c) {
  const card = root.querySelector(".card");
  card.className = `card c-${v.color}`;
  root.querySelector(".title").textContent = c.title;
  root.querySelector(".timer").textContent = c.timer;
  root.querySelector(".subtitle").textContent = c.subtitle;
  const box = root.querySelector(".actions");
  const sig = JSON.stringify(c.buttons);
  if (box.dataset.sig === sig) return; // keep focus and hover between ticks
  box.dataset.sig = sig;
  box.replaceChildren(...c.buttons.map(([label, name, cls]) => {
    const b = box.ownerDocument.createElement("button");
    b.textContent = label;
    if (cls) b.className = cls;
    b.addEventListener("click", () => { unlockAudio(); ACTIONS[name](); });
    return b;
  }));
}

let lastMenuSig = "";
function renderMenu() {
  const m = engine.mode;
  // Break now, Pause and Resume live on the card, next to the timer.
  const items = [["Today's summary", () => togglePanel("summary-panel")]];
  items.push(["Dashboard", () => togglePanel("dashboard-panel")]);
  items.push(m === Mode.DAY_ENDED ? ["Start a new day", ACTIONS.startDay] : ["End my day", ACTIONS.endDay]);
  if ("documentPictureInPicture" in window) items.push(["Open floating timer", () => { unlockAudio(); openFloat(); }]);
  items.push(["Export CSV", exportCsv], ["Import CSV", () => $("import-file").click()]);
  items.push(["Start with Windows…", () => togglePanel("help-panel")]);
  const sig = items.map((i) => i[0]).join("|");
  if (sig === lastMenuSig) return;
  lastMenuSig = sig;
  $("menu").replaceChildren(...items.map(([label, fn]) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.addEventListener("click", fn);
    return b;
  }));
}

async function turnOnNotifications() {
  try { await Notification.requestPermission(); } catch { /* ignore */ }
  render();
}
async function turnOnIdle() {
  try {
    if ((await IdleDetector.requestPermission()) === "granted") await startIdle();
    else idleState = "denied";
  } catch { idleState = "denied"; }
  render();
}

const BLOCKED_HELP = "blocked for this site. To allow it: click the icon at the left of the " +
  "address bar (in the installed app: ⋯ → App info), set it to Allow, then reload";

let lastStatusSig = "";
function renderStatus() {
  const notif = !("Notification" in window) ? "unsupported" : Notification.permission;
  // [ok, text, fix button label, fix action]
  const parts = [
    soundOn() ? [true, "Sound on"] : [false, "Sound off", "Turn on", () => { unlockAudio(); render(); }],
    notif === "granted" ? [true, "Notifications on"]
      : notif === "denied" ? [false, `Notifications ${BLOCKED_HELP}`]
      : notif === "unsupported" ? [false, "Notifications not supported here"]
      : [false, "Notifications off", "Turn on", turnOnNotifications],
    idleState === "on" ? [true, "Away detection on"]
      : idleState === "unsupported" ? [false, "Away detection not supported here (only sleep counts)"]
      : [false, "Away detection off (only sleep counts)", "Turn on", turnOnIdle],
    !("documentPictureInPicture" in window) ? [false, "Floating timer not supported in this browser"]
      : pip ? [true, "Floating timer open"]
      : [false, pipError ? `Floating timer could not open: ${pipError}` : "Floating timer closed",
        "Open", () => { unlockAudio(); openFloat(); }],
    storageOk ? [true, "Log saved"] : [false, "Could not save the log"],
  ];
  // Rebuild only on change, so a button is never replaced under the mouse.
  const sig = parts.map((x) => x.slice(0, 3).join("|")).join("/");
  if (sig === lastStatusSig) return;
  lastStatusSig = sig;
  $("status").replaceChildren(...parts.map(([ok, text, fixLabel, fix]) => {
    const s = document.createElement("span");
    s.textContent = `${ok ? "✓" : "•"} ${text} `;
    if (!ok) s.className = "bad";
    if (fix) {
      const b = document.createElement("button");
      b.className = "fix";
      b.textContent = fixLabel;
      b.addEventListener("click", fix);
      s.append(b);
    }
    return s;
  }));
}

function renderSummary() {
  const v = engine.view();
  const s = dayStats(rows, dateOf(nowSec()), v.screenMin);
  $("summary").replaceChildren(...summaryLines(s).flatMap(([k, val]) => {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = k; dd.textContent = val;
    return [dt, dd];
  }));
}

function renderDashboard() {
  const m = dashboardModel(rows, dateOf(nowSec()));
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const months = el("div", "months");
  for (const { col, label } of m.months) {
    const s = el("span", "", label);
    s.style.gridColumn = col;
    months.append(s);
  }
  const days = el("div", "rows");
  for (const [row, label] of [[1, "Mon"], [3, "Wed"], [5, "Fri"]]) {
    const s = el("span", "", label);
    s.style.gridRow = row;
    days.append(s);
  }
  const grid = el("div", "grid");
  for (const c of m.cells) {
    const d = el("div", `day d-${c.color}`);
    d.title = c.title;
    grid.append(d);
  }
  const wrap = el("div", "wrap");
  wrap.append(el("div"), months, days, grid);
  const legend = el("div", "legend");
  legend.append(el("span", "", "Skipped"),
    ...["grey", "dark_red", "light_red", "light_green", "dark_green"].map((c) => el("div", `sw d-${c}`)),
    el("span", "", "Took breaks"));
  const totals = el("div", "totals");
  for (const [n, label] of [[m.totals.breaks, "breaks taken"], [m.totals.skips, "skipped"],
    [m.totals.snoozes, "snoozed"], [m.totals.overdue, "overdue alerts"], [m.rate, "break rate"],
    [m.current, "current streak (days)"], [m.best, "best streak (days)"]]) {
    const d = el("div");
    d.append(el("b", "", String(n)), label);
    totals.append(d);
  }
  $("dashboard").replaceChildren(wrap, legend, totals);
}

function togglePanel(id) {
  const p = $(id);
  p.hidden = !p.hidden;
  render();
  if (!p.hidden) p.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

let lastDashboardRows = -1;
function render() {
  const v = engine.view();
  const c = cardContent(v);
  fillCard(document, v, c);
  if (pip) fillCard(pip.document, v, c);
  document.title = `${v.label} · Horizon`;
  renderMenu();
  renderStatus();
  if (!$("summary-panel").hidden) renderSummary();
  if (!$("dashboard-panel").hidden && rows.length !== lastDashboardRows) {
    lastDashboardRows = rows.length;
    renderDashboard();
  }
  if ($("dashboard-panel").hidden) lastDashboardRows = -1;
}

// ----------------------------------------------------------- pause dialog

function openPauseDialog() {
  const dlg = $("pause-dialog");
  const kind = defaultPauseKind(nowSec());
  for (const r of dlg.querySelectorAll("input[name=kind]")) r.checked = r.value === kind;
  $("pause-min").value = "";
  $("pause-error").textContent = "";
  dlg.showModal();
  $("pause-min").focus();
}
$("pause-form").addEventListener("submit", (e) => {
  if (e.submitter?.value === "cancel") return;
  try {
    const minutes = parsePauseMinutes($("pause-min").value);
    const kind = $("pause-form").querySelector("input[name=kind]:checked")?.value || "Meeting";
    act((t) => engine.pause(t, kind, minutes));
  } catch (err) {
    e.preventDefault();
    $("pause-error").textContent = err.message;
  }
});

// ------------------------------------------------------- import / export

function exportCsv() {
  const blob = new Blob([toCsv(rows)], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "horizon-log.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
$("import-file").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  const incoming = parseCsv(await file.text());
  const before = rows.length;
  rows = mergeRows(rows, incoming);
  saveRows();
  lastDashboardRows = -1;
  render();
  alert(`Imported ${rows.length - before} new rows (${incoming.length - (rows.length - before)} were already here).`);
});

// ------------------------------------------------------------ start gate

async function onStartClick() {
  unlockAudio();
  if ("Notification" in window && Notification.permission === "default") {
    try { await Notification.requestPermission(); } catch { /* ignore */ }
  }
  if ("IdleDetector" in window && !idleDetector) {
    try {
      if ((await IdleDetector.requestPermission()) === "granted") await startIdle();
      else idleState = "denied";
    } catch { idleState = "denied"; }
  }
  try { await navigator.storage?.persist?.(); } catch { /* ignore */ }
  await openFloat();
  $("gate").hidden = true;
  render();
}

// ------------------------------------------------------------------ main

function boot() {
  const saved = load("state", null);
  engine = saved ? Engine.fromState(config, log, saved.engine) : null;
  if (!engine) {
    engine = new Engine(config, log);
    const snap = saved?.snapshot;
    handle(engine.begin(nowSec(), rows.slice(), snap?.lastActivity ?? null, snap?.screenMin ?? 0));
  }
  if (FAST) $("fast-tag").hidden = false;
  $("gate").hidden = false;
  $("start-btn").addEventListener("click", onStartClick);

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("sw.js").then((r) => { swReg = r; }).catch(() => {});
    navigator.serviceWorker.ready.then((r) => { swReg = r; });
    navigator.serviceWorker.addEventListener("message", (e) => {
      const a = e.data?.action;
      if (a === "break") ACTIONS.takeBreak();
      else if (a === "skip") ACTIONS.skip();
      else if (a === "snooze5") ACTIONS.snooze5();
    });
  }
  idleAllowedWithoutClick().then((ok) => { if (ok) startIdle(); });

  addEventListener("beforeunload", (e) => {
    saveState();
    if (engine.mode !== Mode.DAY_ENDED) { e.preventDefault(); e.returnValue = ""; }
  });
  document.addEventListener("visibilitychange", tick);
  addEventListener("pointerdown", unlockAudio, { capture: true });
  addEventListener("keydown", unlockAudio, { capture: true });

  tick();
  setInterval(tick, TICK_MS);
}

if (navigator.locks) {
  navigator.locks.request("eyebreak" + (FAST ? "-fast" : ""), { ifAvailable: true }, (lock) => {
    if (!lock) {
      $("other-copy").hidden = false;
      $("card").hidden = true;
      return undefined;
    }
    boot();
    return new Promise(() => {}); // hold the lock while this page is open
  });
} else {
  boot();
}
