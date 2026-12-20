#!/usr/bin/env python3
"""ROBCO SYSTEM MONITOR - live CPU / memory / disk and a process table."""
import curses
import glob
import os
import shutil
import signal
import subprocess
import time

from robco_ui import UI, read

BOX_W, BOX_H = 76, 22
PROC_ROWS = 8


def read_cpu():
    parts = read("/proc/stat").splitlines()[0].split()[1:]
    vals = [int(v) for v in parts]
    return vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals)


def meminfo():
    v = {}
    for line in read("/proc/meminfo").splitlines():
        p = line.split()
        if len(p) >= 2 and p[1].isdigit():
            v[p[0].rstrip(":")] = int(p[1])
    return v


def battery():
    for p in glob.glob("/sys/class/power_supply/BAT*"):
        cap = read(p + "/capacity")
        if cap:
            return f"{cap}% {read(p + '/status')[:4].upper()}"
    return "N/A"


def temperature():
    best = None
    for p in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        t = read(p)
        if t.lstrip("-").isdigit():
            c = int(t) / 1000
            best = c if best is None else max(best, c)
    return f"{best:.0f}C" if best is not None else "N/A"


def uptime():
    try:
        secs = int(float(read("/proc/uptime").split()[0]))
    except (IndexError, ValueError):
        return "?"
    d, r = divmod(secs, 86400)
    h, r = divmod(r, 3600)
    return (f"{d}D " if d else "") + f"{h}H{r // 60:02d}M"


def processes(sort):
    try:
        out = subprocess.run(
            ["ps", "-eo", "pid,user:12,pcpu,pmem,comm", "--no-headers", f"--sort=-{sort}"],
            capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        p = line.split(None, 4)
        if len(p) == 5 and p[0].isdigit():
            rows.append((int(p[0]), p[1], p[2], p[3], p[4]))
    return rows


class Monitor:
    def __init__(self, ui):
        self.ui = ui
        self.sort = "pcpu"
        self.sel = None
        self.prev = read_cpu()
        self.cpu = 0.0
        self.msg = ""

    def sample_cpu(self):
        idle, total = read_cpu()
        di, dt = idle - self.prev[0], total - self.prev[1]
        self.prev = (idle, total)
        if dt > 0:
            self.cpu = 100.0 * (1 - di / dt)

    def draw(self, procs):
        ui = self.ui
        ui.scr.erase()
        pos = ui.center(BOX_H + 2, BOX_W)
        if not pos:
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        title = "S Y S T E M   M O N I T O R"
        ui.put(y0 + 1, x0 + (BOX_W - len(title)) // 2, title)
        ui.put(y0 + 1, x0 + 3, "ROBCO TERMLINK", ui.dim)
        ui.put(y0 + 1, x0 + BOX_W - 3 - len(ui.clock()), ui.clock(), ui.dim)

        mem = meminfo()
        mt = mem.get("MemTotal", 1)
        mu = mt - mem.get("MemAvailable", 0)
        st = mem.get("SwapTotal", 0)
        su = st - mem.get("SwapFree", 0)
        du = shutil.disk_usage("/")
        bx = x0 + 14
        rows = [
            ("CPU", self.cpu / 100, f"{self.cpu:5.1f} %"),
            ("MEMORY", mu / mt, f"{mu // 1024} / {mt // 1024} MB"),
            ("SWAP", (su / st) if st else 0, f"{su // 1024} / {st // 1024} MB"),
            ("DISK /", du.used / du.total, f"{du.used // 2**30} / {du.total // 2**30} GB"),
        ]
        for i, (lab, frac, txt) in enumerate(rows):
            y = y0 + 3 + i
            ui.put(y, x0 + 4, lab)
            ui.bar(y, bx, 34, frac)
            ui.put(y, bx + 37, txt, ui.dim)

        la = os.getloadavg()
        info = f"LOAD {la[0]:.2f}   TEMP {temperature()}   BATT {battery()}   UP {uptime()}"
        ui.put(y0 + 8, x0 + 4, info, ui.dim)
        ui.rule(y0 + 9, x0, BOX_W)

        ui.put(y0 + 10, x0 + 4, f"{'PID':>7}  {'USER':<12} {'%CPU':>5} {'%MEM':>5}  COMMAND",
               ui.attr | curses.A_UNDERLINE)
        shown = procs[:PROC_ROWS]
        pids = [p[0] for p in shown]
        if self.sel not in pids and shown:
            self.sel = pids[0]
        for i, (pid, user, cpu, mm, comm) in enumerate(shown):
            line = f"{pid:>7}  {user:<12} {cpu:>5} {mm:>5}  {comm}"
            ui.put(y0 + 11 + i, x0 + 4, line.ljust(BOX_W - 8)[: BOX_W - 8],
                   ui.rev if pid == self.sel else ui.attr)
        if self.msg:
            ui.put(y0 + BOX_H - 2, x0 + 4, self.msg[: BOX_W - 8], ui.dim)
        foot = ("Up/Down:Select  F5:Sort(%s)  F9:Terminate  F3:Exit"
                % ("CPU" if self.sort == "pcpu" else "MEM"))
        ui.put(y0 + BOX_H + 1, x0 + (BOX_W - len(foot)) // 2, foot, ui.dim)
        ui.scr.refresh()
        return shown

    def run(self):
        ui = self.ui
        time.sleep(0.2)
        while True:
            self.sample_cpu()
            procs = processes(self.sort)
            shown = self.draw(procs) or []
            ch = ui.getch()
            if ch == -1:
                continue
            self.msg = ""
            pids = [p[0] for p in shown]
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            if ch == curses.KEY_DOWN and pids:
                i = pids.index(self.sel) if self.sel in pids else -1
                self.sel = pids[(i + 1) % len(pids)]
            elif ch == curses.KEY_UP and pids:
                i = pids.index(self.sel) if self.sel in pids else 0
                self.sel = pids[(i - 1) % len(pids)]
            elif ch == curses.KEY_F5:
                self.sort = "pmem" if self.sort == "pcpu" else "pcpu"
            elif ch == curses.KEY_F9 and self.sel in pids:
                name = next(p[4] for p in shown if p[0] == self.sel)
                if ui.confirm(f"TERMINATE {self.sel} ({name[:16]})?"):
                    try:
                        os.kill(self.sel, signal.SIGTERM)
                        self.msg = f"SIGNAL SENT TO {self.sel}"
                    except PermissionError:
                        self.msg = "PERMISSION DENIED (NOT YOUR PROCESS)"
                    except ProcessLookupError:
                        self.msg = "PROCESS ALREADY GONE"
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Monitor(UI(scr)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
