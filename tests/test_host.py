# SPDX-License-Identifier: MIT
# Host module tests against the PC simulator (tests/run.sh starts it and tests/servers.py).
# Runs on the MicroPython unix port; the same file is meant to run on a board later.
import struct
import sys
import time

sys.path.insert(0, "host")
from cclink import link as L  # noqa: E402
from cclink import sock as S  # noqa: E402
from cclink import wlan as W  # noqa: E402

fails = []
ECHO, DOWN, REFUSED = 7701, 7702, 7703


def check(name, cond, extra=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        fails.append(name)


def raises(fn, err):
    try:
        fn()
    except OSError as e:
        return e.args[0] == err, e.args[0]
    return False, None


def sim(cmd):
    return L.default().request(L.CH_SYS, 0x7F, cmd)


def pattern(n, seed=1):
    out = bytearray(n)
    x = seed
    for i in range(n):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        out[i] = (x >> 16) & 0xFF
    return out


lk = L.default()

# -- system --
info = lk.hello()
check("hello", info["protocol"] == 1 and info["max_sockets"] == 4, repr(info))
check("ping", lk.ping(b"x" * 300) >= 0)
st = lk.stats()
check("stats", st["rx"] >= 2 and st["crc"] == 0, repr(st))

# -- WiFi --
sta = W.WLAN(W.STA_IF)
sta.active(True)
nets = sta.scan()
check("scan", len(nets) == 2 and nets[0][0] == b"Lab" and len(nets[0]) == 6, repr(nets[0]))
sta.connect("Lab", "wrong")
t0 = time.ticks_ms()
while sta.status() == W.STAT_CONNECTING and time.ticks_diff(time.ticks_ms(), t0) < 3000:
    time.sleep_ms(20)
check("bad password", sta.status() == W.STAT_WRONG_PASSWORD and not sta.isconnected())
sta.connect("Nowhere", "x")
time.sleep_ms(500)
check("no network", sta.status() == W.STAT_NO_AP_FOUND)
sta.connect("Lab", "password")
t0 = time.ticks_ms()
while not sta.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 3000:
    time.sleep_ms(20)
check("connect", sta.isconnected(), "%d ms" % time.ticks_diff(time.ticks_ms(), t0))
# a scan asked for during the join (2026-12-23: the companion's WiFi stayed down after one)
sta.disconnect()
sta.connect("Lab", "password")
t0 = time.ticks_ms()
nets = sta.scan()
check("scan during a join: after it", len(nets) == 2 and sta.isconnected(),
      "%d ms" % time.ticks_diff(time.ticks_ms(), t0))
sim(b"scanlost")
try:
    sta.scan()
    e = 0
except OSError as x:
    e = x.args[0]
check("a scan without an end: ETIMEDOUT", e == L.ETIMEDOUT, repr(e))
check("and the next one works, still connected", len(sta.scan()) == 2 and sta.isconnected())
check("ifconfig", sta.ifconfig()[0] == "192.168.4.2", repr(sta.ifconfig()))
check("essid", sta.config("essid") == "Lab")

# -- names --
ai = S.getaddrinfo("localhost", ECHO)
check("getaddrinfo", ai[0][-1] == ("127.0.0.1", ECHO), repr(ai))
check("getaddrinfo literal", S.getaddrinfo("10.1.2.3", 80)[0][-1] == ("10.1.2.3", 80))
ok, e = raises(lambda: S.getaddrinfo("no-such-host.invalid", 80), -2)
check("getaddrinfo unknown", ok, repr(e))

# -- TCP --
s = S.socket()
s.connect(ai[0][-1])
data = pattern(100000)
t0 = time.ticks_ms()
s.sendall(data)
got = bytearray()
buf = bytearray(2048)
while len(got) < len(data):
    n = s.readinto(buf)
    got += buf[:n]
dt = time.ticks_diff(time.ticks_ms(), t0)
check("echo 100 KB", got == data, "%d ms" % dt)
s.settimeout(0.3)
ok, e = raises(lambda: s.recv(10), L.ETIMEDOUT)
check("recv timeout", ok, repr(e))
s.settimeout(0)
check("non-blocking readinto", s.readinto(buf) is None)
s.close()
ok, e = raises(lambda: s.send(b"x"), L.EBADF)
check("closed socket", ok, repr(e))

# download like weather.py: non-blocking readinto, sleep when nothing
s = S.socket()
s.settimeout(8)
s.connect(("127.0.0.1", DOWN))
N = 1000000
s.write(b"%d\n" % N)
s.settimeout(0)
total = 0
bad = 0
t0 = time.ticks_ms()
while True:
    n = s.readinto(buf)
    if n == 0:
        break
    if n is None:
        time.sleep_ms(1)
        continue
    for j in range(0, n, 997):
        if buf[j] != (total + j) & 0xFF:
            bad += 1
    total += n
dt = time.ticks_diff(time.ticks_ms(), t0)
s.close()
check("download 1 MB", total == N and bad == 0, "%d B in %d ms" % (total, dt))

r = S.socket()
ok, e = raises(lambda: r.connect(("127.0.0.1", REFUSED)), L.ECONNREFUSED)
r.close()
check("refused", ok, repr(e))

# four sockets at once, a fifth is refused
socks = []
for i in range(4):
    x = S.socket()
    x.connect(("127.0.0.1", ECHO))
    socks.append(x)
ok, e = raises(lambda: S.socket(), L.EMFILE)
check("EMFILE on the fifth socket", ok, repr(e))
for i, x in enumerate(socks):
    x.write(b"socket %d\n" % i)
check("four at once", all(x.readline() == b"socket %d\n" % i for i, x in enumerate(socks)))

# select.poll on a socket
import select  # noqa: E402

p = select.poll()
p.register(socks[0], select.POLLIN)
check("poll idle", p.poll(0) == [])
socks[0].write(b"ping\n")
ev = p.poll(1000)
check("poll POLLIN", len(ev) == 1 and ev[0][1] & select.POLLIN, repr(ev))
check("poll read", socks[0].readline() == b"ping\n")
for x in socks:
    x.close()

# asyncio streams on a socket (needs asyncio on the path: tests/run.sh sets MICROPYPATH)
try:
    import asyncio
except ImportError:
    asyncio = None
if asyncio:
    async def aio():
        x = S.socket()
        x.connect(("127.0.0.1", ECHO))
        x.setblocking(False)
        rd = asyncio.StreamReader(x)
        wr = asyncio.StreamWriter(x, {})
        wr.write(b"hello asyncio\n")
        await wr.drain()
        line = await asyncio.wait_for_ms(rd.readline(), 2000)
        x.close()
        return line

    check("asyncio stream", asyncio.run(aio()) == b"hello asyncio\n")
else:
    print("SKIP asyncio stream (no asyncio)")

# -- faults (R4 and docs/link.md 4) --
# a lost DATA frame closes the socket with ECONNRESET: data is never silently lost
s = S.socket()
s.connect(("127.0.0.1", DOWN))
sim(b"drop 7")
s.write(b"200000\n")
total = 0
err = None
try:
    while True:
        n = s.readinto(buf)
        if not n:
            break
        total += n
except OSError as ex:
    err = ex.args[0]
sim(b"clear")
s.close()
check("lost frame -> ECONNRESET", err == L.ECONNRESET, "after %d B" % total)

# corrupted frames are dropped; requests whose reply is lost time out; the link recovers
sim(b"corrupt 3")
res = []
for i in range(9):
    try:
        lk.ping(b"%d" % i)
        res.append(1)
    except OSError as ex:
        res.append(ex.args[0])
sim(b"clear")
check("corrupt: some pings time out", L.ETIMEDOUT in res and 1 in res, repr(res))
lk.hello()
check("recovered after corruption", lk.ping() >= 0)

# companion restart: open sockets get EIO, new ones work
s = S.socket()
s.connect(("127.0.0.1", ECHO))
sim(b"restart")
lk.poll(200)
ok, e = raises(lambda: s.send(b"x"), L.EIO)
check("restart -> EIO", ok, repr(e))
s.close()
s = S.socket()
s.connect(("127.0.0.1", ECHO))
s.write(b"again\n")
check("works after restart", s.readline() == b"again\n")

# link lost: calls fail with ETIMEDOUT, then EIO; nothing hangs (R4)
from cclink import frame as F  # noqa: E402

lk._send(F.REQ, L.CH_SYS, 0, 0x7F, b"stall")  # never answered: that is the point
t0 = time.ticks_ms()
s.write(b"lost\n")  # an event: accepted locally, nobody answers
try:
    s.readline()
    e = None
except OSError as ex:
    e = ex.args[0]
check("blocked read on a lost link -> EIO", e == L.EIO, "%r after %d ms" % (e, time.ticks_diff(time.ticks_ms(), t0)))
t0 = time.ticks_ms()
codes = []
for i in range(3):
    try:
        lk.ping()
    except OSError as ex:
        codes.append(ex.args[0])
dt = time.ticks_diff(time.ticks_ms(), t0)
check("stall -> pings time out", codes and all(c == L.ETIMEDOUT for c in codes), "%r in %d ms" % (codes, dt))
check("link marked down", not lk.up)
ok, e = raises(lambda: s.recv(1), L.EIO)
check("socket after link down -> EIO", ok, repr(e))
s.close()
lk._send(F.REQ, L.CH_SYS, 2, 0x7F, b"clear")
lk.poll(300)
lk.hello()
# the same with the weather.py way of reading: non-blocking readinto in a loop
s = S.socket()
s.connect(("127.0.0.1", ECHO))
s.settimeout(0)
lk._send(F.REQ, L.CH_SYS, 0, 0x7F, b"stall")
t0 = time.ticks_ms()
e = None
while time.ticks_diff(time.ticks_ms(), t0) < 15000:
    try:
        if s.readinto(buf) is None:
            time.sleep_ms(2)
    except OSError as ex:
        e = ex.args[0]
        break
dt = time.ticks_diff(time.ticks_ms(), t0)
check("non-blocking read on a lost link -> EIO", e == L.EIO and dt < 6000, "%r after %d ms" % (e, dt))
lk._send(F.REQ, L.CH_SYS, 1, 0x7F, b"clear")  # the simulator obeys SIM_CTL while stalled
lk.poll(300)
lk.hello()
check("link back", lk.ping() >= 0)

# -- a socket with nothing to read says again what it has read (a lost CREDIT), once a second:
#    in a blocking read and when it is only polled (select, asyncio) --
x = S.socket()
x.connect(S.getaddrinfo("127.0.0.1", ECHO)[0][-1])
x.write(b"credit\n")
check("echo before the quiet time", x.readline() == b"credit\n")
sent = []
ev0 = lk.event


def _count(ch, op, p=b""):
    if op == L.CREDIT:
        sent.append((ch, bytes(p)))
    return ev0(ch, op, p)


lk.event = _count
po = select.poll()
po.register(x, select.POLLIN)
t0 = time.ticks_ms()
got = []
while time.ticks_diff(time.ticks_ms(), t0) < 2600:
    got += po.poll(50)
check("polled with nothing to read for 2.6 s: CREDIT said again twice, with the bytes read so far",
      got == [] and len(sent) == 2 and all(c == (x._ch(), struct.pack("<I", 7)) for c in sent), str(sent))
del sent[:]
x.settimeout(1.6)
try:
    x.read(1)
    e = None
except OSError as er:
    e = er.args[0]
check("a blocking read of 1.6 s with nothing: one more, then the timeout", e == L.ETIMEDOUT and len(sent) == 1,
      "%r %s" % (e, sent))
x.write(b"after\n")
check("the socket still works", x.readline() == b"after\n")
lk.event = ev0
x.close()

# -- R1: the same application code with `import socket, network` --
sys.path.insert(0, "host/app")
for m in ("socket", "network"):
    sys.modules.pop(m, None)
import socket  # noqa: E402
import network  # noqa: E402

check("R1 socket module", socket.socket is S.socket)
if getattr(network, "WLAN", None) is W.WLAN:
    check("R1 network module", True)
else:
    # A firmware with a built-in, non-extensible `network` (the V1.3 today): only a build with
    # MICROPY_PY_NETWORK=0 lets the frozen network.py in (a frozen module does not hide a built-in one).
    print("SKIP R1 network module: built-in `network` wins on this firmware (N0.5)")
a = socket.getaddrinfo("localhost", ECHO)[0][-1]
x = socket.socket()
x.connect(a)
x.write(b"R1\n")
check("R1 round trip", x.readline() == b"R1\n")
x.close()

print("test_host:", "PASS" if not fails else "FAIL %s" % fails)
sys.exit(1 if fails else 0)
