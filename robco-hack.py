#!/usr/bin/env python3
"""ROBCO TERMINAL HACK - find the password. Likeness = letters in the right place."""
import curses
import os
import random

from robco_ui import UI

WORDS = ("STORAGE MACHINE PROCESS NETWORK PROGRAM SERVICE MONITOR CONSOLE PASSKEY "
         "COMMAND READING WARNING HACKING BUFFERS SESSION SIGNALS VOLTAGE LOADING "
         "CURRENT BATTERY CONTROL DISPLAY PACKETS KERNELS").split()
WORDS = [w for w in WORDS if len(w) == 7]
JUNK = "!@#$%^&*()_+-={}[]|;:'\",.<>/?\\~`"
ROWS, WIDTH, WLEN = 16, 12, 7
COLLEN = ROWS * WIDTH
GRID_Y = 7


class Game:
    def __init__(self, ui):
        self.ui = ui
        self.new()

    def new(self):
        words = random.sample(WORDS, 12)
        self.answer = random.choice(words)
        self.cols, self.spans = [], []
        for c in range(2):
            ws = words[c * 6:(c + 1) * 6]
            text = [random.choice(JUNK) for _ in range(COLLEN)]
            spans, pos = [], 0
            for k, w in enumerate(ws):
                rem = 6 - k
                max_start = COLLEN - (rem * WLEN + (rem - 1))
                lo = pos + (1 if k else 0)
                start = random.randint(lo, max(lo, min(max_start, lo + 45)))
                text[start:start + WLEN] = list(w)
                spans.append([start, start + WLEN, w])
                pos = start + WLEN
            self.cols.append(text)
            self.spans.append(spans)
        self.attempts = 4
        self.log = []
        self.cc = self.cr = self.cx = 0
        self.state = "play"

    def span_at(self, c, idx):
        for sp in self.spans[c]:
            if sp[0] <= idx < sp[1]:
                return sp
        return None

    def move(self, dr, dx):
        if dx:
            self.cx += dx
            if self.cx < 0:
                if self.cc == 1:
                    self.cc, self.cx = 0, WIDTH - 1
                else:
                    self.cx = 0
            elif self.cx >= WIDTH:
                if self.cc == 0:
                    self.cc, self.cx = 1, 0
                else:
                    self.cx = WIDTH - 1
        if dr:
            self.cr = max(0, min(ROWS - 1, self.cr + dr))

    def select(self):
        sp = self.span_at(self.cc, self.cr * WIDTH + self.cx)
        if not sp:
            return
        word = sp[2]
        self.log.append(">" + word)
        if word == self.answer:
            self.log += [">Exact match!", ">Please wait", ">while system is", ">being accessed."]
            self.state = "won"
            return
        like = sum(a == b for a, b in zip(word, self.answer))
        self.log += [">Entry denied", f">Likeness={like}"]
        self.attempts -= 1
        # used words turn into dots and can't be picked again
        self.cols[self.cc][sp[0]:sp[1]] = ["."] * WLEN
        self.spans[self.cc].remove(sp)
        if self.attempts <= 0:
            self.log += [">Lockout in", ">progress."]
            self.state = "lost"

    def draw(self):
        ui = self.ui
        ui.scr.erase()
        H, W = ui.scr.getmaxyx()
        need_h, need_w = GRID_Y + ROWS + 3, 70
        if H < need_h or W < need_w:
            ui.put(0, 0, "TERMINAL TOO SMALL (NEED %dx%d)" % (need_w, need_h))
            ui.scr.refresh()
            return
        x0 = (W - need_w) // 2 + 1
        y0 = max(0, (H - need_h) // 2)
        ui.put(y0, x0, "ROBCO INDUSTRIES (TM) TERMLINK PROTOCOL")
        ui.put(y0 + 1, x0, "ENTER PASSWORD NOW")
        left = self.attempts
        ui.put(y0 + 3, x0, f"{left} ATTEMPT(S) LEFT: " + " ".join("#" * left))

        hl = None
        sp = self.span_at(self.cc, self.cr * WIDTH + self.cx)
        if sp:
            hl = (self.cc, sp[0], sp[1])
        else:
            i = self.cr * WIDTH + self.cx
            hl = (self.cc, i, i + 1)
        hovered = ""
        for c in range(2):
            cx0 = x0 + c * 22
            for r in range(ROWS):
                y = y0 + GRID_Y - 1 + r
                addr = 0xF4A0 + (c * ROWS + r) * WIDTH
                ui.put(y, cx0, f"0x{addr:04X}", ui.dim)
                for x in range(WIDTH):
                    idx = r * WIDTH + x
                    on = hl[0] == c and hl[1] <= idx < hl[2]
                    ui.put(y, cx0 + 7 + x, self.cols[c][idx], ui.rev if on else ui.attr)
            if hl[0] == c:
                hovered = "".join(self.cols[c][hl[1]:hl[2]])

        lx = x0 + 46
        shown = self.log[-(ROWS - 2):]
        for i, line in enumerate(shown):
            ui.put(y0 + GRID_Y - 1 + (ROWS - 2 - len(shown)) + i, lx, line)
        ui.put(y0 + GRID_Y - 1 + ROWS - 1, lx, ">" + hovered)

        foot = "Arrows:Move  Enter:Select  F3:Exit"
        ui.put(y0 + need_h - 1, x0, foot, ui.dim)
        if self.state != "play":
            msg = (" ACCESS GRANTED " if self.state == "won"
                   else " TERMINAL LOCKED - CONTACT ADMINISTRATOR ")
            ui.put(y0 + 5, x0, msg, ui.rev)
            ui.put(y0 + need_h - 1, x0, "R:Play again   Any other key:Exit".ljust(40), ui.dim)
        ui.scr.refresh()

    def run(self):
        ui = self.ui
        ui.scr.timeout(-1)
        while True:
            self.draw()
            ch = ui.getch()
            if self.state != "play":
                if ch in (ord("r"), ord("R")):
                    self.new()
                    continue
                return
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch == curses.KEY_UP:
                self.move(-1, 0)
            elif ch == curses.KEY_DOWN:
                self.move(1, 0)
            elif ch == curses.KEY_LEFT:
                self.move(0, -1)
            elif ch == curses.KEY_RIGHT:
                self.move(0, 1)
            elif ch in (10, 13, curses.KEY_ENTER, ord(" ")):
                self.select()
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Game(UI(scr)).run()


if __name__ == "__main__":
    seed = os.environ.get("ROBCO_SEED")
    if seed:
        random.seed(int(seed))
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
