# SPDX-License-Identifier: MIT
# The V1.3 (V13LINK) with no companion answering. The boot console must not
# stop the board (REPL on UART1, at most a warning), the attention wire must stay disarmed, and
# the network modules must fail quickly with a clear error, not hang.
#   (the Pico W in BOOTSEL or unpowered)
#   python3 tests/board_run.py tests/no_companion_v13.py --keep-boot --timeout 120
import sys
import time

fails = []


def check(name, cond, extra=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        fails.append(name)


def timed(f):
    t0 = time.ticks_ms()
    try:
        r = ("ok", f())
    except Exception as e:
        r = ("raised", repr(e))
    return r, time.ticks_diff(time.ticks_ms(), t0)


I = sys.modules.get("cclink.input")
check("boot console installed", I is not None and I._term[1])
check("link down", not I._link().up)
check("attention wire not armed", not I.attn_armed())
import socket  # noqa: E402
import network  # noqa: E402

r, ms = timed(lambda: socket.getaddrinfo("example.com", 80))
check("getaddrinfo: an OSError within 10 s", r[0] == "raised" and "OSError" in r[1] and ms < 10000, "%r %d ms" % (r, ms))
r, ms = timed(lambda: network.WLAN(network.STA_IF).isconnected())
check("WLAN.isconnected(): an answer or an OSError within 10 s", ms < 10000, "%r %d ms" % (r, ms))


def connect():
    s = socket.socket()
    try:
        s.connect(("93.184.215.14", 80))
    finally:
        s.close()


r, ms = timed(connect)
check("socket connect: an OSError within 10 s", r[0] == "raised" and ms < 10000, "%r %d ms" % (r, ms))
check("board still answers after them", True)
print("no_companion_v13:", "PASS" if not fails else "FAIL %s" % fails)
