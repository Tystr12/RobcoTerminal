#!/usr/bin/env python3
"""ROBCO boot sequence: a fake power-on self test (POST) with REAL numbers from
this machine - CPU, memory, disks, network, battery. Press any key to skip.
Turn it off in Settings (Boot Sequence) or just delete the line in ~/.zprofile.
"""
import glob
import json
import os
import select
import sys
import time

GREEN = "\033[32;1m"
DIM = "\033[32m"
RESET = "\033[0m"
SETTINGS = os.path.expanduser("~/.config/robco/setup.json")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from robco_ui import bar_text, load_settings, motd  # noqa: E402

CFG = load_settings()
STYLE = CFG.get("bar_style", "HASH")


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def enabled():
    try:
        with open(SETTINGS) as f:
            return json.load(f).get("boot_seq", "ON") != "OFF"
    except (OSError, ValueError):
        return True


class Skip(Exception):
    pass


def pause(seconds):
    """Sleep, but return early by raising Skip if a key is pressed."""
    if select.select([sys.stdin], [], [], seconds)[0]:
        os.read(sys.stdin.fileno(), 64)
        raise Skip


def say(text, delay=0.02, end="\n"):
    for ch in text:
        sys.stdout.write(ch)
        sys.stdout.flush()
        pause(delay)
    sys.stdout.write(end)
    sys.stdout.flush()


def facts():
    cpu, cores = "UNKNOWN PROCESSOR", 0
    for line in read("/proc/cpuinfo").splitlines():
        if line.startswith("model name") and cpu == "UNKNOWN PROCESSOR":
            cpu = line.split(":", 1)[1].strip()
        if line.startswith("processor"):
            cores += 1
    mem_kb = 0
    for line in read("/proc/meminfo").splitlines():
        if line.startswith("MemTotal"):
            mem_kb = int(line.split()[1])
    disks = []
    for d in sorted(glob.glob("/sys/block/*")):
        name = os.path.basename(d)
        if name.startswith(("loop", "ram", "zram", "sr", "dm-")):
            continue
        sectors = read(d + "/size", "0")
        gb = int(sectors) * 512 / 1e9 if sectors.isdigit() else 0
        disks.append((name, gb))
    nics = []
    for n in sorted(glob.glob("/sys/class/net/*")):
        name = os.path.basename(n)
        if name != "lo":
            nics.append((name, read(n + "/operstate", "unknown")))
    bat = ""
    for b in glob.glob("/sys/class/power_supply/BAT*"):
        bat = f"{read(b + '/capacity', '?')}% {read(b + '/status', '').upper()}"
        break
    return cpu, cores, mem_kb, disks, nics, bat


def run():
    cpu, cores, mem_kb, disks, nics, bat = facts()
    user = os.environ.get("USER", "USER").upper()
    sys.stdout.write("\033[2J\033[H" + GREEN)
    say("ROBCO INDUSTRIES (TM) TERMLINK PROTOCOL", 0.015)
    say("COPYRIGHT 2075-2077 ROBCO INDUSTRIES", 0.01)
    say(f"-SERVER {os.uname().nodename.upper()}-", 0.01)
    print()
    say(f"UNIFIED OPERATING SYSTEM  KERNEL {os.uname().release}", 0.01)
    pause(0.3)
    say(f"PROCESSOR . . . . {cpu.upper()}  ({cores} THREADS)", 0.005)
    pause(0.2)
    total = max(mem_kb, 1)
    step = max(total // 40, 1)
    for done in range(0, total + step, step):
        sys.stdout.write(f"\rMEMORY TEST . . . {min(done, total):>10} KB  "
                         + bar_text(min(done, total) / total, 20, STYLE))
        sys.stdout.flush()
        pause(0.03)
    say(f"\rMEMORY TEST . . . {total:>10} KB  " + bar_text(1.0, 20, STYLE) + f"  {DIM}OK{GREEN}")
    pause(0.2)
    for name, gb in disks:
        say(f"STORAGE  {name.upper():<10} {gb:>7.0f} GB   ", 0.005, end="")
        pause(0.3)
        say(f"{DIM}ONLINE{GREEN}", 0.01)
    for name, state in nics:
        say(f"NETWORK  {name.upper():<10} {state.upper():<8}", 0.005, end="")
        pause(0.25)
        say(f"{DIM}DETECTED{GREEN}", 0.01)
    if bat:
        say(f"POWER    BATTERY    {bat}", 0.005)
    pause(0.3)
    print()
    for item in ("LOADING TERMLINK PROTOCOL", "MOUNTING USER PROFILE " + user, "STARTING MAIN MENU"):
        say(item + " . . . ", 0.01, end="")
        pause(0.35)
        say(f"{DIM}OK{GREEN}", 0.01)
    if CFG.get("motd", "ON") == "ON":
        print()
        say("MESSAGE OF THE DAY: " + motd(), 0.01)
    pause(0.6)


def main():
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or not enabled():
        return
    import termios
    import tty
    old = termios.tcgetattr(sys.stdin)
    try:
        tty.setcbreak(sys.stdin.fileno())
        run()
    except (Skip, KeyboardInterrupt):
        pass
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)
        sys.stdout.write(RESET + "\033[2J\033[H")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
