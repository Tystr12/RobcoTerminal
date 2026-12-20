#!/usr/bin/env python3
"""ROBCO TICKER LINES - your own lines for the menu ticker (and the message of the day).

N new   E edit   D delete   P pin (the ticker shows only that line)   U unpin
Tab switches between YOUR lines and the BUILT-IN lines   C copies a built-in line to yours
M switches between ticker.txt and motd.txt   F3 or Q exit
Files: ~/.config/robco/ticker.txt and motd.txt (plain text, one line each, # = comment)
"""
import curses
import json
import os
import tempfile

from robco_ui import CONF, TICKER, UI, load_settings

DIR = os.path.expanduser("~/.config/robco")
BOX_W, BOX_H = 76, 22
ROWS = BOX_H - 9
HEAD = {"ticker.txt": "# ROBCO ticker lines - one per line. Edit in the TICKER screen or by hand.\n",
        "motd.txt": "# ROBCO message of the day - one per line. One is picked per day.\n"}


def read_lines(name):
    try:
        with open(os.path.join(DIR, name), encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return []


def write_lines(name, lines):
    os.makedirs(DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DIR, prefix=".tk-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(HEAD[name])
        for l in lines:
            f.write(l + "\n")
    os.replace(tmp, os.path.join(DIR, name))


def save_setting(**kv):
    try:
        with open(CONF, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.update(kv)
    os.makedirs(DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DIR, prefix=".set-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, CONF)


class Screen:
    def __init__(self, ui):
        self.ui = ui
        self.file = "ticker.txt"
        self.builtin = False
        self.cur = self.top = 0
        self.msg = ""
        self.mine = read_lines(self.file)

    def lines(self):
        return list(TICKER) if self.builtin else self.mine

    def draw(self):
        ui = self.ui
        s = load_settings()
        pin = (s.get("ticker_pin") or "").strip().upper()
        ui.scr.erase()
        pos = ui.center(BOX_H, BOX_W)
        if not pos:
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        ui.put(y0, x0 + 2, " TICKER LINES " if self.file == "ticker.txt" else " MESSAGE OF THE DAY LINES ")
        items = self.lines()
        self.cur = min(self.cur, max(0, len(items) - 1))
        which = "BUILT-IN" if self.builtin else "YOURS (%s)" % self.file
        ui.put(y0 + 1, x0 + 2, f"{which}   {len(items)} LINE(S)"[:BOX_W - 4], ui.dim)
        mode = s.get("ticker_mode", "MIX")
        state = ("PINNED: " + pin[:40]) if mode == "PINNED" and pin else "TICKER MODE: " + mode
        ui.put(y0 + 2, x0 + 2, state[:BOX_W - 4], ui.dim)
        ui.rule(y0 + 3, x0, BOX_W)
        if self.cur < self.top:
            self.top = self.cur
        if self.cur >= self.top + ROWS:
            self.top = self.cur - ROWS + 1
        for i in range(ROWS):
            idx = self.top + i
            if idx >= len(items):
                break
            l = items[idx]
            mark = "*" if l.upper() == pin and pin else " "
            txt = (mark + " " + l)[:BOX_W - 5]
            ui.put(y0 + 4 + i, x0 + 2, txt.ljust(BOX_W - 4), ui.rev if idx == self.cur else ui.attr)
        if not items and not self.builtin:
            ui.put(y0 + 4, x0 + 4, "** NOTHING YET - PRESS N TO ADD A LINE **", ui.dim)
        ui.rule(y0 + BOX_H - 4, x0, BOX_W)
        ui.put(y0 + BOX_H - 3, x0 + 2, self.msg or " ", ui.rev if self.msg else ui.dim)
        ui.put(y0 + BOX_H - 2, x0 + 2,
               "N=New E=Edit D=Del P=Pin U=Unpin Tab=Built-in C=Copy M=File F3=Exit", ui.dim)
        ui.scr.refresh()

    def run(self):
        ui = self.ui
        while True:
            self.draw()
            ch = ui.getch()
            if ch == -1:
                continue
            self.msg = ""
            items = self.lines()
            cur = items[self.cur] if items else None
            mine_ok = not self.builtin
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch == curses.KEY_DOWN:
                self.cur = min(self.cur + 1, max(0, len(items) - 1))
            elif ch == curses.KEY_UP:
                self.cur = max(self.cur - 1, 0)
            elif ch == 9:
                self.builtin = not self.builtin and self.file == "ticker.txt"
                self.cur = self.top = 0
            elif ch in (ord("m"), ord("M")):
                self.file = "motd.txt" if self.file == "ticker.txt" else "ticker.txt"
                self.mine = read_lines(self.file)
                self.builtin, self.cur, self.top = False, 0, 0
            elif ch in (ord("n"), ord("N")):
                self.builtin = False
                text = ui.prompt("NEW LINE:", "", 120)
                if text and text.strip():
                    self.mine.append(text.strip())
                    write_lines(self.file, self.mine)
                    self.cur = len(self.mine) - 1
                    self.msg = " LINE SAVED "
            elif ch in (ord("e"), ord("E")) and cur and mine_ok:
                text = ui.prompt("EDIT LINE:", cur, 120)
                if text and text.strip():
                    self.mine[self.cur] = text.strip()
                    write_lines(self.file, self.mine)
                    self.msg = " LINE UPDATED "
            elif ch in (ord("d"), ord("D"), curses.KEY_DC) and cur and mine_ok:
                if ui.confirm("DELETE THIS LINE?"):
                    del self.mine[self.cur]
                    write_lines(self.file, self.mine)
                    self.msg = " LINE DELETED "
            elif ch in (ord("c"), ord("C")) and cur and self.builtin:
                if cur not in read_lines("ticker.txt"):
                    mine = read_lines("ticker.txt") + [cur]
                    write_lines("ticker.txt", mine)
                self.msg = " COPIED TO YOUR LINES "
            elif ch in (ord("p"), ord("P")) and cur and self.file == "ticker.txt":
                save_setting(ticker_pin=cur, ticker_mode="PINNED")
                self.msg = " PINNED. THE TICKER NOW SHOWS ONLY THIS LINE "
            elif ch in (ord("u"), ord("U")):
                save_setting(ticker_mode="MIX")
                self.msg = " UNPINNED. TICKER MODE: MIX "
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Screen(UI(scr)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
