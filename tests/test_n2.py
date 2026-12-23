# SPDX-License-Identifier: MIT
# Phase N2 tests: TCP servers, UDP, non-blocking connect, asyncio servers, mDNS registration.
# Unix port + simulator: tests/run.sh. On the V1.3 with the real companion:
#   python3 tests/board_run.py tests/test_n2.py --set PC_IP=<the PC's address>
# with SERVERS_BIND=0.0.0.0 python3 tests/servers.py running on the PC.
import sys
import time

sys.path.insert(0, "host")
from cclink import link as L  # noqa: E402
from cclink import mdns  # noqa: E402
from cclink import sock as S  # noqa: E402
from cclink import wlan as W  # noqa: E402

import select  # noqa: E402

fails = []
ECHO, BACK, UDP_ECHO = 7701, 7706, 7707
PC = globals().get("PC_IP", "127.0.0.1")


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


def pattern(n, seed=1):
    out = bytearray(n)
    x = seed
    for i in range(n):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        out[i] = (x >> 16) & 0xFF
    return out


lk = L.default()
info = lk.hello()
st0 = lk.stats()  # frame errors are counted from here (a board reset leaves garbage on the wire)
SIM = info["board"] == "PC simulator"
need = L.CAP_TCP_SERVER | L.CAP_UDP | L.CAP_MDNS
check("caps: server, UDP, mDNS", info["caps"] & need == need, hex(info["caps"]))

sta = W.WLAN(W.STA_IF)
if SIM:
    sta.connect("Lab", "password")
    t0 = time.ticks_ms()
    while not sta.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 3000:
        time.sleep_ms(20)
    ME = "127.0.0.1"  # the simulator binds servers there
else:
    ME = sta.ifconfig()[0]
check("wifi up", sta.isconnected(), ME)


def ask_back(mode, port, n=None):
    """The PC connects to our listener (tests/servers.py 7706)."""
    c = S.socket()
    c.connect((PC, BACK))
    c.write(b"%s %s %d%s\n" % (mode, ME.encode(), port, b"" if n is None else b" %d" % n))
    c.close()


def wait_readable(obj, ms):
    p = select.poll()
    p.register(obj, select.POLLIN)
    return p.poll(ms)


# -- TCP server, as photo_web.py and native_api.py use it --
ls = S.socket(S.AF_INET, S.SOCK_STREAM)
ls.setsockopt(S.SOL_SOCKET, S.SO_REUSEADDR, 1)
ls.bind(S.getaddrinfo("0.0.0.0", 0)[0][-1])
port = ls.local[1]
check("bind port 0 -> a port", port > 0, str(port))
ls.listen(2)
ls.setblocking(False)
ok, e = raises(ls.accept, L.EAGAIN)
check("accept, nobody waiting -> EAGAIN", ok, repr(e))

ask_back(b"echo", port)
ev = wait_readable(ls, 5000)
check("listener POLLIN on a connection", len(ev) == 1, repr(ev))
c, addr = ls.accept()
check("accept -> peer address", addr[0] == PC or SIM, repr(addr))
c.setblocking(True)
data = pattern(100000, 3)
got = bytearray()
buf = bytearray(4096)
t0 = time.ticks_ms()
sent = 0
while len(got) < len(data):
    if sent < len(data):
        sent += c.send(memoryview(data)[sent:sent + 4096])
    while len(got) < sent:
        n = c.readinto(buf)
        got += buf[:n]
dt = time.ticks_diff(time.ticks_ms(), t0)
check("accepted socket: 100 KB echo", got == data, "%d ms" % dt)
c.close()

# two connections waiting at once, taken one after the other
ask_back(b"echo", port)
ask_back(b"echo", port)
t0 = time.ticks_ms()
while ls.waiting < 2 and time.ticks_diff(time.ticks_ms(), t0) < 5000:
    lk.poll(20)
check("two waiting (PENDING 2)", ls.waiting == 2, str(ls.waiting))
c1, _ = ls.accept()
c2, _ = ls.accept()
c1.setblocking(True)
c2.setblocking(True)
c1.write(b"one\n")
c2.write(b"two\n")
check("two accepted, independent", c1.readline() == b"one\n" and c2.readline() == b"two\n")
ok, e = raises(ls.accept, L.EAGAIN)
check("then nobody waiting", ok, repr(e))
c1.close()
c2.close()

# the peer sends and closes before we accept: the data and the end are kept
ask_back(b"bye", port)
wait_readable(ls, 5000)
time.sleep_ms(300)
c, _ = ls.accept()
c.settimeout(5)
check("closed while waiting: data kept", c.read() == b"bye")
c.close()

# an upload into an accepted socket (the photo frame's PUT)
N = 1000000
ask_back(b"upload", port, N)
wait_readable(ls, 5000)
c, _ = ls.accept()
c.settimeout(10)
t0 = time.ticks_ms()
total = 0
bad = 0
big = bytearray(8192)
while total < N:
    n = c.readinto(big)
    if not n:
        break
    for i in (0, n - 1):
        if big[i] != (total + i) & 0xFF:
            bad += 1
    total += n
dt = time.ticks_diff(time.ticks_ms(), t0)
c.close()
check("upload 1 MB into an accepted socket", total == N and not bad,
      "%d B in %d ms, %d B/s" % (total, dt, total * 1000 // max(dt, 1)))
ls.close()

# a fixed port: bound again after close (SO_REUSEADDR is implied)
ls = S.socket()
ls.bind(("0.0.0.0", 7710))
ls.listen(1)
ls.close()
ls = S.socket()
ls.bind(("0.0.0.0", 7710))
check("bind the same port again after close", ls.local[1] == 7710)
ls.close()

# -- non-blocking connect (asyncio.open_connection) --
s = S.socket()
s.setblocking(False)
ok, e = raises(lambda: s.connect((PC, ECHO)), L.EINPROGRESS)
check("non-blocking connect -> EINPROGRESS", ok, repr(e))
p = select.poll()
p.register(s, select.POLLOUT)
ev = p.poll(5000)
check("POLLOUT when connected", len(ev) == 1 and ev[0][1] & select.POLLOUT, repr(ev))
s.write(b"nb\n")
s.setblocking(True)
check("then data flows", s.readline() == b"nb\n")
s.close()
s = S.socket()
s.setblocking(False)
raises(lambda: s.connect((PC, 7703)), L.EINPROGRESS)
p = select.poll()
p.register(s, select.POLLOUT)
ev = p.poll(5000)
check("refused: poll reports an error", len(ev) == 1 and ev[0][1] & select.POLLERR, repr(ev))
ok, e = raises(lambda: s.send(b"x"), L.ECONNREFUSED)
check("refused: send raises ECONNREFUSED", ok, repr(e))
s.close()

# -- UDP, as ntptime uses it --
u = S.socket(S.AF_INET, S.SOCK_DGRAM)
u.settimeout(2)
a = S.getaddrinfo(PC, UDP_ECHO)[0][-1]
check("getaddrinfo for UDP", S.getaddrinfo(PC, 123, 0, S.SOCK_DGRAM)[0][2] == S.IPPROTO_UDP)
u.sendto(b"\x1b" + b"\0" * 47, a)
m = u.recv(48)
check("UDP sendto + recv (ntptime)", m == b"\x1b" + b"\0" * 47, repr(m[:4]))
u.sendto(b"from", a)
m, frm = u.recvfrom(100)
check("UDP recvfrom gives the sender", m == b"from" and frm[1] == UDP_ECHO, repr(frm))
u.sendto(b"x" * 300, a)
m = u.recv(10)
check("UDP: a short read truncates the datagram", m == b"x" * 10)
u.sendto(b"next", a)
check("... and the next datagram is whole", u.recv(100) == b"next")
ok, e = raises(lambda: u.sendto(b"x" * 1100, a), L.EMSGSIZE)
check("UDP: too long -> EMSGSIZE", ok, repr(e))
u.settimeout(0.3)
ok, e = raises(lambda: u.recv(10), L.ETIMEDOUT)
check("UDP: nothing -> ETIMEDOUT", ok, repr(e))
u.setblocking(False)
ok, e = raises(lambda: u.recv(10), L.EAGAIN)
check("UDP: non-blocking -> EAGAIN", ok, repr(e))
u.setblocking(True)
u.connect(a)
u.send(b"conn")
check("UDP connect + send + recv", u.recv(10) == b"conn")
got = 0
for i in range(50):
    u.sendto(b"%03d" % i + bytes(200), a)
u.settimeout(1)
try:
    while got < 50:
        u.recv(300)
        got += 1
except OSError:
    pass
check("UDP: 50 datagrams of 203 B", got >= 45, "%d back, %d dropped here" % (got, u.dgram_drops))
u.close()

# -- asyncio: open_connection and start_server --
try:
    import asyncio
except ImportError:
    asyncio = None
if asyncio:
    # asyncio.stream imports `socket`: make it ours, as the frozen socket.py does on a board
    sys.modules["socket"] = S

    async def client():
        rd, wr = await asyncio.open_connection(PC, ECHO)
        wr.write(b"open_connection\n")
        await wr.drain()
        line = await asyncio.wait_for_ms(rd.readline(), 3000)
        wr.close()
        return line

    check("asyncio.open_connection", asyncio.run(client()) == b"open_connection\n")

    # the connect-back peer only echoes: the handler speaks first
    async def server2():
        done = []

        async def handle(rd, wr):
            wr.write(b"hello server\n")
            await wr.drain()
            done.append(await asyncio.wait_for_ms(rd.readline(), 3000))
            wr.close()

        srv = await asyncio.start_server(handle, "0.0.0.0", 7711)
        ask_back(b"echo", 7711)
        t0 = time.ticks_ms()
        while not done and time.ticks_diff(time.ticks_ms(), t0) < 5000:
            await asyncio.sleep_ms(20)
        srv.close()
        await srv.wait_closed()
        return done

    r = asyncio.run(server2())
    check("asyncio.start_server", r == [b"hello server\n"], repr(r))
    sys.modules.pop("socket", None)
else:
    print("SKIP asyncio (no asyncio)")

# -- mDNS --
name = mdns.hostname()
check("hostname: the companion's own", name.startswith("cclink-"), name)
check("hostname set", mdns.hostname("cclink-test") == "cclink-test")
sid = mdns.add_service("CCLink test", "_esphomelib", "_tcp", 6053,
                       {"version": "2025.6.0", "friendly_name": "CCLink test"})
check("mdns add_service", sid >= 0)
if SIM:
    lst = lk.request(L.CH_SYS, 0x7F, b"mdns")
    check("mdns: registered on the companion", b"_esphomelib._tcp:6053" in lst, repr(lst))
    lk.request(L.CH_SYS, 0x7F, b"restart")
    lk.poll(200)
    lk.keepalive()  # the services are registered again outside the frame callback
    lst = lk.request(L.CH_SYS, 0x7F, b"mdns")
    check("mdns: registered again after a restart", b"_esphomelib._tcp:6053" in lst
          and lst.startswith(b"cclink-test"), repr(lst))
    mdns.remove_service(sid)
    lst = lk.request(L.CH_SYS, 0x7F, b"mdns")
    check("mdns remove_service", b"_esphomelib" not in lst, repr(lst))
else:
    print("board: mDNS announced; check from the PC: avahi-browse -rt _esphomelib._tcp")
    globals()["MDNS_SID"] = sid

st = lk.stats()
check("no frame errors in this test", st["crc"] == st0["crc"] and st["cobs"] == st0["cobs"]
      and st["dropped"] == st0["dropped"], repr(st))
print("test_n2:", "PASS" if not fails else "FAIL %s" % fails)
sys.exit(1 if fails else 0)
