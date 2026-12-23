#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Path B: the ESP32-4848S040 from a reset, with what it runs at power-on (its launcher and
# application, the frozen blehid and pointer): does the bonded mouse come back, does the
# cursor show. Runs on the PC: it resets the board through its CH340 (EN on RTS), waits for the
# application, then asks the normal REPL for the state once a second. Nothing is stopped.
#   python3 tests/poweron_esp32.py [A|B] [seconds of polling]      (port /dev/ttyUSB1)
# A: a green box on the screen tells the owner when to move the mouse, with the count of the
#    reports; it is removed at the end.
# B: no box: the owner moves the mouse from the reset on (it connects while the application
#    starts; ESP-IDF's "ACL buf alloc failed" lines are counted).
# Read the Q lines: connected, mouse moves, cursor shown, connections, devices held, callbacks
# lost, attempt in progress. The launcher prints the WiFi network's name: it is not shown.
import sys
import time
import serial

mode = sys.argv[1] if len(sys.argv) > 1 else "A"
poll_s = int(sys.argv[2]) if len(sys.argv) > 2 else 40
SETUP = ("import blehid,time,lvgl as lv;from blehid import input as I;import cclink.pointer as P\r\n",
         "def q():print('Q',[d[2] for d in blehid.devices()],I.mouse_moves(),P._st['shown'],len(blehid._conns),"
         "blehid._hold,I.lost[0],blehid._st['connecting'] is not None)\r\n", "\r\n",
         "def u():L.set_text('MOVE THE MOUSE NOW\\nreports: %d'%I.mouse_moves());q()\r\n", "\r\n")
BOX = ("L=lv.label(lv.layer_top());L.set_style_bg_color(lv.color_hex(0x1B8A3A),0);L.set_style_bg_opa(255,0)\r\n",
       "L.set_style_text_color(lv.color_hex(0xFFFFFF),0);L.set_style_pad_all(14,0)\r\n",
       "f=getattr(lv,'font_montserrat_28',None) or getattr(lv,'font_montserrat_24',None)\r\n",
       "f and L.set_style_text_font(f,0)\r\n",
       "L.set_text('MOVE THE MOUSE NOW');L.center()\r\n")
s = serial.Serial()
s.port, s.baudrate, s.timeout = "/dev/ttyUSB1", 115200, 0.1
s.dtr, s.rts = False, False
s.open()
s.rts = True  # EN low
time.sleep(0.2)
s.rts = False
t0 = time.time()
acl = [0, 0]
ready = [None]
last = [None, 0]


def show(buf):
    for line in buf.decode(errors="replace").splitlines():
        t = time.time() - t0
        if "ACL buf alloc failed" in line or "Free ACL mbufs" in line or "MBUF alloc stuck" in line:
            if not acl[0]:
                print("%5.1f first 'ACL buf alloc failed'" % t)
            acl[0] += 1
            acl[1] = t
        elif "connected to" in line and "cac_settings" in line:  # the network's name: not shown
            print("%5.1f (the launcher's WiFi line: joined)" % t)
        elif line.startswith("Q "):
            if line != last[0] or t - last[1] > 8:
                last[0], last[1] = line, t
                print("%5.1f %s" % (t, line[:200]))
        elif line.strip() and line.strip() not in (">>>", "...", ">>> q()", "q()", ">>> u()", "u()") and not line.startswith(
                ("load:", "SPIWP", "mode:", "Build:", "ESP-ROM", ">>> import", ">>> def q", "... ", ">>> L", ">>> f",
                 "import blehid", "def q", "def u", "L.", "L=", "f=", "f and")):
            if "LMS_APP_READY" in line:
                ready[0] = t
            print("%5.1f %s" % (t, line[:200]))


def read_for(sec):
    end = time.time() + sec
    buf = b""
    while time.time() < end:
        buf += s.read(4096)
    show(buf)


while ready[0] is None and time.time() - t0 < 45:
    read_for(0.5)
read_for(6)  # the application settles
for line in SETUP:
    s.write(line.encode())
    read_for(0.4)
s.write(b"q()\r\n")
read_for(1)
if mode == "A":
    for line in BOX:
        s.write(line.encode())
        read_for(0.3)
    print("%5.1f the box is on the screen: the owner moves the mouse" % (time.time() - t0))
for i in range(poll_s):
    s.write(b"u()\r\n" if mode == "A" else b"q()\r\n")
    read_for(1)
if mode == "A":
    s.write(b"L.delete()\r\n")
    read_for(0.5)
print("%5.1f end; 'ACL buf alloc failed' lines: %d, the last at %.1f" % (time.time() - t0, acl[0], acl[1]))
print("columns of Q: connected, mouse moves, cursor shown, connections, hold, callbacks lost, attempt in progress")
s.close()
