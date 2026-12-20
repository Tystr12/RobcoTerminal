"""Shared drawing helpers for the ROBCO screens.

Reads the same settings file as robco-setup.py, so changing the phosphor
colour in SYSTEM SETUP changes every screen.
"""
import atexit
import curses
import json
import math
import os
import random
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time

os.environ.setdefault("ESCDELAY", "25")  # must be set before curses starts

CONF = os.path.expanduser("~/.config/robco/setup.json")
ASCII_ONLY = "--ascii" in sys.argv
# Colour themes. GREEN / AMBER / WHITE use the console's own colours (GREEN is the default and
# is never touched). The others re-programme the console palette (escape code ESC ] P) to an
# exact RGB value, so any hex colour works on the text console. See apply_palette().
THEME_HEX = {
    # greens / teals
    "LIME": "#A6FF3C", "CHARTREUSE": "#C8FF2E", "MOSS": "#8FD14F", "SEAFOAM": "#5CFFA0",
    "MINT": "#3CFFB4", "JADE": "#2ED9A0", "TEAL": "#19D3C5", "AQUA": "#2EF2E0", "CYAN": "#00E5FF",
    # blues
    "ICE": "#7FDBFF", "SKY": "#4DA6FF", "AZURE": "#2E9BFF", "BLUE": "#6C84FF", "COBALT": "#5B6CFF",
    "INDIGO": "#8A7DFF",
    # purples / pinks
    "VIOLET": "#9B5CFF", "PURPLE": "#C792FF", "LAVENDER": "#D2B8FF", "ORCHID": "#E27BFF",
    "MAGENTA": "#FF4FD8", "PINK": "#FF7FC8", "ROSE": "#FF8FB1",
    # reds / oranges
    "CORAL": "#FF7F6B", "SALMON": "#FF9E8A", "RED": "#FF4B4B", "CRIMSON": "#FF3355",
    "RUST": "#E8603C", "ORANGE": "#FF8C1A", "TANGERINE": "#FFA033",
    # yellows / warm neutrals
    "GOLD": "#FFD23C", "YELLOW": "#FFEB3B", "LEMON": "#F4FF6B", "PEACH": "#FFC9A0",
    "SAND": "#E6D3A3", "COPPER": "#D98C5F", "BRONZE": "#C9A24B",
    # whites / greys
    "PAPER": "#E8E6D9", "SILVER": "#C8D0D8", "SLATE": "#9FB3C8"}
COLORS = {"GREEN": curses.COLOR_GREEN, "AMBER": curses.COLOR_YELLOW, "WHITE": curses.COLOR_WHITE}
for _n in THEME_HEX:
    COLORS[_n] = curses.COLOR_GREEN

DEFAULTS = {"term_id": "ROBCO-1", "phosphor": "GREEN", "intensity": "BRIGHT",
            "border": "SINGLE", "clock": "24H", "sound": "MODEL M",
            "crt_saver": "ON", "saver_delay": "5M", "saver_style": "RAIN", "boot_seq": "ON", "menu_fx": "ON", "logo_fx": "TYPE",
            "menu_icon": "ON", "auto_lock": "10M", "menu_border": "ON", "scanline": "OFF", "custom": "NO", "ticker_mode": "MIX", "ticker_pin": "", "custom_hex": "#18FF6D", "menu_layout": "GROUPED", "popups": "ON", "view_limit": "10M", "bar_style": "HASH", "ticker": "ON", "motd": "ON", "media_viewer": "ON", "img_viewer": "DESKTOP", "pdf_viewer": "TEXT",
            "code_indent": "ON", "code_pair": "OFF", "code_match": "ON", "code_numbers": "ON", "code_tab": "4",
            "code_tabs": "SPACES", "code_flags": "-Wall -Wextra -g", "code_run": "AUTO", "code_split": "55", "code_fkeys": "EDITOR", "code_after": "EDITOR", "code_zoom": "OFF", "code_colors": "MIXED"}


# How long the screensaver waits. Older versions saved "60S"/"120S"/"300S": still understood.
DELAYS = {"30S": 30, "1M": 60, "2M": 120, "5M": 300, "10M": 600, "15M": 900,
          "30M": 1800, "1H": 3600}
OLD_DELAYS = {"60S": "1M", "120S": "2M", "300S": "5M"}


LOGO = "R O B C O   I N D U S T R I E S   ( T M )"


def logo_frame(mode, now=None):
    """What the ROBCO logo line shows right now ('' = nothing) for mode TYPE / BLINK /
    STATIC / OFF. It runs on the clock, so callers just ask again on every redraw."""
    full = LOGO
    t = time.time() if now is None else now
    if mode == "OFF":
        return ""
    if mode == "STATIC":
        return full
    if mode == "BLINK":  # slow: about 1.2 s on, 0.8 s off
        return full if (t % 2.0) < 1.2 else ""
    # TYPE: type it out, hold, erase, pause, repeat
    type_t, hold_t, erase_t, gap_t = len(full) * 0.09, 5.0, len(full) * 0.03, 1.0
    p = t % (type_t + hold_t + erase_t + gap_t)
    if p < type_t:
        return full[:int(p / 0.09) + 1]
    if p < type_t + hold_t:
        return full
    p -= type_t + hold_t
    if p < erase_t:
        return full[:len(full) - int(p / 0.03) - 1]
    return ""


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONF) as f:
            s.update(json.load(f))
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


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


# Key sounds are played by robco-sound.py: ONE audio stream that stays open, with the
# clicks mixed into it. Starting a player per key (as before v23r) opened and closed the
# sound chip many times a second, which jammed it until a full shutdown.
SOUND_PLAYERS = ["pacat", "aplay"]   # what the engine can play through
STYLES = ["MODEL M", "TYPEWRITER", "SOFT", "BEEP"]  # plus "OFF" in the setup screen

# Each sound is a mix of up to four parts. (amp, decay) = how loud, how fast it dies.
#   noise = the 'tick' of the key, ping = spring ring (Hz), thump = body (Hz), bell = ding (Hz)
PARAMS = {
    "MODEL M": {
        "click": dict(dur=0.07, noise=(0.55, 150), ping=(2300, 0.35, 160), thump=(260, 0.35, 55)),
        "clack": dict(dur=0.11, noise=(0.55, 90), ping=(1500, 0.35, 160), thump=(160, 0.7, 55)),
    },
    "TYPEWRITER": {
        "click": dict(dur=0.09, noise=(0.6, 70), ping=(3200, 0.3, 120), thump=(120, 0.5, 50)),
        "clack": dict(dur=0.6, noise=(0.5, 60), thump=(100, 0.6, 45), bell=(2400, 0.4, 7)),
    },
    "SOFT": {
        "click": dict(dur=0.05, noise=(0.15, 200), thump=(200, 0.5, 90)),
        "clack": dict(dur=0.08, noise=(0.15, 160), thump=(120, 0.7, 70)),
    },
    "BEEP": {
        "click": dict(dur=0.03, ping=(1000, 0.4, 25)),
        "clack": dict(dur=0.07, ping=(700, 0.4, 15)),
    },
}


def _sound_sock():
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return os.path.join(base, f"robco-sound-{os.getuid()}.sock")


class Sound:
    """Sends key sounds to the sound engine. Never blocks and never raises: with no
    engine, player or sound card it silently does nothing. The style comes from the
    'sound' setting (MODEL M / TYPEWRITER / SOFT / BEEP / OFF)."""

    ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "robco-sound.py")

    def __init__(self, settings):
        self.s = settings
        self.last = 0.0
        self.started = 0.0
        found = [p for p in SOUND_PLAYERS if shutil.which(p)]
        self.player = found if found and os.path.exists(self.ENGINE) else None
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.setblocking(False)

    def close(self):
        pass

    def style(self):
        v = self.s.get("sound", "MODEL M")
        return "MODEL M" if v == "ON" else v

    def send(self, msg):
        """True if the engine got it. Starts the engine when it is not running."""
        try:
            self.sock.sendto(msg.encode(), _sound_sock())
            return True
        except (BlockingIOError, InterruptedError):
            return True                   # engine busy: drop this sound, never wait
        except OSError:
            if msg != "quit":
                self.start_engine()
            return False

    def start_engine(self):
        now = time.time()
        if not self.player or now - self.started < 5:
            return
        self.started = now
        try:
            subprocess.Popen([sys.executable, self.ENGINE], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError:
            self.player = None

    def stop_engine(self):
        """Close the stream (before the desktop starts, so ROBCO holds nothing open)."""
        self.send("quit")

    def play(self, kind="click", style=None):
        style = style or self.style()
        if style not in STYLES or not self.player:
            return
        now = time.time()
        if now - self.last < 0.05:  # very fast typing/animations: skip instead of piling up
            return
        self.last = now
        self.send(f"{style}|{kind}")

    def demo(self, style=None, taps=3):
        """A short 'tick tick tick CLACK' so a style can be judged. Ignores the typing throttle."""
        style = style or self.style()
        if style not in STYLES or not self.player:
            return False
        if not self.send("ping"):         # engine just starting: give it a moment
            for _ in range(15):
                time.sleep(0.1)
                if self.send("ping"):
                    break
            time.sleep(0.4)               # and let its stream open
        for i in range(taps + 1):
            self.last = 0
            self.play("clack" if i == taps else "click", style)
            time.sleep(0.2)
        return True


def key_sound(sound, ch):
    if ch == -1 or ch == curses.KEY_RESIZE:
        return
    sound.play("clack" if ch in (10, 13, 32, curses.KEY_ENTER) else "click")


# ---- idle lock shared by every screen (each screen is its own process) ----
IDLE = {"last": time.time(), "off": False}


def idle_touch():
    IDLE["last"] = time.time()


def run_lock(scr):
    """Show the lock screen and do not return until it exits with code 0 (right password).
    If it crashes or is killed it starts again (fail closed). Code 2 = account can't be locked."""
    here = os.path.dirname(os.path.abspath(__file__))
    scr.refresh()
    curses.def_prog_mode()
    curses.endwin()
    sigs = (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP)
    saved = [signal.signal(s, signal.SIG_IGN) for s in sigs]
    rc = 1
    try:
        while rc not in (0, 2):
            subprocess.call(["clear"])
            rc = subprocess.call([sys.executable, os.path.join(here, "robco-lock.py"), "--auto"])
            if rc not in (0, 2):
                time.sleep(0.5)
    finally:
        for s, old in zip(sigs, saved):
            signal.signal(s, old)
        curses.reset_prog_mode()
        scr.keypad(True)
        curses.flushinp()
        scr.clear()
        apply_palette(load_settings())
    return rc


def idle_check(scr, s):
    """Call when a screen's key read times out. Locks if the terminal has been idle too long.
    Returns True if it locked (the caller should redraw)."""
    if IDLE["off"]:
        return False
    v = s.get("auto_lock", "10M")
    lim = None if v == "OFF" else DELAYS.get(v)
    if not lim or time.time() - IDLE["last"] <= lim:
        return False
    rc = run_lock(scr)
    IDLE["last"] = time.time()
    if rc == 2:
        IDLE["off"] = True
    return True


BAR_STYLES = ["HASH", "BLOCK", "ARROW", "PERCENT"]


def parse_hex(v):
    v = (v or "").strip().lstrip("#")
    if len(v) == 6:
        try:
            return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
        except ValueError:
            return None
    return None


def apply_palette(s):
    """Text console only: put the chosen theme colour into the console palette. Everything
    that follows (our screens, the shell, less) then uses it. GREEN/AMBER/WHITE reset the
    palette to the normal console colours."""
    if os.environ.get("TERM") != "linux":
        return
    name = s.get("phosphor", "GREEN")
    hx = s.get("custom_hex") if s.get("custom") == "YES" else THEME_HEX.get(name)
    rgb = parse_hex(hx)
    out = "\033]R"
    if rgb:
        r, g, b = rgb
        out += "\033]P2%02X%02X%02X\033]PA%02X%02X%02X" % (
            int(r * .55), int(g * .55), int(b * .55), r, g, b)
    try:
        curses.doupdate()          # let curses finish what it buffered (its own reset comes first)
    except curses.error:
        pass
    try:
        sys.stdout.write(out)
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


def style_attrs(s):
    """Set up the two colour pairs and return (attr, dim, rev) for these settings."""
    fg = COLORS.get(s.get("phosphor"), curses.COLOR_GREEN)
    curses.init_pair(1, fg, -1)
    curses.init_pair(2, curses.COLOR_BLACK, fg)   # highlight: black text on a phosphor bar
    base = curses.color_pair(1)
    level = s.get("intensity", "BRIGHT")
    if level == "NIGHT":                          # automatic: dim between 22:00 and 07:00
        h = time.localtime().tm_hour
        level = "DIM" if (h >= 22 or h < 7) else "BRIGHT"
    if level == "DIM":
        return base, base | curses.A_DIM, curses.color_pair(2)
    return base | (curses.A_BOLD if level != "NORMAL" else 0), base, curses.color_pair(2)


def border_chars(s):
    style = s.get("border", "SINGLE")
    if ASCII_ONLY or style == "ASCII":
        return dict(h="-", v="|", tl="+", tr="+", bl="+", br="+", lt="+", rt="+")
    if style == "THICK":      # solid blocks: works on every console font
        b = curses.ACS_BLOCK
        return dict(h=b, v=b, tl=b, tr=b, bl=b, br=b, lt=b, rt=b)
    if style == "DOUBLE":
        return dict(h="\u2550", v="\u2551", tl="\u2554", tr="\u2557", bl="\u255a",
                    br="\u255d", lt="\u2560", rt="\u2563")
    return dict(h=curses.ACS_HLINE, v=curses.ACS_VLINE, tl=curses.ACS_ULCORNER,
                tr=curses.ACS_URCORNER, bl=curses.ACS_LLCORNER,
                br=curses.ACS_LRCORNER, lt=curses.ACS_LTEE, rt=curses.ACS_RTEE)


# CRT scanline: a darker (or, in DIM mode, brighter) band drifts down our screens.
# level: (rows in the band, seconds for one trip down, flicker frames)
SCAN = {}      # CRT scanline removed (it cannot look like a real CRT on a text console)


def scan_overlay(w, s):
    p = SCAN.get(s.get("scanline", "OFF"))
    if not p:
        return
    height, period, flick = p
    H, W = w.getmaxyx()
    now = time.time()
    pos = int((now % period) / period * (H + height)) - height
    rows = range(H) if (flick and s.get("scanline") == "MAX" and int(now * 10) % 37 == 0) \
        else range(max(0, pos), min(H, pos + height))
    for y in rows:
        for x in range(W - (1 if y == H - 1 else 0)):
            a = w.inch(y, x)
            if (a & 0xFF) == 32 or curses.pair_number(a) != 1:
                continue
            attr = a & ~curses.A_CHARTEXT
            if attr & curses.A_DIM:
                attr = (attr & ~curses.A_DIM) | curses.A_BOLD
            else:
                attr = (attr & ~curses.A_BOLD) | curses.A_DIM
            try:
                w.chgat(y, x, 1, attr)
            except curses.error:
                pass


class Win:
    """Wraps a curses window so refresh() can add the scanline overlay first."""
    def __init__(self, w, s):
        self._w = w
        self._s = s

    def __getattr__(self, name):
        return getattr(self._w, name)

    def refresh(self, *a):
        try:
            scan_overlay(self._w, self._s)
        except curses.error:
            pass
        return self._w.refresh(*a)


def bar_text(frac, width, style="HASH", label=False):
    """A progress bar as plain text, `width` cells wide inside the brackets.
    HASH [####....]  BLOCK [████░░░░]  ARROW [===>    ]  PERCENT  42%"""
    frac = max(0.0, min(1.0, frac))
    n = int(round(frac * width))
    if ASCII_ONLY and style == "BLOCK":
        style = "HASH"
    if style == "BLOCK":
        body = "[" + "\u2588" * n + "\u2591" * (width - n) + "]"
    elif style == "ARROW":
        body = "[" + ("=" * (n - 1) + ">" if n else "").ljust(width) + "]"
    elif style == "PERCENT":
        body = f"{int(round(frac * 100)):>3}%".center(width + 2)
    else:
        body = "[" + "#" * n + "." * (width - n) + "]"
    return body + (f" {int(round(frac * 100)):>3}%" if label and style != "PERCENT" else "")


# ---- message ticker / message of the day ----
TICKER = [
    "REMINDER: A BACKUP YOU HAVE NOT TESTED IS A WISH.",
    "SAVE EARLY. SAVE OFTEN. SAVE ELSEWHERE TOO.",
    "THE CLOUD IS JUST SOMEONE ELSE'S TERMINAL.",
    "TRUST, BUT VERIFY. THEN VERIFY THE VERIFIER.",
    "NEVER REUSE A PASSWORD. NEVER.",
    "IF IT WORKS, DO NOT TOUCH IT. IF IT DOES NOT, SAVE THE LOG.",
    "READ THE LOG. THE LOG KNOWS.",
    "EVERY SYSTEM IS SECURE UNTIL SOMEONE LOOKS.",
    "LEAST PRIVILEGE: GIVE ONLY THE ACCESS THAT IS NEEDED.",
    "TWO-FACTOR AUTHENTICATION: BECAUSE ONE FACTOR IS A GAMBLE.",
    "DOCUMENT WHAT YOU DID. FUTURE YOU IS A STRANGER.",
    "CHECK THE DNS. IT IS ALWAYS DNS.",
    "DRINK WATER. THE TERMINAL WILL WAIT.",
    "STAND UP. STRETCH. THE TICKET CAN WAIT 30 SECONDS.",
    "A GOOD NIGHT SHIFT HAS COFFEE AND QUIET QUEUES.",
    "PATCH TUESDAY IS A STATE OF MIND.",
    "THE SECOND-BEST TIME TO LOCK YOUR SCREEN IS NOW.",
    "PHISHING STARTS WITH A FRIENDLY SUBJECT LINE.",
    "SLOW IS SMOOTH. SMOOTH IS FAST.",
    "WHAT GETS MEASURED GETS FIXED. WHAT GETS LOGGED GETS UNDERSTOOD.",
    "TIP: PRESS V ON THE MENU TO START THE SCREENSAVER, L TO LOCK.",
    "TIP: SPACE MARKS FILES IN THE FILE BROWSER. C, X, P COPY, CUT AND PASTE.",
    "TIP: V ON A FILE CHOOSES ITS VIEWER.",
    "TIP: F8 IN THE EDITOR REVERTS EVERYTHING TO THE ORIGINAL.",
    "TIP: ADD YOUR OWN LINES TO ~/.config/robco/ticker.txt",
]
_ticker_cache = [0.0, []]


def _user_lines(name):
    try:
        with open(os.path.expanduser("~/.config/robco/" + name), encoding="utf-8") as f:
            return [l.strip().upper() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return []


def ticker_lines():
    """Fixed lines + your own (ticker.txt) + a few live facts. Cached for 30 s."""
    now = time.time()
    if now - _ticker_cache[0] < 30 and _ticker_cache[1]:
        return _ticker_cache[1]
    cfg = load_settings()
    mine = _user_lines("ticker.txt")
    mode = cfg.get("ticker_mode", "MIX")
    pin = (cfg.get("ticker_pin") or "").strip().upper()
    if mode == "PINNED" and pin:
        _ticker_cache[0], _ticker_cache[1] = now, [pin]
        return _ticker_cache[1]
    if mode == "MINE" and mine:
        _ticker_cache[0], _ticker_cache[1] = now, mine
        return mine
    lines = list(TICKER) + mine
    lines.append(time.strftime("TODAY IS %A %d %B %Y.").upper())
    try:
        secs = int(float(open("/proc/uptime").read().split()[0]))
        lines.append(f"SYSTEM UP {secs // 86400}D {secs % 86400 // 3600}H {secs % 3600 // 60}M.")
    except (OSError, ValueError, IndexError):
        pass
    try:
        du = shutil.disk_usage("/")
        lines.append(f"STORAGE: {du.free // 2**30} GB FREE OF {du.total // 2**30} GB.")
    except OSError:
        pass
    _ticker_cache[0], _ticker_cache[1] = now, lines
    return lines


def motd():
    """One message for today (same all day). motd.txt lines replace the built-in ones."""
    pool = _user_lines("motd.txt") or [l for l in TICKER if not l.startswith("TIP")]
    day = int(time.strftime("%Y%j"))
    return pool[day % len(pool)]


def ticker_frame(width, now=None):
    """Typewriter-style rotating line (stateless, driven by the clock)."""
    lines = ticker_lines()
    if not lines or width < 10:
        return ""
    now = time.time() if now is None else now
    if len(lines) == 1 and load_settings().get("ticker_mode") == "PINNED":
        return lines[0][:width]          # a pinned line just stays put
    t = 0.0
    total = sum(len(l[:width]) / 28.0 + 6.0 for l in lines)
    t = now % total
    for l in lines:
        l = l[:width]
        dur = len(l) / 28.0 + 6.0
        if t < dur:
            return l[:int(t * 28)]
        t -= dur
    return ""


class UI:
    def __init__(self, scr, timeout=1000, autolock=True, fx=True):
        self.autolock = autolock
        self.tmo = timeout
        self.s = load_settings()
        self.scr = Win(scr, self.s) if fx else scr
        self.sound = Sound(self.s)
        curses.curs_set(0)
        curses.use_default_colors()
        self.apply_colors()
        scr.keypad(True)
        scr.timeout(timeout)

    def reload(self):
        """Re-read the settings file. The main menu stays open while other screens
        (like Settings) change it, so it calls this after each one returns."""
        _ticker_cache[0] = 0.0
        new = load_settings()
        self.s.clear()
        self.s.update(new)  # Sound holds this same dict, so it sees the change
        self.apply_colors()

    def apply_colors(self):
        apply_palette(self.s)
        self.attr, self.dim, self.rev = style_attrs(self.s)
        if os.environ.get("TERM") == "linux":
            self.scr.clear()       # the console only recolours cells drawn AFTER a palette change

    def getch(self):
        """Read a key and click for it. Every screen reads keys through this."""
        ch = self.scr.getch()
        if ch == -1:
            if self.autolock and idle_check(self.scr, self.s):
                return -1
        else:
            idle_touch()
        key_sound(self.sound, ch)
        return ch

    def getwch(self):
        """Like getch but returns real characters (str) so æ ø å work, or an
        int for special keys, or -1 on timeout. Used by the log editor."""
        try:
            ch = self.scr.get_wch()
        except curses.error:
            if self.autolock:
                idle_check(self.scr, self.s)
            return -1
        idle_touch()
        key_sound(self.sound, ord(ch) if isinstance(ch, str) and len(ch) == 1 else ch)
        return ch

    # ---- drawing primitives ----
    def put(self, y, x, text, attr=None):
        try:
            self.scr.addstr(y, x, text, self.attr if attr is None else attr)
        except curses.error:
            pass

    def chars(self):
        return border_chars(self.s)

    def _ch(self, y, x, ch):
        try:
            self.scr.addch(y, x, ch, self.dim)
        except (curses.error, OverflowError):
            pass  # bottom-right cell raises after drawing

    def box(self, y, x, h, w):
        c = self.chars()
        for i in range(1, w - 1):
            self._ch(y, x + i, c["h"])
            self._ch(y + h - 1, x + i, c["h"])
        for j in range(1, h - 1):
            self._ch(y + j, x, c["v"])
            self._ch(y + j, x + w - 1, c["v"])
        self._ch(y, x, c["tl"])
        self._ch(y, x + w - 1, c["tr"])
        self._ch(y + h - 1, x, c["bl"])
        self._ch(y + h - 1, x + w - 1, c["br"])

    def rule(self, y, x, w, tees=True):
        c = self.chars()
        for i in range(1, w - 1):
            self._ch(y, x + i, c["h"])
        if tees:
            self._ch(y, x, c["lt"])
            self._ch(y, x + w - 1, c["rt"])

    def bar(self, y, x, width, frac, attr=None, label=False):
        """Progress bar in the style chosen under Settings > DISPLAY > Progress Style."""
        self.put(y, x, bar_text(frac, width, self.s.get("bar_style", "HASH"), label), attr)

    def prompt(self, title, initial="", maxlen=300):
        """One-line text box in the middle of the screen. Returns the text, or None on Esc."""
        text = initial
        w = 56
        H, W = self.scr.getmaxyx()
        y, x = (H - 6) // 2, (W - w) // 2
        self.scr.timeout(-1)
        try:
            while True:
                for j in range(6):
                    self.put(y + j, x, " " * w)
                self.box(y, x, 6, w)
                self.put(y + 1, x + 2, title[:w - 4])
                self.put(y + 3, x + 2, ("> " + text[-(w - 8):] + "_").ljust(w - 4), self.rev)
                self.put(y + 4, x + 2, "Enter=OK  Esc=Cancel", self.dim)
                self.scr.refresh()
                ch = self.getwch()
                if ch in ("\n", "\r", curses.KEY_ENTER):
                    return text
                if ch == "\x1b":
                    return None
                if ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
                    text = text[:-1]
                elif isinstance(ch, str) and ch.isprintable() and len(text) < maxlen:
                    text += ch
        finally:
            self.scr.timeout(self.tmo)

    def center(self, h, w):
        """Return (y, x) that centres an h x w block, or None if it won't fit."""
        H, W = self.scr.getmaxyx()
        if H < h or W < w:
            self.put(0, 0, "TERMINAL TOO SMALL (NEED %dx%d)" % (w, h))
            return None
        return (H - h) // 2, (W - w) // 2

    def clock(self):
        import time
        return time.strftime("%H:%M" if self.s.get("clock") != "12H" else "%I:%M %p")

    # ---- dialogs ----
    def confirm(self, text):
        H, W = self.scr.getmaxyx()
        w, h = max(len(text) + 8, 34), 5
        y, x = (H - h) // 2, (W - w) // 2
        for j in range(h):
            self.put(y + j, x, " " * w)
        self.box(y, x, h, w)
        self.put(y + 1, x + 3, text)
        self.put(y + 3, x + 3, "Y:Yes   N:No", self.dim)
        self.scr.refresh()
        self.scr.timeout(-1)
        ch = self.getch()
        self.scr.timeout(self.tmo)
        return ch in (ord("y"), ord("Y"))

    def notice(self, text):
        H, W = self.scr.getmaxyx()
        w, h = max(len(text) + 8, 34), 5
        y, x = (H - h) // 2, (W - w) // 2
        for j in range(h):
            self.put(y + j, x, " " * w)
        self.box(y, x, h, w)
        self.put(y + 1, x + 3, text)
        self.put(y + 3, x + 3, "Press any key", self.dim)
        self.scr.refresh()
        self.scr.timeout(-1)
        self.getch()
        self.scr.timeout(self.tmo)
