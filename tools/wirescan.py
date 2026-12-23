#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Find where the four link pins of the V1.3 land on the Pico W: which wires are right, open or
# swapped. For the time of the scan the Pico runs the firmware of tools/wirescan-pico (its
# "~gpio N z|0|1" command) in place of the companion's. Each STM pin is driven high in turn (the
# others are inputs with pull-down) and every safe Pico GPIO is read; then each Pico GPIO is
# driven high in turn and the STM pins are read. GP23-25 (CYW43) and GP16-17 are left alone.
#   python3 tools/wirescan.py [--pico /dev/ttyACM0] [--stm /dev/ttyUSB0]
import argparse
import os
import sys
import time

import serial

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from v13 import V13  # noqa: E402

EXPECT = {"D5": 5, "A3": 4, "D4": 6, "D3": 7}  # PD5->GP5, PA3<-GP4, PD4->GP6, PD3<-GP7
GP = [g for g in range(29) if g not in (16, 17, 23, 24, 25)]  # 16/17: the bridge's own UART

ap = argparse.ArgumentParser()
ap.add_argument("--pico", default="/dev/ttyACM0")
ap.add_argument("--stm", default="/dev/ttyUSB0")
a = ap.parse_args()
pico = serial.Serial(a.pico, 115200, timeout=0.3)


def pc(c):
    pico.reset_input_buffer()
    pico.write(c.encode() + b"\r\n")
    time.sleep(0.06)
    return pico.read(512).decode(errors="replace").strip()


pc("~pins 16 17")  # keep the bridge's own UART off GP0-7
stm = V13(a.stm)
stm.run("from machine import Pin\nN=('D5','A3','D4','D3')\nP={n:Pin(n,Pin.IN,Pin.PULL_DOWN) for n in N}")


def levels():
    return {g: pc("~gpio %d z" % g).split("in=")[-1] for g in GP}


base = levels()
found = {}
for n in EXPECT:
    stm.run("P[%r]=Pin(%r,Pin.OUT,value=1)" % (n, n))
    lv = levels()
    stm.run("P[%r]=Pin(%r,Pin.IN,Pin.PULL_DOWN)" % (n, n))
    found[n] = [g for g in GP if lv[g] != base[g] and g != 1]
back = {}
for g in GP:
    if base[g] == "1" or g == 1:
        continue
    pc("~gpio %d 1" % g)
    r = stm.run("print([n for n in N if P[n].value()])")
    pc("~gpio %d z" % g)
    if r not in ("[]", ""):
        back[g] = r
stm.close()
ok = True
for n, g in EXPECT.items():
    seen = found[n]
    good = seen == [g] and repr([n]) in back.get(g, "")
    ok &= good
    print("%-4s P%s <-> GP%d: %s (STM high -> GP%s; GP%d high -> STM %s)" % (
        "OK" if good else "BAD", n, g, "connected" if good else "NOT as expected",
        seen, g, back.get(g, "[]")))
extra = {g: r for g, r in back.items() if g not in EXPECT.values()}
if extra:
    ok = False
    print("BAD  unexpected: %r" % extra)
print("wirescan:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
