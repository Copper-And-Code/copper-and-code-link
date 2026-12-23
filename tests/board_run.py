#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Run a test on the STM32H7_CORE V1.3 with the host module, from RAM: a littlefs in RAM is
# mounted at /ram, host/ and the test are copied there; /flash and /sd are not touched.
# The companion side is the real one, or sim/companion_sim.py --serial through a UART<->USB bridge.
#
#   python3 tests/board_run.py tests/test_host.py [--port /dev/ttyUSB0] [--timeout 300]
#
# The V1.3 CH340 has DTR on BOOT0 and RTS on NRST: open with DTR=1 RTS=0 (each open resets).
import argparse
import os
import sys
import time

import serial

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
# --board esp32: the ESP32-4848S040 (path B, BLE straight on the board): its own CH340 with DTR
# on IO0 (held low it would start the ROM loader), no companion, the blehid package
ESP32_FILES = ["host/blehid/__init__.py", "host/blehid/hidmap.py", "host/blehid/input.py",
               "host/blehid/keytext.py",
               "host/cclink/__init__.py", "host/cclink/pointer.py"]
# every module of the host: a test runs the working tree's copy, never the frozen one
FILES = ["host/cclink/__init__.py", "host/cclink/frame.py", "host/cclink/link.py",
         "host/cclink/sock.py", "host/cclink/wlan.py", "host/cclink/mdns.py", "host/cclink/input.py",
         "host/cclink/tls.py", "host/cclink/bt.py", "host/cclink/pointer.py",
         "host/app/socket.py", "host/app/network.py", "host/app/ssl.py", "host/app/tls.py"]

RAMFS = """
import vfs, os, sys
class _RAMBD:
    def __init__(s, n): s.d = bytearray(n * 512)
    def readblocks(s, b, buf, o=0): a = b * 512 + o; buf[:] = s.d[a:a + len(buf)]
    def writeblocks(s, b, buf, o=None):
        a = b * 512 + (o or 0); s.d[a:a + len(buf)] = buf
    def ioctl(s, op, arg):
        if op == 4: return len(s.d) // 512
        if op == 5: return 512
        if op == 6: return 0
try:
    os.chdir("/")  # the board was not reset (its own USB): the disk of the test before is still there
    vfs.umount("/ram")
except OSError:
    pass
_bd = _RAMBD(1024)
vfs.VfsLfs2.mkfs(_bd)
vfs.mount(vfs.VfsLfs2(_bd), "/ram")
for d in ("/ram/host", "/ram/host/cclink", "/ram/host/app", "/ram/tests"):
    os.mkdir(d)
"""
# V13LINK starts the keyboard console at boot with the frozen cclink: drop it, so the test
# imports the copy in /ram (the one being tested) and installs its own terminal
DROP_BOOT = """
_m = sys.modules.get("cclink.input")
if _m:
    os.dupterm(None, 2)
    if _m._pin[0]:
        _m._pin[0].irq(handler=None)
_m = sys.modules.get("cclink.link")
if _m and _m._default:
    # What the firmware left running still holds the frozen link (the mouse pointer of
    # display_driver polls it from LVGL's timer): it reads the same UART as the test's own link
    # and would take its bytes (2026-12-04: a 100 KB echo lost a frame). It reads no more.
    _m._default.up = False
    _m._default.poll = lambda ms=0: False
    _m._default.keepalive = lambda: None
for _k in [k for k in sys.modules if k == "cclink" or k.startswith("cclink.")]:
    del sys.modules[_k]
"""
# The 4848S040's display_driver imports the frozen blehid and, with a device bonded, turns BLE
# on: stop it and drop it, so the test imports the copy in /ram and is alone on the radio.
# display_driver is imported here first: a launcher that joins the WiFi before it shows anything
# has not got to it when it is interrupted, and the test's own import would then start the
# frozen blehid in the middle of the test (2026-12-04: its looks and its direct attempts under
# a test of the bluetooth module, whose scans were refused while an attempt was on).
DROP_BOOT_ESP32 = """
try:
    import display_driver
except Exception as _e:
    print("board_run: display_driver:", repr(_e))
_m = sys.modules.get("blehid")
if _m:
    try:
        _m.stop()
    except Exception as _e:
        print("board_run: the frozen blehid.stop():", repr(_e))
for _k in [k for k in sys.modules if k.split(".")[0] in ("blehid", "cclink")]:
    del sys.modules[_k]
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("test")
    ap.add_argument("--board", choices=("v13", "esp32"), default="v13")
    ap.add_argument("--port", help="default /dev/ttyUSB0 (v13), /dev/ttyUSB1 (esp32)")
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--pre", help="a file run on the board first, never printed (wifi_cfg.py)")
    ap.add_argument("--set", action="append", default=[], help="NAME=VALUE, a string global")
    ap.add_argument("--extra", action="append", default=[],
                    help="SRC=DEST: one more file, copied to /ram/DEST (an application's modules; "
                    "with the DEST of a host module, another version of it)")
    ap.add_argument("--keep-boot", action="store_true",
                    help="keep what the firmware started at boot (V13LINK: the keyboard console; "
                    "4848S040: the frozen blehid)")
    ap.add_argument("--drive", help="a host-side file run after the test with the open port `s` "
                    "in the normal REPL (interactive bench sessions)")
    ap.add_argument("--watch", type=float, default=0,
                    help="seconds: after the test, stay in the normal REPL and print what it shows")
    a = ap.parse_args()

    esp32 = a.board == "esp32"
    s = serial.Serial()
    s.port = a.port or ("/dev/ttyUSB1" if esp32 else "/dev/ttyUSB0")
    s.baudrate, s.timeout = 115200, 0.2
    s.dtr, s.rts = not esp32, False
    s.open()
    time.sleep(5 if esp32 else 3.5)
    s.reset_input_buffer()
    seen = b""
    for _ in range(3):  # the boot shell (main.py) may still be starting: try again
        s.write(b"\r\x03\x03")
        time.sleep(0.3)
        s.write(b"\x01")
        time.sleep(0.5)
        t_drain = time.time() + 5  # a board that never stops printing must not hang this
        while time.time() < t_drain:  # all of it: the shell clears its line with thousands of spaces
            b = s.read(65536)
            if not b:
                break
            seen += b[-4096:]
        if b"raw REPL" in seen:
            break
    else:
        sys.exit("no raw REPL")

    def run(code, wait=10):
        data = code.encode() + b"\x04"
        for i in range(0, len(data), 128):  # in pieces: over the V1.3's own USB a long write is lost
            s.write(data[i:i + 128])
            time.sleep(0.005)
        out = b""
        t = time.time() + wait
        while time.time() < t and out.count(b"\x04") < 2:
            out += s.read(s.in_waiting or 1)  # what is there: read(4096) waits its 0.2 s each time
        o = out.split(b"\x04")
        if len(o) < 2 or o[1].strip():
            sys.exit("board error: %r" % (o[1][-300:] if len(o) > 1 else b"no answer"))
        if not o[-1].endswith(b">"):  # the raw prompt, unless it came with the answer
            s.read_until(b">")
        return o[0]

    s.read_until(b">")
    run(RAMFS)
    if not a.keep_boot:
        run(DROP_BOOT_ESP32 if esp32 else DROP_BOOT, wait=20)
    copies = [(os.path.join(ROOT, f), f) for f in (ESP32_FILES if esp32 else FILES) + [a.test]]
    extra = [tuple(x.split("=", 1)) for x in a.extra]
    # an --extra with a module's DEST takes its place (another version of it): written once
    copies = [c for c in copies if c[1] not in {d for _, d in extra}] + extra
    for src, f in copies:
        data = open(src, "rb").read()
        parts = f.split("/")[:-1]
        for k in range(1, len(parts) + 1):
            run("try:\n os.mkdir(%r)\nexcept OSError:\n pass" % ("/ram/" + "/".join(parts[:k])))
        run("_f=open(%r,'wb')" % ("/ram/" + f))
        for i in range(0, len(data), 512):
            run("_f.write(%r)" % data[i:i + 512])
        run("_f.close()")
    print("board: %d files in /ram" % len(copies), flush=True)
    if a.pre:
        # passed to the board without being read here: no echo of it
        with open(a.pre) as f:
            run(f.read())
        print("board: --pre file run (not shown)", flush=True)
    for kv in a.set:
        k, v = kv.split("=", 1)
        run("%s = %r" % (k, v))

    s.write(("import os, sys\nos.chdir('/ram')\nexec(open(%r).read())\n" % a.test).encode() + b"\x04")
    end = time.time() + a.timeout
    buf = b""
    done = 0
    while time.time() < end and done < 2:
        b = s.read(4096)
        if not b:
            continue
        done += b.count(b"\x04")
        text = b.replace(b"\x04", b"").replace(b"OK", b"", 1 if not buf else 0)
        buf += b
        sys.stdout.write(text.decode(errors="replace"))
        sys.stdout.flush()
    s.write(b"\x02")
    if a.drive:  # the port stays open, as for --watch
        g = {"s": s, "__name__": "__drive__"}
        exec(compile(open(a.drive).read(), a.drive, "exec"), g)
        if not g.get("ok", False):
            buf = b""
    if a.watch:  # the port stays open: closing and opening again would reset the board
        print("\nboard: normal REPL, watching for %d s" % a.watch, flush=True)
        end = time.time() + a.watch
        while time.time() < end:
            b = s.read(4096)
            if b:
                sys.stdout.write(b.decode(errors="replace"))
                sys.stdout.flush()
    s.close()
    ok = any(ln.rstrip().endswith(b": PASS") for ln in buf.splitlines())
    sys.exit(0 if ok else 1)


main()
