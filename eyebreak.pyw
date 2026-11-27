"""EyeBreak: Windows UI shell (tkinter) around eyebreak_core.

Run with pythonw. Options: --fast (1 minute = 1 second, for testing) and
--data-dir PATH (log, settings.json, state.json and dashboard.html; default: this folder).
"""
import argparse
import ctypes
import os
import socket
import sys
import threading
import time
import traceback
import webbrowser
from ctypes import wintypes
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

core = None  # eyebreak_core, imported in main() so a failure gets logged

PORT = 47820
PORT_FAST = 47821
MINI_W, MINI_H = 160, 40
DRAG_THRESHOLD = 4  # pixels a press must move before it counts as a drag
MINI_COLORS = {  # view().color -> (background, text)
    "grey": ("#e1e4e8", "#24292f"),
    "yellow": ("#ffd33d", "#24292f"),
    "red": ("#d73a49", "#ffffff"),
    "green": ("#34d058", "#24292f"),
    "blue": ("#79b8ff", "#24292f"),
}
BEEPS = {  # effect name -> (count, Hz, ms)
    "BEEP_NORMAL": (2, 880, 200),
    "BEEP_OVERDUE": (5, 1200, 180),
    "BEEP_SOFT": (1, 660, 120),
}
FONT = "Segoe UI"


def write_error(data_dir: Path, text: str) -> None:
    """Append to eyebreak-error.log (pythonw has no console)."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for folder in (data_dir, HERE):
        try:
            with open(Path(folder) / "eyebreak-error.log", "a",
                      encoding="utf-8") as f:
                f.write(f"--- {stamp}\n{text.rstrip()}\n")
            return
        except OSError:
            continue


def mmss(seconds) -> str:
    s = max(0, int(seconds or 0))
    return f"{s // 60:02d}:{s % 60:02d}"


# ------------------------------------------------------------ Windows helpers

class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    get_ticks = ctypes.windll.kernel32.GetTickCount64
    get_ticks.restype = ctypes.c_ulonglong
    # dwTime is a 32-bit tick count; compare modulo 2**32 to survive wrap.
    idle_ms = (get_ticks() - info.dwTime) & 0xFFFFFFFF
    return idle_ms / 1000.0


def screen_locked() -> bool:
    user32 = ctypes.windll.user32
    user32.OpenInputDesktop.restype = ctypes.c_void_p
    user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL,
                                        wintypes.DWORD)
    user32.CloseDesktop.argtypes = (ctypes.c_void_p,)
    handle = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not handle:
        return True
    user32.CloseDesktop(handle)
    return False


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def monitor_work_area(x: int, y: int, w: int, h: int):
    """(left, top, right, bottom) work area of the monitor that overlaps the
    rectangle, or None when no monitor does (e.g. it was unplugged)."""
    user32 = ctypes.windll.user32
    user32.MonitorFromRect.restype = ctypes.c_void_p
    user32.MonitorFromRect.argtypes = (ctypes.POINTER(wintypes.RECT),
                                       wintypes.DWORD)
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.GetMonitorInfoW.argtypes = (ctypes.c_void_p,
                                       ctypes.POINTER(MONITORINFO))
    rect = wintypes.RECT(x, y, x + w, y + h)
    monitor = user32.MonitorFromRect(ctypes.byref(rect), 0)  # DEFAULTTONULL
    if not monitor:
        return None
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    r = info.rcWork
    return (r.left, r.top, r.right, r.bottom)


def play(effect) -> None:
    import winsound
    count, freq, ms = BEEPS[effect.value]

    def run():
        for _ in range(count):
            winsound.Beep(freq, ms)

    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------ single instance

def acquire_instance(port: int):
    """Return a listening socket, or None after asking the running copy to
    show itself."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen(5)
        return sock
    except OSError:
        sock.close()
    with socket.create_connection(("127.0.0.1", port), timeout=3) as c:
        c.sendall(b"show")
    return None


def serve_instance(sock, on_show) -> None:
    while True:
        try:
            conn, _ = sock.accept()
        except OSError:
            return  # socket closed on quit
        with conn:
            conn.settimeout(2)
            try:
                data = conn.recv(16)
            except OSError:
                continue
        if data.strip() == b"show":
            on_show()


# ------------------------------------------------------------ the app

class App:
    def __init__(self, fast: bool, data_dir: Path, sock):
        import tkinter as tk
        from tkinter import messagebox
        self.tk, self.messagebox = tk, messagebox
        self.fast = fast
        self.data_dir = data_dir
        self.sock = sock
        self.settings_path = data_dir / "settings.json"
        self.settings = core.load_settings(self.settings_path)
        self.state_path = data_dir / "state.json"
        self.state_saved_at = 0.0  # monotonic time of the last state save
        self.log = core.CsvLog(data_dir / "eye-breaks-log.csv")
        self.engine = core.Engine(core.Config.fast() if fast else core.Config(),
                                  self.log)
        self.script = str(Path(__file__).resolve())
        self.pythonw = str(Path(sys.executable).with_name("pythonw.exe"))
        self.startup_dir = (Path(os.environ["APPDATA"])
                            / "Microsoft/Windows/Start Menu/Programs/Startup")

        self.root = root = tk.Tk()
        root.report_callback_exception = self.on_callback_error
        root.title("EyeBreak")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        x, y = self.initial_position()
        root.geometry(f"{MINI_W}x{MINI_H}+{x}+{y}")
        self.mini = tk.Label(root, font=(FONT, 12, "bold"))
        self.mini.pack(fill="both", expand=True)
        root.bind("<ButtonPress-1>", self.drag_start)
        root.bind("<B1-Motion>", self.drag_move)
        root.bind("<ButtonRelease-1>", self.drag_end)
        root.bind("<Double-Button-1>", lambda e: self.show_summary())
        root.bind("<Button-3>", self.show_menu)
        self.drag = None
        self.topmost_at = 0.0  # last time -topmost was re-applied
        self.tick_failures = 0  # consecutive tick exceptions
        self.tick_error_logged_at = 0.0
        self.tick_error_shown = False
        self.menu = tk.Menu(root, tearoff=0)
        self.startup_var = tk.BooleanVar(value=self.settings["startup"])

        self.popup = tk.Toplevel(root)
        self.popup.withdraw()
        self.popup.title("EyeBreak")
        self.popup.resizable(False, False)
        self.popup.attributes("-topmost", True)
        self.popup.attributes("-toolwindow", True)  # no minimize/maximize
        self.popup.protocol("WM_DELETE_WINDOW", lambda: None)
        self.popup_mode = None
        self.popup_recentre = True  # centre on the next show (see build_popup)
        self.popup_live = {}  # widgets refreshed every tick
        self.pause_dialog = None
        self.pause_entry = None
        self.summary = None

    def initial_position(self):
        """Saved spot, clamped into the monitor it is on; the default
        bottom-right of the primary screen when it is on none (any more)."""
        sx, sy = self.settings["x"], self.settings["y"]
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        if sx is not None and sy is not None:
            try:
                area = monitor_work_area(sx, sy, MINI_W, MINI_H)
            except Exception:
                write_error(self.data_dir, traceback.format_exc())
                area = (0, 0, screen_w, screen_h)
            if area is not None:
                left, top, right, bottom = area
                return core.clamp_position(sx, sy, MINI_W, MINI_H, right,
                                           bottom, left=left, top=top)
        return core.clamp_position(None, None, MINI_W, MINI_H, screen_w,
                                   screen_h)

    # -- startup / exit ------------------------------------------------
    def run(self) -> None:
        state = core.load_state(self.state_path)
        self.apply(self.engine.begin(
            time.time(), self.log.read_all(), state.get("last_activity"),
            state.get("screen_min", 0)))
        if self.settings["startup"] and not self.fast:
            self.update_startup(True)
        threading.Thread(target=serve_instance, daemon=True, args=(
            self.sock, lambda: self.root.after(0, self.show_mini))).start()
        self.root.after(1000, self.loop)
        self.root.mainloop()

    def confirm_quit(self) -> None:
        if self.messagebox.askyesno(
                "EyeBreak", "Quit EyeBreak? Reminders will stop until you "
                "start it again.", parent=self.root):
            self.quit()

    def quit(self) -> None:
        # The window must close even if logging the Quit row fails; an
        # exception still reaches report_callback_exception and is logged.
        self.save_state()
        try:
            self.engine.quit(time.time())
        finally:
            try:
                self.sock.close()
            finally:
                self.root.destroy()

    def on_callback_error(self, exc, value, tb) -> None:
        write_error(self.data_dir,
                    "".join(traceback.format_exception(exc, value, tb)))

    # -- engine glue ---------------------------------------------------
    def loop(self) -> None:
        try:
            self.apply(self.engine.tick(time.time(), idle_seconds(),
                                        screen_locked()))
            self.tick_failures = 0
            if time.monotonic() - self.state_saved_at >= 60:
                self.save_state()
        except Exception:
            self.on_tick_error(traceback.format_exc())
        finally:
            self.root.after(1000, self.loop)

    def save_state(self) -> None:
        """Write state.json (last activity, screen minutes); never fatal."""
        self.state_saved_at = time.monotonic()
        try:
            core.save_state(self.state_path, self.engine.snapshot())
        except OSError:
            write_error(self.data_dir, traceback.format_exc())

    def on_tick_error(self, text: str) -> None:
        """Log a failing tick at most once a minute; after 10 failures in a
        row tell the user once, since reminders have stopped working."""
        self.tick_failures += 1
        now = time.monotonic()
        if now - self.tick_error_logged_at >= 60 or not self.tick_error_logged_at:
            self.tick_error_logged_at = now
            write_error(self.data_dir, text)
        if self.tick_failures >= 10 and not self.tick_error_shown:
            self.tick_error_shown = True
            # A native box on its own thread, so the Tk loop keeps running.
            threading.Thread(target=show_tick_failure, daemon=True).start()

    def act(self, action) -> None:
        """Run an engine action (a function of `now`) and apply its effects."""
        try:
            effects = action(time.time())
        except ValueError:  # the mode changed under an open menu/dialog
            write_error(self.data_dir, traceback.format_exc())
            effects = []
        self.apply(effects)

    def apply(self, effects) -> None:
        Mode, Effect = core.Mode, core.Effect
        mode = self.engine.mode
        changed = mode != self.popup_mode
        if changed:
            self.build_popup()
        for effect in effects:
            if effect in (Effect.SHOW_POPUP, Effect.RAISE_POPUP):
                self.show_popup()
            elif effect == Effect.HIDE_POPUP:
                self.popup.withdraw()
            else:
                play(effect)
        if changed and mode == Mode.BREAK:
            self.show_popup()  # the pop-up switches to the break countdown
        if mode not in (Mode.DUE, Mode.OVERDUE, Mode.BREAK):
            self.popup.withdraw()
        self.refresh()

    def refresh(self) -> None:
        self.keep_mini_visible()
        view = self.engine.view()
        bg, fg = MINI_COLORS[view.color]
        self.mini.config(text="\U0001F441  " + view.label, bg=bg, fg=fg)
        live = self.popup_live
        if "screen" in live:
            live["screen"].config(text=live["screen_fmt"].format(view.screen_min))
        if "countdown" in live:
            live["countdown"].config(text=mmss(view.seconds_left))

    # -- mini window ---------------------------------------------------
    def keep_mini_visible(self) -> None:
        """Win+D or a display change can hide the borderless window, which
        has no taskbar entry: bring it back, and re-assert -topmost about
        once a minute."""
        root = self.root
        if root.state() != "normal":
            root.deiconify()
        now = time.monotonic()
        if now - self.topmost_at >= 60:
            self.topmost_at = now
            root.attributes("-topmost", True)

    def show_mini(self) -> None:
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.lift()

    def drag_start(self, event) -> None:
        # (offset x, offset y, press x, press y, moved)
        self.drag = (event.x_root - self.root.winfo_x(),
                     event.y_root - self.root.winfo_y(),
                     event.x_root, event.y_root, False)

    def drag_move(self, event) -> None:
        if self.drag:
            dx, dy, px, py, moved = self.drag
            if not moved and max(abs(event.x_root - px),
                                 abs(event.y_root - py)) < DRAG_THRESHOLD:
                return  # still a click, not a drag
            self.root.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")
            self.drag = (dx, dy, px, py, True)

    def drag_end(self, event) -> None:
        if self.drag is None:
            return
        moved = self.drag[4]
        self.drag = None
        if moved:
            self.settings["x"] = self.root.winfo_x()
            self.settings["y"] = self.root.winfo_y()
            core.save_settings(self.settings_path, self.settings)
        elif self.engine.mode in (core.Mode.DUE, core.Mode.OVERDUE,
                                  core.Mode.BREAK):
            self.show_popup()  # a click brings a covered pop-up back

    def show_menu(self, event) -> None:
        Mode = core.Mode
        mode = self.engine.mode
        working = (Mode.WORK, Mode.DUE, Mode.OVERDUE, Mode.SNOOZED)
        m = self.menu
        m.delete(0, "end")
        if mode in working:
            m.add_command(label="Break now",
                          command=lambda: self.act(self.engine.take_break))
        if mode in working + (Mode.BREAK,):
            m.add_command(label="Pause: meeting / lunch…",
                          command=self.show_pause_dialog)
        if mode == Mode.PAUSED:
            m.add_command(label="Resume now",
                          command=lambda: self.act(self.engine.resume_now))
        m.add_separator()
        m.add_command(label="Today's summary", command=self.show_summary)
        m.add_command(label="Open dashboard", command=self.open_dashboard)
        m.add_separator()
        if mode == Mode.DAY_ENDED:
            m.add_command(label="Start a new day",
                          command=lambda: self.act(self.engine.start_day))
        else:
            m.add_command(label="End my day…", command=self.end_day)
        m.add_checkbutton(label="Start with Windows", variable=self.startup_var,
                          command=self.toggle_startup,
                          state="disabled" if self.fast else "normal")
        m.add_separator()
        m.add_command(label="Quit", command=self.confirm_quit)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    # -- menu actions --------------------------------------------------
    def end_day(self) -> None:
        when = datetime.now().strftime("%H:%M")
        if self.messagebox.askyesno("EyeBreak", f"End your day at {when}?",
                                    parent=self.root):
            self.act(self.engine.end_day)

    def show_summary(self) -> None:
        tk = self.tk
        if self.summary is not None and self.summary.winfo_exists():
            self.summary.destroy()
        text = core.format_summary(core.day_stats(
            self.log.read_all(), date.today(), self.engine.view().screen_min))
        win = self.summary = tk.Toplevel(self.root)
        win.title("EyeBreak – today")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        tk.Label(win, text="Today", font=(FONT, 13, "bold")).pack(
            anchor="w", padx=16, pady=(14, 4))
        tk.Label(win, text=text, font=(FONT, 10), justify="left").pack(
            anchor="w", padx=16)
        tk.Button(win, text="Close", width=10, command=win.destroy).pack(
            pady=12)
        win.bind("<Escape>", lambda e: win.destroy())
        self.center(win)
        win.lift()
        win.focus_force()

    def open_dashboard(self) -> None:
        try:
            path = core.write_dashboard(self.data_dir / "dashboard.html",
                                        self.log.read_all(), date.today())
        except OSError as e:
            self.messagebox.showerror("EyeBreak",
                                      f"Could not write the dashboard:\n{e}",
                                      parent=self.root)
            return
        webbrowser.open(path.resolve().as_uri())

    def toggle_startup(self) -> None:
        enabled = self.startup_var.get()
        if self.update_startup(enabled):
            self.settings["startup"] = enabled
            core.save_settings(self.settings_path, self.settings)
        else:
            self.startup_var.set(not enabled)

    def update_startup(self, enabled: bool) -> bool:
        try:
            core.set_startup(enabled, self.startup_dir, self.pythonw,
                             self.script)
            return True
        except OSError as e:
            write_error(self.data_dir, traceback.format_exc())
            self.messagebox.showerror(
                "EyeBreak", f"Could not change Start with Windows:\n{e}",
                parent=self.root)
            return False

    # -- pop-up --------------------------------------------------------
    def build_popup(self) -> None:
        # A pop-up for a new mode starts centred; later raises keep wherever
        # the user dragged it.
        self.popup_recentre = True
        tk, Mode = self.tk, core.Mode
        view = self.engine.view()
        self.popup_mode = view.mode
        self.popup_live = {}
        for child in self.popup.winfo_children():
            child.destroy()
        bg, fg = {Mode.DUE: MINI_COLORS["yellow"],
                  Mode.OVERDUE: MINI_COLORS["red"],
                  Mode.BREAK: MINI_COLORS["green"]}.get(view.mode, ("#ffffff", "#24292f"))
        self.popup.config(bg=bg)
        body = tk.Frame(self.popup, bg=bg, padx=24, pady=18)
        body.pack(fill="both", expand=True)

        def label(text, size=11, bold=False):
            w = tk.Label(body, text=text, bg=bg, fg=fg, justify="left",
                         font=(FONT, size, "bold" if bold else "normal"))
            w.pack(anchor="w", pady=(0, 4))
            return w

        def button(text, command, parent=body):
            b = tk.Button(parent, text=text, command=command,
                          font=(FONT, 10), padx=10, pady=3)
            if parent is body:
                b.pack(fill="x", pady=3)
            return b

        pause = ("Pause: meeting / lunch…", self.show_pause_dialog)
        if view.mode == Mode.DUE:
            label("Time for an eye break", 14, bold=True)
            self.popup_live["screen_fmt"] = "You've been on screen for {} min"
            self.popup_live["screen"] = label("")
            tk.Frame(body, bg=bg, height=8).pack()
            button("Take break", lambda: self.act(self.engine.take_break))
            row = tk.Frame(body, bg=bg)
            row.pack(fill="x")
            for i, minutes in enumerate(core.SNOOZE_OPTIONS):
                button(f"Snooze {minutes} min",
                       lambda m=minutes: self.act(
                           lambda now: self.engine.snooze(now, m)),
                       parent=row).pack(side="left", fill="x", expand=True,
                                        padx=(0 if i == 0 else 3, 0), pady=3)
            button("Skip, start next session",
                   lambda: self.act(self.engine.skip))
            button(*pause)
        elif view.mode == Mode.OVERDUE:
            self.popup_live["screen_fmt"] = "No break for {} min. Look away now!"
            self.popup_live["screen"] = label("", 14, bold=True)
            tk.Frame(body, bg=bg, height=8).pack()
            button("Take break", lambda: self.act(self.engine.take_break))
            skip = (f"Skip, finish this session ({mmss(view.skip_left)})"
                    if view.skip_left is not None
                    else "Skip, start next session")
            button(skip, lambda: self.act(self.engine.skip))
            button(*pause)
        elif view.mode == Mode.BREAK:
            label("Go drink some water. Look 20 feet (6 m) away.", 12,
                  bold=True)
            self.popup_live["countdown"] = label("", 28, bold=True)
            button("Start next session",
                   lambda: self.act(self.engine.start_next))

    def show_popup(self) -> None:
        if self.popup_mode != self.engine.mode:
            self.build_popup()
        self.refresh()
        if self.popup_recentre:
            self.popup_recentre = False
            self.center(self.popup)
        self.popup.deiconify()
        self.popup.attributes("-topmost", True)
        self.popup.lift()
        if self.pause_dialog is not None and self.pause_dialog.winfo_exists():
            # Keep the open dialog above the pop-up, with its Entry focused.
            self.pause_dialog.lift()
            self.pause_entry.focus_force()
        else:
            self.popup.focus_force()

    def center(self, win) -> None:
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        x = (win.winfo_screenwidth() - w) // 2
        y = (win.winfo_screenheight() - h) // 3
        win.geometry(f"+{x}+{y}")

    # -- pause dialog --------------------------------------------------
    def show_pause_dialog(self) -> None:
        tk = self.tk
        if self.pause_dialog is not None and self.pause_dialog.winfo_exists():
            self.pause_dialog.lift()
            return
        win = self.pause_dialog = tk.Toplevel(self.root)
        win.title("EyeBreak")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        body = tk.Frame(win, padx=20, pady=14)
        body.pack()
        tk.Label(body, text="Pause reminders", font=(FONT, 12, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        kind = tk.StringVar(value=core.default_pause_kind(datetime.now()))
        for col, name in enumerate(("Meeting", "Lunch")):
            tk.Radiobutton(body, text=name, value=name, variable=kind,
                           font=(FONT, 10)).grid(row=1, column=col, sticky="w")
        tk.Label(body, text="For", font=(FONT, 10)).grid(row=2, column=0,
                                                          sticky="w", pady=6)
        entry = self.pause_entry = tk.Entry(body, width=6, font=(FONT, 10))
        entry.grid(row=2, column=1, sticky="w")
        tk.Label(body, text="minutes", font=(FONT, 10)).grid(row=2, column=2,
                                                              sticky="w")
        error = tk.Label(body, text="", fg="#d73a49", font=(FONT, 9))
        error.grid(row=3, column=0, columnspan=3, sticky="w")

        def confirm(event=None):
            try:
                minutes = core.parse_pause_minutes(entry.get())
            except ValueError as e:
                error.config(text=str(e))
                entry.focus_set()
                return
            win.destroy()
            self.act(lambda now: self.engine.pause(now, kind.get(), minutes))

        buttons = tk.Frame(body)
        buttons.grid(row=4, column=0, columnspan=3, sticky="e", pady=(8, 0))
        tk.Button(buttons, text="Pause", width=9, command=confirm).pack(
            side="left", padx=(0, 6))
        tk.Button(buttons, text="Cancel", width=9, command=win.destroy).pack(
            side="left")
        win.bind("<Return>", confirm)
        win.bind("<Escape>", lambda e: win.destroy())
        self.center(win)
        win.lift()
        win.grab_set()
        win.focus_force()
        entry.focus_force()


def show_fatal(error: Exception) -> None:
    """pythonw has no console: tell the user the app did not start. A
    native message box is used (MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST)
    because a Tk one opens behind other windows and needs Tk to work."""
    try:
        ctypes.windll.user32.MessageBoxW(
            None, f"EyeBreak could not start: {error}.\n\n"
            "Details in eyebreak-error.log.", "EyeBreak", 0x10 | 0x10000 | 0x40000)
    except Exception:
        pass  # already logged; there is no other way to report it


def show_tick_failure() -> None:
    """Shown once when the timer keeps failing (see App.on_tick_error)."""
    try:
        ctypes.windll.user32.MessageBoxW(
            None, "EyeBreak has a problem and reminders may not work.\n\n"
            "Details in eyebreak-error.log. Restarting EyeBreak may help.",
            "EyeBreak", 0x30 | 0x10000 | 0x40000)
    except Exception:
        pass  # already logged


def parse_args(argv):
    p = argparse.ArgumentParser(description="EyeBreak 20-20-20 reminder")
    p.add_argument("--fast", action="store_true",
                   help="1 minute takes 1 second (testing)")
    p.add_argument("--data-dir", help="folder for the log and settings")
    return p.parse_args(argv)


def main() -> None:
    global core
    args = parse_args(sys.argv[1:])
    data_dir = Path(args.data_dir) if args.data_dir else HERE
    try:
        import eyebreak_core
        core = eyebreak_core
        data_dir.mkdir(parents=True, exist_ok=True)
        sock = acquire_instance(PORT_FAST if args.fast else PORT)
        if sock is None:
            return  # the running copy brings its window forward
        App(args.fast, data_dir, sock).run()
    except Exception as e:
        write_error(data_dir, traceback.format_exc())
        show_fatal(e)
        sys.exit(1)


if __name__ == "__main__":
    main()
