# SPDX-License-Identifier: MIT
# Phase N3 on the V1.3: the attention wire PG9 (P2-33) to the Pico W's GP8 (pin 11), with the
# companion's bench request ATTN_TEST (system 0x06). Nothing is written to the board's filesystems.
#   python3 tests/board_run.py tests/attn_v13.py
import sys
import time

import machine

sys.path.insert(0, "host")
from cclink import link as L  # noqa: E402

lk = L.default()
print("companion:", lk.hello()["firmware"])


def level(pulse=False):
    return lk.request(L.CH_SYS, 0x06, b"\x01" if pulse else b"\x00")[0]


fails = []
p = machine.Pin("G9", machine.Pin.OUT, value=0)
time.sleep_ms(2)
low = level()
p.value(1)
time.sleep_ms(2)
high = level()
print("host drives G9 low -> companion reads %d; high -> %d" % (low, high))
if (low, high) != (0, 1):
    fails.append("continuity")

edges = [0]


def irq(_):
    edges[0] += 1


p = machine.Pin("G9", machine.Pin.IN, machine.Pin.PULL_UP)
p.irq(trigger=machine.Pin.IRQ_FALLING, handler=irq, hard=True)
time.sleep_ms(5)
print("idle with the host pull-up: host reads %d, companion reads %d" % (p.value(), level()))
for _ in range(10):
    level(True)
    time.sleep_ms(20)
p.irq(handler=None)
print("10 pulses from the companion -> %d falling edges on the host" % edges[0])
if edges[0] != 10:
    fails.append("pulses")
print("attn_v13:", "PASS" if not fails else "FAIL %s" % fails)
