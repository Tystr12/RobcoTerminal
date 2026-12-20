#!/usr/bin/env python3
"""ROBCO EDIT - a small full-screen text/code editor.

    python3 robco-edit.py [file]

  F2 or Ctrl+S   save                F3 or Ctrl+Q   quit (asks if unsaved)
  F5 or Ctrl+F   find                F6             find next
  F4 or Ctrl+G   go to line          F7 or Ctrl+Z   undo
  Ctrl+K         cut line            Ctrl+U         paste line(s)

Syntax shading (python, shell, javascript, json, markdown, config) uses bold, plain,
underline and dim instead of colours, to keep the phosphor look. It works line by
line, so it does not understand strings that span several lines.
"""
import curses
import os
import re
import shutil
import sys
import tempfile

from robco_ui import UI

TAB = 4
CODE_DEFAULTS = {
    "code_indent": "ON",        # smart auto-indent after { and :
    "code_pair": "OFF",         # auto-close ( [ { " '
    "code_match": "ON",         # highlight the matching bracket
    "code_numbers": "ON",       # line numbers
    "code_tab": "4",            # tab width
    "code_tabs": "SPACES",      # SPACES or TABS (Makefiles always use real tabs)
    "code_flags": "-Wall -Wextra -g",
    "code_run": "AUTO",         # AUTO / FILE / MAKE
    "code_fkeys": "EDITOR",
    "code_after": "EDITOR",     # after F9 finishes: EDITOR / STAY / ON ERROR
    "code_zoom": "OFF",         # start the Code screen with one pane full screen (Ctrl+O toggles)
    "code_colors": "MIXED",
    "code_split": "55",         # editor share of the Code screen, in percent
}
_PAL_CACHE = {}


def make_palette(ui, mode):
    """Colours for code, guides and the terminal pane.
    THEME = everything in your phosphor colour (the old look).
    MIXED = text in your phosphor colour, code pieces in real colours.
    COLOR = normal light text, code pieces in real colours.
    Returns a dict of curses attributes: base kw str num com pre red green yellow blue magenta cyan white."""
    if mode == "THEME" or not curses.has_colors():
        return dict(base=ui.dim, text=ui.dim, kw=ui.attr, str=ui.dim | curses.A_UNDERLINE, num=ui.attr,
                    com=ui.dim | curses.A_DIM, pre=ui.attr, head=ui.attr, plain=True,
                    red=ui.attr, green=ui.attr, yellow=ui.attr, blue=ui.dim, magenta=ui.attr,
                    cyan=ui.attr, white=ui.attr)
    cols = dict(red=curses.COLOR_RED, green=curses.COLOR_GREEN, yellow=curses.COLOR_YELLOW,
                blue=curses.COLOR_BLUE, magenta=curses.COLOR_MAGENTA, cyan=curses.COLOR_CYAN,
                white=curses.COLOR_WHITE)
    p = {}
    for n, (name, col) in enumerate(cols.items()):
        try:
            curses.init_pair(21 + n, col, -1)
            p[name] = curses.color_pair(21 + n) | curses.A_BOLD     # bold = the bright version
        except curses.error:
            p[name] = ui.attr
    base = ui.attr if mode == "MIXED" else (p["white"] & ~curses.A_BOLD)
    p.update(base=base, text=base, kw=p["yellow"], str=p["cyan"], num=p["magenta"], com=p["blue"],
             pre=p["red"], head=p["yellow"], plain=False)
    return p


PAIRS = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'"}
OPEN, CLOSE = "([{", ")]}"
MAX_BYTES = 2 * 1024 * 1024

KEYWORDS = {
    "py": "and as assert async await break class continue def del elif else except False finally for from "
          "global if import in is lambda None nonlocal not or pass raise return True try while with yield self",
    "sh": "if then else elif fi for while until do done case esac in function return exit break continue "
          "export local source echo cd set unset read shift trap eval exec",
    "js": "var let const function return if else for while do switch case break continue new delete typeof "
          "instanceof class extends import export from default try catch finally throw async await this null "
          "undefined true false",
    "json": "true false null",
    "c": "auto break case char const continue default do double else enum extern float for goto if inline "
         "int long register restrict return short signed sizeof static struct switch typedef union unsigned "
         "void volatile while bool true false NULL size_t uint8_t uint16_t uint32_t uint64_t int8_t int16_t "
         "int32_t int64_t FILE",
    "cpp": "alignas alignof and auto bool break case catch char class const constexpr continue decltype "
           "default delete do double else enum explicit extern false float for friend goto if inline int long "
           "mutable namespace new noexcept nullptr operator or private protected public register return short "
           "signed sizeof static struct switch template this throw true try typedef typename union unsigned "
           "using virtual void volatile while std string vector size_t",
    "make": "ifeq ifneq ifdef ifndef else endif include define endef export override",
}
EXT = {".py": "py", ".sh": "sh", ".bash": "sh", ".zsh": "sh", ".zprofile": "sh", ".bashrc": "sh",
       ".js": "js", ".ts": "js", ".json": "json", ".md": "md", ".conf": "conf", ".ini": "conf",
       ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp",
       ".mk": "make", ".cfg": "conf", ".yml": "conf", ".yaml": "conf", ".toml": "conf", ".desktop": "conf"}
COMMENT = {"py": "#", "sh": "#", "js": "//", "conf": "#", "c": "//", "cpp": "//", "make": "#"}
STRING = r"\"(?:\\.|[^\"\\])*\"?|'(?:\\.|[^'\\])*'?"
NUMBER = r"\b\d+(?:\.\d+)?\b"
WORD = r"[A-Za-z_][A-Za-z0-9_]*"


def language(path):
    if not path:
        return None
    base = os.path.basename(path)
    if base in ("Makefile", "makefile", "GNUmakefile"):
        return "make"
    if base.startswith(".") and base in (".zprofile", ".bashrc", ".zshrc", ".profile", ".bash_profile"):
        return "sh"
    return EXT.get(os.path.splitext(path)[1].lower())


class Editor:
    def __init__(self, ui, path):
        self.ui = ui
        self.path = path
        self.lang = language(path)
        self.lines = [""]
        self.cy = self.cx = self.top = self.left = 0
        self.dirty = False
        self.undo = []
        self.orig = [""]       # the file as it was when opened, for F8 (revert)
        self.last_op = ""
        self.clip = []
        self.find_term = ""
        self.msg = ""
        self.want_x = 0

    # ---------- options ----------
    def opt(self, key):
        return str(self.ui.s.get(key, CODE_DEFAULTS[key]))

    @property
    def tw(self):
        try:
            return max(1, min(8, int(self.opt("code_tab"))))
        except ValueError:
            return 4

    def unit(self):
        """What one level of indent is: spaces, or a real tab."""
        if self.lang == "make" or self.opt("code_tabs") == "TABS":
            return "\t"
        return " " * self.tw

    # ---------- file ----------
    def load(self):
        """Returns an error string, or None."""
        if not self.path:
            return None
        if os.path.isdir(self.path):
            return "THAT IS A FOLDER"
        if not os.path.exists(self.path):
            self.msg = " NEW FILE "
            return None
        try:
            if os.path.getsize(self.path) > MAX_BYTES:
                return "FILE IS OVER 2 MB - TOO BIG FOR THIS EDITOR"
            with open(self.path, "rb") as f:
                data = f.read()
        except OSError as e:
            return f"CANNOT OPEN: {e.strerror}".upper()
        if b"\0" in data[:8192]:
            return "THIS LOOKS LIKE A BINARY FILE"
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return "NOT A UTF-8 TEXT FILE"
        self.lines = text.replace("\r\n", "\n").split("\n")
        if len(self.lines) > 1 and self.lines[-1] == "":
            self.lines.pop()
        self.orig = list(self.lines)
        return None

    def save(self):
        if not self.path:
            name = self.prompt("SAVE AS ===> ", "")
            if not name:
                return False
            self.path = resolve(name)
            self.lang = language(self.path)
        target = os.path.realpath(self.path)
        text = "\n".join(self.lines) + "\n"
        try:
            d = os.path.dirname(target) or "."
            fd, tmp = tempfile.mkstemp(dir=d, prefix=".robco-edit-")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            if os.path.exists(target):
                shutil.copymode(target, tmp)
            os.replace(tmp, target)
        except OSError as e:
            self.msg = f" SAVE FAILED: {e.strerror} ".upper()
            return False
        self.dirty = False
        self.msg = f" SAVED {len(self.lines)} LINES "
        return True

    # ---------- helpers ----------
    def snapshot(self, op):
        if op != "ins" or self.last_op != "ins":
            self.undo.append((list(self.lines), self.cy, self.cx))
            del self.undo[:-200]
        self.last_op = op
        self.dirty = True

    def do_undo(self):
        if not self.undo:
            self.msg = " NOTHING TO UNDO "
            return
        self.lines, self.cy, self.cx = self.undo.pop()
        self.dirty = True
        self.last_op = ""

    def prompt(self, label, default=""):
        ui = self.ui
        buf = default
        H, W = ui.scr.getmaxyx()
        ui.scr.timeout(-1)
        curses.curs_set(1)
        try:
            while True:
                ui.put(H - 2, 0, " " * (W - 1))
                ui.put(H - 2, 1, (label + buf + "_")[-(W - 3):].ljust(W - 3), ui.rev)
                ui.scr.refresh()
                ch = ui.getwch()
                if ch in ("\n", "\r", curses.KEY_ENTER):
                    return buf
                if ch == "\x1b" or ch == curses.KEY_F3:
                    return None
                if ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
                    buf = buf[:-1]
                elif isinstance(ch, str) and len(ch) == 1 and ch.isprintable():
                    buf += ch
        finally:
            ui.scr.timeout(ui.tmo)
            curses.curs_set(1)

    def ask_save(self):
        """True = go ahead and quit."""
        ui = self.ui
        H, W = ui.scr.getmaxyx()
        ui.put(H - 2, 0, " " * (W - 1))
        ui.put(H - 2, 1, " UNSAVED CHANGES: Y=Save and quit  N=Quit without saving  other=Cancel ", ui.rev)
        ui.scr.refresh()
        ui.scr.timeout(-1)
        ch = ui.getwch()
        ui.scr.timeout(ui.tmo)
        if ch in ("y", "Y"):
            return self.save()
        return ch in ("n", "N")

    def help(self):
        ui = self.ui
        lines = [
            "ROBCO EDIT - KEYS",
            "",
            "Type to write. Arrow keys, Home, End, PgUp, PgDn move around.",
            "Backspace and Delete remove characters. Enter starts a new line.",
            "",
            "F2  or Ctrl+S   Save the file",
            "F3  or Ctrl+Q   Quit (it asks if there are unsaved changes)",
            "F4  or Ctrl+G   Go to a line number",
            "F5  or Ctrl+F   Find text      F6  Find the next one",
            "F7  or Ctrl+Z   Undo (one step at a time)",
            "F8              Revert everything to the file as it was when you opened it",
            "Ctrl+K          Cut the current line",
            "Ctrl+U          Paste the cut line(s)",
            "Ctrl+T          Comment / uncomment the current line",
            "Ctrl+D          Duplicate the current line",
            "",
            "Options (auto-indent, brackets, tabs, line numbers...) are in Settings > CODE.",
            "In the CODE screen: F9 runs the file, F11 / F12 jump to the next / previous error,",
            "Ctrl+B opens the cheat sheets (C, C++, bash, python).",
            "",
            "Press any key to go back to your file.",
        ]
        pos = ui.center(len(lines) + 4, 70)
        if not pos:
            return
        y0, x0 = pos
        for j in range(len(lines) + 4):
            ui.put(y0 + j, x0, " " * 70)
        ui.box(y0, x0, len(lines) + 4, 70)
        for i, line in enumerate(lines):
            ui.put(y0 + 2 + i, x0 + 3, line, ui.attr if i == 0 else ui.dim)
        ui.scr.refresh()
        ui.scr.timeout(-1)
        ui.getwch()
        ui.scr.timeout(ui.tmo)

    @staticmethod
    def complete(buf):
        """Tab completion for file names. Returns (new_text, list_of_matches)."""
        expanded = os.path.expanduser(buf)
        folder = os.path.dirname(expanded) or "."
        prefix = os.path.basename(expanded)
        keep = buf[:len(buf) - len(os.path.basename(buf))]
        try:
            names = sorted(n for n in os.listdir(folder)
                           if n.startswith(prefix) and (prefix.startswith(".") or not n.startswith(".")))
        except OSError:
            return buf, []
        if not names:
            return buf, []
        if len(names) == 1:
            n = names[0]
            return keep + n + ("/" if os.path.isdir(os.path.join(folder, n)) else ""), names
        return keep + os.path.commonprefix(names), names

    def open_dialog(self):
        """Full-screen 'which file?' page for when the editor starts without a file."""
        ui = self.ui
        buf = ""
        shown = None  # matches from the last Tab press
        cwd = os.getcwd()
        try:
            here = sorted(os.listdir(cwd), key=lambda n: (not os.path.isdir(os.path.join(cwd, n)), n.lower()))
            here = [n + ("/" if os.path.isdir(os.path.join(cwd, n)) else "") for n in here if not n.startswith(".")]
        except OSError:
            here = []
        ui.scr.timeout(-1)
        curses.curs_set(0)
        try:
            while True:
                ui.scr.erase()
                pos = ui.center(22, 72)
                if not pos:
                    ui.getwch()
                    return None
                y0, x0 = pos
                ui.box(y0, x0, 22, 72)
                ui.put(y0, x0 + 2, " ROBCO EDIT - OPEN A FILE ")
                intro = [
                    "Type the name of a file and press Enter.",
                    "",
                    "   notes.txt          opens it - or creates it, if the name is new",
                    "   ~/projects/a.py    full paths and folders work too",
                    "",
                    "Tab finishes the name for you.     Esc goes back to the menu.",
                ]
                for i, line in enumerate(intro):
                    ui.put(y0 + 2 + i, x0 + 3, line, ui.attr if i == 0 else ui.dim)
                ui.rule(y0 + 9, x0, 72)
                title = "MATCHES:" if shown else f"FILES IN {cwd}:"
                ui.put(y0 + 10, x0 + 3, title[:66], ui.dim)
                items = shown if shown else here
                for i, name in enumerate(items[:15]):
                    ui.put(y0 + 11 + i // 3, x0 + 3 + (i % 3) * 22, name[:20], ui.attr)
                if len(items) > 15:
                    ui.put(y0 + 16, x0 + 3, f"... AND {len(items) - 15} MORE", ui.dim)
                ui.rule(y0 + 18, x0, 72)
                ui.put(y0 + 19, x0 + 3, ("OPEN ===> " + buf + "_").ljust(66)[-66:], ui.rev)
                ui.scr.refresh()
                ch = ui.getwch()
                if ch in ("\n", "\r", curses.KEY_ENTER):
                    if buf.strip():
                        return buf.strip()
                elif ch == "\x1b" or ch == curses.KEY_F3:
                    return None
                elif ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
                    buf = buf[:-1]
                    shown = None
                elif ch == "\t":
                    buf, matches = self.complete(buf)
                    shown = matches if len(matches) > 1 else None
                elif isinstance(ch, str) and len(ch) == 1 and ch.isprintable():
                    buf += ch
                    shown = None
        finally:
            ui.scr.timeout(ui.tmo)

    # ---------- syntax ----------
    def shade(self, text):
        ui = self.ui
        pal = self.pal
        base = pal["base"]
        attrs = [base] * len(text)
        lang = self.lang
        if not lang:
            return attrs
        if lang == "md":
            if re.match(r"\s*(#{1,6}\s|[-*]\s|\d+\.\s)", text):
                attrs = [pal["head"]] * len(text)
            return attrs
        parts = [STRING]
        if lang in COMMENT:
            parts.insert(0, re.escape(COMMENT[lang]) + ".*")
        parts += [NUMBER, WORD]
        kw = set(KEYWORDS.get(lang, "").split())
        for m in re.finditer("|".join(f"({p})" for p in parts), text):
            s, e = m.span()
            tok = m.group(0)
            if lang in COMMENT and tok.startswith(COMMENT[lang]):
                a = pal["com"]
            elif tok[0] in "\"'":
                a = pal["str"]
            elif tok[0].isdigit():
                a = pal["num"]
            elif tok in kw:
                a = pal["kw"]
            else:
                continue
            for i in range(s, e):
                attrs[i] = a
        return attrs

    def block_state(self, upto):
        """Is line number `upto` (0-based) inside a /* ... */ comment that began earlier?"""
        inside = False
        for i in range(min(upto, len(self.lines))):
            ln = self.lines[i]
            pos = 0
            while pos < len(ln):
                if inside:
                    e = ln.find("*/", pos)
                    if e < 0:
                        break
                    inside, pos = False, e + 2
                else:
                    cands = [p for p in (ln.find("/*", pos), ln.find("//", pos)) if p >= 0]
                    if not cands:
                        break
                    p = min(cands)
                    if ln.startswith("//", p):
                        break
                    inside, pos = True, p + 2
        return inside

    def shade_c(self, text, inside):
        """C / C++ shading for one line. Returns (attrs, still_inside_a_block_comment)."""
        ui = self.ui
        pal = self.pal
        base = pal["base"]
        attrs = [base] * len(text)
        kw = set(KEYWORDS.get(self.lang, "").split())
        i, n = 0, len(text)
        while i < n:
            if inside:
                e = text.find("*/", i)
                end = n if e < 0 else e + 2
                for k in range(i, end):
                    attrs[k] = pal["com"]
                i = end
                inside = e < 0
                continue
            two = text[i:i + 2]
            ch = text[i]
            if two == "//":
                for k in range(i, n):
                    attrs[k] = pal["com"]
                break
            if two == "/*":
                inside = True
                for k in range(i, min(i + 2, n)):
                    attrs[k] = pal["com"]
                i += 2
                continue
            if ch == "#" and not text[:i].strip():
                m = re.match(r"#\s*\w+", text[i:])
                end = i + (m.end() if m else 1)
                for k in range(i, end):
                    attrs[k] = pal["pre"]
                i = end
                m = re.match(r"\s*<[^>]*>", text[i:])      # #include <stdio.h>
                if m:
                    for k in range(i, i + m.end()):
                        attrs[k] = pal["str"]
                    i += m.end()
                continue
            if ch in "\"'":
                j = i + 1
                while j < n and text[j] != ch:
                    j += 2 if text[j] == "\\" else 1
                j = min(j + 1, n)
                for k in range(i, j):
                    attrs[k] = pal["str"]
                i = j
                continue
            if ch.isdigit():
                m = re.match(r"(0[xX][0-9a-fA-F]+|\d+(\.\d+)?[fFlLuU]*)", text[i:])
                end = i + (m.end() if m else 1)
                for k in range(i, end):
                    attrs[k] = pal["num"]
                i = end
                continue
            if ch.isalpha() or ch == "_":
                m = re.match(r"[A-Za-z_]\w*", text[i:])
                end = i + m.end()
                if m.group(0) in kw:
                    for k in range(i, end):
                        attrs[k] = pal["kw"]
                i = end
                continue
            i += 1
        return attrs, inside

    def find_match(self):
        """(row, col) of the bracket matching the one at/before the cursor, or None."""
        line = self.lines[self.cy]
        for off in (0, -1):
            x = self.cx + off
            if 0 <= x < len(line) and line[x] in OPEN + CLOSE:
                ch = line[x]
                break
        else:
            return None
        fwd = ch in OPEN
        want = CLOSE[OPEN.index(ch)] if fwd else OPEN[CLOSE.index(ch)]
        depth, y, cx = 0, self.cy, x
        steps = 0
        while 0 <= y < len(self.lines) and steps < 20000:
            ln = self.lines[y]
            rng = range(cx, len(ln)) if fwd else range(cx, -1, -1)
            for k in rng:
                c = ln[k]
                if c == ch:
                    depth += 1
                elif c == want:
                    depth -= 1
                    if depth == 0:
                        return (y, k)
                steps += 1
            y += 1 if fwd else -1
            if 0 <= y < len(self.lines):
                cx = 0 if fwd else len(self.lines[y]) - 1
        return None

    # ---------- drawing ----------
    def draw(self):
        ui = self.ui
        scr = ui.scr
        scr.erase()
        H, W = scr.getmaxyx()
        if H < 8 or W < 40:
            ui.put(0, 0, "TERMINAL TOO SMALL")
            scr.refresh()
            return 1
        body = H - 3
        self.pal = make_palette(ui, self.opt("code_colors"))
        numbers = self.opt("code_numbers") == "ON"
        gut = (len(str(len(self.lines))) + 2) if numbers else 1
        area = W - gut - 1
        tw = self.tw
        line = self.lines[self.cy]
        vcol = len(line[:self.cx].expandtabs(tw))
        if self.cy < self.top:
            self.top = self.cy
        if self.cy >= self.top + body:
            self.top = self.cy - body + 1
        if vcol < self.left:
            self.left = vcol
        if vcol >= self.left + area:
            self.left = vcol - area + 1
        name = self.path or "(NEW FILE)"
        flag = " [MODIFIED]" if self.dirty else ""
        ui.put(0, 0, f" ROBCO EDIT  {name}{flag}".ljust(W - 1)[:W - 1], ui.rev)
        pos = f"LN {self.cy + 1}/{len(self.lines)}  COL {vcol + 1} "
        ui.put(0, W - len(pos) - 1, pos, ui.rev)
        match = self.find_match() if self.opt("code_match") == "ON" else None
        inside = self.block_state(self.top) if self.lang in ("c", "cpp") else False
        for i in range(body):
            idx = self.top + i
            if idx >= len(self.lines):
                break
            if numbers:
                ui.put(1 + i, 0, f"{idx + 1:>{gut - 1}} ", ui.dim | curses.A_DIM)
            text = self.lines[idx].expandtabs(tw)
            if self.lang in ("c", "cpp"):
                attrs, inside = self.shade_c(text, inside)
            else:
                attrs = self.shade(text)
            if match and match[0] == idx:
                mc = len(self.lines[idx][:match[1]].expandtabs(tw))
                if mc < len(attrs):
                    attrs[mc] = ui.rev
            for j, ch in enumerate(text[self.left:self.left + area]):
                try:
                    scr.addch(1 + i, gut + j, ch, attrs[self.left + j])
                except (curses.error, UnicodeEncodeError):
                    pass
        ui.put(H - 2, 1, self.msg, ui.rev if self.msg else ui.dim)
        ui.put(H - 1, 1, getattr(self, "help_line", None) or
               "F1=Help F2=Save F3=Quit F4=Goto F5=Find F6=Next F7=Undo F8=Orig ^K=Cut ^U=Paste", ui.dim)
        scr.move(1 + self.cy - self.top, gut + vcol - self.left)
        scr.refresh()
        return body

    # ---------- editing ----------
    def clamp_x(self):
        self.cx = min(self.want_x, len(self.lines[self.cy]))

    def insert(self, ch):
        ln = self.lines[self.cy]
        nxt = ln[self.cx] if self.cx < len(ln) else ""
        if self.opt("code_pair") == "ON" and len(ch) == 1:
            if ch in CLOSE + "\"'" and nxt == ch:          # typing the closer that is already there
                self.cx += 1
                self.want_x = self.cx
                return
            if ch in PAIRS and not (nxt.isalnum() or nxt == "_") and \
                    not (ch in "\"'" and self.cx > 0 and ln[self.cx - 1].isalnum()):
                self.snapshot("ins")
                self.lines[self.cy] = ln[:self.cx] + ch + PAIRS[ch] + ln[self.cx:]
                self.cx += 1
                self.want_x = self.cx
                return
        self.snapshot("ins")
        if ch == "}" and self.opt("code_indent") == "ON" and ln[:self.cx].strip() == "" and ln[:self.cx]:
            u = self.unit()                                # a lone } steps back one level
            before = ln[:self.cx]
            before = before[:-len(u)] if before.endswith(u) else before.rstrip(" \t")[:-1] if before else before
            ln = before + ln[self.cx:]
            self.cx = len(before)
        self.lines[self.cy] = ln[:self.cx] + ch + ln[self.cx:]
        self.cx += len(ch)
        self.want_x = self.cx

    def newline(self):
        self.snapshot("nl")
        ln = self.lines[self.cy]
        indent = re.match(r"\s*", ln[:self.cx]).group(0)
        before, after = ln[:self.cx], ln[self.cx:]
        extra = ""
        if self.opt("code_indent") == "ON":
            b = before.rstrip()
            if (self.lang in ("c", "cpp", "js", "json") and b.endswith(("{", "(", "["))) or \
               (self.lang == "py" and b.endswith(":")) or \
               (self.lang == "sh" and re.search(r"(\bthen|\bdo|\belse|\{)$", b)) or \
               (self.lang == "make" and b.endswith(":")):
                extra = self.unit()
        self.lines[self.cy] = before
        if extra and after.lstrip()[:1] in ("}", ")", "]") and self.lang != "py":
            # Enter between { and } : open a blank indented line and keep the } below it
            self.lines.insert(self.cy + 1, indent + extra)
            self.lines.insert(self.cy + 2, indent + after.lstrip())
            self.cy += 1
            self.cx = len(indent + extra)
        else:
            self.lines.insert(self.cy + 1, indent + extra + after)
            self.cy += 1
            self.cx = len(indent + extra)
        self.want_x = self.cx

    def backspace(self):
        if self.cx == 0 and self.cy == 0:
            return
        self.snapshot("del")
        if self.cx > 0:
            ln = self.lines[self.cy]
            if (self.opt("code_pair") == "ON" and self.cx < len(ln) and ln[self.cx - 1] in PAIRS
                    and ln[self.cx] == PAIRS[ln[self.cx - 1]]):
                self.lines[self.cy] = ln[:self.cx - 1] + ln[self.cx + 1:]     # delete both halves
            else:
                self.lines[self.cy] = ln[:self.cx - 1] + ln[self.cx:]
            self.cx -= 1
        else:
            prev = len(self.lines[self.cy - 1])
            self.lines[self.cy - 1] += self.lines.pop(self.cy)
            self.cy -= 1
            self.cx = prev
        self.want_x = self.cx

    def delete(self):
        ln = self.lines[self.cy]
        if self.cx < len(ln):
            self.snapshot("del")
            self.lines[self.cy] = ln[:self.cx] + ln[self.cx + 1:]
        elif self.cy < len(self.lines) - 1:
            self.snapshot("del")
            self.lines[self.cy] += self.lines.pop(self.cy + 1)

    def cut_line(self):
        self.snapshot("cut")
        self.clip = [self.lines.pop(self.cy)]
        if not self.lines:
            self.lines = [""]
        self.cy = min(self.cy, len(self.lines) - 1)
        self.cx = min(self.cx, len(self.lines[self.cy]))

    def paste(self):
        if not self.clip:
            self.msg = " CLIPBOARD EMPTY (CTRL+K CUTS A LINE) "
            return
        self.snapshot("paste")
        self.lines[self.cy:self.cy] = list(self.clip)
        self.cy += len(self.clip)

    def toggle_comment(self):
        mark = COMMENT.get(self.lang or "")
        if not mark:
            self.msg = " NO COMMENT STYLE FOR THIS FILE TYPE "
            return
        self.snapshot("comment")
        ln = self.lines[self.cy]
        m = re.match(r"(\s*)(.*)", ln)
        ind, rest = m.group(1), m.group(2)
        if rest.startswith(mark):
            rest = rest[len(mark):]
            rest = rest[1:] if rest.startswith(" ") else rest
            self.cx = max(len(ind), self.cx - (len(mark) + (1 if ln[len(ind) + len(mark):len(ind) + len(mark) + 1] == " " else 0)))
        else:
            rest = mark + " " + rest
            self.cx += len(mark) + 1
        self.lines[self.cy] = ind + rest
        self.cx = min(self.cx, len(self.lines[self.cy]))
        self.want_x = self.cx

    def dup_line(self):
        self.snapshot("dup")
        self.lines.insert(self.cy + 1, self.lines[self.cy])
        self.cy += 1
        self.clamp_x()

    def goto_line(self, line, col=0):
        """Jump to a 1-based line (used by the compiler-error keys)."""
        self.cy = max(0, min(len(self.lines) - 1, line - 1))
        self.cx = max(0, min(len(self.lines[self.cy]), col - 1 if col else 0))
        self.want_x = self.cx
        self.top = max(0, self.cy - 3)

    def find(self, prompt_first):
        if prompt_first:
            term = self.prompt("FIND ===> ", self.find_term)
            if not term:
                return
            self.find_term = term
        if not self.find_term:
            self.msg = " NOTHING TO FIND YET (F5) "
            return
        t = self.find_term.lower()
        n = len(self.lines)
        for step in range(n + 1):
            y = (self.cy + step) % n
            start = self.cx + 1 if step == 0 else 0
            hit = self.lines[y].lower().find(t, start)
            if hit >= 0:
                self.msg = " SEARCH WRAPPED " if y < self.cy else ""
                self.cy, self.cx = y, hit
                self.want_x = hit
                return
        self.msg = " NOT FOUND "

    def goto(self):
        raw = self.prompt("GO TO LINE ===> ")
        if raw and raw.strip().isdigit():
            self.cy = max(0, min(int(raw) - 1, len(self.lines) - 1))
            self.cx = 0
            self.want_x = 0

    def revert(self):
        """F8: put the text back to how it was when the file was opened (even if saved since)."""
        if self.lines == self.orig:
            self.msg = " ALREADY THE ORIGINAL TEXT "
            return
        if not self.ui.confirm("REVERT ALL CHANGES TO THE ORIGINAL?"):
            return
        self.snapshot("revert")          # so Undo can bring your edits back
        self.lines = list(self.orig)
        self.cy = min(self.cy, len(self.lines) - 1)
        self.cx = 0
        self.msg = " REVERTED - PRESS F2 TO SAVE IT TO THE FILE (F7 UNDOES THIS) "

    def run(self):
        ui = self.ui
        curses.raw()  # Ctrl+S / Ctrl+Q / Ctrl+Z reach us as keys instead of signals
        curses.curs_set(1)
        while True:
            body = self.draw()
            ch = ui.getwch()
            if ch == -1:
                continue
            if self.handle_key(ch, body):
                return

    def handle_key(self, ch, body):
        """One key press. Returns True when the editor should close."""
        self.msg = ""
        if isinstance(ch, str):
            c = ch
            if c == "\x13":
                self.save()
            elif c == "\x11":
                if not self.dirty or self.ask_save():
                    return True
            elif c == "\x06":
                self.find(True)
            elif c == "\x07":
                self.goto()
            elif c == "\x1a":
                self.do_undo()
            elif c == "\x0b":
                self.cut_line()
            elif c == "\x15":
                self.paste()
            elif c == "\x14":
                self.toggle_comment()
            elif c == "\x04":
                self.dup_line()
            elif c in ("\n", "\r"):
                self.newline()
            elif c in ("\x7f", "\b"):
                self.backspace()
            elif c == "\t":
                self.insert(self.unit())
            elif len(c) == 1 and c.isprintable():
                self.insert(c)
            return False
        if ch == curses.KEY_F1:
            self.help()
        elif ch == curses.KEY_F2:
            self.save()
        elif ch == curses.KEY_F3:
            if not self.dirty or self.ask_save():
                return True
        elif ch == curses.KEY_F4:
            self.goto()
        elif ch == curses.KEY_F5:
            self.find(True)
        elif ch == curses.KEY_F6:
            self.find(False)
        elif ch == curses.KEY_F7:
            self.do_undo()
        elif ch == curses.KEY_F8:
            self.revert()
        elif ch == curses.KEY_UP and self.cy > 0:
            self.cy -= 1
            self.clamp_x()
        elif ch == curses.KEY_DOWN and self.cy < len(self.lines) - 1:
            self.cy += 1
            self.clamp_x()
        elif ch == curses.KEY_LEFT:
            if self.cx > 0:
                self.cx -= 1
            elif self.cy > 0:
                self.cy -= 1
                self.cx = len(self.lines[self.cy])
            self.want_x = self.cx
        elif ch == curses.KEY_RIGHT:
            if self.cx < len(self.lines[self.cy]):
                self.cx += 1
            elif self.cy < len(self.lines) - 1:
                self.cy += 1
                self.cx = 0
            self.want_x = self.cx
        elif ch == curses.KEY_HOME:
            self.cx = self.want_x = 0
        elif ch == curses.KEY_END:
            self.cx = self.want_x = len(self.lines[self.cy])
        elif ch == curses.KEY_PPAGE:
            self.cy = max(0, self.cy - body)
            self.clamp_x()
        elif ch == curses.KEY_NPAGE:
            self.cy = min(len(self.lines) - 1, self.cy + body)
            self.clamp_x()
        elif ch == curses.KEY_BACKSPACE:
            self.backspace()
        elif ch == curses.KEY_DC:
            self.delete()
        elif ch == curses.KEY_RESIZE:
            ui.scr.clear()
        return False


def resolve(name):
    return os.path.abspath(os.path.expanduser(name))


def main(scr, path):
    ui = UI(scr)
    ed = Editor(ui, path)
    if path is None:
        name = ed.open_dialog()
        if not name:
            return
        ed.path = resolve(name)
        ed.lang = language(ed.path)
    while True:
        err = ed.load()
        if not err:
            break
        ui.notice(err)
        name = ed.open_dialog()
        if not name:
            return
        ed.path = resolve(name)
        ed.lang = language(ed.path)
    if ed.msg:
        ed.msg = ed.msg.rstrip() + " - F1 FOR HELP "
    ed.run()


if __name__ == "__main__":
    arg = resolve(sys.argv[1]) if len(sys.argv) > 1 else None
    try:
        curses.wrapper(main, arg)
    except KeyboardInterrupt:
        pass
