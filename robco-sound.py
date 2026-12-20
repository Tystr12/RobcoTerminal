#!/usr/bin/env python3
"""ROBCO sound engine: one audio stream that stays open, with key sounds mixed in.

The screens used to start a new player (pw-play) for every key, which opened and
closed the sound chip many times a second. Some laptop sound chips (Intel SOF)
lock up under that. This engine opens ONE stream and keeps it open, writing
silence between sounds, so the chip only ever sees a single steady stream.

The screens send it tiny messages over a local socket ("MODEL M|click").
It starts itself on the first key press and quits after 10 idle minutes,
or when a screen sends "quit" (the main menu does that before the desktop starts).
"""
import array
import math
import os
import random
import select
import socket
import subprocess
import sys
import time

RATE = 48000                  # the sound server's own rate, so nothing is resampled
CHUNK = RATE // 50            # 20 ms of audio per write
LEAD = 0.06                   # keep about 60 ms queued ahead of the speaker
IDLE_EXIT = 600               # quit after 10 minutes with no sounds
VOLUME = 30000

PLAYERS = [
    ["pacat", "--playback", "--format=s16le", f"--rate={RATE}", "--channels=1",
     "--latency-msec=60", "--client-name=ROBCO", "--stream-name=Key sounds"],
    ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", "1"],
]


def sock_path():
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return os.path.join(base, f"robco-sound-{os.getuid()}.sock")


def synth(params):
    """Same recipe as the old WAV files, made at 48 kHz."""
    p = params
    rnd = random.Random(7)
    out = array.array("h")
    for i in range(int(RATE * p["dur"])):
        t = i / RATE
        v = 0.0
        if "noise" in p:
            v += rnd.uniform(-1, 1) * p["noise"][0] * math.exp(-t * p["noise"][1])
        for part in ("ping", "thump", "bell"):
            if part in p:
                f, amp, dec = p[part]
                v += math.sin(2 * math.pi * f * t) * amp * math.exp(-t * dec)
        v = max(-1.0, min(1.0, v))
        out.append(int(v * VOLUME))
    # short fade-out so no sound ends on a click of its own
    n = min(len(out), RATE // 200)
    for k in range(n):
        out[len(out) - n + k] = int(out[len(out) - n + k] * (n - k) / n)
    return out


class Engine:
    def __init__(self, params):
        self.params = params
        self.cache = {}
        self.voices = []          # [samples, position]
        self.proc = None
        self.fd = None
        self.next_try = 0.0
        self.stall = None
        self.silence = array.array("h", bytes(CHUNK * 2)).tobytes()

    def sound(self, style, kind):
        key = (style, kind)
        if key not in self.cache:
            p = self.params.get(style, {}).get(kind)
            if not p:
                return None
            self.cache[key] = synth(p)
        return self.cache[key]

    def start_player(self, now):
        if now < self.next_try:
            return
        self.next_try = now + 3          # audio not up yet (just logged in)? try again in 3 s
        for cmd in PLAYERS:
            try:
                p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
            except OSError:
                continue
            time.sleep(0.3)
            if p.poll() is not None:     # refused (no sound server yet): next player
                continue
            self.proc, self.fd = p, p.stdin.fileno()
            os.set_blocking(self.fd, False)
            self.stall = None
            return

    def stop_player(self):
        if self.proc:
            try:
                self.proc.kill()
                self.proc.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.proc = self.fd = None

    def mix(self):
        if not self.voices:
            return self.silence
        buf = [0] * CHUNK
        alive = []
        for v in self.voices:
            s, pos = v
            n = min(CHUNK, len(s) - pos)
            for i in range(n):
                buf[i] += s[pos + i]
            v[1] = pos + n
            if v[1] < len(s):
                alive.append(v)
        self.voices = alive
        return array.array("h", (max(-32767, min(32767, x)) for x in buf)).tobytes()

    def write(self, data, now):
        if self.proc is None or self.proc.poll() is not None:
            self.stop_player()
            self.voices = []             # no speaker: drop sounds, never queue them up
            self.start_player(now)
            return
        try:
            os.write(self.fd, data)
            self.stall = None
        except BlockingIOError:
            # the player is not taking audio. Drop this chunk; if it stays stuck, restart it.
            if self.stall is None:
                self.stall = now
            elif now - self.stall > 3:
                self.stop_player()
        except OSError:
            self.stop_player()


def main():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from robco_ui import PARAMS
    except Exception:
        return
    path = sock_path()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        srv.bind(path)
    except OSError:
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            probe.connect(path)
            probe.send(b"ping")
            return                       # another engine is already running
        except OSError:
            os.unlink(path)              # left over from a crash
            srv.bind(path)
    eng = Engine(PARAMS)
    last_msg = time.monotonic()
    written = time.monotonic()
    try:
        eng.start_player(time.monotonic())
        while True:
            now = time.monotonic()
            if written < now:            # fell behind (or just started): no catch-up burst
                written = now
            while written < now + LEAD:
                eng.write(eng.mix(), now)
                written += CHUNK / RATE
            wait = max(0.002, written - LEAD - time.monotonic())
            r, _, _ = select.select([srv], [], [], wait)
            if r:
                try:
                    msg = srv.recv(256).decode("utf-8", "replace")
                except OSError:
                    msg = ""
                if msg == "quit":
                    break
                if msg and msg != "ping":
                    last_msg = time.monotonic()
                    style, _, kind = msg.partition("|")
                    s = eng.sound(style, kind)
                    if s is not None and eng.proc is not None:
                        if len(eng.voices) >= 4:  # never stack more than a few at once
                            eng.voices.pop(0)
                        eng.voices.append([s, 0])
            if time.monotonic() - last_msg > IDLE_EXIT:
                break
    finally:
        eng.stop_player()
        try:
            os.unlink(path)
        except OSError:
            pass


if __name__ == "__main__":
    main()
