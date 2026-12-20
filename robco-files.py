#!/usr/bin/env python3
"""ROBCO DATASET LIST - a file browser in the style of an ISPF dataset list.

Up/Down select, Enter opens a folder or views a file, Backspace/Left goes up.
Space marks items (A marks all). C copy, X cut, P paste, M new folder, N new file,
R rename, D or F8 trash (marked items, else the highlighted one).
E or F4 edits, H/F5 shows hidden files, S/F6 changes sort, F3/Q exits.
Nothing here deletes for good: trash goes to the desktop trash.
Pass a folder as the first argument to start there.
"""
import curses
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

from robco_ui import UI, idle_touch

BOX_W, BOX_H = 76, 23
ROWS = BOX_H - 10
SORTS = ["NAME", "SIZE", "DATE"]
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
PDF_EXT = {".pdf"}
LIMITS = {"2M": 2, "10M": 10, "50M": 50, "100M": 100}   # MB, Settings > FILES > Text Viewer Limit



class Cancelled(Exception):
    pass


BIG_BYTES = 32 * 1024 * 1024      # copies bigger than this (or with many files) show a progress bar
BIG_FILES = 300


def scan(path, cap=20000):
    """(files, bytes) under path. Stops counting after `cap` files (then the result is a minimum)."""
    files = size = 0
    try:
        st = os.lstat(path)
    except OSError:
        return 0, 0
    if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):
        return 1, st.st_size
    for root, dirs, names in os.walk(path):
        for n in names:
            files += 1
            try:
                size += os.lstat(os.path.join(root, n)).st_size
            except OSError:
                pass
            if files >= cap:
                return files, size
    return files, size


def human(n):
    for unit in ("B", "K", "M", "G", "T"):
        if n < 1024 or unit == "T":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024


class Files:
    def __init__(self, ui, start):
        self.ui = ui
        self.path = start
        self.hidden = False
        self.sort = 0
        self.entries = []
        self.cur = 0
        self.top = 0
        self.msg = ""
        self.history = {}
        self.marks = set()
        self.clip = []        # full paths
        self.clip_cut = False
        self.load()

    def load(self):
        out = []
        try:
            names = os.listdir(self.path)
        except OSError as e:
            self.msg = f"CANNOT READ FOLDER: {e.strerror}".upper()
            names = []
        for n in names:
            if n.startswith(".") and not self.hidden:
                continue
            full = os.path.join(self.path, n)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            isdir = os.path.isdir(full)
            out.append(dict(name=n, full=full, dir=isdir, size=st.st_size,
                            mtime=st.st_mtime, mode=st.st_mode,
                            link=stat.S_ISLNK(st.st_mode)))
        key = [lambda e: e["name"].lower(), lambda e: -e["size"], lambda e: -e["mtime"]][self.sort]
        out.sort(key=key)
        out.sort(key=lambda e: not e["dir"])  # folders first, stable
        self.entries = out
        self.cur = min(self.cur, max(0, len(out) - 1))
        self.top = 0

    def draw(self):
        ui = self.ui
        ui.scr.erase()
        pos = ui.center(BOX_H, BOX_W)
        if not pos:
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        ui.put(y0, x0 + 2, " DATASET LIST ")
        t = ui.clock()
        ui.put(y0, x0 + BOX_W - len(t) - 3, f" {t} ", ui.dim)
        shown = self.path if len(self.path) < BOX_W - 14 else "..." + self.path[-(BOX_W - 17):]
        ui.put(y0 + 1, x0 + 2, "Path ===> ", ui.dim)
        ui.put(y0 + 1, x0 + 12, shown)
        ui.rule(y0 + 2, x0, BOX_W)
        hdr = f"{'':2}{'NAME':<32}{'SIZE':>8}  {'MODIFIED':<16}  {'PERMS':<10}"
        ui.put(y0 + 3, x0 + 2, hdr, ui.dim)
        ui.rule(y0 + 4, x0, BOX_W)

        if self.cur < self.top:
            self.top = self.cur
        if self.cur >= self.top + ROWS:
            self.top = self.cur - ROWS + 1
        for i in range(ROWS):
            idx = self.top + i
            if idx >= len(self.entries):
                break
            e = self.entries[idx]
            name = e["name"] + ("/" if e["dir"] else "") + ("@" if e["link"] else "")
            if len(name) > 31:
                name = name[:30] + "~"
            size = "<DIR>" if e["dir"] else human(e["size"])
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e["mtime"]))
            mark = "*" if e["full"] in self.marks else " "
            line = f"{mark} {name:<32}{size:>8}  {when:<16}  {stat.filemode(e['mode']):<10}"
            ui.put(y0 + 5 + i, x0 + 2, line.ljust(BOX_W - 4),
                   ui.rev if idx == self.cur else (ui.attr if e["dir"] else ui.dim))
        if not self.entries:
            ui.put(y0 + 5, x0 + 4, "** EMPTY **", ui.dim)

        ui.rule(y0 + BOX_H - 5, x0, BOX_W)
        n = len(self.entries)
        status = f"{n} ITEM(S)  SORT:{SORTS[self.sort]}  HIDDEN:{'SHOWN' if self.hidden else 'OFF'}"
        if self.marks:
            status += f"  MARKED:{len(self.marks)}"
        if self.clip:
            status += f"  CLIPBOARD:{len(self.clip)} ({'CUT' if self.clip_cut else 'COPY'})"
        ui.put(y0 + BOX_H - 4, x0 + 2, (self.msg or status)[:BOX_W - 4],
               ui.rev if self.msg else ui.dim)
        ui.put(y0 + BOX_H - 3, x0 + 2,
               "Enter=Open Bksp=Up Spc=Mark A=All C=Copy X=Cut P=Paste", ui.dim)
        ui.put(y0 + BOX_H - 2, x0 + 2,
               "M=MkDir N=NewFile R=Rename E=Edit D=Trash V=View H=Hidden S=Sort Q=Exit", ui.dim)
        ui.scr.refresh()

    ERROR_WORDS = ("NO ", "NEED", "COULD NOT", "CANNOT", "DENIED", "FAILED", "INVALID", "EXISTS",
                   "EMPTY", "TOO LONG", "ONLY WORKS", "ADD YOURSELF", "BROKEN", "BINARY", "TRY V")

    def is_error(self, msg):
        m = msg.upper() + " "
        return any(w in m for w in self.ERROR_WORDS)

    def suspend(self, cmd):
        curses.def_prog_mode()
        curses.endwin()
        subprocess.call(["clear"])
        old = signal.signal(signal.SIGINT, lambda *a: None)  # see robco-main.launch
        try:
            subprocess.call(cmd)
        except OSError as e:
            input(f"COULD NOT START: {e}  (PRESS ENTER)")
        finally:
            signal.signal(signal.SIGINT, old)
            subprocess.call(["stty", "sane"], stderr=subprocess.DEVNULL)
            curses.reset_prog_mode()
            self.ui.scr.keypad(True)
            curses.flushinp()
            self.ui.scr.clear()
            self.ui.apply_colors()      # the child's exit reset the console palette
            idle_touch()  # time spent in the viewer/editor is not idle time

    def go(self, path):
        self.history[self.path] = (self.cur, self.top)
        self.marks.clear()
        self.path = path
        self.cur = 0
        self.load()
        if path in self.history:
            self.cur = min(self.history[path][0], max(0, len(self.entries) - 1))

    def up(self):
        parent = os.path.dirname(self.path.rstrip("/")) or "/"
        if parent == self.path:
            return
        child = os.path.basename(self.path.rstrip("/"))
        self.go(parent)
        for i, e in enumerate(self.entries):
            if e["name"] == child:
                self.cur = i
                break

    # ---- media viewers (images and PDFs) ----
    def kind(self, e):
        ext = os.path.splitext(e["name"])[1].lower()
        return "image" if ext in IMAGE_EXT else "pdf" if ext in PDF_EXT else None

    def fb_ok(self):
        """fbi draws on the text console's framebuffer: needs a real console + access."""
        return bool(shutil.which("fbi")) and os.environ.get("TERM") == "linux" \
            and os.access("/dev/fb0", os.W_OK)

    def fb_hint(self):
        if not shutil.which("fbi"):
            return "sudo apt install fbi"
        if os.environ.get("TERM") != "linux":
            return "fbi only works on the text console (not in the desktop)"
        return "add yourself to the video group: sudo usermod -aG video $USER, then log in again"

    def choose(self, title, options):
        """Tiny pick-one box. Returns the chosen option or None."""
        ui = self.ui
        H, W = ui.scr.getmaxyx()
        w = max(len(title), *(len(o) + 6 for o in options)) + 6
        h = len(options) + 5
        y, x = (H - h) // 2, (W - w) // 2
        for j in range(h):
            ui.put(y + j, x, " " * w)
        ui.box(y, x, h, w)
        ui.put(y + 1, x + 2, title)
        for i, o in enumerate(options):
            ui.put(y + 3 + i, x + 3, f"{i + 1}) {o}")
        ui.put(y + h - 1, x + 2, " Esc=Cancel ", ui.dim)
        ui.scr.refresh()
        ui.scr.timeout(-1)
        ch = ui.getch()
        ui.scr.timeout(ui.tmo)
        if ord("1") <= ch < ord("1") + len(options):
            return options[ch - ord("1")]
        return None

    def pager(self, title, lines):
        """Scrolling text viewer inside the app. Q / Esc / F3 goes back."""
        ui = self.ui
        top = 0
        while True:
            H, W = ui.scr.getmaxyx()
            body = H - 2
            ui.scr.erase()
            ui.put(0, 0, (" " + title)[:W - 1].ljust(W - 1), ui.rev)
            for i in range(body):
                if top + i < len(lines):
                    ui.put(1 + i, 0, lines[top + i].expandtabs(8)[:W - 1])
            pct = 100 if len(lines) <= body else min(100, (top + body) * 100 // len(lines))
            foot = f" Up/Down PgUp/PgDn Home/End scroll   Q=Back   {pct}% "
            ui.put(H - 1, 0, foot[:W - 1].ljust(W - 1), ui.rev)
            ui.scr.refresh()
            ch = ui.getch()
            mx = max(0, len(lines) - body)
            if ch in (ord("q"), ord("Q"), 27, curses.KEY_F3):
                return
            elif ch in (curses.KEY_DOWN, ord("j")):
                top = min(top + 1, mx)
            elif ch in (curses.KEY_UP, ord("k")):
                top = max(top - 1, 0)
            elif ch in (curses.KEY_NPAGE, ord(" ")):
                top = min(top + body - 1, mx)
            elif ch == curses.KEY_PPAGE:
                top = max(top - body + 1, 0)
            elif ch == curses.KEY_HOME:
                top = 0
            elif ch == curses.KEY_END:
                top = mx

    # ---- real desktop apps (same app a double-click in Thunar would use) ----
    def desktop_cmd(self, path):
        """The command the desktop would run for this file, or None."""
        try:
            mime = subprocess.run(["xdg-mime", "query", "filetype", path], capture_output=True,
                                  text=True, timeout=10).stdout.strip()
            desk = subprocess.run(["xdg-mime", "query", "default", mime], capture_output=True,
                                  text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            mime = desk = ""
        if desk:
            for d in (os.path.expanduser("~/.local/share/applications"),
                      "/usr/local/share/applications", "/usr/share/applications"):
                f = os.path.join(d, desk)
                if os.path.exists(f):
                    try:
                        for line in open(f, encoding="utf-8", errors="replace"):
                            if line.startswith("Exec="):
                                import shlex
                                parts = shlex.split(line[5:].strip())
                                has = any(p in ("%f", "%F", "%u", "%U") for p in parts)
                                parts = [path if p in ("%f", "%F", "%u", "%U") else p for p in parts]
                                parts = [p for p in parts if p == path or
                                         not (p.startswith("%") and len(p) == 2)]
                                return parts if has else parts + [path]
                    except (OSError, ValueError):
                        pass
        for app in ("ristretto", "eog", "loupe", "gpicview", "atril", "evince", "xreader", "okular"):
            if shutil.which(app):
                return [app, path]
        return None

    def view_desktop(self, path):
        cmd = self.desktop_cmd(path)
        if not cmd:
            self.msg = " NO DESKTOP VIEWER FOUND "
            return
        if os.environ.get("DISPLAY"):          # already inside a desktop: just run it
            self.suspend(cmd)
            return
        if not shutil.which("xinit"):
            self.msg = " NEED: sudo apt install xinit "
            return
        n = next(i for i in range(1, 20) if not os.path.exists(f"/tmp/.X11-unix/X{i}"))
        vt = os.environ.get("XDG_VTNR")
        # Helper script run as the only X client. When it ends, X ends. It starts a window
        # manager with NO minimize button and Alt+Tab able to bring back minimized windows,
        # so there is no way to lose the window in a session that has no taskbar.
        helper = r'''#!/bin/sh
# keyboard layout like the console's (e.g. Norwegian) + Ctrl+Alt+Backspace kills X
if command -v setxkbmap >/dev/null 2>&1; then
  [ -r /etc/default/keyboard ] && . /etc/default/keyboard
  setxkbmap ${XKBLAYOUT:+-layout "$XKBLAYOUT"} ${XKBVARIANT:+-variant "$XKBVARIANT"} -option terminate:ctrl_alt_bksp >/dev/null 2>&1
fi
# xfwm4 settings must NOT touch the real desktop's config: give this mini session its own
# config folder (everything else is linked from the real one, so the viewer keeps its settings)
REAL="${XDG_CONFIG_HOME:-$HOME/.config}"
TMPCFG="$(mktemp -d /tmp/robco-cfg-XXXXXX)"
if [ -d "$REAL" ]; then
  for e in "$REAL"/* "$REAL"/.[!.]*; do
    [ -e "$e" ] || continue
    [ "$(basename "$e")" = "xfce4" ] && continue
    ln -s "$e" "$TMPCFG/" 2>/dev/null
  done
fi
mkdir -p "$TMPCFG/xfce4"
export XDG_CONFIG_HOME="$TMPCFG"
dbus-run-session -- sh -c '
if command -v xfwm4 >/dev/null 2>&1; then
  xfwm4 --compositor=off >/dev/null 2>&1 &
  sleep 1
  if command -v xfconf-query >/dev/null 2>&1; then
    xfconf-query -c xfwm4 -n -p /general/button_layout -t string -s "O|MC" >/dev/null 2>&1
    xfconf-query -c xfwm4 -n -p /general/cycle_minimized -t bool -s true >/dev/null 2>&1
  fi
fi
"$@"
' sh "$@"
rc=$?
rm -rf "$TMPCFG"
exit $rc
'''
        fd, hp = tempfile.mkstemp(prefix="robco-gui-", suffix=".sh")
        with os.fdopen(fd, "w") as f:
            f.write(helper)
        os.chmod(hp, 0o700)
        try:
            self.msg = " BACK FROM VIEWER. STUCK? Ctrl+Alt+Backspace ENDS IT "
            self.suspend(["xinit", hp] + cmd + ["--", f":{n}"] + ([f"vt{vt}"] if vt else []))
        finally:
            try:
                os.unlink(hp)
            except OSError:
                pass

    def view_image(self, path, how=None):
        if how is None:
            pref = self.ui.s.get("img_viewer", "DESKTOP")
            how = {"FBI": "fbi", "DESKTOP": "desktop"}.get(pref, "chafa")
        if how == "desktop":
            self.view_desktop(path)
            return
        if how == "chafa" and not shutil.which("chafa") and self.fb_ok():
            how = "fbi"
        if how == "fbi":
            if not self.fb_ok():
                self.msg = " " + self.fb_hint()[:70].upper() + " "
                return
            self.suspend(["fbi", "-a", "-1", "-noverbose", path])
        else:
            if not shutil.which("chafa"):
                self.msg = " NEED: sudo apt install chafa " if not self.fb_ok() else " NEED chafa "
                return
            # The text console only has the CP437 block glyphs (half blocks, 16 fg / 8 bg colours),
            # so ask chafa for exactly that: 2 pixels per character cell instead of '#' noise.
            self.suspend(["sh", "-c",
                          'chafa -f symbols -c 16/8 --symbols vhalf+space --dither diffusion "$1"; '
                          'printf "\\n-- PRESS ENTER --"; read x', "sh", path])

    def view_pdf(self, path, how=None):
        how = how or self.ui.s.get("pdf_viewer", "TEXT")
        if how == "DESKTOP":
            self.view_desktop(path)
            return
        if how == "TEXT":
            if not shutil.which("pdftotext"):
                self.msg = " NEED: sudo apt install poppler-utils "
                return
            try:
                r = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True,
                                   text=True, errors="replace", timeout=60)
            except subprocess.TimeoutExpired:
                self.msg = " PDF TOOK TOO LONG "
                return
            if r.returncode != 0:
                self.msg = " COULD NOT READ THIS PDF (EMPTY OR CORRUPT?) "
                return
            if not r.stdout.replace("\f", "").strip():
                self.msg = " NO TEXT IN THIS PDF (SCANNED?) - TRY V, THEN 1 FOR THE REAL VIEWER "
                return
            lines = r.stdout.replace("\f", "\n" + "-" * 20 + " NEW PAGE " + "-" * 20 + "\n").splitlines()
            self.pager(os.path.basename(path), lines)
            return
        # PAGES: render to pictures, show with fbi
        if not shutil.which("pdftoppm"):
            self.msg = " NEED: sudo apt install poppler-utils "
            return
        if not self.fb_ok():
            self.msg = " " + self.fb_hint()[:70].upper() + " "
            return
        with tempfile.TemporaryDirectory(prefix="robco-pdf-") as tmp:
            self.ui.put(0, 0, " RENDERING PAGES... ", self.ui.rev)
            self.ui.scr.refresh()
            r = subprocess.run(["pdftoppm", "-r", "90", "-l", "30", "-png", path,
                                os.path.join(tmp, "p")], capture_output=True)
            pages = sorted(os.path.join(tmp, f) for f in os.listdir(tmp))
            if r.returncode != 0 or not pages:
                self.msg = " COULD NOT RENDER PDF "
                return
            self.suspend(["fbi", "-a", "-noverbose"] + pages)

    def view_as(self, e):
        """V key: pick a viewer by hand."""
        k = self.kind(e)
        if k == "image":
            c = self.choose("VIEW IMAGE AS", ["DESKTOP APP (real picture)", "FRAMEBUFFER (fbi)", "TEXT ART (chafa)"])
            if c:
                self.view_image(e["full"], "desktop" if c.startswith("DESK") else
                                "fbi" if c.startswith("FRAME") else "chafa")
        elif k == "pdf":
            c = self.choose("VIEW PDF AS", ["DESKTOP APP (real PDF)", "TEXT", "PAGES (fbi)"])
            if c:
                self.view_pdf(e["full"], "DESKTOP" if c.startswith("DESK") else
                              "TEXT" if c == "TEXT" else "PAGES")
        else:
            self.msg = " NO SPECIAL VIEWER FOR THIS TYPE "

    def open(self, e):
        if e["dir"]:
            if os.access(e["full"], os.R_OK | os.X_OK):
                self.go(os.path.realpath(e["full"]))
            else:
                self.msg = " ACCESS DENIED "
        elif self.kind(e) and self.ui.s.get("media_viewer", "ON") == "ON":
            if self.kind(e) == "image":
                self.view_image(e["full"])
            else:
                self.view_pdf(e["full"])
        else:
            if not os.path.exists(e["full"]):
                self.msg = " BROKEN LINK: THE TARGET DOES NOT EXIST "
                return
            if not os.access(e["full"], os.R_OK):
                self.msg = " ACCESS DENIED "
                return
            self.view_text(e)

    def view_text(self, e):
        """Read-only viewer inside the app (no way to change the file by accident)."""
        mb = LIMITS.get(self.ui.s.get("view_limit", "10M"), 10)
        limit = mb * 1024 * 1024
        try:
            size = os.path.getsize(e["full"])
            if size > 5 * 1024 * 1024:
                self.ui.put(0, 0, " LOADING... ", self.ui.rev)
                self.ui.scr.refresh()
            with open(e["full"], "rb") as f:
                data = f.read(limit + 1)
        except OSError as ex:
            self.msg = f" CANNOT OPEN: {ex.strerror} ".upper()
            return
        if b"\0" in data[:8192]:
            self.msg = " BINARY FILE - NOT SHOWN (USE V FOR PICTURES/PDF) "
            return
        cut = len(data) > limit
        text = data[:limit].decode("utf-8", errors="replace").replace("\r\n", "\n")
        W = self.ui.scr.getmaxyx()[1] - 2
        lines = []
        for raw in text.split("\n"):
            raw = raw.expandtabs(8)
            while len(raw) > W:
                lines.append(raw[:W])
                raw = raw[W:]
            lines.append(raw)
        if cut:
            lines += ["", f"-- FILE IS BIGGER THAN {mb} MB: ONLY THE FIRST {mb} MB IS SHOWN --",
                      "-- (RAISE THE LIMIT IN SETTINGS > FILES > TEXT VIEWER LIMIT) --"]
        self.pager(e["name"], lines)

    def edit(self, e):
        if e["dir"]:
            return
        mine = os.path.join(os.path.dirname(os.path.abspath(__file__)), "robco-edit.py")
        if os.path.exists(mine):
            self.suspend([sys.executable, mine, e["full"]])
            self.load()
            return
        ed = os.environ.get("EDITOR") or shutil.which("nano") or shutil.which("vi")
        if ed:
            self.suspend([ed, e["full"]])
            self.load()
        else:
            self.msg = " NO EDITOR INSTALLED "

    # ---- file operations ----
    def targets(self):
        """Marked items in this folder, else the highlighted one."""
        if self.marks:
            return [e for e in self.entries if e["full"] in self.marks]
        return [self.entries[self.cur]] if self.entries else []

    def prompt(self, title, initial=""):
        """Small text box. Returns the text, or None if cancelled with Esc."""
        ui = self.ui
        text = initial
        w = 50
        H, W = ui.scr.getmaxyx()
        y, x = (H - 6) // 2, (W - w) // 2
        ui.scr.timeout(-1)
        try:
            while True:
                for j in range(6):
                    ui.put(y + j, x, " " * w)
                ui.box(y, x, 6, w)
                ui.put(y + 1, x + 2, title[:w - 4])
                shown = text[-(w - 7):]
                ui.put(y + 3, x + 2, ("> " + shown + "_").ljust(w - 4), ui.rev)
                ui.put(y + 4, x + 2, "Enter=OK  Esc=Cancel", ui.dim)
                ui.scr.refresh()
                ch = ui.getwch()
                if ch in ("\n", "\r", curses.KEY_ENTER):
                    return text
                if ch in ("\x1b",):
                    return None
                if ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
                    text = text[:-1]
                elif isinstance(ch, str) and ch.isprintable():
                    text += ch
        finally:
            ui.scr.timeout(ui.tmo)

    @staticmethod
    def valid_name(n):
        return bool(n) and n not in (".", "..") and "/" not in n and "\0" not in n and len(n) <= 255

    @staticmethod
    def unique(folder, name):
        """name, or name_copy / name_copy2 ... (before the extension) if taken."""
        if not os.path.lexists(os.path.join(folder, name)):
            return name
        stem, ext = os.path.splitext(name)
        if not stem:
            stem, ext = name, ""
        i = 1
        while True:
            cand = f"{stem}_copy{'' if i == 1 else i}{ext}"
            if not os.path.lexists(os.path.join(folder, cand)):
                return cand
            i += 1

    def select(self, name):
        for i, e in enumerate(self.entries):
            if e["name"] == name:
                self.cur = i
                break

    def mark(self):
        if self.entries:
            f = self.entries[self.cur]["full"]
            self.marks.symmetric_difference_update({f})
            self.cur = min(self.cur + 1, len(self.entries) - 1)

    def mark_all(self):
        allp = {e["full"] for e in self.entries}
        self.marks = set() if allp and allp <= self.marks else allp

    def copy(self, cut):
        t = self.targets()
        if not t:
            return
        self.clip = [e["full"] for e in t]
        self.clip_cut = cut
        self.marks.clear()
        self.msg = f" {len(t)} ITEM(S) {'CUT' if cut else 'COPIED'} - GO TO A FOLDER AND PRESS P "

    # ---- copy with a progress bar ----
    def progress_draw(self, st, force=False):
        now = time.time()
        if not force and now - st["last"] < 0.1:
            return
        st["last"] = now
        ui = self.ui
        H, W = ui.scr.getmaxyx()
        w, h = 66, 9
        y, x = (H - h) // 2, (W - w) // 2
        for j in range(h):
            ui.put(y + j, x, " " * w)
        ui.box(y, x, h, w)
        ui.put(y, x + 2, " MOVING " if st["cut"] else " COPYING ")
        ui.put(y + 2, x + 3, st["name"][-(w - 8):], ui.dim)
        frac = st["done"] / st["total"] if st["total"] else 0
        ui.bar(y + 4, x + 3, 44, frac, label=True)
        el = max(now - st["t0"], 0.001)
        ui.put(y + 6, x + 3, f"{human(st['done'])} / {human(st['total'])}    {human(st['done'] / el)}/s"
               f"    {st['files']} FILES", ui.dim)
        ui.put(y + 7, x + 3, "ESC = CANCEL", ui.dim)
        ui.scr.refresh()

    def progress_tick(self, st, name=None):
        if name:
            st["name"] = name
        self.progress_draw(st)
        ui = self.ui
        ui.scr.timeout(0)
        try:
            ch = ui.scr.getch()
        finally:
            ui.scr.timeout(ui.tmo)
        if ch == 27:
            raise Cancelled()

    def copy_file(self, src, dst, st):
        self.progress_tick(st, os.path.basename(src))
        try:
            with open(src, "rb") as a, open(dst, "wb") as b:
                while True:
                    chunk = a.read(1024 * 1024)
                    if not chunk:
                        break
                    b.write(chunk)
                    st["done"] += len(chunk)
                    self.progress_tick(st)
            shutil.copystat(src, dst, follow_symlinks=False)
        except BaseException:
            try:
                os.remove(dst)
            except OSError:
                pass
            raise
        st["files"] += 1

    def copy_tree(self, src, dst, st):
        if os.path.islink(src):
            os.symlink(os.readlink(src), dst)
            st["files"] += 1
        elif os.path.isdir(src):
            os.mkdir(dst)
            for n in sorted(os.listdir(src)):
                self.copy_tree(os.path.join(src, n), os.path.join(dst, n), st)
            try:
                shutil.copystat(src, dst)
            except OSError:
                pass
        else:
            self.copy_file(src, dst, st)

    def paste(self):
        if not self.clip:
            self.msg = " CLIPBOARD EMPTY (C=COPY OR X=CUT FIRST) "
            return
        dest_real = os.path.realpath(self.path)
        done = skipped = renamed = 0
        fails = []   # (name, reason)
        cancelled = False
        # big jobs get a progress bar (a quick same-disk move never needs one)
        files = size = 0
        for src in self.clip:
            if os.path.lexists(src):
                f, b = scan(src)
                files += f
                size += b
        st = None
        if size >= BIG_BYTES or files >= BIG_FILES:
            st = dict(done=0, total=size, files=0, name="", last=0.0, t0=time.time(), cut=self.clip_cut)
        for src in self.clip:
            name = os.path.basename(src)
            if not os.path.lexists(src):
                fails.append((name, "NO LONGER EXISTS"))
                continue
            src_real = os.path.realpath(src)
            if os.path.isdir(src) and not os.path.islink(src) and \
                    (dest_real == src_real or dest_real.startswith(src_real + os.sep)):
                fails.append((name, "CANNOT PUT A FOLDER INSIDE ITSELF"))
                continue
            same = os.path.realpath(os.path.dirname(src)) == dest_real
            if self.clip_cut and same:
                skipped += 1
                continue
            new = self.unique(self.path, name)
            renamed += new != name
            dst = os.path.join(self.path, new)
            try:
                if st and (not self.clip_cut or os.stat(os.path.dirname(src)).st_dev
                           != os.stat(self.path).st_dev):
                    self.copy_tree(src, dst, st)
                    if self.clip_cut:      # different disk: copied OK, now remove the original
                        if os.path.isdir(src) and not os.path.islink(src):
                            shutil.rmtree(src)
                        else:
                            os.remove(src)
                elif self.clip_cut:
                    shutil.move(src, dst)
                elif os.path.isdir(src) and not os.path.islink(src):
                    shutil.copytree(src, dst, symlinks=True)
                else:
                    shutil.copy2(src, dst, follow_symlinks=False)
                done += 1
            except Cancelled:
                cancelled = True
                try:           # the half-copied item is ours (a fresh name), so clean it up
                    if os.path.isdir(dst) and not os.path.islink(dst):
                        shutil.rmtree(dst)
                    elif os.path.lexists(dst):
                        os.remove(dst)
                except OSError:
                    pass
                break
            except shutil.Error:
                fails.append((name, "SOME FILES INSIDE COULD NOT BE COPIED"))
            except OSError as ex:
                fails.append((name, (ex.strerror or "COPY FAILED").upper()))
        if self.clip_cut and not fails and not cancelled:
            self.clip = []
        self.load()
        parts = [f"{done} DONE"]
        if renamed:
            parts.append(f"{renamed} RENAMED (NAME TAKEN)")
        if skipped:
            parts.append(f"{skipped} ALREADY HERE")
        if cancelled:
            parts.append("CANCELLED (HALF-COPIED ITEM REMOVED)")
        if fails:
            n, why = fails[0]
            more = f" +{len(fails) - 1} MORE" if len(fails) > 1 else ""
            parts.append(f"{len(fails)} FAILED: {n[:22]} ({why}){more}")
        self.msg = " " + ", ".join(parts) + " "

    def make(self, folder):
        name = self.prompt("NEW FOLDER NAME:" if folder else "NEW FILE NAME:")
        if name is None:
            return
        name = name.strip()
        if not self.valid_name(name):
            self.msg = " INVALID NAME "
            return
        full = os.path.join(self.path, name)
        try:
            if folder:
                os.mkdir(full)
            else:
                open(full, "x").close()
        except FileExistsError:
            self.msg = " ALREADY EXISTS "
            return
        except OSError as ex:
            self.msg = f" FAILED: {ex.strerror} ".upper()
            return
        self.load()
        self.select(name)
        self.msg = " CREATED "

    def rename(self, e):
        name = self.prompt(f"RENAME {e['name'][:30]} TO:", e["name"])
        if name is None or name == e["name"]:
            return
        name = name.strip()
        if not self.valid_name(name):
            self.msg = " INVALID NAME "
            return
        new = os.path.join(self.path, name)
        if os.path.lexists(new):
            self.msg = " NAME ALREADY EXISTS "
            return
        try:
            os.rename(e["full"], new)
        except OSError as ex:
            self.msg = f" FAILED: {ex.strerror} ".upper()
            return
        self.clip = [new if p == e["full"] else p for p in self.clip]
        self.load()
        self.select(name)
        self.msg = " RENAMED "

    def trash(self):
        t = self.targets()
        if not t:
            return
        gio = shutil.which("gio") or shutil.which("trash-put")
        if not gio:
            self.msg = " NO TRASH TOOL (sudo apt install trash-cli) "
            return
        what = t[0]["name"][:24] if len(t) == 1 else f"{len(t)} ITEMS"
        if not self.ui.confirm(f"MOVE {what} TO TRASH?"):
            return
        ok = 0
        for e in t:
            cmd = [gio, "trash", e["full"]] if gio.endswith("gio") else [gio, e["full"]]
            r = subprocess.run(cmd, capture_output=True, text=True)
            ok += r.returncode == 0
            self.clip = [p for p in self.clip if p != e["full"]]
        self.marks.clear()
        self.load()
        self.msg = " MOVED TO TRASH " if ok == len(t) else f" TRASHED {ok} OF {len(t)} "

    def run(self):
        ui = self.ui
        while True:
            if self.msg and ui.s.get("popups", "ON") == "ON" and self.is_error(self.msg):
                self.draw()
                ui.notice(self.msg.strip()[:min(76, ui.scr.getmaxyx()[1] - 12)])
                self.msg = ""
            self.draw()
            ch = ui.getch()
            if ch == -1:
                continue
            self.msg = ""
            e = self.entries[self.cur] if self.entries else None
            if ch in (curses.KEY_F3, ord("q"), ord("Q"), 27):
                return
            elif ch == curses.KEY_DOWN and self.entries:
                self.cur = min(self.cur + 1, len(self.entries) - 1)
            elif ch == curses.KEY_UP:
                self.cur = max(self.cur - 1, 0)
            elif ch == curses.KEY_NPAGE:
                self.cur = min(self.cur + ROWS, max(0, len(self.entries) - 1))
            elif ch == curses.KEY_PPAGE:
                self.cur = max(self.cur - ROWS, 0)
            elif ch == curses.KEY_HOME:
                self.cur = 0
            elif ch == curses.KEY_END:
                self.cur = max(0, len(self.entries) - 1)
            elif ch in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT) and e:
                self.open(e)
            elif ch in (curses.KEY_BACKSPACE, 127, 8, curses.KEY_LEFT):
                self.up()
            elif ch in (ord("~"),):
                self.go(os.path.expanduser("~"))
            elif ch in (ord("e"), ord("E"), curses.KEY_F4) and e:
                self.edit(e)
            elif ch in (curses.KEY_F5, ord("h"), ord("H")):
                self.hidden = not self.hidden
                self.load()
            elif ch in (curses.KEY_F6, ord("s"), ord("S")):
                self.sort = (self.sort + 1) % len(SORTS)
                self.load()
            elif ch in (curses.KEY_F8, curses.KEY_DC, ord("d"), ord("D")) and e:
                self.trash()
            elif ch == ord(" "):
                self.mark()
            elif ch in (ord("a"), ord("A")):
                self.mark_all()
            elif ch in (ord("c"), ord("C")):
                self.copy(False)
            elif ch in (ord("x"), ord("X")):
                self.copy(True)
            elif ch in (ord("p"), ord("P")):
                self.paste()
            elif ch in (ord("m"), ord("M")):
                self.make(True)
            elif ch in (ord("n"), ord("N")):
                self.make(False)
            elif ch in (ord("v"), ord("V")) and e:
                self.view_as(e)
            elif ch in (ord("r"), ord("R")) and e:
                self.rename(e)
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    start = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) \
        else os.path.expanduser("~")
    Files(UI(scr), start).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
