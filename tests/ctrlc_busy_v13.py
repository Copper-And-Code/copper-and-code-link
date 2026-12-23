# SPDX-License-Identifier: MIT
# Phase N3 on the V1.3: Ctrl-C from the Bluetooth keyboard while the program is busy and does not
# read the link: only the attention wire (PG9 <- GP8) can stop it. Each busy round lasts 10 s;
# the owner presses Ctrl-C once per round. Nothing is written to the board's filesystems.
#   python3 tests/board_run.py tests/ctrlc_busy_v13.py --set ROUNDS=10 --timeout 300
import sys
import time

sys.path.insert(0, "host")
from cclink import input as I  # noqa: E402
from cclink import link as L  # noqa: E402

ROUNDS = int(globals().get("ROUNDS", 10))
lk = L.default()
print("companion:", lk.hello()["firmware"])
I.start(text=True, attn_pin="G9")
print("connected:", [(d[0], d[3]) for d in I.devices()])
stopped = double = 0
for r in range(ROUNDS):
    print("round %d: busy for 10 s, press Ctrl-C" % (r + 1))
    t0 = time.ticks_ms()
    try:
        x = 0
        while time.ticks_diff(time.ticks_ms(), t0) < 10000:
            for i in range(1000):  # pure computation, no link reads
                x += i * i
        print("  not stopped")
    except KeyboardInterrupt:
        stopped += 1
        print("  stopped after %d ms (pulses so far %d)" % (time.ticks_diff(time.ticks_ms(), t0), I.attn_pulses[0]))
    # the 0x03 that follows the pulse must not raise a second time
    try:
        t1 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t1) < 1500:
            I.poll()
            time.sleep_ms(5)
    except KeyboardInterrupt:
        double += 1
        print("  second KeyboardInterrupt (the byte after the pulse)")
st = lk.stats()
print("rounds %d, stopped %d, double %d, pulses %d, text ring %d, crc %d cobs %d" % (
    ROUNDS, stopped, double, I.attn_pulses[0], I.text_available(), st["crc"], st["cobs"]))
I.stop()
print("ctrlc_busy_v13:", "PASS" if stopped == ROUNDS and double == 0 else "FAIL")
