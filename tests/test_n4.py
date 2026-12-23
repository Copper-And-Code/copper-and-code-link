# SPDX-License-Identifier: MIT
# Phase N4 tests on the unix port + simulator: TLS on a connected socket (TLS_START) through
# the frozen ssl/tls modules, and channel 4 (roots, clock). The simulator does the handshake
# with Python's ssl against tests/servers.py's TLS echo (7708), trusting the tests' own CA.
import struct
import sys
import time

sys.path.insert(0, "host")
from cclink import link as L  # noqa: E402
from cclink import sock as socket  # noqa: E402  (what host/app/socket.py gives the apps)
from cclink import tls  # noqa: E402

lk = L.default()
info = lk.hello()  # the PC's own socket module is loaded now, for the link to the simulator
sys.path.insert(0, "host/app")
import ssl  # noqa: E402
import tls as tls_mod  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        fails.append(name)


check("caps: TLS client", info["caps"] & L.CAP_TLS, hex(info["caps"]))
from cclink import wlan  # noqa: E402

net = wlan.WLAN(0)
net.active(True)
net.connect("Lab", "password")
for _ in range(100):
    if net.isconnected():
        break
    lk.poll(20)

ADDR = ("127.0.0.1", 7708)


def connect():
    s = socket.socket()
    s.connect(ADDR)
    return s


def echo(s, data):
    s.write(data)
    got = b""
    while len(got) < len(data):
        b = s.read(len(data) - len(got))
        if not b:
            break
        got += b
    return got


# 1. checked: the right name, the tests' CA (SIM_TLS_CA)
s = ssl.wrap_socket(connect(), server_hostname="localhost", cert_reqs=ssl.CERT_REQUIRED)
check("wrap_socket CERT_REQUIRED: same socket object, tls on", s.tls)
check("echo through TLS", echo(s, b"hello tls\n") == b"hello tls\n")
big = bytes(i & 0xFF for i in range(100000))
check("100 KB through TLS (records of 16 KB, the windows)", echo(s, big) == big)
check("TLS_INFO: one in use", tls.info()["in_use"] == 1, repr(tls.info()))

# 2. only one TLS connection at a time
s2 = connect()
try:
    ssl.wrap_socket(s2, server_hostname="localhost")
    check("a second TLS connection: ENOMEM", False)
except OSError as e:
    check("a second TLS connection: ENOMEM", e.args[0] == L.ENOMEM, repr(e))
s2.close()
s.close()
check("TLS_INFO: none in use after close", tls.info()["in_use"] == 0, repr(tls.info()))

# 3. a wrong name is refused with the error MicroPython's ssl gives
s = connect()
try:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.wrap_socket(s, server_hostname="not-this-host.example")
    check("wrong name refused: OSError(-9984)", False)
except OSError as e:
    check("wrong name refused: OSError(-9984)", e.args[0] == -9984, repr(e))
    check("verify flags: name mismatch (0x04)", s.tls_flags & 0x04, hex(s.tls_flags))
try:
    s.write(b"x")
    s.read(1)
    check("the refused socket is closed", False)
except OSError as e:
    check("the refused socket is closed", True, repr(e))
s.close()

# 4. not checked (CERT_NONE, the legacy default): the wrong name passes
s = ssl.wrap_socket(connect(), server_hostname="not-this-host.example")
check("CERT_NONE: no check, echo works", echo(s, b"x" * 10) == b"x" * 10)
s.close()

# 5. the tls module is the same API (micropython-lib requests uses it)
ctx = tls_mod.SSLContext(tls_mod.PROTOCOL_TLS_CLIENT)
ctx.verify_mode = tls_mod.CERT_REQUIRED
s = ctx.wrap_socket(connect(), server_hostname="localhost")
check("tls.SSLContext", echo(s, b"ok") == b"ok")
s.close()

# 6. what is refused before anything is sent
for name, f in (("server side", lambda: ssl.wrap_socket(connect(), server_side=True)),
                ("load_verify_locations", lambda: ssl.SSLContext().load_verify_locations(cadata=b"x")),
                ("not connected", lambda: ssl.wrap_socket(socket.socket(), server_hostname="localhost"))):
    try:
        f()
        check("refused: " + name, False)
    except OSError as e:
        check("refused: " + name, True, repr(e))

# 7. a non-blocking connect then wrap (asyncio's way)
s = socket.socket()
s.setblocking(False)
try:
    s.connect(ADDR)
except OSError as e:
    pass
s.setblocking(True)
s = ssl.wrap_socket(s, server_hostname="localhost", cert_reqs=ssl.CERT_REQUIRED)
check("wrap while connecting", echo(s, b"async") == b"async")
s.close()

# 7b. a handshake that keeps the companion silent for 6 s (the Pico W computing: 4.5 s measured
# with api.open-meteo.com, 2026-12-04) while something else looks after the link, as the
# keyboard console does from its timer: the keepalive must not take it for a lost link (it gave
# OSError(5) on the V1.3)
lk.request(L.CH_SYS, 0x7F, b"tlsbusy 6000")
poll0 = lk.poll


def poll_and_keepalive(ms=0):
    got = poll0(ms)
    lk.keepalive()
    return got


lk.poll = poll_and_keepalive
s = connect()
t0 = time.ticks_ms()
try:
    s = ssl.wrap_socket(s, server_hostname="localhost", cert_reqs=ssl.CERT_REQUIRED)
    dt = time.ticks_diff(time.ticks_ms(), t0)
    check("a handshake silent for 6 s: TLS is up, the link is not lost", lk.up and 5900 < dt < 9000, "%d ms" % dt)
    check("and the socket works", echo(s, b"after the silence") == b"after the silence")
except OSError as e:
    check("a handshake silent for 6 s: TLS is up, the link is not lost", False,
          "%r after %d ms" % (e, time.ticks_diff(time.ticks_ms(), t0)))
check("busy() ended with the request", lk.busy_until is None)
s.close()
# the same silence with a handshake allowed 2 s: the request's own timeout ends it (4 s), as
# ETIMEDOUT and not as a lost link; the late answer is dropped
s = connect()
t0 = time.ticks_ms()
try:
    s._tls_start(b"localhost", True, timeout_ms=2000)
    check("a handshake past its timeout: ETIMEDOUT", False)
except OSError as e:
    dt = time.ticks_diff(time.ticks_ms(), t0)
    check("a handshake past its timeout: ETIMEDOUT", e.args[0] == L.ETIMEDOUT and 3900 < dt < 4600 and lk.up,
          "%r after %d ms, up %s" % (e, dt, lk.up))
lk.poll = poll0
try:
    s.close()
except OSError:
    pass
t0 = time.ticks_ms()
while time.ticks_diff(time.ticks_ms(), t0) < 3000:  # the simulator wakes and answers late
    lk.poll(50)
    lk.keepalive()
check("after it the link is up and answers", lk.up and lk.ping(b"x") >= 0)
lk.request(L.CH_SYS, 0x7F, b"clear")

# 8. channel 4: roots
i0 = tls.info()
check("built-in roots: 12, 11211 B", i0["roots"] == "built-in" and i0["count"] == 12 and i0["bytes"] == 11211, repr(i0))
# a bundle of the first two built-in certificates
src = open("companion/src/roots_builtin.c").read()
body = src[src.index("{"):src.index("};")]
allb = bytes(int(x, 16) for x in body.replace(",", " ").replace("{", " ").split() if x.startswith("0x"))
n1 = (allb[0] << 8) | allb[1]
n2 = (allb[2 + n1] << 8) | allb[3 + n1]
two = allb[:4 + n1 + n2]
check("roots_put: 2 certificates", tls.roots_put(two) == 2)
i1 = tls.info()
check("stored roots in use", i1["roots"] == "stored" and i1["count"] == 2 and i1["bytes"] == len(two), repr(i1))
try:
    tls.roots_put(two[:-1])
    check("a broken bundle refused", False)
except OSError as e:
    check("a broken bundle refused", e.args[0] == L.EINVAL, repr(e))
try:
    lk.request(L.CH_TLS, L.TLS_ROOTS_PUT, struct.pack("<I", 4) + b"xx")
    check("a part out of order refused", False)
except OSError as e:
    check("a part out of order refused", e.args[0] == L.EINVAL, repr(e))
tls.roots_reset()
check("roots_reset: built-in again", tls.info()["roots"] == "built-in")
tls.time_set(1767225600)
check("time_set accepted, clock known", tls.info()["time"] > 0)

print("test_n4:", "PASS" if not fails else "FAIL %s" % fails)
sys.exit(1 if fails else 0)
