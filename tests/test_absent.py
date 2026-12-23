# SPDX-License-Identifier: MIT
# No companion, or one that is not of the same release (unix port + simulator, tests/run.sh): the
# board goes on, with no error and no wait at its prompt, asks for the companion now and then, and
# says clearly what is wrong. Also the board's UART with CTS held.
#   CCLINK_HOST=<another host/ directory>: the same tests on other host code.
import io
import os
import sys
import time

sys.path.insert(0, os.getenv("CCLINK_HOST") or "host")
from cclink import bt  # noqa: E402
from cclink import input as I  # noqa: E402
from cclink import link as L  # noqa: E402
from cclink import sock as S  # noqa: E402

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


def sim_raw(cmd):
    """A command to the simulator that needs no link: written on the wire, no answer awaited."""
    lk.seq = (lk.seq + 1) & 0xFF
    lk._send(0, L.CH_SYS, lk.seq, SIM_CTL, cmd)


worst = [0]


def prompt(ms, until=None):
    """The board at its prompt for ms: reads the terminal, nothing else. Returns the ms gone when
    until() became true, None if it never did."""
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < ms:
        a = time.ticks_us()
        term.readinto(buf)
        worst[0] = max(worst[0], time.ticks_diff(time.ticks_us(), a))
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


term = None
lk.hello()

# 1. No companion: no error, no wait, HELLO now and then; and it comes back when there is one
try:
    fresh()
    n0 = int.from_bytes(sim(b"hellos"), "little")
    sim_raw(b"stall")
    prompt(5500)
    check("companion silent: link down", not lk.up)
    worst[0] = 0
    prompt(12000)
    # (the simulator shares the PC with the other tests: a wait would be of 300 ms and more)
    check("no companion: the prompt never waits", worst[0] < 100000, "longest read %d us" % worst[0])
    sim_raw(b"clear")
    t = prompt(6000, lambda: lk.up)
    check("companion there again: link up", t is not None, "never" if t is None else "after %d ms" % t)
    n = int.from_bytes(sim(b"hellos"), "little") - n0
    check("HELLO tried again, and not often: 3 to 8 in 18 to 24 s", 3 <= n <= 8, "%d" % n)
except OSError as e:
    check("no companion", False, repr(e))

# 2. Another release. The same protocol: they work, and note() says it. Another protocol: a clear
# error at once, nothing else sent, the prompt goes on; the right one is taken when it comes
try:
    sim(b"release cclink_%s 1" % L.VERSION.encode())
    lk.hello()
    check("same release: nothing to say", lk.note() is None, repr(lk.note()))
    sim(b"release cclink_0.6.2 1")
    lk.hello()
    note = lk.note() or ""
    check("companion of an older release: works, with a note", lk.up and "0.6.2" in note and L.VERSION in note, note)
    sim(b"release cclink_9.0.0 2")
    t0 = time.ticks_ms()
    try:
        lk.hello()
        e = None
    except OSError as x:
        e = x
    check("another protocol: EPROTONOSUPPORT at once, with the reason", e and e.args[0] == 93
          and "9.0.0" in e.args[1] and time.ticks_diff(time.ticks_ms(), t0) < 300, repr(e))
    e = None
    try:
        S.getaddrinfo("example.com", 80)
    except OSError as x:
        e = x
    check("another protocol: the program's network call says it too", e and e.args[0] == 93, repr(e))
    I.start(text=True, defer=True)
    worst[0] = 0
    prompt(3000)
    check("another protocol: the prompt goes on, the link stays down", not lk.up and worst[0] < 100000,
          "longest read %d us" % worst[0])
    bt.main([])  # says why, instead of "does not answer"
    sim_raw(b"release cclink_%s 1" % L.VERSION.encode())
    t = prompt(7000, lambda: lk.up)
    check("the right release comes: link up", t is not None, "never" if t is None else "after %d ms" % t)
except (OSError, AttributeError) as e:
    check("releases", False, repr(e))

# 3. The board's UART with CTS held (no companion: the pin has a pull-up), as MicroPython drives
# it on the STM32H7: 16 bytes of FIFO, 34 ms of wait for it to empty, then nothing is taken

class UART(io.IOBase):
    def __init__(self):
        self.held, self.fifo, self.sent = 1, 0, 0

    def write(self, b):
        n = len(b)
        if self.held:
            n = min(n, 16 - self.fifo)
            if not n:
                return None
            self.fifo += n
            time.sleep_ms(34)
        self.sent += n
        return n

    def readinto(self, b):
        return None

    def ioctl(self, op, arg):
        return 0


u = UART()
try:
    lu = L.Link(L.UARTTransport(u, lambda: u.held), timeout_ms=1000)
except TypeError:  # older host code: it cannot read CTS
    lu = L.Link(L.UARTTransport(u), timeout_ms=1000)
for k in ("first", "second"):
    t0 = time.ticks_ms()
    try:
        lu.hello()
        e = None
    except OSError as x:
        e = x.args[0]
    t = time.ticks_diff(time.ticks_ms(), t0)
    check("CTS held, %s hello(): ETIMEDOUT at its timeout" % k, e == L.ETIMEDOUT and t < 1300, "%r after %d ms" % (e, t))
t0 = time.ticks_ms()
long = 0
while time.ticks_diff(time.ticks_ms(), t0) < 3500:
    a = time.ticks_us()
    lu.keepalive()
    long = max(long, time.ticks_diff(time.ticks_us(), a))
    time.sleep_ms(1)
check("CTS held: keepalive() writes nothing and never waits", u.sent == 0 and long < 20000,
      "%d bytes, longest %d us" % (u.sent, long))
lu.up, lu.last_rx = True, time.ticks_add(time.ticks_ms(), -1400)  # as if it had been there
t0 = time.ticks_ms()
long = 0
while lu.up and time.ticks_diff(time.ticks_ms(), t0) < 6000:
    a = time.ticks_us()
    lu.keepalive()
    long = max(long, time.ticks_diff(time.ticks_us(), a))
    time.sleep_ms(1)
t = time.ticks_diff(time.ticks_ms(), t0)
check("the companion goes and leaves CTS held: link lost after 3 s, no write", not lu.up and 2900 < t < 3600
      and u.sent == 0 and long < 20000, "%d ms, %d bytes" % (t, u.sent))
u.held = 0
t0 = time.ticks_ms()
while not u.sent and time.ticks_diff(time.ticks_ms(), t0) < 6000:
    lu.keepalive()
    time.sleep_ms(1)
check("CTS released: HELLO goes out", u.sent > 0, "after %d ms" % time.ticks_diff(time.ticks_ms(), t0))

print("test_absent:", "PASS" if not fails else "FAIL %d: %s" % (len(fails), fails))
sys.exit(1 if fails else 0)
