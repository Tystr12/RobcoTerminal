#!/usr/bin/env python3
"""ROBCO TERMINAL LOGS - a personal log book, like the terminal entries in the vaults.

List:    Up/Down select, Enter reads, N new entry, E edit, D delete, F3/Q exit.
Reader:  Up/Down scroll, E edit, Esc back.
Editor:  type, arrows move, F2 saves, Esc cancels. The FIRST LINE is the title.

Entries live in ~/.config/robco/journal.json (plain JSON, easy to back up).
"""
import curses
import json
import os
import textwrap
import time

from robco_ui import UI

PATH = os.path.expanduser("~/.config/robco/journal.json")
BOX_W, BOX_H = 76, 24
TEXT_W = BOX_W - 6
LIST_ROWS = 8
PREVIEW_ROWS = 5


def load():
    try:
        with open(PATH) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save(entries):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(entries, f, indent=2, ensure_ascii=False)
    os.replace(tmp, PATH)  # never leaves a half-written file behind


def wrap(text, width=TEXT_W):
    out = []
    for para in text.split("\n"):
        out += textwrap.wrap(para, width, replace_whitespace=False,
                             drop_whitespace=True) or [""]
    return out


class Journal:
    def __init__(self, ui):
        self.ui = ui
        self.entries = load()
        self.cur = 0
        self.top = 0
        self.msg = ""

    # ---------- common frame ----------
    def frame(self, title):
        ui = self.ui
        ui.scr.erase()
        pos = ui.center(BOX_H, BOX_W)
        if not pos:
            ui.scr.refresh()
            return None
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        ui.put(y0, x0 + 2, f" {title} ")
        t = ui.clock()
        ui.put(y0, x0 + BOX_W - len(t) - 3, f" {t} ", ui.dim)
        return y0, x0

    # ---------- list ----------
    def draw_list(self):
        ui = self.ui
        pos = self.frame("TERMINAL LOGS")
        if not pos:
            return
        y0, x0 = pos
        ui.put(y0 + 1, x0 + 2, f"Log book of {os.environ.get('USER', 'user').upper()}"
                               f" - {len(self.entries)} ENTRIES", ui.dim)
        ui.rule(y0 + 2, x0, BOX_W)
        ui.put(y0 + 3, x0 + 2, f"{'ENTRY':<8}{'DATE / TIME':<19}TITLE", ui.dim)
        ui.rule(y0 + 4, x0, BOX_W)
        if self.cur < self.top:
            self.top = self.cur
        if self.cur >= self.top + LIST_ROWS:
            self.top = self.cur - LIST_ROWS + 1
        n = len(self.entries)
        for i in range(LIST_ROWS):
            idx = self.top + i
            if idx >= n:
                break
            e = self.entries[idx]
            line = f"{idx + 1:03d}     {e['time']:<19}{e['title'][:44]}"
            ui.put(y0 + 5 + i, x0 + 2, line.ljust(BOX_W - 4),
                   ui.rev if idx == self.cur else ui.attr)
        if not n:
            ui.put(y0 + 5, x0 + 4, "** NO ENTRIES - PRESS N TO WRITE THE FIRST **", ui.dim)
        py = y0 + 5 + LIST_ROWS
        ui.rule(py, x0, BOX_W)
        if n:
            body = wrap(self.entries[self.cur]["body"], TEXT_W)
            for i, line in enumerate(body[:PREVIEW_ROWS]):
                ui.put(py + 1 + i, x0 + 3, line, ui.dim)
            if len(body) > PREVIEW_ROWS:
                ui.put(py + PREVIEW_ROWS, x0 + 3, "...", ui.dim)
        ui.rule(y0 + BOX_H - 4, x0, BOX_W)
        ui.put(y0 + BOX_H - 3, x0 + 2, self.msg or "", ui.rev if self.msg else ui.dim)
        ui.put(y0 + BOX_H - 2, x0 + 2,
               "Enter=Read  N=New  E=Edit  D=Delete  F3=Exit", ui.dim)
        ui.scr.refresh()

    def run(self):
        ui = self.ui
        while True:
            self.draw_list()
            ch = ui.getch()
            if ch == -1:
                continue
            self.msg = ""
            n = len(self.entries)
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch == curses.KEY_DOWN and n:
                self.cur = min(self.cur + 1, n - 1)
            elif ch == curses.KEY_UP:
                self.cur = max(self.cur - 1, 0)
            elif ch in (ord("n"), ord("N")):
                self.new()
            elif ch in (10, 13, curses.KEY_ENTER) and n:
                self.read()
            elif ch in (ord("e"), ord("E")) and n:
                self.edit(self.cur)
            elif ch in (ord("d"), ord("D"), curses.KEY_DC) and n:
                if ui.confirm("DELETE THIS LOG ENTRY?"):
                    del self.entries[self.cur]
                    self.persist()
                    self.cur = min(self.cur, max(0, len(self.entries) - 1))
                    self.msg = " ENTRY DELETED "
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()

    def persist(self):
        try:
            save(self.entries)
        except OSError as e:
            self.msg = f" COULD NOT SAVE: {e.strerror} ".upper()

    # ---------- reader ----------
    def read(self):
        ui = self.ui
        scroll = 0
        while True:
            e = self.entries[self.cur]
            pos = self.frame(f"LOG ENTRY {self.cur + 1:03d}")
            if not pos:
                ui.getch()
                return
            y0, x0 = pos
            ui.put(y0 + 1, x0 + 2, e["title"][:BOX_W - 6], ui.attr | curses.A_BOLD)
            ui.put(y0 + 2, x0 + 2, "Recorded " + e["time"], ui.dim)
            ui.rule(y0 + 3, x0, BOX_W)
            lines = wrap(e["body"])
            rows = BOX_H - 8
            scroll = max(0, min(scroll, max(0, len(lines) - rows)))
            for i, line in enumerate(lines[scroll:scroll + rows]):
                ui.put(y0 + 4 + i, x0 + 3, line)
            if len(lines) > rows:
                ui.put(y0 + BOX_H - 4, x0 + BOX_W - 12,
                       f" {scroll + 1}-{min(len(lines), scroll + rows)}/{len(lines)} ", ui.dim)
            if len(lines) <= rows:
                ui.rule(y0 + BOX_H - 4, x0, BOX_W)
            ui.put(y0 + BOX_H - 2, x0 + 2, "Up/Down=Scroll  E=Edit  Esc=Back", ui.dim)
            ui.scr.refresh()
            ch = ui.getch()
            if ch in (27, ord("q"), ord("Q"), curses.KEY_F3, curses.KEY_BACKSPACE, 127):
                return
            elif ch == curses.KEY_DOWN:
                scroll += 1
            elif ch == curses.KEY_UP:
                scroll -= 1
            elif ch == curses.KEY_NPAGE:
                scroll += rows
            elif ch == curses.KEY_PPAGE:
                scroll -= rows
            elif ch in (ord("e"), ord("E")):
                self.edit(self.cur)
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()

    # ---------- editor ----------
    def new(self):
        text = self.editor("NEW LOG ENTRY", "")
        if text is None:
            return
        self.store(None, text)

    def edit(self, idx):
        e = self.entries[idx]
        text = self.editor(f"EDIT ENTRY {idx + 1:03d}", e["title"] + "\n" + e["body"])
        if text is None:
            return
        self.store(idx, text)

    def store(self, idx, text):
        lines = text.rstrip().split("\n")
        title = lines[0].strip() or "UNTITLED"
        body = "\n".join(lines[1:]).strip("\n")
        if idx is None:
            self.entries.append(dict(time=time.strftime("%Y-%m-%d %H:%M"),
                                     title=title, body=body))
            self.cur = len(self.entries) - 1
        else:
            self.entries[idx].update(title=title, body=body)
        self.persist()
        if not self.msg:
            self.msg = " ENTRY SAVED "

    def editor(self, heading, text):
        """A small full-screen text editor. Returns the text, or None if cancelled."""
        ui = self.ui
        lines = text.split("\n") if text else [""]
        cy = cx = top = 0
        dirty = False
        rows = BOX_H - 7
        curses.curs_set(1)
        try:
            while True:
                pos = self.frame(heading)
                if not pos:
                    ui.getch()
                    return None
                y0, x0 = pos
                ui.put(y0 + 1, x0 + 2, "FIRST LINE = TITLE", ui.dim)
                ui.put(y0 + 1, x0 + BOX_W - 18, f"LN {cy + 1:>3} COL {cx + 1:>2}", ui.dim)
                ui.rule(y0 + 2, x0, BOX_W)
                if cy < top:
                    top = cy
                if cy >= top + rows:
                    top = cy - rows + 1
                for i in range(rows):
                    idx = top + i
                    if idx < len(lines):
                        ui.put(y0 + 3 + i, x0 + 3, lines[idx][:TEXT_W],
                               ui.attr | (curses.A_BOLD if idx == 0 else 0))
                ui.rule(y0 + BOX_H - 3, x0, BOX_W)
                ui.put(y0 + BOX_H - 2, x0 + 2, "F2=Save  Esc=Cancel  Arrows=Move", ui.dim)
                ui.scr.move(y0 + 3 + cy - top, x0 + 3 + min(cx, TEXT_W))
                ui.scr.refresh()

                ch = ui.getwch()
                if ch == -1:
                    continue
                if isinstance(ch, str):
                    code = ord(ch) if len(ch) == 1 else 0
                    if ch == "\x1b":
                        if not dirty or ui.confirm("DISCARD CHANGES?"):
                            return None
                        curses.curs_set(1)
                    elif ch in ("\n", "\r"):
                        lines.insert(cy + 1, lines[cy][cx:])
                        lines[cy] = lines[cy][:cx]
                        cy, cx, dirty = cy + 1, 0, True
                    elif ch in ("\x7f", "\b"):
                        self.backspace(lines, cy, cx)
                        if cx > 0:
                            cx -= 1
                        elif cy > 0:
                            cx = self.join_pos
                            cy -= 1
                        dirty = True
                    elif ch == "\t":
                        lines[cy] = lines[cy][:cx] + "    " + lines[cy][cx:]
                        cx += 4
                        dirty = True
                    elif code >= 32:
                        lines[cy] = lines[cy][:cx] + ch + lines[cy][cx:]
                        cx += 1
                        dirty = True
                        if len(lines[cy]) > TEXT_W:  # soft limit: break at the last space
                            cut = lines[cy].rfind(" ", 0, TEXT_W + 1)
                            cut = cut + 1 if cut > 0 else TEXT_W
                            lines.insert(cy + 1, lines[cy][cut:])
                            lines[cy] = lines[cy][:cut].rstrip()
                            if cx > cut:
                                cy, cx = cy + 1, cx - cut
                else:
                    if ch in (curses.KEY_F2, curses.KEY_F10):
                        return "\n".join(lines)
                    elif ch == curses.KEY_UP and cy > 0:
                        cy -= 1
                        cx = min(cx, len(lines[cy]))
                    elif ch == curses.KEY_DOWN and cy < len(lines) - 1:
                        cy += 1
                        cx = min(cx, len(lines[cy]))
                    elif ch == curses.KEY_LEFT:
                        if cx > 0:
                            cx -= 1
                        elif cy > 0:
                            cy -= 1
                            cx = len(lines[cy])
                    elif ch == curses.KEY_RIGHT:
                        if cx < len(lines[cy]):
                            cx += 1
                        elif cy < len(lines) - 1:
                            cy += 1
                            cx = 0
                    elif ch == curses.KEY_HOME:
                        cx = 0
                    elif ch == curses.KEY_END:
                        cx = len(lines[cy])
                    elif ch == curses.KEY_BACKSPACE:
                        self.backspace(lines, cy, cx)
                        if cx > 0:
                            cx -= 1
                        elif cy > 0:
                            cx = self.join_pos
                            cy -= 1
                        dirty = True
                    elif ch == curses.KEY_DC:
                        if cx < len(lines[cy]):
                            lines[cy] = lines[cy][:cx] + lines[cy][cx + 1:]
                        elif cy < len(lines) - 1:
                            lines[cy] += lines.pop(cy + 1)
                        dirty = True
                    elif ch == curses.KEY_NPAGE:
                        cy = min(cy + rows, len(lines) - 1)
                        cx = min(cx, len(lines[cy]))
                    elif ch == curses.KEY_PPAGE:
                        cy = max(cy - rows, 0)
                        cx = min(cx, len(lines[cy]))
                    elif ch == curses.KEY_RESIZE:
                        ui.scr.clear()
        finally:
            curses.curs_set(0)

    def backspace(self, lines, cy, cx):
        """Delete the character before the cursor, joining lines at column 0.
        Records where the cursor should land after a join in self.join_pos."""
        if cx > 0:
            lines[cy] = lines[cy][:cx - 1] + lines[cy][cx:]
        elif cy > 0:
            self.join_pos = len(lines[cy - 1])
            lines[cy - 1] += lines.pop(cy)


def main(scr):
    Journal(UI(scr)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
