# SPDX-License-Identifier: MIT
# The host module on the V1.3 against the real companion firmware on the Pico W (N1).
# tests/board_run.py tests/test_companion.py --pre <wifi_cfg.py> --set PC_IP=<the PC>
# The PC runs tests/servers.py; WIFI_SSID / WIFI_PASS come from the --pre file and are never
# printed.
import sys
import time

sys.path.insert(0, "host")
from cclink import link as L  # noqa: E402
from cclink import sock as S  # noqa: E402
from cclink import wlan as W  # noqa: E402

fails = []
ECHO, DOWN, REFUSED, DISCARD = 7701, 7702, 7703, 7704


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


lk = L.default()
info = lk.hello()
check("hello", info["firmware"].startswith("cclink") and info["max_sockets"] == 4, repr(info))
t0 = time.ticks_us()
for i in range(20):
    lk.ping(b"x" * 64)
check("ping x20", True, "%d us each" % (time.ticks_diff(time.ticks_us(), t0) // 20))
st = lk.stats()
check("stats", st["crc"] == 0 and st["cobs"] == 0, repr(st))

sta = W.WLAN(W.STA_IF)
sta.active(True)
nets = sta.scan()
check("scan", len(nets) > 0, "%d networks" % len(nets))
t0 = time.ticks_ms()
sta.connect(WIFI_SSID, WIFI_PASS)  # noqa: F821 (from the --pre file)
while not sta.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 20000:
    time.sleep_ms(50)
check("connect", sta.isconnected(), "%d ms, status %d" % (time.ticks_diff(time.ticks_ms(), t0), sta.status()))
cfg = sta.ifconfig()
check("ifconfig", cfg[0] != "0.0.0.0", repr(cfg))
check("rssi", sta.status("rssi") < 0, "%d dBm" % sta.status("rssi"))

ai = S.getaddrinfo("example.com", 80)
check("dns example.com", ai[0][-1][1] == 80, repr(ai[0][-1]))
ok, e = raises(lambda: S.getaddrinfo("no-such-host.invalid", 80), -2)
check("dns unknown", ok, repr(e))

# HTTP the way weather.py does it
s = S.socket()
s.settimeout(8)
s.connect(ai[0][-1])
s.write(b"GET / HTTP/1.0\r\nHost: example.com\r\n\r\n")
s.settimeout(0)
data = bytearray()
buf = bytearray(1024)
t0 = time.ticks_ms()
while time.ticks_diff(time.ticks_ms(), t0) < 15000:
    n = s.readinto(buf)
    if n == 0:
        break
    if n is None:
        time.sleep_ms(2)
        continue
    data += buf[:n]
s.close()
check("http example.com", data[:20].find(b" 200 ") > 0, "%r, %d B" % (bytes(data[:15]), len(data)))

pc = (PC_IP, ECHO)  # noqa: F821 (from --set)
s = S.socket()
s.connect(pc)
payload = bytes(range(256)) * 400
t0 = time.ticks_ms()
s.sendall(payload)
got = bytearray()
while len(got) < len(payload):
    n = s.readinto(buf)
    got += buf[:n]
check("echo 100 KB via WiFi", got == payload, "%d ms" % time.ticks_diff(time.ticks_ms(), t0))
s.close()

s = S.socket()
s.connect((PC_IP, DOWN))  # noqa: F821
N = 2000000
s.write(b"%d\n" % N)
total = 0
bad = 0
big = bytearray(4096)
t0 = time.ticks_ms()
while True:
    n = s.readinto(big)
    if not n:
        break
    if big[0] != total & 0xFF:
        bad += 1
    total += n
dt = time.ticks_diff(time.ticks_ms(), t0)
s.close()
check("download 2 MB", total == N and bad == 0, "%d B/s" % (total * 1000 // dt))

s = S.socket()
s.connect((PC_IP, DISCARD))  # noqa: F821
blk = bytes(range(256)) * 16
n = 0
t0 = time.ticks_ms()
while time.ticks_diff(time.ticks_ms(), t0) < 5000:
    s.write(blk)
    n += len(blk)
dt = time.ticks_diff(time.ticks_ms(), t0)
s.close()
check("upload 5 s", True, "%d B/s" % (n * 1000 // dt))

r = S.socket()
ok, e = raises(lambda: r.connect((PC_IP, REFUSED)), L.ECONNREFUSED)  # noqa: F821
r.close()
check("refused", ok, repr(e))

socks = []
for i in range(4):
    x = S.socket()
    x.connect((PC_IP, ECHO))  # noqa: F821
    socks.append(x)
ok, e = raises(lambda: S.socket(), L.EMFILE)
check("EMFILE", ok, repr(e))
for i, x in enumerate(socks):
    x.write(b"socket %d\n" % i)
check("four at once", all(x.readline() == b"socket %d\n" % i for i, x in enumerate(socks)))
for x in socks:
    x.close()

import asyncio  # noqa: E402


async def aio():
    x = S.socket()
    x.connect((PC_IP, ECHO))  # noqa: F821
    x.setblocking(False)
    rd = asyncio.StreamReader(x)
    wr = asyncio.StreamWriter(x, {})
    wr.write(b"hello asyncio\n")
    await wr.drain()
    line = await asyncio.wait_for_ms(rd.readline(), 3000)
    x.close()
    return line


check("asyncio stream", asyncio.run(aio()) == b"hello asyncio\n")
st = lk.stats()
check("stats at the end", st["crc"] == 0 and st["cobs"] == 0 and st["dropped"] == 0, repr(st))
print("test_host:", "PASS" if not fails else "FAIL %s" % fails)
