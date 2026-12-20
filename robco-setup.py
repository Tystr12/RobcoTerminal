#!/usr/bin/env python3
"""ROBCO SYSTEM SETUP - a 3151-style setup screen for the Linux console.

Arrow keys / Tab move between fields, Space or Enter changes a value,
Left/Right (or PgUp/PgDn) switch menus, F3 or Q exits.
Run with --ascii if the box lines look wrong on your console.
"""
import curses
import getpass
import glob
import json
import os
import shutil
import subprocess
import sys
import time

from robco_ui import (COLORS, parse_hex, BAR_STYLES, DELAYS, Win, apply_palette, border_chars, style_attrs, OLD_DELAYS, STYLES, Sound, bar_text, idle_check,
                      idle_touch, key_sound)

CONF = os.path.expanduser("~/.config/robco/setup.json")
ASCII_ONLY = "--ascii" in sys.argv

DEFAULTS = {
    "term_id": "ROBCO-1",
    "crt_saver": "ON",
    "saver_delay": "5M",
    "clock": "24H",
    "phosphor": "GREEN",
    "intensity": "BRIGHT",
    "border": "SINGLE",
    "sound": "MODEL M",
    "saver_style": "RAIN",
    "boot_seq": "ON",
    "menu_fx": "ON",
    "logo_fx": "TYPE",
    "menu_icon": "ON",
    "auto_lock": "10M",
    "menu_border": "ON",
    "media_viewer": "ON",
    "popups": "ON",
    "bar_style": "HASH",
    "scanline": "OFF",
    "custom": "NO",
    "menu_layout": "GROUPED",
    "custom_hex": "#18FF6D",
    "ticker": "ON",
    "ticker_mode": "MIX",
    "ticker_pin": "",
    "motd": "ON",
    "view_limit": "10M",
    "img_viewer": "DESKTOP",
    "pdf_viewer": "TEXT",
    "code_indent": "ON",
    "code_pair": "OFF",
    "code_match": "ON",
    "code_numbers": "ON",
    "code_tab": "4",
    "code_tabs": "SPACES",
    "code_flags": "-Wall -Wextra -g",
    "code_run": "AUTO",
    "code_split": "55",
    "code_fkeys": "EDITOR",
    "code_after": "EDITOR",
    "code_zoom": "OFF",
    "code_colors": "MIXED",
}

BOX_W, BOX_H = 76, 25
VALUE_X = 36  # column (inside the box) where values start


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONF) as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    if s.get("phosphor") == "CUSTOM":      # older versions had CUSTOM as a colour name
        s["phosphor"], s["custom"] = "GREEN", "YES"
    if s.get("phosphor") not in COLORS:
        s["phosphor"] = "GREEN"
    if s.get("sound") == "ON":
        s["sound"] = "MODEL M"
    s["saver_delay"] = OLD_DELAYS.get(s.get("saver_delay"), s.get("saver_delay"))
    if s["saver_delay"] not in DELAYS:
        s["saver_delay"] = "5M"
    return s


def save_settings(s):
    try:
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        with open(CONF, "w") as f:
            json.dump(s, f, indent=2)
    except OSError:
        pass


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def fmt_uptime():
    try:
        secs = int(float(read("/proc/uptime").split()[0]))
    except (IndexError, ValueError):
        return "?"
    d, r = divmod(secs, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return (f"{d}D " if d else "") + f"{h}H {m:02d}M"


def meminfo():
    vals = {}
    for line in read("/proc/meminfo").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].isdigit():
            vals[parts[0].rstrip(":")] = int(parts[1])
    total = vals.get("MemTotal", 0)
    avail = vals.get("MemAvailable", 0)
    return total, total - avail


def battery():
    for p in glob.glob("/sys/class/power_supply/BAT*"):
        cap = read(p + "/capacity")
        if cap:
            return f"{cap}% {read(p + '/status').upper()}"
    return "N/A"


def pactl(*args):
    """Run pactl and return its output, or None if it is missing, fails or hangs."""
    try:
        r = subprocess.run(["pactl", *args], capture_output=True, text=True, errors="replace",
                           timeout=2, env={**os.environ, "LC_ALL": "C.UTF-8"})
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def output_name(sink):
    """A short name for an audio output, such as SPEAKER or MONITOR (2460X)."""
    props = sink.get("properties") or {}
    desc = sink.get("description") or sink["name"]
    port = next((p for p in sink.get("ports") or [] if p["name"] == sink.get("active_port")), None)
    if props.get("device.api") == "bluez5":
        name = f"{desc} (BLUETOOTH)"
    elif port and "HDMI" in port["name"].upper():
        screen = props.get("alsa.name") or ""
        name = f"MONITOR ({screen})" if screen and not screen.startswith("HDMI") else port["description"]
    elif port:
        name = port["description"]
        if props.get("device.bus") == "usb":
            name = f"{desc} (USB)"
    elif props.get("device.api"):
        name = desc
    else:
        name = f"{desc} (VIRTUAL)"
    return name.upper()


def audio_outputs():
    """[dict(id, name, muted, current)] for every output that is plugged in, or None when
    the audio system does not answer."""
    raw, info = pactl("-f", "json", "list", "sinks"), pactl("info")
    if raw is None or info is None:
        return None
    default = next((l.split(":", 1)[1].strip() for l in info.splitlines()
                    if l.startswith("Default Sink:")), "")
    try:
        sinks = json.loads(raw)
    except ValueError:
        return None
    out = []
    for k in sinks:
        ports = k.get("ports") or []
        gone = ports and all(p.get("availability") == "not available" for p in ports)
        if gone and k["name"] != default:
            continue                      # nothing plugged into this one
        out.append(dict(id=k["name"], name=output_name(k), muted=bool(k.get("mute")),
                        current=k["name"] == default))
    return out


class Setup:
    def __init__(self, scr):
        self.s = load_settings()
        self.scr = Win(scr, self.s)
        self.sound = Sound(self.s)
        self.tab = 0
        self.cur = 0
        self.editing = False
        self.edit_backup = ""
        self.last_key = time.time()
        self.net_cache = (0, [])
        self.audio_cache = (0, [])
        self.message = ""
        curses.curs_set(0)
        curses.use_default_colors()
        self.apply_colors()
        scr.keypad(True)
        scr.timeout(1000)

    # ---------- appearance ----------
    def apply_colors(self):
        apply_palette(self.s)
        self.attr, self.dim, self.rev = style_attrs(self.s)
        if os.environ.get("TERM") == "linux":
            self.scr.clear()       # the console only recolours cells drawn AFTER a palette change

    def line_chars(self):
        return border_chars(self.s)

    # ---------- data ----------
    def network_rows(self):
        now = time.time()
        if now - self.net_cache[0] > 5:
            rows = []
            try:
                out = subprocess.run(["ip", "-br", "addr"], capture_output=True,
                                     text=True, timeout=2).stdout
                for line in out.splitlines():
                    p = line.split()
                    if len(p) >= 2:
                        addr = p[2] if len(p) > 2 else "-"
                        rows.append(f"{p[0]:<16}{p[1]:<10}{addr}")
            except (OSError, subprocess.SubprocessError):
                rows = ["IP COMMAND NOT AVAILABLE"]
            self.net_cache = (now, rows)
        return self.net_cache[1]

    def audio_rows(self):
        now = time.time()
        if now - self.audio_cache[0] > 3:     # plugged something in? it shows up by itself
            outs = audio_outputs()
            self.audio_cache = (time.time(), outs)
        outs = self.audio_cache[1]
        rows = [dict(kind="head", label=f"  {'AUDIO OUTPUT':<48}STATE")]
        if outs is None:
            why = "AUDIO SYSTEM NOT ANSWERING" if shutil.which("pactl") else "NEED: sudo apt install pulseaudio-utils"
            rows.append(dict(kind="info", label=why, value=""))
        elif not outs:
            rows.append(dict(kind="info", label="NO AUDIO OUTPUTS FOUND", value=""))
        for o in (outs or [])[:8]:
            state = " ".join(w for w, on in (("IN USE", o["current"]), ("MUTED", o["muted"])) if on)
            rows.append(dict(kind="row", label=f"{'*' if o['current'] else ' '} {o['name'][:46]:<48}{state}",
                             action=lambda o=o: self.pick_output(o)))
        return rows + [
            dict(kind="info", label="", value=""),
            dict(kind="info", label="Space = use this output. Connect Bluetooth devices first.", value=""),
            dict(kind="info", label="", value=""),
            dict(kind="choice", label="Key Sound", key="sound", options=STYLES + ["OFF"]),
            dict(kind="action", label="Test Sound", action=self.test_sound),
        ]

    def pick_output(self, o):
        """Make this the output for everything. The audio system remembers it after a restart."""
        self.audio_cache = (0, [])            # read the real state back on the next draw
        if pactl("set-default-sink", o["id"]) is None:
            self.message = f" COULD NOT SWITCH TO {o['name']} "
            return
        muted = "yes" in (pactl("get-sink-mute", o["id"]) or "")     # now, not when the list was read
        if muted:
            pactl("set-sink-mute", o["id"], "0")
        # Programs follow the default by themselves, except ones tied to another output.
        sinks, streams = pactl("list", "short", "sinks"), pactl("list", "short", "sink-inputs")
        num = next((l.split("\t")[0] for l in (sinks or "").splitlines()
                    if l.split("\t")[1:2] == [o["id"]]), None)
        for l in (streams or "").splitlines():
            f = l.split("\t")
            if num and len(f) > 1 and f[1] != num:
                pactl("move-sink-input", f[0], o["id"])
        self.message = f" SOUND NOW PLAYS ON {o['name']}" + (" (UNMUTED) " if muted else " ")

    def rows(self):
        s = self.s
        tab = self.TABS[self.tab]
        if tab == "GENERAL":
            clock = time.strftime("%H:%M:%S" if s["clock"] == "24H" else "%I:%M:%S %p")
            return [
                dict(kind="info", label="Machine Mode", value="ROBCO TERMLINK"),
                dict(kind="info", label="Host", value=os.uname().nodename.upper()),
                dict(kind="info", label="User", value=getpass.getuser().upper()),
                dict(kind="info", label="Time", value=clock),
                dict(kind="text", label="Terminal ID", key="term_id", maxlen=16),
                dict(kind="choice", label="Clock", key="clock", options=["24H", "12H"]),
                dict(kind="choice", label="Screen Saver", key="crt_saver", options=["ON", "OFF"]),
                dict(kind="choice", label="Saver Delay", key="saver_delay", options=list(DELAYS)),
                dict(kind="choice", label="Saver Style", key="saver_style", options=["RAIN", "TYPER", "LOGO"]),
                dict(kind="action", label="Preview Saver Now", action=self.saver),
                dict(kind="choice", label="Boot Sequence", key="boot_seq", options=["ON", "OFF"]),
                dict(kind="choice", label="Menu Effect", key="menu_fx", options=["ON", "OFF"]),
                dict(kind="choice", label="Menu Logo", key="logo_fx", options=["TYPE", "BLINK", "STATIC", "OFF"]),
                dict(kind="choice", label="Menu Border", key="menu_border", options=["ON", "OFF"]),
                dict(kind="choice", label="Menu Layout", key="menu_layout", options=["GROUPED", "TABS", "CLASSIC", "COMPACT", "GRID", "MINIMAL"]),
                dict(kind="choice", label="Menu Icon", key="menu_icon", options=["ON", "OFF"]),
                dict(kind="choice", label="Auto Lock", key="auto_lock",
                     options=["OFF", "1M", "5M", "10M", "15M", "30M", "1H"]),
            ]
        if tab == "DISPLAY":
            return [
                dict(kind="choice", label="Phosphor", key="phosphor", options=list(COLORS)),
                dict(kind="choice", label="Custom Colour", key="custom", options=["NO", "YES"]),
                (dict(kind="text", label="  Hex Code", key="custom_hex", maxlen=7)
                 if self.s.get("custom") == "YES"
                 else dict(kind="info", label="  Hex Code", value="(SET CUSTOM COLOUR TO YES)")),
                dict(kind="choice", label="Intensity", key="intensity", options=["BRIGHT", "NORMAL", "DIM", "NIGHT"]),
                dict(kind="choice", label="Border", key="border", options=["SINGLE", "DOUBLE", "THICK", "ASCII"]),
                dict(kind="choice", label="Progress Style", key="bar_style", options=list(BAR_STYLES)),
                dict(kind="choice", label="Menu Ticker", key="ticker", options=["ON", "OFF"]),
                dict(kind="choice", label="Ticker Mode", key="ticker_mode", options=["MIX", "MINE", "PINNED"]),
                dict(kind="action", label="Edit Ticker / MOTD Lines", action=self.run_ticker),
                dict(kind="choice", label="Message of Day", key="motd", options=["ON", "OFF"]),
                dict(kind="info", label="Progress Preview", value=bar_text(0.6, 16, self.s.get("bar_style", "HASH"), True)),
                dict(kind="action", label="Reset Display to Default", action=self.reset_display),
                dict(kind="info", label="Screen", value="NORMAL"),
                dict(kind="info", label="Row and Column", value="%d x %d" % self.scr.getmaxyx()),
            ]
        if tab == "AUDIO":
            return self.audio_rows()
        if tab == "FILES":
            return [
                dict(kind="choice", label="Popup Messages", key="popups", options=["ON", "OFF"]),
                dict(kind="choice", label="Media Viewer", key="media_viewer", options=["ON", "OFF"]),
                dict(kind="choice", label="Image Viewer", key="img_viewer", options=["DESKTOP", "TEXT", "FBI"]),
                dict(kind="choice", label="PDF Viewer", key="pdf_viewer", options=["TEXT", "DESKTOP"]),
                dict(kind="choice", label="Text Viewer Limit", key="view_limit",
                     options=["2M", "10M", "50M", "100M"]),
                dict(kind="info", label="Editor Limit", value="2M (fixed)"),
            ]
        if tab == "CODE":
            return [
                dict(kind="choice", label="Code Colours", key="code_colors", options=["MIXED", "COLOR", "THEME"]),
                dict(kind="choice", label="Auto Indent", key="code_indent", options=["ON", "OFF"]),
                dict(kind="choice", label="Auto Pair ( [ { \" '", key="code_pair", options=["ON", "OFF"]),
                dict(kind="choice", label="Bracket Match", key="code_match", options=["ON", "OFF"]),
                dict(kind="choice", label="Line Numbers", key="code_numbers", options=["ON", "OFF"]),
                dict(kind="choice", label="Tab Width", key="code_tab", options=["2", "4", "8"]),
                dict(kind="choice", label="Tab Key Inserts", key="code_tabs", options=["SPACES", "TABS"]),
                dict(kind="choice", label="Run Mode", key="code_run", options=["AUTO", "FILE", "MAKE"]),
                dict(kind="text", label="Compiler Flags", key="code_flags", maxlen=32, keepcase=True),
                dict(kind="choice", label="Editor Share of Screen", key="code_split", options=["40", "55", "70"]),
                dict(kind="choice", label="F1-F3 in Terminal", key="code_fkeys", options=["EDITOR", "SHELL"]),
                dict(kind="choice", label="After Run (F9)", key="code_after", options=["EDITOR", "STAY", "ON ERROR"]),
                dict(kind="choice", label="Start Full Screen (^O)", key="code_zoom", options=["OFF", "ON"]),
                dict(kind="info", label="Keys", value="F9 RUN  ^B GUIDES  ^O FULL SCREEN"),
                dict(kind="info", label="More Keys", value="^T COMMENT  ^D DUP LINE"),
            ]
        if tab == "NETWORK":
            rows = [dict(kind="head", label=f"{'INTERFACE':<16}{'STATE':<10}ADDRESS")]
            rows += [dict(kind="row", label=r) for r in self.network_rows()]
            return rows
        if tab == "SYSTEM":
            total, used = meminfo()
            du = shutil.disk_usage("/")
            la = os.getloadavg()
            return [
                dict(kind="info", label="Kernel", value=os.uname().release),
                dict(kind="info", label="Uptime", value=fmt_uptime()),
                dict(kind="info", label="Load Average", value=f"{la[0]:.2f} {la[1]:.2f} {la[2]:.2f}"),
                dict(kind="info", label="Memory", value=f"{used // 1024} / {total // 1024} MB"),
                dict(kind="info", label="Disk /", value=f"{du.used // 2**30} / {du.total // 2**30} GB"),
                dict(kind="info", label="Battery", value=battery()),
            ]
        return [
            dict(kind="action", label="System Monitor", action=self.run_monitor),
            dict(kind="action", label="Reboot System", action=lambda: self.confirm("REBOOT", ["systemctl", "reboot"])),
            dict(kind="action", label="Shut Down System", action=lambda: self.confirm("SHUT DOWN", ["systemctl", "poweroff"])),
        ]

    TABS = ["GENERAL", "DISPLAY", "AUDIO", "FILES", "CODE", "NETWORK", "SYSTEM", "ACTIONS"]

    def selectable(self, rows):
        return [i for i, r in enumerate(rows) if r["kind"] in ("choice", "text", "action", "row")]

    # ---------- drawing ----------
    def put(self, y, x, text, attr=None):
        try:
            self.scr.addstr(y, x, text, self.attr if attr is None else attr)
        except curses.error:
            pass

    def box(self, y, x, h, w, c):
        a = self.dim
        for i in range(1, w - 1):
            self.scr.addch(y, x + i, c["h"], a)
            self.scr.addch(y + h - 1, x + i, c["h"], a)
        for j in range(1, h - 1):
            self.scr.addch(y + j, x, c["v"], a)
            self.scr.addch(y + j, x + w - 1, c["v"], a)
        self.scr.addch(y, x, c["tl"], a)
        self.scr.addch(y, x + w - 1, c["tr"], a)
        self.scr.addch(y + h - 1, x, c["bl"], a)
        try:
            self.scr.addch(y + h - 1, x + w - 1, c["br"], a)
        except curses.error:
            pass  # writing the bottom-right cell raises after drawing

    def draw(self):
        scr = self.scr
        scr.erase()
        H, W = scr.getmaxyx()
        if H < BOX_H + 3 or W < BOX_W + 2:
            self.put(0, 0, "TERMINAL TOO SMALL (NEED %dx%d)" % (BOX_W + 2, BOX_H + 3))
            scr.refresh()
            return
        y0 = max(0, (H - (BOX_H + 3)) // 2)
        x0 = (W - BOX_W) // 2
        c = self.line_chars()
        self.box(y0, x0, BOX_H, BOX_W, c)

        title = "S Y S T E M   S E T U P"
        self.put(y0 + 1, x0 + (BOX_W - len(title)) // 2, title)
        self.put(y0 + 1, x0 + 3, "ROBCO TERMLINK", self.dim)
        self.put(y0 + 1, x0 + BOX_W - 3 - len(self.s["term_id"]), self.s["term_id"], self.dim)

        # tab bar
        x = x0 + 3
        for i, name in enumerate(self.TABS):
            label = f" {name} "
            self.put(y0 + 3, x, label, self.rev if i == self.tab else self.attr)
            x += len(label) + 1

        # separator under the tab bar
        self.scr.addch(y0 + 4, x0, c["lt"], self.dim)
        for i in range(1, BOX_W - 1):
            self.scr.addch(y0 + 4, x0 + i, c["h"], self.dim)
        self.scr.addch(y0 + 4, x0 + BOX_W - 1, c["rt"], self.dim)

        # content
        rows = self.rows()
        sel = self.selectable(rows)
        if sel:
            self.cur = max(0, min(self.cur, len(sel) - 1))
        focus = sel[self.cur] if sel else None
        top = y0 + 6
        for n, r in enumerate(rows[: BOX_H - 8]):
            y = top + n
            lx = x0 + 4
            is_focus = (n == focus)
            if r["kind"] == "head":
                self.put(y, lx, r["label"], self.attr | curses.A_UNDERLINE)
            elif r["kind"] == "row":
                self.put(y, lx, r["label"].ljust(BOX_W - 8), self.rev if is_focus else self.attr)
            elif r["kind"] == "action":
                self.put(y, lx, (" " + r["label"].upper() + " ").ljust(30), self.rev if is_focus else self.attr)
            else:
                self.put(y, lx, r["label"], self.attr)
                if r["kind"] == "info":
                    self.put(y, x0 + VALUE_X, str(r["value"]), self.dim)
                elif r["kind"] == "choice":
                    v = f" {self.s[r['key']]} "
                    self.put(y, x0 + VALUE_X, v, self.rev if is_focus else self.attr)
                elif r["kind"] == "text":
                    v = self.s[r["key"]]
                    if self.editing and is_focus:
                        self.put(y, x0 + VALUE_X, f" {v}_ ", self.rev)
                    else:
                        self.put(y, x0 + VALUE_X, f" {v} ", self.rev if is_focus else self.attr)

        if self.message:
            self.put(y0 + BOX_H - 2, x0 + 4, self.message[: BOX_W - 8], self.dim)

        foot = "Arrows:Move  Space:Alternatives  Tab:Next Field  </>:Menu  F3:Exit"
        if self.editing:
            foot = "Type to edit   Enter:Accept   Esc:Cancel"
        self.put(y0 + BOX_H + 1, x0 + (BOX_W - len(foot)) // 2, foot, self.dim)
        scr.refresh()
        self.rows_cache = rows
        self.sel_cache = sel

    # ---------- actions ----------
    def confirm(self, what, cmd):
        scr = self.scr
        H, W = scr.getmaxyx()
        w, h = 44, 5
        y, x = (H - h) // 2, (W - w) // 2
        c = self.line_chars()
        for j in range(h):
            self.put(y + j, x, " " * w)
        self.box(y, x, h, w, c)
        self.put(y + 1, x + 3, f"{what} SYSTEM NOW?")
        self.put(y + 3, x + 3, "Y:Yes   N:No", self.dim)
        scr.refresh()
        scr.timeout(-1)
        ch = self.key()
        scr.timeout(1000)
        if ch in (ord("y"), ord("Y")):
            curses.endwin()
            subprocess.call(cmd)
            sys.exit(0)

    def run_ticker(self):
        prog = os.path.join(os.path.dirname(os.path.abspath(__file__)), "robco-ticker.py")
        if not os.path.exists(prog):
            self.message = " robco-ticker.py NOT INSTALLED "
            return
        curses.def_prog_mode()
        curses.endwin()
        subprocess.call([sys.executable, prog])
        curses.reset_prog_mode()
        self.scr.clear()
        self.s.update(load_settings())
        self.apply_colors()      # the editor may have pinned a line

    def run_monitor(self):
        mon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "robco-monitor.py")
        if os.path.exists(mon):
            cmd = [sys.executable, mon]
        else:
            prog = shutil.which("htop") or shutil.which("top")
            if not prog:
                self.message = "NO MONITOR PROGRAM INSTALLED (sudo apt install htop)"
                return
            cmd = [prog]
        curses.def_prog_mode()
        curses.endwin()
        subprocess.call(cmd)
        curses.reset_prog_mode()
        self.scr.clear()
        self.apply_colors()

    def saver(self):
        """Blank 'CRT saver'. RAIN and TYPER run robco-saver.py; LOGO is a dim label drifting around."""
        scr = self.scr
        prog = os.path.join(os.path.dirname(os.path.abspath(__file__)), "robco-saver.py")
        style = self.s.get("saver_style", "RAIN")
        if style != "LOGO" and os.path.exists(prog):
            curses.def_prog_mode()
            curses.endwin()
            subprocess.call([sys.executable, prog, style])
            curses.reset_prog_mode()
            scr.clear()
            self.apply_colors()
            scr.timeout(1000)
            self.last_key = time.time()
            return
        scr.timeout(400)
        n = 0
        label = "ROBCO INDUSTRIES (TM)"
        while True:
            H, W = scr.getmaxyx()
            scr.erase()
            y = (n * 3) % max(1, H - 1)
            x = (n * 7) % max(1, W - len(label) - 1)
            self.put(y, x, label, self.dim)
            scr.refresh()
            if self.key() != -1:
                break
            n += 1
        scr.timeout(1000)
        self.last_key = time.time()

    def key(self):
        ch = self.scr.getch()
        if ch == -1:
            idle_check(self.scr, self.s)
        else:
            idle_touch()
        rows = getattr(self, "rows_cache", [])
        sel = getattr(self, "sel_cache", [])
        cur = rows[sel[self.cur]] if sel and self.cur < len(sel) else None
        if cur and cur.get("key") == "sound" and ch in (32, 10, 13):
            return ch       # changing the style plays the NEW style's demo, not the old click
        key_sound(self.sound, ch)
        return ch

    def change(self, row, step=1):
        opts = row["options"]
        cur = self.s[row["key"]]
        i = opts.index(cur) if cur in opts else 0
        self.s[row["key"]] = opts[(i + step) % len(opts)]
        save_settings(self.s)
        if row["key"] == "sound":
            self.sound.demo(self.s["sound"], taps=2)
        if row["key"] in ("phosphor", "intensity", "custom"):
            self.apply_colors()

    def test_sound(self):
        if self.s.get("sound") == "OFF":
            self.message = " KEY SOUND IS OFF - PICK A STYLE FIRST "
        elif not self.sound.player:
            self.message = " NO SOUND PLAYER FOUND (INSTALL pulseaudio-utils OR alsa-utils) "
        else:
            self.sound.demo(taps=3)
            self.message = f" PLAYED {self.s.get('sound')} (ONE OPEN STREAM) "

    def reset_display(self):
        """The default look: green phosphor, bright, single border, no scanline."""
        self.s.update(phosphor="GREEN", custom="NO", intensity="BRIGHT", border="SINGLE", scanline="OFF",
                      bar_style="HASH")
        save_settings(self.s)
        self.apply_colors()
        self.message = " DISPLAY RESET TO DEFAULT "

    # ---------- main loop ----------
    def run(self):
        while True:
            self.draw()
            ch = self.key()
            if ch == -1:
                delay = DELAYS.get(self.s["saver_delay"], 300)
                if (self.s["crt_saver"] == "ON" and not self.editing
                        and time.time() - self.last_key > delay):
                    self.saver()
                continue
            self.last_key = time.time()
            self.message = ""
            rows = getattr(self, "rows_cache", [])
            sel = getattr(self, "sel_cache", [])
            row = rows[sel[self.cur]] if sel else None

            if self.editing:
                key = row["key"]
                if ch in (10, 13, curses.KEY_ENTER):
                    if key == "custom_hex":
                        v = "#" + self.s[key].lstrip("#")
                        if not parse_hex(v):
                            self.s[key] = self.edit_backup
                            self.editing = False
                            self.message = " NOT A HEX COLOUR (EXAMPLE: #18FF6D) "
                            continue
                        self.s[key] = v.upper()
                    self.editing = False
                    save_settings(self.s)
                    if key == "custom_hex":
                        self.apply_colors()   # picks the new colour up
                elif ch == 27:
                    self.s[key] = self.edit_backup
                    self.editing = False
                elif ch in (curses.KEY_BACKSPACE, 127, 8):
                    self.s[key] = self.s[key][:-1]
                elif 32 <= ch < 127 and len(self.s[key]) < row["maxlen"]:
                    self.s[key] += chr(ch) if row.get("keepcase") else chr(ch).upper()
                continue

            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch in (curses.KEY_RIGHT, curses.KEY_NPAGE):
                self.tab = (self.tab + 1) % len(self.TABS)
                self.cur = 0
            elif ch in (curses.KEY_LEFT, curses.KEY_PPAGE):
                self.tab = (self.tab - 1) % len(self.TABS)
                self.cur = 0
            elif ch in (curses.KEY_DOWN, 9) and sel:
                self.cur = (self.cur + 1) % len(sel)
            elif ch in (curses.KEY_UP, curses.KEY_BTAB) and sel:
                self.cur = (self.cur - 1) % len(sel)
            elif ch in (ord(" "), 10, 13, curses.KEY_ENTER) and row:
                if row["kind"] == "choice":
                    self.change(row)
                elif row["kind"] == "text":
                    self.editing = True
                    self.edit_backup = self.s[row["key"]]
                elif row.get("action"):
                    row["action"]()
            elif ch == curses.KEY_RESIZE:
                self.scr.clear()


def main(scr):
    os.environ.setdefault("ESCDELAY", "25")
    Setup(scr).run()


if __name__ == "__main__":
    os.environ.setdefault("ESCDELAY", "25")
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
