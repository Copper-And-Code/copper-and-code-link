# SPDX-License-Identifier: MIT
# Gate N4 on the V1.3 (V13LINK with ssl/tls frozen) with the real companion 0.5 on WiFi:
# HTTPS to public sites with the certificate checked against the built-in roots, refused
# certificates, the clock, memory on the companion, time of a handshake, a download.
#   python3 tests/board_run.py tests/tls_v13.py --keep-boot --timeout 300
import socket
import ssl
import time

from cclink import link as L
from cclink import tls

fails = []


def check(name, cond, extra=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        fails.append(name)


lk = L.default()
print("companion:", lk.info["firmware"] if lk.info else lk.hello()["firmware"])
for _ in range(150):  # SNTP after the WiFi join
    i = tls.info()
    if i["clock"] != "none":
        break
    time.sleep_ms(200)
print("tls:", i)
check("clock set by SNTP", i["clock"] == "sntp" and i["time"] > 1764547200, repr(i))
check("built-in roots, 12", i["roots"] == "built-in" and i["count"] == 12)


def heap():
    return lk.stats().get("heap_free", -1)


def get(host, path="/", verify=True, limit=4096):
    """HTTPS GET: (status line, bytes read, handshake ms, total ms)."""
    t0 = time.ticks_ms()
    a = socket.getaddrinfo(host, 443)[0][-1]
    s = socket.socket()
    s.settimeout(20)  # a stall is an error here, not a hang
    try:
        s.connect(a)
        t1 = time.ticks_ms()
        s = ssl.wrap_socket(s, server_hostname=host, cert_reqs=ssl.CERT_REQUIRED if verify else ssl.CERT_NONE)
        t2 = time.ticks_ms()
        s.write(b"GET %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\nUser-Agent: cclink-test\r\n\r\n"
                % (path.encode(), host.encode()))
        status = s.readline().strip()
        n = len(status)
        buf = bytearray(2048)
        while n < limit:
            k = s.readinto(buf)
            if not k:
                break
            n += k
        return status, n, time.ticks_diff(t2, t1), time.ticks_diff(time.ticks_ms(), t0)
    finally:
        s.close()


h0 = heap()
print("companion heap free before: %d" % h0)
for host in ("www.google.com", "github.com", "api.open-meteo.com", "example.com"):
    try:
        st, n, hs, tot = get(host)
        check("HTTPS %s, certificate checked" % host, st.startswith(b"HTTP/1.1 "),
              "%r, %d B, handshake %d ms, total %d ms" % (st, n, hs, tot))
    except OSError as e:
        check("HTTPS %s, certificate checked" % host, False, repr(e))
    print("  companion heap free: %d" % heap())



def badssl(host, verify=True):
    """get() from a badssl.com host. The site drops connections at times (2026-12-04: 5 of 12
    from a PC too), and that says nothing about the certificate: an attempt that ends in a
    network error is made again, three times in all. Gives (result, None) or (None, the errors)."""
    errs = []
    for attempt in range(3):
        try:
            return get(host, verify=verify), None
        except OSError as e:
            errs.append(e.args[0])
            if e.args[0] not in (103, 104, 110, 111, 113):  # an answer about the certificate
                break
            time.sleep(2)
    return None, errs


for host in ("expired.badssl.com", "wrong.host.badssl.com", "self-signed.badssl.com",
             "untrusted-root.badssl.com"):
    r, errs = badssl(host)
    check("refused: %s" % host, r is None and errs[-1] == -9984,
          "errors %s" % errs if r is None else "accepted")

r, errs = badssl("self-signed.badssl.com", verify=False)
check("CERT_NONE: self-signed accepted", r is not None and r[0].startswith(b"HTTP/1.1 "),
      "%r" % r[0] if r else "errors %s" % errs)

# a download: speed through TLS (records of 16 KB)
try:
    t0 = time.ticks_ms()
    st, n, hs, tot = get("speed.cloudflare.com", "/__down?bytes=500000", limit=510000)
    check("HTTPS download 500 KB", n > 500000, "%r, %d B in %d ms (%.0f KB/s), handshake %d ms"
          % (st, n, tot, n / max(1, tot) * 1000 / 1024, hs))
except OSError as e:
    check("HTTPS download 500 KB", False, repr(e))
h1 = heap()
print("companion heap free after: %d (before %d)" % (h1, h0))
check("companion heap back after the TLS sockets", abs(h1 - h0) < 2048, "%d -> %d" % (h0, h1))
check("TLS_INFO: none in use", tls.info()["in_use"] == 0)
print("tls_v13:", "PASS" if not fails else "FAIL %s" % fails)
