# SPDX-License-Identifier: MIT
# HTTPS downloads in a row on the V1.3, reading to the end of the connection (EOF), with a
# socket timeout: a hang shows as OSError(110) with the bytes received against Content-Length
# (all of it: the end of the stream was lost; less: the data stalled).
#   python3 tests/board_run.py tests/tls_soak_v13.py --keep-boot --set ROUNDS=20 --timeout 1500
import socket
import ssl
import time

from cclink import link as L

ROUNDS = int(globals().get("ROUNDS", 20))
SIZE = int(globals().get("SIZE", 500000))
HOST = globals().get("HOST", "speed.cloudflare.com")
lk = L.default()
print("companion:", (lk.info or lk.hello())["firmware"])
res = {"ok": 0, "eof_lost": 0, "stalled": 0, "other": 0}
buf = bytearray(2048)
for r in range(ROUNDS):
    s = socket.socket()
    s.settimeout(15)
    n = body = 0
    clen = None
    t0 = time.ticks_ms()
    try:
        s.connect(socket.getaddrinfo(HOST, 443)[0][-1])
        s = ssl.wrap_socket(s, server_hostname=HOST, cert_reqs=ssl.CERT_REQUIRED)
        s.write(b"GET /__down?bytes=%d HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n" % (SIZE, HOST.encode()))
        while True:
            line = s.readline()
            if line.lower().startswith(b"content-length:"):
                clen = int(line.split(b":")[1])
            if line in (b"\r\n", b""):
                break
        while True:
            k = s.readinto(buf)
            if not k:
                break
            body += k
        res["ok"] += 1
        print("round %d: ok %d B in %d ms" % (r, body, time.ticks_diff(time.ticks_ms(), t0)))
    except OSError as e:
        kind = "eof_lost" if clen is not None and body >= clen else ("stalled" if e.args[0] == 110 else "other")
        res[kind] += 1
        print("round %d: %s %r: body %d of %s, after %d ms; stats %s" % (
            r, kind.upper(), e, body, clen, time.ticks_diff(time.ticks_ms(), t0), lk.stats()))
        log = b""
        for _ in range(16):  # the companion's own view of the stall (its bench log)
            b = lk.request(L.CH_SYS, 0x05)
            if not b:
                break
            log += b
        for line in log.decode("utf-8", "replace").splitlines():
            if any(k in line for k in ("stalled", " tls: rx", " tcp: state", "pbuf pool")):
                print("   companion:", line)
    s.close()
print("tls_soak:", res)
