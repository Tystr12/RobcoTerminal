#!/usr/bin/env python3
"""ROBCO CALC - a calculator with a paper tape.

Type a sum and press Enter:  2+3*4   (1500-200)/12   sqrt(2)   2^10   ans*3
Up/Down recall earlier sums.  F5 clears the tape.  F3 or Esc exits.
Functions: sqrt sin cos tan asin acos atan log (base 10) ln abs round floor ceil
Constants: pi e ans.  The tape is kept in ~/.config/robco/tape.json
"""
import ast
import curses
import json
import math
import operator
import os
import tempfile
import time

from robco_ui import UI

FILE = os.path.expanduser("~/.config/robco/tape.json")
BOX_W, BOX_H = 64, 26
KEEP = 300

BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
       ast.Mod: operator.mod, ast.Pow: operator.pow}
FUNCS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
         "asin": math.asin, "acos": math.acos, "atan": math.atan, "log": math.log10,
         "ln": math.log, "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil}


class CalcError(Exception):
    pass


def evaluate(text, ans=0):
    """Safe arithmetic only: numbers, + - * / // % **, brackets, the functions above."""
    text = text.replace("^", "**").replace("\u00d7", "*").replace("\u00f7", "/")
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except SyntaxError:
        raise CalcError("SYNTAX ERROR")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) \
                and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp) and type(n.op) in BIN:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > 1000 or abs(a) > 1e100):
                raise CalcError("NUMBER TOO BIG")
            return BIN[type(n.op)](a, b)
        if isinstance(n, ast.Name):
            if n.id == "pi":
                return math.pi
            if n.id == "e":
                return math.e
            if n.id == "ans":
                return ans
            raise CalcError(f"UNKNOWN: {n.id}")
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCS \
                and not n.keywords:
            return FUNCS[n.func.id](*[ev(a) for a in n.args])
        raise CalcError("NOT ALLOWED")

    try:
        v = ev(tree)
    except ZeroDivisionError:
        raise CalcError("DIVIDE BY ZERO")
    except (ValueError, OverflowError, TypeError):
        raise CalcError("MATH ERROR")
    if isinstance(v, complex):
        raise CalcError("MATH ERROR")
    return v


def fmt(v):
    if isinstance(v, int):
        return f"{v:,}".replace(",", " ")
    if v == int(v) and abs(v) < 1e15:
        return f"{int(v):,}".replace(",", " ")
    return f"{v:.10g}"


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            return [tuple(x) for x in json.load(f) if len(x) == 2]
    except (OSError, ValueError):
        return []


def save(tape):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(FILE), prefix=".tape-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(tape[-KEEP:], f)
    os.replace(tmp, FILE)


class Calc:
    def __init__(self, ui):
        self.ui = ui
        self.tape = load()          # (sum, result or error text)
        self.buf = ""
        self.hist = -1
        self.ans = 0
        self.typing = None          # result being "printed" right now: (text, chars shown)
        for s, r in reversed(self.tape):
            try:
                self.ans = float(r.replace(" ", ""))
                break
            except ValueError:
                continue

    def draw(self):
        ui = self.ui
        ui.scr.erase()
        pos = ui.center(BOX_H, BOX_W)
        if not pos:
            ui.scr.refresh()
            return
        y0, x0 = pos
        ui.box(y0, x0, BOX_H, BOX_W)
        ui.put(y0, x0 + 2, " CALC ")
        t = ui.clock()
        ui.put(y0, x0 + BOX_W - len(t) - 3, f" {t} ", ui.dim)
        rows = BOX_H - 6
        lines = []
        for s, r in self.tape:
            lines.append((s, r))
        shown = lines[-rows:]
        # the paper tape: sums on the left, results on the right
        for i, (s, r) in enumerate(shown):
            y = y0 + 1 + (rows - len(shown)) + i
            err = r.startswith("?")
            ui.put(y, x0 + 3, s[:BOX_W - 20], ui.dim)
            if i == len(shown) - 1 and self.typing:
                r = r[:self.typing]
            ui.put(y, x0 + BOX_W - 3 - len(r), r, ui.rev if err else ui.attr)
        ui.rule(y0 + BOX_H - 5, x0, BOX_W)
        ui.put(y0 + BOX_H - 4, x0 + 3, "ANS " + fmt(self.ans), ui.dim)
        cur = "_" if int(time.time() * 2) % 2 == 0 else " "
        ui.put(y0 + BOX_H - 3, x0 + 3, ("> " + self.buf[-(BOX_W - 10):] + cur).ljust(BOX_W - 6), ui.rev)
        ui.put(y0 + BOX_H - 2, x0 + 3, "Enter=Calc Up/Down=Recall F5=Clear tape F3=Exit   2^10 sqrt(2) ans*3",
               ui.dim)
        ui.scr.refresh()

    def enter(self):
        expr = self.buf.strip()
        if not expr:
            return
        try:
            v = evaluate(expr, self.ans)
            res = fmt(v)
            self.ans = v
        except CalcError as e:
            res = "? " + str(e)
        self.tape.append((expr, res))
        save(self.tape)
        self.buf, self.hist = "", -1
        # "print" the result a character at a time (follows Settings > Menu Effect)
        if self.ui.s.get("menu_fx", "ON") == "ON":
            for n in range(1, len(res) + 1):
                self.typing = n
                self.draw()
                time.sleep(0.035)
        self.typing = None

    def recall(self, step):
        sums = [s for s, _ in self.tape]
        if not sums:
            return
        self.hist = max(-1, min(len(sums) - 1, self.hist + step))
        self.buf = "" if self.hist < 0 else sums[-1 - self.hist]

    def run(self):
        ui = self.ui
        ui.scr.timeout(250)
        while True:
            self.draw()
            ch = ui.getwch()
            if ch == -1:
                continue
            if isinstance(ch, str):
                if ch in ("\n", "\r"):
                    self.enter()
                elif ch in ("\x7f", "\b"):
                    self.buf = self.buf[:-1]
                elif ch == "\x1b":
                    return
                elif ch.isprintable() and len(self.buf) < 200:
                    self.buf += ch
                continue
            if ch == curses.KEY_F3:
                return
            elif ch == curses.KEY_ENTER:
                self.enter()
            elif ch == curses.KEY_BACKSPACE:
                self.buf = self.buf[:-1]
            elif ch == curses.KEY_UP:
                self.recall(1)
            elif ch == curses.KEY_DOWN:
                self.recall(-1)
            elif ch == curses.KEY_F5:
                if ui.confirm("CLEAR THE WHOLE TAPE?"):
                    self.tape = []
                    save(self.tape)
            elif ch == curses.KEY_RESIZE:
                ui.scr.clear()


def main(scr):
    Calc(UI(scr, timeout=250)).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
