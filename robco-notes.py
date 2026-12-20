#!/usr/bin/env python3
"""ROBCO MEMO PAD - quick one-line notes, each with a date and time.

N new note    E edit    D delete    Enter read the whole note
/ find        F3 or Q exit.   Notes are saved in ~/.config/robco/notes.json
"""
import curses
import json
import os
import tempfile
import time

from robco_ui import UI

FILE = os.path.expanduser("~/.config/robco/notes.json")
BOX_W, BOX_H = 76, 22
ROWS = BOX_H - 8


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            data = json.load(f)
        return [n for n in data if isinstance(n, dict) and "text" in n]
    except (OSError, ValueError):
        return []


def save(notes):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(FILE), prefix=".notes-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(notes, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)


class Notes:
    def __init__(self, ui):
        self.ui = ui
        self.notes = load()        # oldest first on disk
        self.find = ""
        self.cur = 0
        self.top = 0
        self.msg = ""

    def shown(self):
        """Newest first, filtered by the search text."""
        out = [n for n in reversed(self.notes) if self.find.lower() in n["text"].lower()]
        return out

    def draw(self):
        ui = self.ui
        ui.scr.erase()
        pos = ui.center(BOX_H, BOX_W)
        if not pos:
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        ui.put(y0, x0 + 2, " MEMO PAD ")
        t = ui.clock()
        ui.put(y0, x0 + BOX_W - len(t) - 3, f" {t} ", ui.dim)
        items = self.shown()
        self.cur = min(self.cur, max(0, len(items) - 1))
        head = f"{len(items)} NOTE(S)" + (f'   FILTER: "{self.find}"' if self.find else "")
        ui.put(y0 + 1, x0 + 2, head[:BOX_W - 4], ui.dim)
        ui.rule(y0 + 2, x0, BOX_W)
        if self.cur < self.top:
            self.top = self.cur
        if self.cur >= self.top + ROWS:
            self.top = self.cur - ROWS + 1
        for i in range(ROWS):
            idx = self.top + i
            if idx >= len(items):
                break
            n = items[idx]
            line = f"{n.get('t', '?'):<17} {n['text']}"
            line = line[:BOX_W - 5] + ("~" if len(line) > BOX_W - 5 else "")
            ui.put(y0 + 3 + i, x0 + 2, line.ljust(BOX_W - 4), ui.rev if idx == self.cur else ui.attr)
        if not items:
            ui.put(y0 + 3, x0 + 4, "** NO NOTES - PRESS N TO WRITE ONE **", ui.dim)
        ui.rule(y0 + BOX_H - 4, x0, BOX_W)
        ui.put(y0 + BOX_H - 3, x0 + 2, self.msg or " ", ui.rev if self.msg else ui.dim)
        ui.put(y0 + BOX_H - 2, x0 + 2,
               "N=New E=Edit D=Delete Enter=Read /=Find F3=Exit", ui.dim)
        ui.scr.refresh()

    def read_note(self, n):
        ui = self.ui
        H, W = ui.scr.getmaxyx()
        w = min(66, W - 4)
        words, lines, cur = n["text"].split(" "), [], ""
        for wd in words:
            while len(wd) > w - 6:
                lines.append(wd[:w - 6])
                wd = wd[w - 6:]
            if len(cur) + len(wd) + 1 > w - 6:
                lines.append(cur)
                cur = wd
            else:
                cur = (cur + " " + wd).strip()
        lines.append(cur)
        lines = lines[:H - 10]
        h = len(lines) + 6
        y, x = (H - h) // 2, (W - w) // 2
        for j in range(h):
            ui.put(y + j, x, " " * w)
        ui.box(y, x, h, w)
        ui.put(y + 1, x + 3, n.get("t", ""), ui.dim)
        for i, l in enumerate(lines):
            ui.put(y + 3 + i, x + 3, l)
        ui.put(y + h - 2, x + 3, "Press any key", ui.dim)
        ui.scr.refresh()
        ui.scr.timeout(-1)
        ui.getch()
        ui.scr.timeout(ui.tmo)

    def run(self):
        ui = self.ui
        while True:
            self.draw()
            ch = ui.getch()
            if ch == -1:
                continue
            self.msg = ""
            items = self.shown()
            cur = items[self.cur] if items else None
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch == curses.KEY_DOWN:
                self.cur = min(self.cur + 1, max(0, len(items) - 1))
            elif ch == curses.KEY_UP:
                self.cur = max(self.cur - 1, 0)
            elif ch == curses.KEY_NPAGE:
                self.cur = min(self.cur + ROWS, max(0, len(items) - 1))
            elif ch == curses.KEY_PPAGE:
                self.cur = max(self.cur - ROWS, 0)
            elif ch in (ord("n"), ord("N")):
                text = ui.prompt("NEW NOTE:")
                if text and text.strip():
                    self.notes.append({"t": time.strftime("%Y-%m-%d %H:%M"), "text": text.strip()})
                    save(self.notes)
                    self.find, self.cur, self.top = "", 0, 0
                    self.msg = " NOTE SAVED "
            elif ch in (ord("e"), ord("E")) and cur:
                text = ui.prompt("EDIT NOTE:", cur["text"])
                if text and text.strip():
                    cur["text"] = text.strip()
                    save(self.notes)
                    self.msg = " NOTE UPDATED "
            elif ch in (ord("d"), ord("D"), curses.KEY_DC) and cur:
                if ui.confirm("DELETE THIS NOTE?"):
                    self.notes.remove(cur)
                    save(self.notes)
                    self.msg = " NOTE DELETED "
            elif ch in (10, 13, curses.KEY_ENTER) and cur:
                self.read_note(cur)
            elif ch == ord("/"):
                text = ui.prompt("FIND (EMPTY SHOWS ALL):", self.find, 60)
                if text is not None:
                    self.find, self.cur, self.top = text.strip(), 0, 0
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Notes(UI(scr)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
