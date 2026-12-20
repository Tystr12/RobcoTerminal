#!/usr/bin/env python3
"""ROBCO CODE - editor on top, a real terminal underneath.

    python3 robco-code.py [file]

  Ctrl+B       cheat sheets: C, C++, bash, python (Tab = next)
  F11 / F12    jump to the next / previous error from the last run
  F10          switch between the EDITOR and the TERMINAL
  Ctrl+O       full screen: show only the pane you are in (again = back to the split)
               F10 then flips between a full screen editor and a full screen terminal
  F9           save the file and RUN it in the terminal (.c .cpp .sh .py)
               when the run ends you go back to the editor (Settings > CODE > After Run)
  F3 / Ctrl+Q  quit (from the editor; asks about unsaved changes)

In the editor all the usual ROBCO EDIT keys work (F1 shows them).
In the terminal every key goes to your shell, including Ctrl+C. Programs that wait for
input (read, scanf, input()) work, and so do vim, less, top and man.

Needs the pyte package:  sudo apt install python3-pyte
"""
import copy
import curses
import fcntl
import importlib.util
import inspect
import os
import pty
import re
import select
import shlex
import signal
import struct
import sys
import termios
import time

from robco_ui import UI

try:
    import pyte
except ImportError:
    pyte = None

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("robco_edit", os.path.join(HERE, "robco-edit.py"))
edit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(edit)

BUILD_DIR = os.path.expanduser("~/.cache/robco/build")


LOG = os.path.join(BUILD_DIR, "last.log")
RC_FILE = os.path.join(BUILD_DIR, "last.rc")     # run.sh writes the exit code here when a run ends


def run_command(path, settings=None):
    """Shell lines that F9 runs (inside run.sh). Compiler output is also copied to LOG,
    which is what F11 / F12 read to jump to errors. Returns None for unknown file types."""
    st = settings or {}
    q = shlex.quote(path)
    base = os.path.splitext(os.path.basename(path))[0]
    out = shlex.quote(os.path.join(BUILD_DIR, base))
    ext = os.path.splitext(path)[1].lower()
    log = shlex.quote(LOG)
    flags = str(st.get("code_flags", edit.CODE_DEFAULTS["code_flags"])).strip()
    mode = str(st.get("code_run", edit.CODE_DEFAULTS["code_run"]))
    d = os.path.dirname(path) or "."
    head = f"mkdir -p {shlex.quote(BUILD_DIR)}; : > {log}\n"
    has_make = any(os.path.exists(os.path.join(d, n)) for n in ("Makefile", "makefile", "GNUmakefile"))
    if mode == "MAKE" or (mode == "AUTO" and has_make and ext in (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", "")):
        if not has_make:
            return None
        qd = shlex.quote(d)
        return (head + f"cd {qd} || exit 1\n"
                f"make 2>&1 | tee {log}; rc=${{PIPESTATUS[0]}}\n"
                f"if [ $rc -eq 0 ] && make -n run >/dev/null 2>&1; then make run; rc=$?; fi\n")
    if ext in (".c", ".cpp", ".cc", ".cxx"):
        cc = "gcc" if ext == ".c" else "g++"
        return (head + f"{cc} {flags} -o {out} {q} 2>&1 | tee {log}; rc=${{PIPESTATUS[0]}}\n"
                f"if [ $rc -eq 0 ]; then {out}; rc=$?; fi\n")
    if ext in (".sh", ".bash"):
        return head + f"bash {q} 2> >(tee {log} >&2); rc=$?\nsleep 0.2\n"
    if ext == ".py":
        return head + f"python3 -u {q} 2> >(tee {log} >&2); rc=$?\nsleep 0.2\n"
    return None


_ERR = [
    # gcc / g++ / make:  file:line:col: error: message
    re.compile(r"^(?P<f>[^\s:][^:]*):(?P<l>\d+):(?:(?P<c>\d+):)?\s*(?P<k>fatal error|error|warning):\s*(?P<m>.*)$"),
    # python:  File "x.py", line 3
    re.compile(r'^\s*File "(?P<f>[^"]+)", line (?P<l>\d+)(?P<c>)(?P<k>)(?P<m>)'),
    # bash:  script.sh: line 3: message
    re.compile(r"^(?P<f>[^\s:]+): line (?P<l>\d+):\s*(?P<m>.*)(?P<c>)(?P<k>)$"),
]


def parse_problems(text):
    """List of (file, line, col, kind, message) from compiler / interpreter output."""
    found = []
    last_py = None
    for raw in text.splitlines():
        for k, rx in enumerate(_ERR):
            m = rx.match(raw)
            if m:
                g = m.groupdict()
                found.append([g["f"], int(g["l"]), int(g["c"] or 0), (g["k"] or "error"), g["m"] or ""])
                last_py = found[-1] if k == 1 else None
                break
        else:
            if last_py is not None and raw and not raw.startswith(" ") and ":" in raw:
                last_py[4] = raw.strip()          # e.g.  NameError: name 'x' is not defined
                last_py = None
    if any(p[3] == "error" or p[3] == "fatal error" for p in found):
        pass
    return [tuple(p) for p in found]


KEYMAP = {
    curses.KEY_BACKSPACE: b"\x7f", curses.KEY_DC: b"\x1b[3~", curses.KEY_IC: b"\x1b[2~",
    curses.KEY_HOME: b"\x1b[H", curses.KEY_END: b"\x1b[F",
    curses.KEY_PPAGE: b"\x1b[5~", curses.KEY_NPAGE: b"\x1b[6~", curses.KEY_BTAB: b"\x1b[Z",
    curses.KEY_F1: b"\x1bOP", curses.KEY_F2: b"\x1bOQ", curses.KEY_F3: b"\x1bOR",
    curses.KEY_F4: b"\x1bOS", curses.KEY_F5: b"\x1b[15~", curses.KEY_F6: b"\x1b[17~",
    curses.KEY_F7: b"\x1b[18~", curses.KEY_F8: b"\x1b[19~",
}


class Term:
    """A shell on a pty, drawn into a curses window through the pyte terminal emulator."""

    def __init__(self, rows, cols, cwd):
        self.rows, self.cols, self.cwd = rows, cols, cwd
        self.pid = None
        self.fd = None
        self.screen = None
        self.stream = None
        self.alive = False
        self.start()

    def start(self):
        self.screen = _Screen(self.cols, self.rows, self)
        self.stream = pyte.ByteStream(self.screen)
        shell = os.environ.get("SHELL") or "/bin/bash"
        pid, fd = pty.fork()
        if pid == 0:                      # child: become the shell
            try:
                os.chdir(self.cwd)
            except OSError:
                pass
            env = dict(os.environ, TERM="xterm", ROBCO_CODE="1")
            env.pop("COLORTERM", None)
            env.pop("LINES", None)
            env.pop("COLUMNS", None)
            try:
                os.execvpe(shell, [shell, "-i"], env)
            except OSError:
                os._exit(127)
        self.pid, self.fd = pid, fd
        self.alive = True
        self.set_size(self.rows, self.cols)

    def set_size(self, rows, cols):
        self.rows, self.cols = rows, cols
        try:
            self.screen.resize(rows, cols)
        except Exception:
            pass
        if self.fd is not None:
            try:
                fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            except OSError:
                pass

    def pump(self):
        """Read whatever the shell printed. Returns True if the picture changed."""
        changed = False
        while self.alive:
            r, _, _ = select.select([self.fd], [], [], 0)
            if not r:
                break
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                data = b""
            if not data:
                self.alive = False
                break
            self.stream.feed(data)
            changed = True
        if self.alive:
            try:
                done, _ = os.waitpid(self.pid, os.WNOHANG)
                if done:
                    self.alive = False
            except ChildProcessError:
                self.alive = False
        return changed

    def send(self, data):
        if not self.alive:
            return
        try:
            os.write(self.fd, data)
        except OSError:
            pass

    def key(self, ch):
        """Translate a curses key into what a terminal would send."""
        if isinstance(ch, str):
            data = b"\r" if ch == "\n" else ch.encode("utf-8", "ignore")
            if ch == "\b":
                data = b"\x7f"
            self.send(data)
            return
        app = (1 << 5) in self.screen.mode      # DECCKM (private mode 1): application cursor keys
        arrows = {curses.KEY_UP: b"A", curses.KEY_DOWN: b"B", curses.KEY_RIGHT: b"C", curses.KEY_LEFT: b"D"}
        if ch in arrows:
            self.send((b"\x1bO" if app else b"\x1b[") + arrows[ch])
        elif ch in KEYMAP:
            self.send(KEYMAP[ch])

    def close(self):
        if self.pid:
            for sig in (signal.SIGHUP, signal.SIGKILL):
                try:
                    os.kill(self.pid, sig)
                except OSError:
                    break
                time.sleep(0.05)
                try:
                    done, _ = os.waitpid(self.pid, os.WNOHANG)
                except ChildProcessError:
                    break
                if done:
                    break
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.fd = self.pid = None
        self.alive = False


if pyte:
    class _Screen(pyte.Screen):
        """pyte screen that can answer the shell when it asks questions (cursor position etc.)."""
        def __init__(self, cols, rows, term):
            super().__init__(cols, rows)
            self._term = term

        def write_process_input(self, data):
            self._term.send(data.encode("utf-8", "ignore"))

        def resize(self, lines=None, columns=None):
            """Shrinking (leaving full screen) keeps the top of the output, and only drops
            top lines when the cursor would fall off the bottom. pyte always drops from the
            top, which wiped a short program's output."""
            lines = lines or self.lines
            if lines < self.lines:
                k = max(0, self.cursor.y - (lines - 1))
                if k:
                    y, x = self.cursor.y, self.cursor.x
                    self.cursor.y = 0
                    self.delete_lines(k)
                    self.cursor.y, self.cursor.x = y - k, x
                for row in [r for r in self.buffer if r >= lines]:
                    del self.buffer[row]
                self.lines = lines
                self.set_margins()
                self.dirty.update(range(lines))
            super().resize(lines, columns)


    def _tough(name):
        """pyte raises on sequences it does not know (vim and others send some). Never let
        terminal noise crash the screen: private-mode variants are ignored, any error is dropped."""
        orig = getattr(pyte.Screen, name)
        params = inspect.signature(orig).parameters
        takes_private = "private" in params or any(p.kind == p.VAR_KEYWORD for p in params.values())

        def wrapper(self, *a, **kw):
            if kw.get("private") and not takes_private:
                return None
            try:
                return orig(self, *a, **kw)
            except Exception:
                return None
        wrapper.__name__ = name
        return wrapper

    _names = set(pyte.Stream.csi.values()) | set(pyte.Stream.escape.values()) \
        | set(pyte.Stream.sharp.values()) | set(pyte.Stream.basic.values())
    for _n in _names:
        if hasattr(pyte.Screen, _n) and _n != "write_process_input":
            setattr(_Screen, _n, _tough(_n))


COLOR_NAMES = {"red": "red", "green": "green", "brown": "yellow", "yellow": "yellow", "blue": "blue",
               "magenta": "magenta", "cyan": "cyan", "white": "white", "brightred": "red",
               "brightgreen": "green", "brightyellow": "yellow", "brightblue": "blue",
               "brightmagenta": "magenta", "brightcyan": "cyan", "brightwhite": "white"}


def nearest_color(fg):
    """pyte gives 256/true colours as 'rrggbb'. Map one to the nearest of our basic colours."""
    if not isinstance(fg, str) or len(fg) != 6:
        return None
    try:
        r, g, b = int(fg[0:2], 16), int(fg[2:4], 16), int(fg[4:6], 16)
    except ValueError:
        return None
    if max(r, g, b) - min(r, g, b) < 40:
        return "white"
    best = {"red": (255, 60, 60), "green": (60, 255, 60), "yellow": (255, 255, 60), "blue": (80, 80, 255),
            "magenta": (255, 60, 255), "cyan": (60, 255, 255)}
    return min(best, key=lambda k: sum((a - b2) ** 2 for a, b2 in zip(best[k], (r, g, b))))


class CodeEditor(edit.Editor):
    """The normal editor, but dialogs (help, save?, open) are drawn over the whole screen."""

    def __init__(self, ui, full, path):
        super().__init__(ui, path)
        self.full = full
        self.help_line = "F1=Help F2=Save F3=Quit F9=RUN F10=TERM F11/12=ERRORS ^B=GUIDE ^O=FULL"

    def _wide(self, fn, *a):
        small = self.ui
        self.ui = self.full
        try:
            return fn(*a)
        finally:
            self.ui = small
            self.ui.scr.touchwin() if hasattr(self.ui.scr, "touchwin") else None

    def help(self):
        return self._wide(super().help)

    def ask_save(self):
        return self._wide(super().ask_save)

    def open_dialog(self):
        return self._wide(super().open_dialog)

    def prompt(self, label, default=""):
        return self._wide(super().prompt, label, default)


class Code:
    def __init__(self, scr, path):
        self.scr = scr
        self.ui = UI(scr, timeout=40)
        self.path = path
        self.focus = "edit"
        self.term = None
        self.ed = None
        self.zoom = str(self.ui.s.get("code_zoom", edit.CODE_DEFAULTS["code_zoom"])) == "ON"
        self.layout()

    def layout(self):
        H, W = self.scr.getmaxyx()
        self.H, self.W = H, W
        try:
            pct = int(str(self.ui.s.get("code_split", edit.CODE_DEFAULTS["code_split"])))
        except ValueError:
            pct = 55
        pct = max(30, min(75, pct))
        if self.zoom:
            # full screen: both panes get the whole screen, only the focused one is drawn,
            # so F10 / F9 flip between them without resizing the shell
            self.top_h = H
            self.bar_y = 0
        else:
            self.top_h = max(8, min(H - 6, (H * pct) // 100))   # share of the screen for the editor
            self.bar_y = self.top_h                         # title row of the terminal
        self.term_y = self.bar_y + 1
        self.term_h = max(3, H - self.term_y)
        return H >= 18 and W >= 60

    def windows(self):
        real = self.ui.scr._w if hasattr(self.ui.scr, "_w") else self.ui.scr
        top = real.derwin(self.top_h, self.W, 0, 0)
        small = copy.copy(self.ui)
        small.scr = top
        return top, small

    def run(self):
        ui = self.ui
        if pyte is None:
            ui.notice("MISSING PACKAGE: python3-pyte  -  run:  sudo apt install python3-pyte")
            return
        if not self.layout():
            ui.notice("TERMINAL TOO SMALL FOR THE CODE SCREEN (NEED 60 x 18)")
            return
        top, small = self.windows()
        self.ed = CodeEditor(small, ui, self.path)
        if self.path is None:
            name = self.ed.open_dialog()
            if not name:
                return
            self.ed.path = edit.resolve(name)
            self.ed.lang = edit.language(self.ed.path)
        while True:
            err = self.ed.load()
            if not err:
                break
            ui.notice(err)
            name = self.ed.open_dialog()
            if not name:
                return
            self.ed.path = edit.resolve(name)
            self.ed.lang = edit.language(self.ed.path)
        cwd = os.path.dirname(os.path.abspath(self.ed.path)) if self.ed.path else os.path.expanduser("~")
        if not os.path.isdir(cwd):
            cwd = os.path.expanduser("~")
        self.term = Term(self.term_h, self.W, cwd)
        curses.raw()
        try:
            self.loop(top, small)
        except Exception:
            self.rescue()      # never lose unsaved work to a bug
            raise
        finally:
            self.term.close()

    def rescue(self):
        ed = self.ed
        if not ed or not ed.dirty:
            return
        try:
            d = os.path.expanduser("~/.cache/robco/recover")
            os.makedirs(d, exist_ok=True)
            name = os.path.basename(ed.path or "unnamed") + time.strftime(".%Y%m%d-%H%M%S")
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write("\n".join(ed.lines) + "\n")
            sys.stderr.write(f"ROBCO CODE crashed. Your unsaved text is in {d}/{name}\n")
        except OSError:
            pass

    def run_it(self):
        ed = self.ed
        if not ed.path:
            if not ed.save():
                return
        elif not ed.save():
            return
        cmd = run_command(ed.path, self.ui.s)
        if not cmd:
            ed.msg = " NO RUN COMMAND FOR THIS FILE (.c .cpp .sh .py, OR A MAKEFILE) "
            return
        if not self.term.alive:
            self.term.start()
        # the build+run line lives in a small script so the terminal only shows a short command
        script = os.path.expanduser("~/.cache/robco/run.sh")
        try:
            os.makedirs(os.path.dirname(script), exist_ok=True)
            with open(script, "w", encoding="utf-8") as f:
                f.write("#!/bin/bash\n" + cmd + '\necho\necho "[exit code: $rc]"\n'
                        f'echo $rc > {shlex.quote(RC_FILE)}\n')
        except OSError as e:
            ed.msg = f" CANNOT WRITE RUN SCRIPT: {e.strerror} ".upper()
            return
        try:
            os.remove(RC_FILE)
        except OSError:
            pass
        self.term.send(b"\x03")          # Ctrl+C: stop anything still running
        time.sleep(0.15)
        self.term.send(b"\x15")          # Ctrl+U: clear a half-typed line
        time.sleep(0.05)
        self.term.send(b"clear; bash ~/.cache/robco/run.sh\r")
        self.focus = "term"
        self.running = True                        # loop() watches RC_FILE for the end of the run
        self.problems, self.pi = None, -1          # re-read the log on the next F11

    def check_run_done(self):
        """When the F9 run has finished, go back to the editor (Settings > CODE > After Run).
        It waits for the program to exit, so scanf / input() prompts can still be answered."""
        if not getattr(self, "running", False):
            return False
        try:
            with open(RC_FILE, encoding="utf-8") as f:
                rc = int(f.read().strip() or "0")
        except (OSError, ValueError):
            return False
        self.running = False
        mode = str(self.ui.s.get("code_after", edit.CODE_DEFAULTS["code_after"]))
        if self.focus != "term" or mode == "STAY" or (mode == "ON ERROR" and rc == 0):
            return False
        self.focus = "edit"
        curses.curs_set(1)
        if rc == 0:
            self.ed.msg = " RUN FINISHED - EXIT CODE 0 - F10 = SEE OUTPUT "
        else:
            self.ed.msg = f" RUN FAILED - EXIT CODE {rc} - F11 = NEXT ERROR  F10 = SEE OUTPUT "
        return True

    def jump(self, step):
        """F11 / F12: move the editor cursor to the next / previous problem in the last log."""
        ed = self.ed
        if getattr(self, "problems", None) is None:
            try:
                with open(LOG, encoding="utf-8", errors="replace") as f:
                    raw = parse_problems(f.read())
            except OSError:
                raw = []
            here = os.path.basename(ed.path or "")
            # problems in this file first-class; others are shown by message only
            self.problems = [p for p in raw if os.path.basename(p[0]) == here] or raw
            self.pi = -1 if step > 0 else len(self.problems)
        if not self.problems:
            ed.msg = " NO ERRORS IN THE LAST RUN (F9 RUNS THE FILE) "
            self.problems = None
            return
        self.pi = (self.pi + step) % len(self.problems)
        f, l, c, kind, msg = self.problems[self.pi]
        n = len(self.problems)
        text = f"[{self.pi + 1}/{n}] {kind.upper()}: {msg}".strip()
        if os.path.basename(f) == os.path.basename(ed.path or ""):
            ed.goto_line(l, c)
        else:
            text = f"[{self.pi + 1}/{n}] {os.path.basename(f)}:{l} {kind.upper()}: {msg}"
        ed.msg = (" " + text[: max(10, self.W - 4)] + " ").upper()

    GUIDES = [("C", "C.txt"), ("C++", "CPP.txt"), ("BASH", "BASH.txt"), ("PYTHON", "PYTHON.txt")]

    GUIDE_TOKENS = re.compile(r'(?P<com>//.*|\s#\s.*)|(?P<str>"[^"]*"|\'[^\']*\')|(?P<fmt>%[-0-9.lz]*[a-z%]|\\n)'
                              r'|(?P<kw>\b(?:int|char|void|double|float|long|if|else|for|while|return|struct|include|'
                              r'def|class|import|print|echo|then|fi|do|done)\b)')

    def guide_line(self, y, ln, pal):
        ui = self.ui
        head = ln[:1].isalpha() and ln.upper() == ln.upper() and ln[:1] not in " " and len(ln.strip()) > 3 \
            and (ln.upper() == ln or ln.endswith("GUIDE") or "QUICK GUIDE" in ln)
        if pal["plain"]:
            ui.put(y, 1, ln, ui.attr if head else ui.dim)
            return
        if head or (ln[:1] not in (" ", "") and ln.upper() == ln):
            ui.put(y, 1, ln, pal["head"])
            return
        if not ln.startswith(" "):
            ui.put(y, 1, ln, pal["text"])
            return
        ui.put(y, 1, ln, pal["text"])
        for m in self.GUIDE_TOKENS.finditer(ln):
            kind = m.lastgroup
            a = {"com": pal["com"], "str": pal["str"], "fmt": pal["num"], "kw": pal["kw"]}[kind]
            ui.put(y, 1 + m.start(), m.group(0), a)

    def guide(self):
        """Ctrl+B: full-screen cheat sheet (C, C++, bash, python). Tab = next guide."""
        ui = self.ui
        lang = (self.ed.lang or "") if self.ed else ""
        idx = {"c": 0, "cpp": 1, "make": 0, "sh": 2, "py": 3}.get(lang, 0)
        dirs = [os.path.join(HERE, "robco-guides"), os.path.join(HERE, "guides")]
        pos = 0
        while True:
            title, fn = self.GUIDES[idx]
            text = None
            for d in dirs:
                try:
                    with open(os.path.join(d, fn), encoding="utf-8") as f:
                        text = f.read().splitlines()
                    break
                except OSError:
                    continue
            if text is None:
                text = [f"GUIDE FILE {fn} NOT FOUND.", "Run the installer again (install-robco-screens.sh)."]
            H, W = self.scr.getmaxyx()
            body = H - 3
            pal = edit.make_palette(ui, str(ui.s.get("code_colors", "MIXED")))
            pos = max(0, min(pos, max(0, len(text) - body)))
            self.scr.erase()
            ui.put(0, 0, (" ROBCO GUIDE - " + title).ljust(W), ui.rev)
            for i in range(body):
                if pos + i < len(text):
                    ln = text[pos + i]
                    self.guide_line(1 + i, ln[: W - 2], pal)
            ui.put(H - 1, 0, (" Up/Down/PgUp/PgDn=Scroll  Tab=Next guide  Q/Esc=Back to code ").ljust(W - 1), ui.rev)
            self.scr.refresh()
            ch = ui.getwch()
            if ch == -1:
                continue
            if ch in ("q", "Q", "\x1b", curses.KEY_F3):
                break
            elif ch == "\t":
                idx, pos = (idx + 1) % len(self.GUIDES), 0
            elif ch == curses.KEY_DOWN:
                pos += 1
            elif ch == curses.KEY_UP:
                pos -= 1
            elif ch == curses.KEY_NPAGE or ch == " ":
                pos += body - 1
            elif ch == curses.KEY_PPAGE:
                pos -= body - 1
            elif ch == curses.KEY_HOME:
                pos = 0
            elif ch == curses.KEY_END:
                pos = len(text)
        self.scr.clear()

    def draw_term(self):
        ui, term = self.ui, self.term
        scr = self.scr
        title = " TERMINAL "
        hint = ("TYPING GOES TO THE SHELL  -  F10 = EDITOR  F9 = RUN" if self.focus == "term"
                else "F10 = TERMINAL  F9 = SAVE + RUN")
        hint += "  ^O = SPLIT" if self.zoom else "  ^O = FULL"
        line = (title + " " + hint).ljust(self.W - 1)[:self.W - 1]
        ui.put(self.bar_y, 0, line, ui.rev if self.focus == "term" else ui.dim)
        buf = term.screen.buffer
        pal = edit.make_palette(ui, str(ui.s.get("code_colors", "MIXED")))
        for y in range(min(self.term_h, term.rows)):
            row = buf[y]
            x = 0
            while x < min(self.W - 1, term.cols):
                c = row[x]
                a = ui.dim
                if c.reverse:
                    a = ui.rev
                elif pal["plain"]:
                    if c.bold or c.fg not in ("default",):
                        a = ui.attr
                else:
                    a = pal["text"]
                    name = COLOR_NAMES.get(c.fg) or nearest_color(c.fg)
                    if name:
                        a = pal[name] if (c.bold or name != "white") else pal["text"]
                    elif c.bold:
                        a = ui.attr
                if c.underscore:
                    a |= curses.A_UNDERLINE
                try:
                    scr.addstr(self.term_y + y, x, c.data if c.data else " ", a)
                except curses.error:
                    pass
                x += 1
        if self.focus == "term":
            cur = term.screen.cursor
            try:
                curses.curs_set(0 if cur.hidden else 1)
                scr.move(self.term_y + cur.y, min(cur.x, self.W - 1))
            except curses.error:
                pass
        if not term.alive:
            ui.put(self.term_y + self.term_h - 1, 1, " SHELL ENDED - PRESS ANY KEY TO START A NEW ONE ", ui.rev)

    def loop(self, top, small):
        ui, scr = self.ui, self.scr
        scr.timeout(40)
        curses.curs_set(1)          # UI() hides the cursor; the editor starts with focus
        dirty = True
        while True:
            changed = self.term.pump()
            if self.check_run_done():
                dirty = True
            if changed or dirty:
                scr.erase()
                self.ed.ui = small
                if self.zoom and self.focus == "edit":
                    # flush the erased full screen first; otherwise the next getwch() refreshes
                    # it and parks the cursor at the top-left corner, hidden in the title bar
                    scr.noutrefresh()
                    self.ed.draw()
                elif self.zoom:
                    self.draw_term()
                    scr.noutrefresh()
                elif self.focus == "edit":
                    self.draw_term()
                    scr.noutrefresh()
                    self.ed.draw()          # draws last so the cursor ends up in the editor
                else:
                    self.ed.draw()
                    self.ed.ui.scr.noutrefresh()
                    self.draw_term()
                    scr.noutrefresh()
                curses.doupdate()
                dirty = False
            ch = ui.getwch()
            if ch == -1:
                continue
            dirty = True
            if ch == curses.KEY_RESIZE:
                if not self.layout():
                    continue
                scr.clear()
                top, small = self.windows()
                self.term.set_size(self.term_h, self.W)
                continue
            if ch == "\x0f":                      # Ctrl+O: full screen <-> split
                self.zoom = not self.zoom
                self.layout()
                scr.clear()
                top, small = self.windows()
                self.term.set_size(self.term_h, self.W)
                if self.focus == "edit":
                    curses.curs_set(1)
                continue
            if ch == curses.KEY_F10:
                self.focus = "term" if self.focus == "edit" else "edit"
                if self.focus == "edit":
                    curses.curs_set(1)
                continue
            if ch == curses.KEY_F9:
                self.run_it()
                continue
            if ch == "\x02":
                self.guide()
                continue
            if (self.focus == "term" and ch in (curses.KEY_F1, curses.KEY_F2, curses.KEY_F3)
                    and str(self.ui.s.get("code_fkeys", "EDITOR")) == "EDITOR"):
                # F1 help / F2 save / F3 quit work from the terminal too (Settings > CODE can turn this off)
                if self.ed.handle_key(ch, self.top_h - 3):
                    return
                continue
            if ch in (curses.KEY_F11, curses.KEY_F12):
                self.focus = "edit"
                curses.curs_set(1)
                self.jump(1 if ch == curses.KEY_F11 else -1)
                continue
            if self.focus == "term":
                if not self.term.alive:
                    self.term.start()
                    continue
                try:
                    self.term.key(ch)
                except Exception:
                    self.ed.msg = " KEY NOT SENT "
                continue
            if self.ed.handle_key(ch, self.top_h - 3):
                return


def main(scr, path):
    os.environ.setdefault("ESCDELAY", "25")
    Code(scr, path).run()


if __name__ == "__main__":
    arg = edit.resolve(sys.argv[1]) if len(sys.argv) > 1 else None
    try:
        curses.wrapper(main, arg)
    except KeyboardInterrupt:
        pass
