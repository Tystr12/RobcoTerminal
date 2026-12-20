#!/usr/bin/env python3
"""ROBCO lock screen. Type your account password to unlock.

After 3 wrong attempts the terminal locks out for a while (30 s, then 60 s, ...).
The password is checked with sudo (sudo -k -S -v) and never stored or logged by us.
Needs an account that is allowed to use sudo - the first user on Mint is.

Honest limits: this locks the ROBCO menu session on this console. It is not a
full security boundary - someone with physical access can still power-cycle the
machine, or switch to another console, where they must log in as usual.
"""
import curses
import getpass
import json
import os
import shutil
import signal
import subprocess
import sys
import time

from robco_ui import LOGO, UI, logo_frame, motd

MAX_TRIES = 3
STATE = os.path.expanduser("~/.config/robco/lock-state.json")


def load_state():
    """Failed attempts and lockout survive a restart of this screen, so killing it
    and starting it again does not give you three fresh tries."""
    try:
        with open(STATE) as f:
            d = json.load(f)
        return int(d.get("fails", 0)), int(d.get("lockouts", 0)), float(d.get("until", 0))
    except (OSError, ValueError, TypeError):
        return 0, 0, 0.0


def save_state(fails, lockouts, until):
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w") as f:
            json.dump({"fails": fails, "lockouts": lockouts, "until": until}, f)
    except OSError:
        pass


def clear_state():
    try:
        os.remove(STATE)
    except OSError:
        pass


def check_password(pw):
    """True if pw is the current user's password, according to sudo."""
    try:
        r = subprocess.run(["sudo", "-k", "-S", "-v", "-p", ""], input=pw + "\n",
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    subprocess.run(["sudo", "-k"], capture_output=True)  # forget the credential again
    return r.returncode == 0


def main(scr):
    ui = UI(scr, timeout=100, autolock=False)
    user = getpass.getuser().upper()
    buf = ""
    fails, lockouts, locked_until = load_state()
    msg = ""
    while True:
        scr.erase()
        H, W = scr.getmaxyx()
        now = time.time()
        locked = now < locked_until
        lines = ["ROBCO INDUSTRIES (TM) TERMLINK PROTOCOL", "",
                 f"USER: {user}", ""]
        if locked:
            lines += ["TERMINAL LOCKED", "",
                      f"PLEASE WAIT {int(locked_until - now) + 1} SECONDS"]
        else:
            lines += ["ENTER PASSWORD NOW", "",
                      "> " + "*" * len(buf) + "_",
                      "", f"{MAX_TRIES - fails} ATTEMPT(S) LEFT"]
        if msg:
            lines += ["", msg]
        y = max(0, (H - len(lines)) // 2)
        for i, line in enumerate(lines):
            x = max(0, (W - len(line)) // 2)
            attr = ui.rev if line in ("TERMINAL LOCKED",) else ui.attr
            ui.put(y + i, x, line, attr)
        # big "LOCKED" sign above, slowly blinking (about 1.4 s on, 0.8 s off)
        if H >= len(lines) + 12:
            sign = "L   O   C   K   E   D"
            bw = len(sign) + 8
            bx, by = max(0, (W - bw) // 2), y - 5
            if now % 2.2 < 1.4:
                ui.box(by, bx, 3, bw)
                ui.put(by + 1, bx + 4, sign, ui.attr | curses.A_BOLD)
            # the ROBCO logo below, with the same effect as the main menu (Settings -> Menu Logo)
            logo = logo_frame(ui.s.get("logo_fx", "TYPE"))
            if logo:
                ui.put(y + len(lines) + 2, max(0, (W - len(LOGO)) // 2), logo, ui.attr | curses.A_BOLD)
        if ui.s.get("motd", "ON") == "ON" and H >= len(lines) + 14:
            m = "MESSAGE OF THE DAY: " + motd()
            ui.put(H - 2, max(0, (W - len(m)) // 2), m[:W - 1], ui.dim)
        scr.refresh()
        ch = ui.getch()
        if ch == -1 or locked:
            continue
        msg = ""
        if ch in (10, 13, curses.KEY_ENTER):
            if not buf:
                continue
            ui.put(H - 1, 0, "CHECKING ...", ui.dim)
            scr.refresh()
            if check_password(buf):
                clear_state()
                return
            buf = ""
            fails += 1
            msg = "PASSWORD INCORRECT"
            if fails >= MAX_TRIES:
                lockouts += 1
                fails = 0
                locked_until = time.time() + 30 * lockouts
                msg = ""
            save_state(fails, lockouts, locked_until)
        elif ch in (curses.KEY_BACKSPACE, 127, 8):
            buf = buf[:-1]
        elif ch == 27:
            buf = ""
        elif 32 <= ch < 127 and len(buf) < 100:
            buf += chr(ch)
        elif ch == curses.KEY_RESIZE:
            scr.clear()


def can_lock():
    """Refuse to lock when we could not unlock again: no sudo, no sudo rights,
    or passwordless sudo (where any password would 'work')."""
    if not shutil.which("sudo"):
        return "THIS LOCK SCREEN NEEDS SUDO TO CHECK YOUR PASSWORD."
    groups = subprocess.run(["id", "-nG"], capture_output=True, text=True).stdout.split()
    if not {"sudo", "admin", "wheel"} & set(groups):
        return "YOUR ACCOUNT IS NOT ALLOWED TO USE SUDO, SO IT CANNOT CHECK THE PASSWORD."
    subprocess.run(["sudo", "-k"], capture_output=True)
    if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
        return "SUDO DOES NOT ASK FOR A PASSWORD ON THIS ACCOUNT, SO A LOCK WOULD BE EMPTY."
    return None


if __name__ == "__main__":
    problem = can_lock()
    if problem and "--auto" in sys.argv:
        sys.exit(2)  # automatic lock: do nothing, and tell the menu to stop trying
    if problem:
        print(problem)
        input("NOT LOCKED. PRESS ENTER")
        sys.exit(2)  # 2 = "cannot lock here" (any other non-zero code means a crash)
    # Ctrl+C / Ctrl+Z / Ctrl+\ must not get you out of the lock screen.
    for sig in (signal.SIGINT, signal.SIGTSTP, signal.SIGQUIT):
        signal.signal(sig, signal.SIG_IGN)
    curses.wrapper(main)
