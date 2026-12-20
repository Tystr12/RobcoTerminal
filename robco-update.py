#!/usr/bin/env python3
"""ROBCO SYSTEM UPDATES - see what apt can upgrade, refresh the lists, install updates.

R  refresh the package lists (asks for your password once, like sudo does)
U  install all available updates (normal upgrade; it never removes packages)
F3 or Q exits.  While apt is running the screen cannot be interrupted on purpose:
stopping apt half way through can leave packages broken.
"""
import curses
import os
import signal
import subprocess
import threading
import time

from robco_ui import UI

BOX_W, BOX_H = 76, 24
ROWS = BOX_H - 11
LISTS_STAMP = ("/var/lib/apt/periodic/update-success-stamp", "/var/cache/apt/pkgcache.bin")


def upgradable():
    """[(name, new_version, old_version)] from apt (no root needed)."""
    env = dict(os.environ, LC_ALL="C")
    try:
        out = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True,
                             env=env, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    res = []
    for line in out.splitlines():
        if "/" not in line or "[upgradable from:" not in line:
            continue
        name = line.split("/")[0]
        parts = line.split()
        new = parts[1] if len(parts) > 1 else "?"
        old = line.split("upgradable from:")[1].strip(" ]")
        res.append((name, new, old))
    return sorted(res)


def lists_age():
    for p in LISTS_STAMP:
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(p)))
        except OSError:
            continue
    return "UNKNOWN"


def battery_warning():
    """'' or text if the laptop is running low on battery."""
    try:
        for d in os.listdir("/sys/class/power_supply"):
            if d.startswith("BAT"):
                base = "/sys/class/power_supply/" + d
                st = open(base + "/status").read().strip()
                cap = int(open(base + "/capacity").read().strip())
                if st == "Discharging" and cap < 30:
                    return f"BATTERY IS AT {cap}% AND NOT CHARGING. PLUG IN POWER FIRST."
    except (OSError, ValueError):
        pass
    return ""


class Job:
    """An apt command running in the background, reading apt's own progress messages."""
    def __init__(self, args):
        self.dl = 0.0
        self.pm = 0.0
        self.now = ""
        self.log = []
        self.rc = None
        cmd = ["sudo", "-n", "env", "DEBIAN_FRONTEND=noninteractive", "LC_ALL=C", "apt-get", "-y",
               "-o", "Dpkg::Options::=--force-confold", "-o", "APT::Status-Fd=1",
               "-o", "Dpkg::Progress-Fancy=0"] + args
        # own process group: Ctrl+C on the console must not reach apt
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, errors="replace", preexec_fn=os.setpgrp)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.proc.stdout:
            line = line.rstrip("\n")
            try:
                if line.startswith("dlstatus:"):
                    _, _, pct, text = line.split(":", 3)
                    self.dl = float(pct)
                    self.now = text
                    continue
                if line.startswith("pmstatus:"):
                    _, pkg, pct, text = line.split(":", 3)
                    self.pm = float(pct)
                    self.now = text
                    continue
            except ValueError:
                pass
            if line.strip():
                self.log.append(line)
                del self.log[:-100]
        self.rc = self.proc.wait()


class Updates:
    def __init__(self, ui):
        self.ui = ui
        self.pk = None
        self.cur = 0
        self.top = 0
        self.msg = ""
        self.refresh_list()

    def refresh_list(self):
        self.ui.put(0, 0, " READING PACKAGE LIST... ", self.ui.rev)
        self.ui.scr.refresh()
        self.pk = upgradable()
        self.cur = min(self.cur, max(0, len(self.pk or []) - 1))

    def draw(self):
        ui = self.ui
        ui.scr.erase()
        pos = ui.center(BOX_H, BOX_W)
        if not pos:
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        ui.put(y0, x0 + 2, " SYSTEM UPDATES ")
        t = ui.clock()
        ui.put(y0, x0 + BOX_W - len(t) - 3, f" {t} ", ui.dim)
        n = len(self.pk) if self.pk is not None else 0
        head = "APT NOT AVAILABLE" if self.pk is None else (
            "SYSTEM IS UP TO DATE" if n == 0 else f"{n} UPDATE(S) AVAILABLE")
        ui.put(y0 + 1, x0 + 2, head, ui.attr | curses.A_BOLD)
        ui.put(y0 + 2, x0 + 2, "LISTS LAST REFRESHED: " + lists_age()
               + ("     ** REBOOT REQUIRED **" if os.path.exists("/var/run/reboot-required") else ""), ui.dim)
        ui.rule(y0 + 3, x0, BOX_W)
        ui.put(y0 + 4, x0 + 2, f"{'PACKAGE':<32}{'NEW VERSION':<20}{'INSTALLED':<18}", ui.dim)
        ui.rule(y0 + 5, x0, BOX_W)
        if self.cur < self.top:
            self.top = self.cur
        if self.cur >= self.top + ROWS:
            self.top = self.cur - ROWS + 1
        for i in range(ROWS):
            idx = self.top + i
            if not self.pk or idx >= len(self.pk):
                break
            name, new, old = self.pk[idx]
            line = f"{name[:30]:<32}{new[:18]:<20}{old[:18]:<18}"
            ui.put(y0 + 6 + i, x0 + 2, line.ljust(BOX_W - 4), ui.rev if idx == self.cur else ui.attr)
        ui.rule(y0 + BOX_H - 4, x0, BOX_W)
        ui.put(y0 + BOX_H - 3, x0 + 2, (self.msg or " ")[:BOX_W - 4], ui.rev if self.msg else ui.dim)
        ui.put(y0 + BOX_H - 2, x0 + 2, "R=Refresh lists  U=Install updates  Up/Down=Scroll  F3=Exit", ui.dim)
        ui.scr.refresh()

    # ---- sudo ----
    def sudo_ok(self):
        if subprocess.call(["sudo", "-n", "true"], stderr=subprocess.DEVNULL) == 0:
            return True
        ui = self.ui
        curses.def_prog_mode()
        curses.endwin()
        subprocess.call(["clear"])
        print("ROBCO SYSTEM UPDATES\n\nINSTALLING NEEDS ADMINISTRATOR RIGHTS.\nENTER YOUR PASSWORD:\n")
        old = signal.signal(signal.SIGINT, lambda *a: None)
        try:
            rc = subprocess.call(["sudo", "-v"])
        finally:
            signal.signal(signal.SIGINT, old)
            curses.reset_prog_mode()
            ui.scr.keypad(True)
            curses.flushinp()
            ui.scr.clear()
            ui.apply_colors()
        return rc == 0

    # ---- running apt ----
    def run_job(self, title, args):
        ui = self.ui
        job = Job(args)
        ui.scr.timeout(100)
        old = signal.signal(signal.SIGINT, lambda *a: None)
        note = ""
        try:
            while job.rc is None:
                ui.scr.erase()
                pos = ui.center(BOX_H - 4, BOX_W)
                if pos:
                    y0, x0 = pos
                    ui.box(y0, x0, BOX_H - 4, BOX_W)
                    ui.put(y0, x0 + 2, f" {title} ")
                    ui.put(y0 + 2, x0 + 3, "DOWNLOAD", ui.dim)
                    ui.bar(y0 + 2, x0 + 14, 40, job.dl / 100.0, label=True)
                    ui.put(y0 + 4, x0 + 3, "INSTALL ", ui.dim)
                    ui.bar(y0 + 4, x0 + 14, 40, job.pm / 100.0, label=True)
                    ui.put(y0 + 6, x0 + 3, ("NOW  " + job.now)[:BOX_W - 6])
                    for i, l in enumerate(job.log[-7:]):
                        ui.put(y0 + 8 + i, x0 + 3, l[:BOX_W - 6], ui.dim)
                    ui.put(y0 + BOX_H - 6, x0 + 3, note or "PLEASE WAIT. DO NOT POWER OFF OR UNPLUG.",
                           ui.rev if note else ui.dim)
                ui.scr.refresh()
                ch = ui.getch()
                if ch == 27:
                    note = " CANNOT STOP APT SAFELY - PLEASE WAIT "
        finally:
            signal.signal(signal.SIGINT, old)
            ui.scr.timeout(ui.tmo)
        time.sleep(0.2)
        return job

    def refresh(self):
        if not self.sudo_ok():
            self.msg = " NO ADMIN RIGHTS (WRONG PASSWORD OR NOT IN THE SUDO GROUP) "
            return
        job = self.run_job("REFRESHING PACKAGE LISTS", ["update"])
        self.refresh_list()
        if job.rc == 0:
            self.msg = f" LISTS REFRESHED: {len(self.pk or [])} UPDATE(S) AVAILABLE "
        else:
            self.msg = " REFRESH FAILED: " + (job.log[-1] if job.log else f"CODE {job.rc}")

    def install(self):
        if not self.pk:
            self.msg = " NOTHING TO INSTALL (PRESS R TO REFRESH THE LISTS FIRST) "
            return
        w = battery_warning()
        if w and not self.ui.confirm(w[:60] + " CONTINUE?"):
            return
        if not self.ui.confirm(f"INSTALL {len(self.pk)} UPDATE(S) NOW?"):
            return
        if not self.sudo_ok():
            self.msg = " NO ADMIN RIGHTS (WRONG PASSWORD OR NOT IN THE SUDO GROUP) "
            return
        job = self.run_job("INSTALLING UPDATES", ["upgrade"])
        self.refresh_list()
        if job.rc == 0:
            left = len(self.pk or [])
            self.msg = " UPDATES INSTALLED" + (f" ({left} HELD BACK)" if left else "") + (
                " - REBOOT REQUIRED " if os.path.exists("/var/run/reboot-required") else " ")
        else:
            self.msg = " INSTALL FAILED: " + (job.log[-1][:50] if job.log else f"CODE {job.rc}")

    def run(self):
        ui = self.ui
        while True:
            self.draw()
            ch = ui.getch()
            if ch == -1:
                continue
            self.msg = ""
            n = len(self.pk or [])
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch == curses.KEY_DOWN:
                self.cur = min(self.cur + 1, max(0, n - 1))
            elif ch == curses.KEY_UP:
                self.cur = max(self.cur - 1, 0)
            elif ch == curses.KEY_NPAGE:
                self.cur = min(self.cur + ROWS, max(0, n - 1))
            elif ch == curses.KEY_PPAGE:
                self.cur = max(self.cur - ROWS, 0)
            elif ch in (ord("r"), ord("R")):
                self.refresh()
            elif ch in (ord("u"), ord("U")):
                self.install()
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Updates(UI(scr)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
