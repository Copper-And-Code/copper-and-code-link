# SPDX-License-Identifier: MIT
# Phase N3 on the V1.3: the events of a real Bluetooth keyboard and gamepad through the
# companion, printed as they arrive. Nothing is written to the board's filesystems.
#   python3 tests/board_run.py tests/input_v13.py --set DURATION=180 --timeout 240
# --set ATTN=G9 also uses the attention wire (PG9 = P2-33 to the Pico's GP8).
import sys
import time

sys.path.insert(0, "host")  # board_run: cwd /ram, the module in /ram/host
from cclink import input as I  # noqa: E402
from cclink import link as L  # noqa: E402

DURATION = int(globals().get("DURATION", 120))
ATTN = globals().get("ATTN") or None
LOG = int(globals().get("LOG", 0))
XTERM = int(globals().get("XTERM", 0))
# 1: accept new devices during the run. Off by default: with the inquiry on, the stored keyboard
# did not reconnect for 4 minutes, and did 2 minutes after it stopped (12-03)
PAIR_NEW = int(globals().get("PAIR", 0))  # 1: the full xterm key sequences (INPUT_MODE bit 4)  # 1: print the companion's debug log (LOG_READ)
lt = [0, ""]
lk = L.default()
info = lk.hello()
print("companion:", info["firmware"], "caps", hex(info["caps"]))

KIND = {1: "keyboard", 2: "gamepad"}
PAIR = {0: "stopped", 1: "accepting new devices", 2: "keyboard asks the PIN (Pico LED on): type 0000 and Enter on it",
        3: "paired", 4: "failed"}


def mac(a):
    return ":".join("%02x" % b for b in a) if a else "-"


I.on_device = lambda k, c, a, n: print("DEVICE", KIND.get(k, k), "connected" if c else "gone", mac(a), repr(n))
I.on_pairing = lambda s, a: print("PAIRING", PAIR.get(s, s), mac(a))
I.on_keys = lambda m, k: print("KEYS mods=%02x" % m, " ".join("%02x" % x for x in k))
last_pad = [None, 0]


def on_pad(s):
    now = time.ticks_ms()
    digital = last_pad[0] is None or s[:3] != last_pad[0][:3]
    if digital or time.ticks_diff(now, last_pad[1]) > 250:
        print("PAD dpad=%x buttons=%04x misc=%x x=%d y=%d rx=%d ry=%d brake=%d throttle=%d" % s)
        last_pad[0], last_pad[1] = s, now


I.on_pad = on_pad
if ATTN:
    import machine

    p = machine.Pin(ATTN, machine.Pin.IN, machine.Pin.PULL_UP)
    print("attention wire %s idle level (pull-up): %d" % (ATTN, p.value()))
    p = machine.Pin(ATTN, machine.Pin.IN, machine.Pin.PULL_DOWN)
    time.sleep_ms(2)
    print("attention wire %s with pull-down: %d (the Pico's GP8 has no pull: 0 expected)" % (ATTN, p.value()))
print("layout:", I.start(text=True, keys=True, pad=True, attn_pin=ATTN, xterm=bool(XTERM)))
print("connected now:", I.devices())
if PAIR_NEW:
    I.pair(DURATION if DURATION < 255 else 255)
buf = bytearray(64)
t0 = time.ticks_ms()
nt = 0
st0 = lk.stats()
nc = 0
while time.ticks_diff(time.ticks_ms(), t0) < DURATION * 1000:
    try:
        I.poll()
        n = I.read_text(buf)
        if n:
            nt += n
            print("TEXT", repr(bytes(buf[:n])))
        if LOG and time.ticks_diff(time.ticks_ms(), lt[0]) > 300:
            lt[0] = time.ticks_ms()
            r = lk.request(L.CH_SYS, 0x05)
            if r:
                part = lt[1] + bytes(r).decode("utf-8", "replace")
                lines = part.split("\n")
                lt[1] = lines.pop()  # an unfinished line waits for the rest
                for line in lines:
                    if line.strip():
                        print("LOG", line)
        time.sleep_ms(5)
    except KeyboardInterrupt:
        nc += 1
        print("CTRL-C -> KeyboardInterrupt", nc)
st = lk.stats()
print("attention pulses %d" % I.attn_pulses[0])
print("Ctrl-C %d; text bytes %d, dropped %d; frame errors crc %d cobs %d dropped %d; companion heap %d" % (
    nc, nt, I.dropped[0], st["crc"] - st0["crc"], st["cobs"] - st0["cobs"], st["dropped"] - st0["dropped"],
    st["heap_free"]))
I.stop()
print("input_v13: done")
