#!/usr/bin/env python3
"""ROBCO screensaver. Styles:  RAIN (falling characters), TYPER (hacker typer), LOGO.

    python3 robco-saver.py RAIN
    python3 robco-saver.py TYPER

RAIN and LOGO: any key ends them.
TYPER: keys make it type faster (like hackertyper.net); Esc or F3 ends it.
"""
import curses
import glob
import os
import random
import sys
import time

from robco_ui import UI

HERE = os.path.dirname(os.path.abspath(__file__))
RAIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ<>[]{}/\\|=+*#$%&@"
PHRASES = ["ROBCO INDUSTRIES (TM)", "TERMLINK PROTOCOL", "ENTER PASSWORD NOW",
           "WELCOME TO ROBCO", "UNIFIED OPERATING SYSTEM", "ALL SYSTEMS NOMINAL"]


class Rain:
    def __init__(self, ui):
        self.ui = ui
        H, W = ui.scr.getmaxyx()
        self.cols = [self.new_drop(H, start=True) for _ in range(W)]
        self.grid = {}
        self.glitch = None
        self.next_glitch = time.time() + 5

    @staticmethod
    def new_drop(H, start=False):
        return dict(y=random.uniform(-H, 0) if start else random.uniform(-10, 0),
                    v=random.uniform(0.25, 1.0), n=random.randint(6, 18))

    def frame(self):
        ui = self.ui
        scr = ui.scr
        H, W = scr.getmaxyx()
        while len(self.cols) < W:
            self.cols.append(self.new_drop(H))
        scr.erase()
        for x in range(W - 1):
            d = self.cols[x]
            d["y"] += d["v"]
            head = int(d["y"])
            for k in range(d["n"]):
                y = head - k
                if 0 <= y < H:
                    ch = self.grid.get((y, x))
                    if ch is None or k == 0 or random.random() < 0.02:
                        ch = random.choice(RAIN_CHARS)
                        self.grid[(y, x)] = ch
                    attr = ui.attr | curses.A_BOLD if k == 0 else (
                        ui.attr if k < 4 else ui.dim | curses.A_DIM)
                    if k == 0:
                        attr = ui.rev
                    try:
                        scr.addch(y, x, ch, attr)
                    except curses.error:
                        pass
            if head - d["n"] > H:
                self.cols[x] = self.new_drop(H)
        if len(self.grid) > 20000:
            self.grid.clear()
        now = time.time()
        if self.glitch and now > self.glitch[0]:
            self.glitch = None
        if not self.glitch and now > self.next_glitch:
            text = random.choice(PHRASES)
            self.glitch = (now + 1.4, random.randrange(H), random.randrange(max(1, W - len(text))), text)
            self.next_glitch = now + random.uniform(6, 12)
        if self.glitch:
            _, gy, gx, text = self.glitch
            ui.put(gy, gx, " " + text + " ", ui.rev)
        scr.refresh()


class Typer:
    def __init__(self, ui):
        self.ui = ui
        src = []
        for path in sorted(glob.glob(os.path.join(HERE, "robco*.py"))) + \
                sorted(glob.glob(os.path.expanduser("~/robco*.py"))):
            try:
                with open(path, errors="replace") as f:
                    src.append(f.read())
            except OSError:
                pass
        self.text = ("\n".join(src) or "ROBCO TERMLINK\n" * 50).replace("\t", "    ")
        self.pos = 0
        self.lines = [""]
        self.banner_until = 0
        self.next_banner = 1200

    def type(self, n):
        for _ in range(n):
            ch = self.text[self.pos % len(self.text)]
            self.pos += 1
            if ch == "\n":
                self.lines.append("")
            else:
                self.lines[-1] += ch
        self.lines = self.lines[-200:]
        if self.pos >= self.next_banner:
            self.next_banner = self.pos + random.randint(1500, 3500)
            self.banner_until = time.time() + 1.6

    def frame(self, burst=0):
        ui = self.ui
        scr = ui.scr
        H, W = scr.getmaxyx()
        self.type(burst or 3)
        scr.erase()
        ui.put(0, 0, " ROBCO TERMLINK - PENETRATION IN PROGRESS ".ljust(W - 1), ui.rev)
        view = self.lines[-(H - 2):]
        for i, line in enumerate(view):
            ui.put(1 + i, 0, line[:W - 1], ui.attr)
        if time.time() < self.banner_until:
            text = " ACCESS GRANTED "
            y, x = H // 2, max(0, (W - len(text) - 4) // 2)
            ui.box(y - 1, x, 3, len(text) + 4)
            ui.put(y, x + 2, text, ui.rev)
        scr.refresh()


class Logo:
    def __init__(self, ui):
        self.ui = ui
        self.n = 0

    def frame(self):
        scr = self.ui.scr
        H, W = scr.getmaxyx()
        label = "ROBCO INDUSTRIES (TM)"
        scr.erase()
        self.ui.put((self.n * 3) % max(1, H - 1), (self.n * 7) % max(1, W - len(label) - 1),
                    label, self.ui.dim)
        scr.refresh()
        self.n += 1


def main(scr, style):
    ui = UI(scr, timeout=70, autolock=False, fx=False)
    if style == "TYPER":
        saver = Typer(ui)
        while True:
            ch = ui.getch()
            if ch in (27, curses.KEY_F3):
                return
            saver.frame(burst=25 if ch not in (-1, curses.KEY_RESIZE) else 0)
    saver = Rain(ui) if style == "RAIN" else Logo(ui)
    if style == "LOGO":
        scr.timeout(400)
    while True:
        saver.frame()
        ch = scr.getch()  # no click sound: this is a screensaver
        if ch not in (-1, curses.KEY_RESIZE):
            return


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    style = (args[0] if args else "RAIN").upper()
    if style not in ("RAIN", "TYPER", "LOGO"):
        style = "RAIN"
    try:
        curses.wrapper(main, style)
    except KeyboardInterrupt:
        pass
