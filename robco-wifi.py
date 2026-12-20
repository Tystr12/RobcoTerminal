#!/usr/bin/env python3
"""ROBCO NETWORK LINK - a Wi-Fi screen built on NetworkManager (nmcli).

Up/Down select a network, Enter connects (asks for the password if needed),
R rescans, W turns the radio on/off, D disconnects, F3/Q exits.
"""
import curses
import shutil
import subprocess
import sys
import time

from robco_ui import UI

BOX_W, BOX_H = 76, 20
ROWS = BOX_H - 9


def split_terse(line):
    """nmcli -t separates fields with ':' and escapes literal ones as '\\:'."""
    out, cur, i = [], "", 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur += line[i + 1]
            i += 2
            continue
        if c == ":":
            out.append(cur)
            cur = ""
        else:
            cur += c
        i += 1
    out.append(cur)
    return out


def nm(*args, timeout=15):
    r = subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def bars(signal):
    n = 0 if signal < 5 else min(4, 1 + signal // 25)
    return "|" * n + "." * (4 - n)


class Wifi:
    def __init__(self, ui):
        self.ui = ui
        self.nets = []
        self.cur = 0
        self.top = 0
        self.radio = True
        self.msg = ""
        self.known = set()
        self.dev = ""
        self.last = 0
        self.refresh()

    def refresh(self):
        self.last = time.time()
        try:
            rc, out = nm("radio", "wifi")
            self.radio = out.strip() == "enabled"
            rc, out = nm("-t", "-f", "DEVICE,TYPE,STATE", "dev")
            for line in out.splitlines():
                f = split_terse(line)
                if len(f) >= 2 and f[1] == "wifi":
                    self.dev = f[0]
                    break
            rc, out = nm("-t", "-f", "NAME", "con", "show")
            self.known = {split_terse(l)[0] for l in out.splitlines()}
            best = {}
            if self.radio:
                rc, out = nm("-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list")
                if rc != 0:
                    self.msg = " " + out.splitlines()[0][:60].upper() + " " if out else " NMCLI ERROR "
                for line in out.splitlines() if rc == 0 else []:
                    f = split_terse(line)
                    if len(f) < 4 or not f[1]:
                        continue
                    sig = int(f[2]) if f[2].isdigit() else 0
                    n = dict(use=f[0] == "*", ssid=f[1], sig=sig, sec=f[3] or "OPEN")
                    old = best.get(f[1])
                    if old is None or n["use"] or (sig > old["sig"] and not old["use"]):
                        best[f[1]] = n
            self.nets = sorted(best.values(), key=lambda n: (not n["use"], -n["sig"]))
            self.cur = min(self.cur, max(0, len(self.nets) - 1))
        except (OSError, subprocess.TimeoutExpired) as e:
            self.nets = []
            self.msg = " NETWORKMANAGER NOT AVAILABLE "

    def draw(self):
        ui = self.ui
        ui.scr.erase()
        pos = ui.center(BOX_H, BOX_W)
        if not pos:
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        ui.put(y0, x0 + 2, " NETWORK LINK ")
        t = ui.clock()
        ui.put(y0, x0 + BOX_W - len(t) - 3, f" {t} ", ui.dim)
        active = next((n["ssid"] for n in self.nets if n["use"]), None)
        ui.put(y0 + 1, x0 + 2, "Adapter . :", ui.dim)
        ui.put(y0 + 1, x0 + 14, (self.dev or "NONE").upper())
        ui.put(y0 + 1, x0 + 30, "Radio . . :", ui.dim)
        ui.put(y0 + 1, x0 + 42, "ON" if self.radio else "OFF")
        ui.put(y0 + 2, x0 + 2, "Linked to :", ui.dim)
        ui.put(y0 + 2, x0 + 14, (active or "NOT CONNECTED")[:50])
        ui.rule(y0 + 3, x0, BOX_W)
        ui.put(y0 + 4, x0 + 2, f"{'':2}{'NETWORK':<32}{'SIGNAL':<10}{'SECURITY':<14}{'SAVED'}", ui.dim)
        ui.rule(y0 + 5, x0, BOX_W)

        if self.cur < self.top:
            self.top = self.cur
        if self.cur >= self.top + ROWS:
            self.top = self.cur - ROWS + 1
        for i in range(ROWS):
            idx = self.top + i
            if idx >= len(self.nets):
                break
            n = self.nets[idx]
            line = (f"{'*' if n['use'] else ' ':2}{n['ssid'][:31]:<32}"
                    f"{bars(n['sig'])} {n['sig']:>3}  {n['sec'][:13]:<14}"
                    f"{'YES' if n['ssid'] in self.known else ''}")
            ui.put(y0 + 6 + i, x0 + 2, line.ljust(BOX_W - 4),
                   ui.rev if idx == self.cur else ui.attr)
        if not self.nets:
            text = "** RADIO IS OFF (PRESS W) **" if not self.radio else "** NO NETWORKS FOUND (PRESS R) **"
            ui.put(y0 + 6, x0 + 4, text, ui.dim)

        ui.rule(y0 + BOX_H - 4, x0, BOX_W)
        ui.put(y0 + BOX_H - 3, x0 + 2, self.msg or f"{len(self.nets)} NETWORK(S) IN RANGE",
               ui.rev if self.msg else ui.dim)
        ui.put(y0 + BOX_H - 2, x0 + 2,
               "Enter=Connect  R=Rescan  W=Radio  D=Disconnect  F3=Exit", ui.dim)
        ui.scr.refresh()

    def banner(self, text):
        ui = self.ui
        H, W = ui.scr.getmaxyx()
        w, h = max(len(text) + 8, 34), 3
        y, x = (H - h) // 2, (W - w) // 2
        for j in range(h):
            ui.put(y + j, x, " " * w)
        ui.box(y, x, h, w)
        ui.put(y + 1, x + 3, text)
        ui.scr.refresh()

    def ask_password(self, ssid):
        ui = self.ui
        buf = ""
        ui.scr.timeout(-1)
        try:
            while True:
                H, W = ui.scr.getmaxyx()
                w, h = 50, 7
                y, x = (H - h) // 2, (W - w) // 2
                for j in range(h):
                    ui.put(y + j, x, " " * w)
                ui.box(y, x, h, w)
                ui.put(y + 1, x + 3, ("PASSWORD FOR " + ssid)[:w - 6])
                ui.put(y + 3, x + 3, ("*" * len(buf) + "_").ljust(w - 6), ui.rev)
                ui.put(y + 5, x + 3, "Enter=Connect   Esc=Cancel", ui.dim)
                ui.scr.refresh()
                ch = ui.getch()
                if ch in (10, 13, curses.KEY_ENTER):
                    return buf
                if ch == 27:
                    return None
                if ch in (curses.KEY_BACKSPACE, 127, 8):
                    buf = buf[:-1]
                elif 32 <= ch < 127 and len(buf) < 63:
                    buf += chr(ch)
        finally:
            ui.scr.timeout(ui.tmo)

    def connect(self, n):
        ssid = n["ssid"]
        if n["use"]:
            self.msg = " ALREADY CONNECTED "
            return
        if ssid in self.known:
            args = ["con", "up", "id", ssid]
        elif n["sec"] == "OPEN":
            args = ["dev", "wifi", "connect", ssid]
        else:
            pw = self.ask_password(ssid)
            if pw is None:
                return
            args = ["dev", "wifi", "connect", ssid, "password", pw]
        self.banner("CONNECTING TO " + ssid[:30] + " ...")
        try:
            rc, out = nm(*args, timeout=45)
        except (OSError, subprocess.TimeoutExpired):
            rc, out = 1, "TIMED OUT"
        if rc == 0:
            self.msg = " LINK ESTABLISHED "
        else:
            line = out.splitlines()[-1] if out else "FAILED"
            self.msg = (" LINK FAILED: " + line[:50] + " ").upper()
        self.refresh()

    def run(self):
        ui = self.ui
        while True:
            if time.time() - self.last > 10:
                self.refresh()
            self.draw()
            ch = ui.getch()
            if ch == -1:
                continue
            self.msg = ""
            n = self.nets[self.cur] if self.nets else None
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch == curses.KEY_DOWN and self.nets:
                self.cur = min(self.cur + 1, len(self.nets) - 1)
            elif ch == curses.KEY_UP:
                self.cur = max(self.cur - 1, 0)
            elif ch in (10, 13, curses.KEY_ENTER) and n:
                self.connect(n)
            elif ch in (ord("r"), ord("R"), curses.KEY_F5):
                self.banner("SCANNING ...")
                try:
                    nm("dev", "wifi", "rescan", timeout=10)
                    time.sleep(2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                self.refresh()
            elif ch in (ord("w"), ord("W")):
                nm("radio", "wifi", "off" if self.radio else "on")
                time.sleep(1)
                self.refresh()
            elif ch in (ord("d"), ord("D")) and self.dev:
                rc, out = nm("dev", "disconnect", self.dev)
                self.msg = " DISCONNECTED " if rc == 0 else " DISCONNECT FAILED "
                self.refresh()
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Wifi(UI(scr)).run()


if __name__ == "__main__":
    if not shutil.which("nmcli"):
        print("nmcli not found. This screen needs NetworkManager (sudo apt install network-manager).")
        input("PRESS ENTER")
        sys.exit(1)
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
