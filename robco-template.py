#!/usr/bin/env python3
"""YOUR FIRST SCREEN - a tiny, heavily commented starting point.

Run it on its own to try it:      python3 robco-template.py
Make it yours: copy this file to robco-mything.py and change things. Ideas:
  - change the title and the texts
  - add a second toggle (copy the "sound" lines)
  - draw something new in draw()
To get it into the main menu (robco-main.py):
  1. add a line to OPTIONS:  ("T", "My thing", "What it does", script("robco-mything.py")),
  2. add "robco-mything.py" to FILES= in install-robco-screens.sh
  3. run  bash install-robco-screens.sh
"""
import curses

from robco_ui import UI   # robco_ui.py has the shared drawing helpers and colours


class MyScreen:
    def __init__(self, ui):
        self.ui = ui          # ui.scr is the curses screen; ui.put / ui.box draw on it
        self.counter = 0      # something to change with the arrow keys
        self.flag = False     # something to toggle with Space (your own "toggle")

    def draw(self):
        ui = self.ui
        ui.scr.erase()                              # 1. wipe the screen
        pos = ui.center(12, 50)                     # 2. find the top-left corner that centres a 50x12 box
        if not pos:                                 #    (None means the terminal is too small)
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, 12, 50)                      # 3. draw a border
        ui.put(y0, x0 + 2, " MY FIRST SCREEN ")     # 4. put text at (row, column)
        ui.put(y0 + 3, x0 + 4, f"Counter:  {self.counter}")
        ui.bar(y0 + 4, x0 + 4, 30, self.counter / 20)   # a [####....] bar, 0.0 - 1.0
        marker = "ON " if self.flag else "OFF"
        # ui.rev is the highlighted style (black text on a green bar)
        ui.put(y0 + 6, x0 + 4, f" Toggle:  {marker} ", ui.rev if self.flag else ui.attr)
        ui.put(y0 + 9, x0 + 4, "Up/Down=Counter  Space=Toggle  F3=Exit", ui.dim)
        ui.scr.refresh()                            # 5. show it

    def run(self):
        while True:
            self.draw()
            key = self.ui.getch()                   # waits for a key (and clicks, if sound is on)
            if key in (curses.KEY_F3, ord("q"), 27):    # F3, q or Esc leave the screen
                return
            elif key == curses.KEY_UP:
                self.counter = min(20, self.counter + 1)
            elif key == curses.KEY_DOWN:
                self.counter = max(0, self.counter - 1)
            elif key == ord(" "):
                self.flag = not self.flag


def main(scr):
    MyScreen(UI(scr)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)   # sets up the terminal for curses and always puts it back
    except KeyboardInterrupt:
        pass
