#!/usr/bin/env python3
"""ROBCO SECURITY LOGS - the machine's own system log (journalctl), in tabs.

Left/Right (or Tab) switch tabs, Up/Down/PgUp/PgDn scroll, / sets a text filter,
R reloads, F3 or Q exits.

  ALL      latest log lines
  WARN     warnings and worse (this boot)
  ERRORS   errors and worse (this boot)
  AUTH     sudo, logins, ssh, su, polkit - who did what with privileges
  KERNEL   hardware and driver messages
  FAILED   services that failed to start
"""
import curses
import re
import subprocess

from robco_ui import UI

JC = ["journalctl", "--no-pager", "-o", "short-iso", "-n", "800"]
TABS = [
    ("ALL", JC),
    ("WARN", JC + ["-b", "-p", "warning"]),
    ("ERRORS", JC + ["-b", "-p", "err"]),
    ("AUTH", JC + sum((["-t", t] for t in
                       ("sudo", "su", "sshd", "login", "lightdm", "systemd-logind",
                        "pkexec", "polkitd", "unix_chkpwd", "gdm-password")), [])),
    ("KERNEL", JC + ["-k", "-b"]),
    ("FAILED", ["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"]),
]
SEVERE = re.compile(r"fail|error|denied|invalid|incorrect|refused|panic|segfault|"
                    r"authentication|not allowed|unauthori|critical", re.I)


def tidy(line):
    """'2026-12-18T01:12:44+0100 host prog[12]: msg' -> '12-18 01:12:44 prog[12]: msg'."""
    m = re.match(r"(\d{4})-(\d\d-\d\d)T(\d\d:\d\d:\d\d)\S*\s+\S+\s+(.*)", line)
    return f"{m.group(2)} {m.group(3)} {m.group(4)}" if m else line


def fetch(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except FileNotFoundError:
        return ["** " + cmd[0] + " NOT FOUND **"]
    except subprocess.TimeoutExpired:
        return ["** TIMED OUT READING THE LOG **"]
    text = (r.stdout or "") + ("" if r.stdout else r.stderr)
    lines = [tidy(l) for l in text.splitlines() if l.strip()]
    return lines or ["** NOTHING TO SHOW **"]


class Logs:
    def __init__(self, ui):
        self.ui = ui
        self.tab = 0
        self.filter = ""
        self.raw = {}
        self.pos = 10 ** 9  # start at the newest lines

    def lines(self):
        if self.tab not in self.raw:
            self.ui.put(0, 0, "READING LOG ...", self.ui.rev)
            self.ui.scr.refresh()
            self.raw[self.tab] = fetch(TABS[self.tab][1])
        rows = self.raw[self.tab]
        if self.filter:
            f = self.filter.lower()
            rows = [l for l in rows if f in l.lower()] or ["** NO LINES MATCH THE FILTER **"]
        return rows

    def draw(self):
        ui = self.ui
        scr = ui.scr
        scr.erase()
        H, W = scr.getmaxyx()
        if H < 10 or W < 50:
            ui.put(0, 0, "TERMINAL TOO SMALL")
            scr.refresh()
            return 0
        rows = self.lines()
        body = H - 5
        self.pos = max(0, min(self.pos, max(0, len(rows) - body)))
        ui.put(0, 0, (" ROBCO SECURITY LOGS").ljust(W - 1), ui.rev)
        x = 1
        for i, (name, _) in enumerate(TABS):
            label = f" {name} "
            ui.put(1, x, label, ui.rev if i == self.tab else ui.attr)
            x += len(label) + 1
        ui.rule(2, 0, W - 1, tees=False)
        for i, line in enumerate(rows[self.pos:self.pos + body]):
            ui.put(3 + i, 1, line[:W - 3], ui.attr if SEVERE.search(line) else ui.dim)
        ui.rule(H - 2, 0, W - 1, tees=False)
        shown = f"{self.pos + 1}-{min(len(rows), self.pos + body)} OF {len(rows)}"
        flt = f"   FILTER: {self.filter}" if self.filter else ""
        ui.put(H - 2, 2, f" {shown}{flt} ", ui.dim)
        ui.put(H - 1, 1, "Left/Right=Tab  Up/Down=Scroll  /=Filter  R=Reload  F3=Exit", ui.dim)
        scr.refresh()
        return body

    def ask_filter(self):
        ui = self.ui
        buf = self.filter
        H, W = ui.scr.getmaxyx()
        ui.scr.timeout(-1)
        try:
            while True:
                ui.put(H - 1, 0, " " * (W - 1))
                ui.put(H - 1, 1, "FILTER ===> " + buf + "_", ui.rev)
                ui.scr.refresh()
                ch = ui.getch()
                if ch in (10, 13, curses.KEY_ENTER):
                    return buf
                if ch == 27:
                    return self.filter
                if ch in (curses.KEY_BACKSPACE, 127, 8):
                    buf = buf[:-1]
                elif 32 <= ch < 127 and len(buf) < 40:
                    buf += chr(ch)
        finally:
            ui.scr.timeout(ui.tmo)

    def run(self):
        ui = self.ui
        while True:
            body = self.draw()
            ch = ui.getch()
            if ch == -1:
                continue
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch in (curses.KEY_RIGHT, 9):
                self.tab = (self.tab + 1) % len(TABS)
                self.pos = 10 ** 9
            elif ch in (curses.KEY_LEFT, curses.KEY_BTAB):
                self.tab = (self.tab - 1) % len(TABS)
                self.pos = 10 ** 9
            elif ch == curses.KEY_UP:
                self.pos -= 1
            elif ch == curses.KEY_DOWN:
                self.pos += 1
            elif ch == curses.KEY_PPAGE:
                self.pos -= body
            elif ch == curses.KEY_NPAGE:
                self.pos += body
            elif ch == curses.KEY_HOME:
                self.pos = 0
            elif ch == curses.KEY_END:
                self.pos = 10 ** 9
            elif ch == ord("/"):
                self.filter = self.ask_filter()
                self.pos = 10 ** 9
            elif ch in (ord("r"), ord("R"), curses.KEY_F5):
                self.raw.pop(self.tab, None)
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Logs(UI(scr)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
