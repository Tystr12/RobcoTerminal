#!/usr/bin/env python3
"""ROBCO PRIMARY OPTION MENU - an ISPF-style front door for the console.

Type an option and press Enter (like 'Option ===> 1'), or use Up/Down + Enter.
F3 logs off. Other screens are started as separate programs and return here.
"""
import curses
import getpass
import os
import signal
import subprocess
import sys
import time

from robco_ui import DELAYS, LOGO, UI, logo_frame, read, ticker_frame

HERE = os.path.dirname(os.path.abspath(__file__))


def script(name):
    return [sys.executable, os.path.join(HERE, name)]


OPTIONS = [
    ("0", "Settings", "Terminal and display parameters", script("robco-setup.py")),
    ("1", "Monitor", "Live system monitor and process table", script("robco-monitor.py")),
    ("2", "Terminal", "Command shell (type exit to return)", [os.environ.get("SHELL", "/bin/sh")]),
    ("3", "Hack", "Break into a locked terminal", script("robco-hack.py")),
    ("W", "NetNavigator", "Surf the World Wide Web, 1997 style", script("robco-web.py")),
    ("4", "Workstation", "Start the graphical desktop", ["startx"]),
    ("5", "Files", "Browse, view, edit and delete files", script("robco-files.py")),
    ("6", "Network", "Wi-Fi networks and connections", script("robco-wifi.py")),
    ("7", "Logs", "Personal log book", script("robco-journal.py")),
    ("8", "Editor", "Edit text and code files", script("robco-edit.py")),
    ("D", "Code", "Editor + terminal (F9 = run)", script("robco-code.py")),
    ("9", "Security", "System, login and error logs", script("robco-syslog.py")),
    ("N", "Notes", "Quick memos with a timestamp", script("robco-notes.py")),
    ("C", "Calc", "Calculator with a paper tape", script("robco-calc.py")),
    ("U", "Updates", "Install system updates with progress", script("robco-update.py")),
    ("B", "Backup", "Copy a folder to a drive (rsync)", script("robco-backup.py")),
    ("L", "Lock", "Lock the terminal (needs password)", "lock"),
    ("V", "Saver", "Start the screensaver now", "saver"),
    ("R", "Reboot", "Restart the system", "reboot"),
    ("S", "Shutdown", "Power off the system", "poweroff"),
]

# GROUPED layout: a short top list; the rest live in sub-menus. Every option still answers to
# its own key from anywhere (type U + Enter runs Updates even from the top list).
TOP_KEYS = ["0", "5", "2", "4", "T", "G", "Y", "L", "V", "R", "S"]
GROUPS = {
    "T": ("Tools", "Notes, calc, editor, code, log book", ["N", "C", "8", "D", "7"]),
    "G": ("Games", "Hack a terminal, surf the Web", ["3", "W"]),
    "Y": ("System", "Monitor, network, updates, backup", ["1", "6", "U", "B", "9"]),
}
TAB_DEFS = [
    ("MAIN", ["0", "5", "2", "4"]),
    ("TOOLS", ["N", "C", "8", "D", "7"]),
    ("GAMES", ["3", "W"]),
    ("SYSTEM", ["1", "6", "U", "B", "9"]),
    ("POWER", ["L", "V", "R", "S"]),
]
LAYOUTS = ("GROUPED", "TABS", "CLASSIC", "COMPACT", "GRID", "MINIMAL")
ICON_LAYOUTS = ("GROUPED", "TABS", "CLASSIC", "MINIMAL")
GRID_COLS = 3
BY_KEY = {o[0]: o for o in OPTIONS}
for _k, (_n, _d, _c) in GROUPS.items():
    BY_KEY[_k] = (_k, _n, _d, ("group", _k))

WIDTH = 78
ICON = [
    ".-------------.",
    "| .---------. |",
    "| |{c0}| |",
    "| |ROBCO    | |",
    "| |TERMLINK | |",
    "| |         | |",
    "| '---------' |",
    "'-------------'",
    "  /___________\\",
]


def uptime():
    try:
        secs = int(float(read("/proc/uptime").split()[0]))
    except (IndexError, ValueError):
        return "?"
    d, r = divmod(secs, 86400)
    h, r = divmod(r, 3600)
    return (f"{d}D " if d else "") + f"{h}H {r // 60:02d}M"


class Main:
    def __init__(self, ui):
        self.ui = ui
        self.sel = 0
        self.group = None
        self.tab = 0
        self.buf = ""
        self.msg = ""
        self.last_key = time.time()
        self.intro_done = False
        self.autolock_off = False

    def cursor_on(self):
        """Blink the input cursor, but keep it solid while you are typing."""
        if not self.fx() or time.time() - self.last_key < 0.6:
            return True
        return int(time.time() * 2) % 2 == 0

    def logo_text(self):
        return logo_frame(self.ui.s.get("logo_fx", "TYPE"))

    def fx(self):
        return self.ui.s.get("menu_fx", "ON") == "ON"

    def intro(self):
        """Type the menu onto the screen like a terminal coming alive. Any key skips."""
        ui = self.ui
        ops = []
        self.draw(rec=ops)
        if not ops:
            return
        scr = ui.scr
        scr.erase()
        scr.timeout(0)
        skip = False
        try:
            for op in ops:
                if scr.getch() != -1:
                    skip = True
                    break
                if op[0] == "b":
                    ui.box(op[1], op[2], op[3], op[4])
                    scr.refresh()
                    time.sleep(0.12)
                    continue
                if op[0] == "r":
                    ui.rule(op[1], op[2], op[3], op[4])
                    scr.refresh()
                    time.sleep(0.03)
                    continue
                _, y, x, text, attr = op
                step = 3 if len(text) > 12 else 2
                ui.sound.play("click")
                for i in range(0, len(text), step):
                    ui.put(y, x + i, text[i:i + step], attr)
                    scr.refresh()
                    time.sleep(0.006)
        finally:
            scr.timeout(ui.tmo)
        scr.erase()

    def lock_limit(self):
        if self.autolock_off:
            return None
        v = self.ui.s.get("auto_lock", "10M")
        return None if v == "OFF" else DELAYS.get(v)

    def lock(self, auto=True):
        """Run the lock screen and do not come back until it exits with code 0 (right
        password). If it crashes or is killed, start it again - failing 'open' would let
        someone walk past the lock. Code 2 means it cannot lock this account (no sudo
        rights, or passwordless sudo); auto-lock then switches itself off for this session."""
        ui = self.ui
        ui.scr.refresh()  # leave any earlier endwin() state first (saver -> lock in a row)
        curses.def_prog_mode()
        curses.endwin()
        # Ctrl+C, Ctrl+\\ and Ctrl+Z go to EVERY program on the console, this menu included.
        # Subprocess.call() would kill the lock screen when it sees Ctrl+C, so ignore them here.
        sigs = (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP)
        saved = [signal.signal(s, signal.SIG_IGN) for s in sigs]
        rc = 1
        try:
            while rc not in (0, 2):
                subprocess.call(["clear"])
                rc = subprocess.call(script("robco-lock.py") + (["--auto"] if auto else []))
                if rc not in (0, 2):
                    time.sleep(0.5)  # crashed or killed: lock again
        finally:
            for s, old_handler in zip(sigs, saved):
                signal.signal(s, old_handler)
        curses.reset_prog_mode()
        ui.scr.clear()
        ui.reload()
        if rc == 2 and auto:
            self.autolock_off = True
            self.msg = " AUTO-LOCK OFF: THIS ACCOUNT CANNOT BE LOCKED (SEE OPTION L) "

    def idle_limit(self):
        s = self.ui.s
        if s.get("crt_saver") != "ON":
            return None
        return DELAYS.get(s.get("saver_delay"), 300)

    def layout(self):
        v = self.ui.s.get("menu_layout", "GROUPED")
        return v if v in LAYOUTS else "GROUPED"

    def compact(self):
        return self.layout() == "COMPACT"

    def items(self):
        """The options on screen right now."""
        lay = self.layout()
        if lay == "GROUPED":
            keys = GROUPS[self.group][2] if self.group else TOP_KEYS
            return [BY_KEY[k] for k in keys]
        if lay == "TABS":
            return [BY_KEY[k] for k in TAB_DEFS[self.tab][1]]
        return OPTIONS

    def inline_cells(self, items, width):
        """MINIMAL layout: options flow left to right like words. -> [(index, row, col)]"""
        out, row, col = [], 0, 0
        for i, o in enumerate(items):
            w = len(o[0]) + len(o[1]) + 4
            if col + w > width:
                row, col = row + 1, 0
            out.append((i, row, col))
            col += w + 1
        return out

    def nrows(self):
        """Rows the option list takes."""
        lay = self.layout()
        items = self.items()
        n = len(items)
        if lay == "COMPACT":
            return (n + 1) // 2 + 1
        if lay == "GRID":
            return (n + GRID_COLS - 1) // GRID_COLS + 1
        if lay == "MINIMAL":
            cells = self.inline_cells(items, 55)
            return max(len(ICON) + 1, cells[-1][1] + 3)
        if lay in ("GROUPED", "TABS"):
            return max(n, len(ICON) + 1)
        return n

    def draw(self, rec=None):
        """Draw the menu. With rec=[] it only records (kind, y, x, text/width, attr) instead."""
        ui = self.ui
        ui.scr.erase()
        H, W = ui.scr.getmaxyx()
        items = self.items()
        if self.sel >= len(items):
            self.sel = 0
        n = self.nrows()
        need = n + 10
        if H < need or W < WIDTH + 2:
            ui.put(0, 0, "TERMINAL TOO SMALL (NEED %dx%d)" % (WIDTH + 2, need))
            ui.scr.refresh()
            return
        x0 = (W - WIDTH) // 2
        # frame around the whole menu (Settings -> Menu Border); skipped if the screen is too small
        tick = ui.s.get("ticker", "ON") == "ON" and H >= n + 12
        extra = 1 if tick else 0
        border = (ui.s.get("menu_border", "ON") == "ON"
                  and H >= n + 14 + extra and W >= WIDTH + 4)

        def put(y, x, text, attr=None):
            if rec is None:
                ui.put(y, x, text, attr)
            else:
                rec.append(("t", y, x, text, ui.attr if attr is None else attr))

        def rule(y, x, w, tees=True):
            if rec is None:
                ui.rule(y, x, w, tees)
            else:
                rec.append(("r", y, x, w, tees))

        def frame(y, x, h, w):
            if rec is None:
                ui.box(y, x, h, w)
            else:
                rec.append(("b", y, x, h, w))

        y = 1 if border else 0
        if border:
            frame(0, x0 - 1, n + 14 + extra, WIDTH + 2)
        user = getpass.getuser().upper()
        host = os.uname().nodename.upper()
        put(y, x0 + 1, "ROBCO", ui.attr | curses.A_BOLD)
        put(y, x0 + 8, "PRIMARY OPTION MENU" + (" > " + GROUPS[self.group][0].upper() if self.group and self.layout() == "GROUPED" else ""))
        right = f"{user}@{host}"
        put(y, x0 + WIDTH - len(right) - 1, right, ui.dim)
        if border:
            rule(y + 1, x0 - 1, WIDTH + 2, tees=True)
        else:
            rule(y + 1, x0, WIDTH, tees=False)
        put(y + 2, x0 + 1, "Option ===> ")
        put(y + 2, x0 + 13, (self.buf + ("_" if self.cursor_on() else " ")).ljust(20), ui.rev)

        lay = self.layout()
        icon = lay in ICON_LAYOUTS and ui.s.get("menu_icon", "ON") == "ON" and W >= WIDTH + 2
        barw = 55 if icon else WIDTH - 4
        if lay == "TABS":
            tx = x0 + 2
            for ti, (tname, _) in enumerate(TAB_DEFS):
                label = f" {tname} "
                put(y + 3, tx, label, ui.rev if ti == self.tab else ui.dim)
                tx += len(label) + 1
        if lay == "COMPACT":
            per = (len(items) + 1) // 2
            for i, (key, name, desc, _) in enumerate(items):
                col, r = divmod(i, per)
                line = f" {key}  {name}".ljust(36)
                put(y + 4 + r, x0 + 2 + col * 38, line, ui.rev if i == self.sel else ui.attr)
            put(y + 4 + per, x0 + 2, (" " + items[self.sel][2]).ljust(WIDTH - 4)[:WIDTH - 4], ui.dim)
        elif lay == "GRID":
            cw = (WIDTH - 4) // GRID_COLS
            for i, (key, name, desc, _) in enumerate(items):
                r, c = divmod(i, GRID_COLS)
                line = f" [{key}] {name}".ljust(cw - 1)[:cw - 1]
                put(y + 4 + r, x0 + 2 + c * cw, line, ui.rev if i == self.sel else ui.attr)
            put(y + 4 + (len(items) + GRID_COLS - 1) // GRID_COLS, x0 + 2,
                (" " + items[self.sel][2]).ljust(WIDTH - 4)[:WIDTH - 4], ui.dim)
        elif lay == "MINIMAL":
            cells = self.inline_cells(items, barw)
            for i, r, c in cells:
                key, name = items[i][0], items[i][1]
                put(y + 4 + r, x0 + 2 + c, f" {key} {name} ", ui.rev if i == self.sel else ui.attr)
            put(y + 5 + cells[-1][1], x0 + 2, (" " + items[self.sel][2])[:barw].ljust(barw), ui.dim)
        else:
            for i, (key, name, desc, _) in enumerate(items):
                row = y + 4 + i
                line = f" {key}  {name:<13}{desc}".ljust(barw)[:barw]
                put(row, x0 + 2, line, ui.rev if i == self.sel else ui.attr)
        if icon:
            cur = "_" if self.cursor_on() else " "
            for i, art in enumerate(ICON):
                art = art.replace("{c0}", ("> " + cur).ljust(9))
                put(y + 4 + i, x0 + WIDTH - 17, art, ui.attr)

        base = y + 4 + n + 1
        info = [
            ("User ID . :", user, "Time. . . :", ui.clock()),
            ("Terminal. :", ui.s.get("term_id", "ROBCO-1"), "Uptime. . :", uptime()),
            ("Host. . . :", host, "Kernel. . :", os.uname().release),
        ]
        for i, (a, b, c, d) in enumerate(info):
            put(base + i, x0 + 2, a, ui.dim)
            put(base + i, x0 + 14, b)
            put(base + i, x0 + 38, c, ui.dim)
            put(base + i, x0 + 50, d)

        if self.msg:
            put(base + 3, x0 + 2, self.msg, ui.rev)
        foot = "F1=Help   F3=Log off   Up/Down=Select   Enter=Run"
        put(min(H - 1, base + 4), x0 + 2, foot, ui.dim)
        if rec is None:
            if tick:
                line = ticker_frame(WIDTH - 6)
                put(base + 5, x0 + 2, ("> " + line + ("_" if self.cursor_on() and len(line) < WIDTH - 6 else "")),
                    ui.dim)
            logo = self.logo_text()
            if logo and H > base + 6 + extra:
                put(base + 6 + extra, x0 + (WIDTH - len(LOGO)) // 2, logo, ui.attr | curses.A_BOLD)
            ui.scr.refresh()

    def leave_group(self):
        keys = [o[0] for o in self.items()]
        parent = self.group
        self.group = None
        self.buf = ""
        top = [o[0] for o in self.items()]
        self.sel = top.index(parent) if parent in top else 0

    def saver(self):
        style = self.ui.s.get("saver_style", "RAIN")
        self.launch(script("robco-saver.py") + [style])

    def launch(self, cmd):
        ui = self.ui
        if cmd == "saver":
            self.saver()
            return
        if cmd == "lock":
            self.lock(auto=False)
            return
        if cmd in ("reboot", "poweroff"):
            label = "RESTART" if cmd == "reboot" else "POWER OFF"
            if ui.confirm(f"{label} THE SYSTEM NOW?"):
                curses.endwin()
                subprocess.call(["systemctl", cmd])
                sys.exit(0)
            return
        if cmd == ["startx"]:
            ui.sound.stop_engine()   # close ROBCO's audio stream so the desktop has the chip to itself
        curses.def_prog_mode()
        curses.endwin()
        subprocess.call(["clear"])
        # A Python handler (not SIG_IGN) keeps Ctrl+C from killing the menu's wait,
        # yet is reset to default in the child, so Ctrl+C still works inside it.
        old = signal.signal(signal.SIGINT, lambda *a: None)
        try:
            subprocess.call(cmd)
        except OSError as e:
            input(f"COULD NOT START: {e}  (PRESS ENTER)")
        finally:
            signal.signal(signal.SIGINT, old)
            subprocess.call(["stty", "sane"], stderr=subprocess.DEVNULL)
            curses.reset_prog_mode()
            ui.scr.keypad(True)   # arrow keys work again even if the child left a mess
            curses.flushinp()
            ui.scr.clear()
        self.last_key = time.time()  # time spent inside the other screen is not idle time
        ui.reload()  # pick up anything changed in Settings (key sound, colours)

    def run(self):
        ui = self.ui
        if not self.intro_done:
            self.intro_done = True
            if self.fx():
                self.intro()
        while True:
            self.draw()
            ch = ui.getch()
            if ch == -1:
                if ui.s.get("intensity") == "NIGHT" and int(time.time()) % 60 == 0:
                    ui.apply_colors()   # switches to dim at 22:00 and back at 07:00
                idle = time.time() - self.last_key
                lim = self.lock_limit()
                if lim and idle > lim:
                    self.lock()
                    self.last_key = time.time()
                    continue
                limit = self.idle_limit()
                if limit and idle > limit:
                    began = self.last_key
                    self.saver()  # returns when a key is pressed
                    # waking up after the lock time: show the lock screen right away
                    if lim and time.time() - began > lim:
                        self.lock()
                    self.last_key = time.time()
                continue
            self.last_key = time.time()
            self.msg = ""
            if ch == curses.KEY_F3:
                if ui.confirm("LOG OFF?"):
                    return
            elif ch == curses.KEY_F1:
                ui.notice("Type an option, Enter runs it")
            elif ch in (curses.KEY_UP, curses.KEY_DOWN):
                n = len(self.items())
                step = GRID_COLS if self.layout() == "GRID" else 1
                self.sel = (self.sel + (step if ch == curses.KEY_DOWN else -step)) % n
                self.buf = ""
            elif ch in (curses.KEY_LEFT, curses.KEY_RIGHT) and self.layout() == "TABS":
                self.tab = (self.tab + (1 if ch == curses.KEY_RIGHT else -1)) % len(TAB_DEFS)
                self.sel = 0
                self.buf = ""
            elif ch in (curses.KEY_LEFT, curses.KEY_RIGHT) and self.layout() in ("GRID", "MINIMAL"):
                self.sel = (self.sel + (1 if ch == curses.KEY_RIGHT else -1)) % len(self.items())
                self.buf = ""
            elif ch in (curses.KEY_LEFT, curses.KEY_RIGHT) and self.compact():
                per = (len(self.items()) + 1) // 2
                j = self.sel + (per if ch == curses.KEY_RIGHT else -per)
                if 0 <= j < len(self.items()):
                    self.sel = j
                self.buf = ""
            elif ch == curses.KEY_RIGHT and self.layout() == "GROUPED" and not self.group \
                    and self.items()[self.sel][0] in GROUPS:
                self.group = self.items()[self.sel][0]
                self.sel = 0
                self.buf = ""
            elif ch == curses.KEY_LEFT and self.group:
                self.leave_group()
            elif ch == 27 and self.group:
                self.leave_group()
            elif ch in (curses.KEY_BACKSPACE, 127, 8):
                if self.buf or not self.group:
                    self.buf = self.buf[:-1]
                else:
                    self.leave_group()
            elif ch in (10, 13, curses.KEY_ENTER):
                if self.buf:
                    code = self.buf.upper()
                    self.buf = ""
                    if code not in BY_KEY or (self.layout() != "GROUPED" and code in GROUPS):
                        self.msg = f" INVALID OPTION: {code} "
                        continue
                    opt = BY_KEY[code]
                    if self.layout() == "TABS":
                        for ti, (_, ks) in enumerate(TAB_DEFS):
                            if code in ks:
                                self.tab = ti
                    here = [o[0] for o in self.items()]
                    if code in here:
                        self.sel = here.index(code)
                else:
                    opt = self.items()[self.sel]
                if isinstance(opt[3], tuple) and opt[3][0] == "group":
                    self.group = opt[3][1]
                    self.sel = 0
                else:
                    self.launch(opt[3])
            elif 32 <= ch < 127 and len(self.buf) < 12:
                self.buf += chr(ch).upper()
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    app = Main(UI(scr, timeout=100, autolock=False))
    while True:
        try:
            app.run()
            return
        except KeyboardInterrupt:
            continue  # Ctrl+C must not log you off


if __name__ == "__main__":
    curses.wrapper(main)
    sys.exit(0)
