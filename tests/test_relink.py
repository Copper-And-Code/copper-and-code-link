# SPDX-License-Identifier: MIT
# The link comes back by itself (unix port + simulator, tests/run.sh): the companion restarts, or
# is away for a while, and its HELLO event is lost. 2026-12-04: the V1.3's keyboard console stayed
# off for 82 minutes after such a restart. The host here does what the board does at its prompt:
# it only reads its terminal; somebody types on the keyboard, and the keys must arrive again.
# (No companion at all, one of another release: tests/test_absent.py.)
#   CCLINK_HOST=<another host/ directory>: the same tests on other host code.
import os
import sys
import time

sys.path.insert(0, os.getenv("CCLINK_HOST") or "host")
from cclink import input as I  # noqa: E402
from cclink import link as L  # noqa: E402

fails = []
SIM_CTL = 0x7F
lk = L.default()
buf = bytearray(64)


def check(name, cond, extra=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        fails.append(name)


def sim(cmd):
    return lk.request(L.CH_SYS, SIM_CTL, cmd)


def prompt(ms, until=None):
    """The board at its prompt for ms: reads the terminal, nothing else. Returns the ms gone when
    until() became true, None if it never did."""
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < ms:
        term.readinto(buf)
        if until and until():
            return time.ticks_diff(time.ticks_ms(), t0)
        time.sleep_ms(1)
    return None


def keys_again(ms):
    """How long until a typed key arrives at the prompt."""
    n = I.text_in[0]
    return prompt(ms, lambda: I.text_in[0] > n)


def fresh():
    """The link up, the console installed, somebody typing."""
    global term
    I.stop()
    lk.hello()
    I.start(text=True, xterm=True, defer=True)
    term = I.Terminal()
    sim(b"typing 1")
    return keys_again(1500)


def case(name, limit, off, how, then=0):
    """The companion off for `off` ms, then started with its HELLO event sent, lost or damaged."""
    try:
        if fresh() is None:
            check(name, False, "no keys before the test")
            return
        prompt(then)
        sim(b"reboot %d %s" % (off, how))
        t = keys_again(off + limit)
        check(name, t is not None, "never" if t is None else "after %d ms" % t)
    except (OSError, AttributeError) as e:
        check(name, False, repr(e))


term = None
lk.hello()

# 1. The companion restarts. Its start takes 1.3 s; it is declared lost after 4.5 s of silence.
case("restart in 1.3 s, HELLO event received", 2000, 1300, b"ok")
case("restart in 1.3 s, HELLO event lost", 6000, 1300, b"lost")
case("restart in 1.3 s after a pause, HELLO event damaged", 6000, 1300, b"bad", 1700)
case("away for 6 s, HELLO event received", 2000, 6000, b"ok")
case("away for 6 s, HELLO event lost", 6000, 6000, b"lost")

# 2. It answers HELLO, and the request that turns the keyboard on is lost
try:
    fresh()
    sim(b"deaf 40 1")
    sim(b"reboot 500 ok")
    t = keys_again(5000)
    check("restart, INPUT_MODE lost once", t is not None, "never" if t is None else "after %d ms" % t)
except OSError as e:
    check("restart, INPUT_MODE lost once", False, repr(e))

# 3. Both boards start together: the board's HELLO is lost, the companion's own event arrives while
# the board waits for the answer
try:
    fresh()
    sim(b"reboot 500 ok")
    lk.link_down()
    try:
        lk.hello()
        ok = "hello() returned"
    except OSError as e:
        ok = repr(e)
    t = keys_again(3000)
    check("started together: HELLO request lost, event received", lk.up and t is not None, ok)
except OSError as e:
    check("started together: HELLO request lost, event received", False, repr(e))

# 4. A socket open across a restart nobody saw: EIO, not a wait for ever
try:
    from cclink import sock as S
    from cclink import wlan as W

    fresh()
    sta = W.WLAN(W.STA_IF)
    sta.active(True)
    sta.connect("Lab", "password")
    t0 = time.ticks_ms()
    while not sta.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 3000:
        pass
    s = S.socket()
    s.settimeout(12)
    s.connect(S.getaddrinfo("127.0.0.1", 7701)[0][-1])
    sim(b"reboot 1300 lost")
    t0 = time.ticks_ms()
    try:
        s.recv(10)
        e = "data"
    except OSError as x:
        e = x.args[0]
    check("a socket open across a restart not seen: EIO", e == L.EIO, "%r after %d ms" % (
        e, time.ticks_diff(time.ticks_ms(), t0)))
    s.close()
except OSError as e:
    check("a socket open across a restart not seen: EIO", False, repr(e))

# -- the companion's log says why it started, also after a restart --
lk.log()
sim(b"reboot 200 ok")
t0 = time.ticks_ms()
time.sleep_ms(400)
while time.ticks_diff(time.ticks_ms(), t0) < 5000:
    lk.poll(20)
    lk.keepalive()
    if lk.up and time.ticks_diff(time.ticks_ms(), t0) > 1000:
        break
try:
    first = lk.log().split(b"\n")[0]
except OSError as e:
    first = repr(e)
check("the log after a restart: its first line gives the reason", b"starting: restarted by" in first, first)

print("test_relink:", "PASS" if not fails else "FAIL %d: %s" % (len(fails), fails))
sys.exit(1 if fails else 0)
