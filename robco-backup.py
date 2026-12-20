#!/usr/bin/env python3
"""ROBCO BACKUP - copy a folder to a drive (or another folder) with rsync and a progress bar.

It never deletes anything unless you switch "Delete extra files" to YES.
Your files end up in  <destination>/ROBCO-BACKUP/<folder name>/
"Dry run first" shows what WOULD be copied before anything is written.
Settings are remembered in ~/.config/robco/backup.json
"""
import curses
import json
import os
import re
import shutil
import subprocess
import threading
import time

from robco_ui import UI

CONF = os.path.expanduser("~/.config/robco/backup.json")
BOX_W, BOX_H = 76, 24
CUSTOM = "CUSTOM FOLDER..."


def load_conf():
    home = os.path.expanduser("~")
    docs = os.path.join(home, "Documents")
    d = {"source": docs if os.path.isdir(docs) else home, "dest": "", "dry": "ON", "delete": "NO"}
    try:
        with open(CONF, encoding="utf-8") as f:
            d.update(json.load(f))
    except (OSError, ValueError):
        pass
    return d


def save_conf(d):
    try:
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        with open(CONF, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except OSError:
        pass


def drives():
    """Mounted removable drives: [(label, mountpoint)]"""
    out = []
    user = os.environ.get("USER", "")
    for base in (f"/media/{user}", f"/run/media/{user}"):
        try:
            for n in sorted(os.listdir(base)):
                p = os.path.join(base, n)
                if os.path.ismount(p):
                    out.append((n, p))
        except OSError:
            pass
    return out


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f}{u}" if u == "B" else f"{n:.1f}{u}"
        n /= 1024


PROG = re.compile(r"^\s*([\d.,]+[KMGT]?)\s+(\d+)%\s+(\S+/s)\s+(\d+:\d+:\d+)")
TO_CHK = re.compile(r"to-chk=(\d+)/(\d+)")


class Run:
    """rsync in the background; a thread reads its output so the screen stays alive."""
    def __init__(self, cmd):
        self.pct = 0
        self.speed = ""
        self.eta = ""
        self.done_bytes = ""
        self.cur = ""
        self.files = (0, 0)
        self.lines = []
        self.rc = None
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        buf = b""
        while True:
            c = self.proc.stdout.read(1)
            if not c:
                break
            if c in (b"\r", b"\n"):
                self.feed(buf.decode("utf-8", "replace"))
                buf = b""
            else:
                buf += c
        if buf:
            self.feed(buf.decode("utf-8", "replace"))
        self.rc = self.proc.wait()

    def feed(self, line):
        if not line.strip():
            return
        m = PROG.match(line)
        if m:
            self.done_bytes, self.pct, self.speed, self.eta = m.group(1), int(m.group(2)), m.group(3), m.group(4)
            t = TO_CHK.search(line)
            if t:
                left, total = int(t.group(1)), int(t.group(2))
                self.files = (total - left, total)
            return
        self.lines.append(line.rstrip())
        del self.lines[:-200]
        if ": " not in line[:40]:      # file names (name1 output); statistics lines have "Label: value"
            self.cur = line.strip()

    def cancel(self):
        try:
            self.proc.terminate()
        except OSError:
            pass


class Backup:
    def __init__(self, ui):
        self.ui = ui
        self.c = load_conf()
        self.cur = 0
        self.msg = ""
        self.result = []          # lines of the last summary

    # ---- fields ----
    def dest_options(self):
        return [p for _, p in drives()]

    def rows(self):
        dopts = self.dest_options()
        dest = self.c["dest"] or ("(none chosen)")
        note = ""
        if self.c["dest"] in dopts:
            note = "  [USB/DRIVE]"
        return [
            ("SOURCE FOLDER", self.c["source"], "Enter=type a path"),
            ("DESTINATION", dest + note, "Space=next drive  Enter=type a path"),
            ("DRY RUN FIRST", self.c["dry"], "Space=toggle  (shows what would be copied)"),
            ("DELETE EXTRA FILES", self.c["delete"], "Space=toggle  (DANGEROUS: removes files not in source)"),
            ("START BACKUP", "", "Enter=go"),
        ]

    def draw(self):
        ui = self.ui
        ui.scr.erase()
        pos = ui.center(BOX_H, BOX_W)
        if not pos:
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        ui.put(y0, x0 + 2, " BACKUP ")
        t = ui.clock()
        ui.put(y0, x0 + BOX_W - len(t) - 3, f" {t} ", ui.dim)
        ui.put(y0 + 1, x0 + 2, "Copy a folder to a drive or another folder (rsync).", ui.dim)
        ui.rule(y0 + 2, x0, BOX_W)
        for i, (name, val, hint) in enumerate(self.rows()):
            y = y0 + 4 + i * 2
            sel = i == self.cur
            ui.put(y, x0 + 3, f"{name:<20}", ui.attr)
            if i == 4:
                ui.put(y, x0 + 3, "[ START BACKUP ]".ljust(24), ui.rev if sel else ui.attr)
            else:
                shown = val if len(val) < 48 else "..." + val[-45:]
                ui.put(y, x0 + 24, f" {shown} ".ljust(BOX_W - 28), ui.rev if sel else ui.attr)
            if sel:
                ui.put(y + 1, x0 + 24, hint[:BOX_W - 28], ui.dim)
        dr = drives()
        ui.put(y0 + 15, x0 + 3, "DRIVES FOUND: " + (", ".join(n for n, _ in dr) if dr else "NONE (PLUG ONE IN, OR USE A FOLDER)"),
               ui.dim)
        for i, l in enumerate(self.result[-4:]):
            ui.put(y0 + 17 + i, x0 + 3, l[:BOX_W - 6], ui.attr)
        ui.rule(y0 + BOX_H - 4, x0, BOX_W)
        ui.put(y0 + BOX_H - 3, x0 + 2, self.msg or " ", ui.rev if self.msg else ui.dim)
        ui.put(y0 + BOX_H - 2, x0 + 2, "Up/Down=Select Space=Change Enter=Edit/Go F3=Exit", ui.dim)
        ui.scr.refresh()

    # ---- checks ----
    def problem(self):
        src = os.path.realpath(os.path.expanduser(self.c["source"]))
        dst = self.c["dest"]
        if not shutil.which("rsync"):
            return "NEED: sudo apt install rsync"
        if not os.path.isdir(src):
            return "SOURCE FOLDER DOES NOT EXIST"
        if not dst:
            return "CHOOSE A DESTINATION FIRST"
        dst = os.path.realpath(os.path.expanduser(dst))
        if not os.path.isdir(dst):
            return "DESTINATION FOLDER DOES NOT EXIST"
        if not os.access(dst, os.W_OK):
            return "CANNOT WRITE TO THE DESTINATION"
        if dst == src or dst.startswith(src + os.sep) or src.startswith(dst + os.sep):
            return "SOURCE AND DESTINATION OVERLAP"
        return ""

    def target(self):
        src = os.path.realpath(os.path.expanduser(self.c["source"]))
        dst = os.path.realpath(os.path.expanduser(self.c["dest"]))
        return src, os.path.join(dst, "ROBCO-BACKUP", os.path.basename(src.rstrip("/")) or "root")

    def cmd(self, dry):
        src, out = self.target()
        c = ["rsync", "-a", "--human-readable", "--no-inc-recursive", "--stats",
             "--info=name1,progress2"]
        if dry:
            c.append("--dry-run")
        if self.c["delete"] == "YES":
            c.append("--delete")
        return c + [src + "/", out + "/"]

    # ---- running ----
    def run_rsync(self, dry):
        ui = self.ui
        src, out = self.target()
        if not dry:
            try:
                os.makedirs(out, exist_ok=True)
            except OSError as e:
                self.msg = f" CANNOT CREATE FOLDER: {e.strerror} ".upper()
                return None
        r = Run(self.cmd(dry))
        ui.scr.timeout(100)
        started = time.time()
        try:
            while r.rc is None:
                H, W = ui.scr.getmaxyx()
                ui.scr.erase()
                pos = ui.center(14, BOX_W)
                if pos:
                    y0, x0 = pos
                    ui.box(y0, x0, 14, BOX_W)
                    ui.put(y0, x0 + 2, " DRY RUN - NOTHING IS WRITTEN " if dry else " COPYING ")
                    ui.put(y0 + 2, x0 + 3, "FROM  " + src[-62:], ui.dim)
                    ui.put(y0 + 3, x0 + 3, "TO    " + out[-62:], ui.dim)
                    ui.bar(y0 + 5, x0 + 3, 50, r.pct / 100.0, label=True)
                    done = f"{r.files[0]} / {r.files[1]} FILES" if r.files[1] else "COUNTING FILES..."
                    ui.put(y0 + 7, x0 + 3, f"{done}    {r.done_bytes}    {r.speed}    ETA {r.eta}".strip()[:BOX_W - 6])
                    ui.put(y0 + 9, x0 + 3, ("NOW  " + r.cur)[:BOX_W - 6], ui.dim)
                    ui.put(y0 + 11, x0 + 3, f"ELAPSED {int(time.time() - started)}S    ESC = CANCEL", ui.dim)
                ui.scr.refresh()
                ch = ui.getch()
                if ch == 27 and ui.confirm("CANCEL THE BACKUP?"):
                    r.cancel()
                    time.sleep(0.3)
                    return "CANCELLED"
        finally:
            ui.scr.timeout(ui.tmo)
        time.sleep(0.2)
        return r

    def summary(self, r, dry):
        keep = {"Number of files:", "Number of regular files transferred:", "Total file size:",
                "Total transferred file size:"}
        out = []
        for l in r.lines:
            k = l.split(":")[0] + ":"
            if k in keep:
                out.append(l.strip())
        if r.rc not in (0, None):
            out = [f"RSYNC STOPPED WITH CODE {r.rc}"] + [l.strip() for l in r.lines[-3:]]
        return out

    def go(self):
        p = self.problem()
        if p:
            self.msg = " " + p + " "
            return
        if self.c["delete"] == "YES" and not self.ui.confirm("DELETE EXTRA FILES AT THE DESTINATION?"):
            return
        if self.c["dry"] == "ON":
            r = self.run_rsync(True)
            if r == "CANCELLED" or r is None:
                self.msg = " CANCELLED "
                return
            self.result = ["DRY RUN RESULT:"] + self.summary(r, True)
            if r.rc != 0:
                self.msg = " DRY RUN FAILED "
                return
            self.draw()
            if not self.ui.confirm("COPY FOR REAL NOW?"):
                self.msg = " NOTHING WAS WRITTEN "
                return
        r = self.run_rsync(False)
        if r == "CANCELLED" or r is None:
            self.msg = " CANCELLED - A PARTIAL COPY MAY BE AT THE DESTINATION "
            return
        self.result = ["BACKUP RESULT:"] + self.summary(r, False)
        self.msg = " BACKUP FINISHED " if r.rc == 0 else " BACKUP FAILED (SEE ABOVE) "
        self.c["last"] = time.strftime("%Y-%m-%d %H:%M")
        save_conf(self.c)

    # ---- keys ----
    def run(self):
        ui = self.ui
        while True:
            self.draw()
            ch = ui.getch()
            if ch == -1:
                continue
            self.msg = ""
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                save_conf(self.c)
                return
            elif ch == curses.KEY_DOWN:
                self.cur = (self.cur + 1) % 5
            elif ch == curses.KEY_UP:
                self.cur = (self.cur - 1) % 5
            elif ch in (ord(" "), 10, 13, curses.KEY_ENTER):
                if self.cur == 0 and ch != ord(" "):
                    t = ui.prompt("SOURCE FOLDER (FULL PATH):", self.c["source"], 300)
                    if t:
                        self.c["source"] = os.path.expanduser(t.strip())
                elif self.cur == 1:
                    dopts = self.dest_options()
                    if ch == ord(" ") and dopts:
                        i = dopts.index(self.c["dest"]) if self.c["dest"] in dopts else -1
                        self.c["dest"] = dopts[(i + 1) % len(dopts)]
                    else:
                        t = ui.prompt("DESTINATION FOLDER (FULL PATH):", self.c["dest"], 300)
                        if t is not None:
                            self.c["dest"] = os.path.expanduser(t.strip())
                elif self.cur == 2:
                    self.c["dry"] = "OFF" if self.c["dry"] == "ON" else "ON"
                elif self.cur == 3:
                    self.c["delete"] = "NO" if self.c["delete"] == "YES" else "YES"
                elif self.cur == 4 and ch != ord(" "):
                    self.go()
                save_conf(self.c)
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Backup(UI(scr)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
