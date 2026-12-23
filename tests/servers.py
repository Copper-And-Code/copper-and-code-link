#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Local TCP servers for the host tests: an echo server and a download server.
#   7701 echo: sends back everything it receives
#   7702 download: reads one line "<bytes>\n", sends that many bytes (i & 0xFF), then closes
#   7703 nothing listens there (connection refused)
#   7704 discard: reads and drops everything (upload tests)
#   7705 http: answers any request with a 200 and a 2000-byte body, then closes
#   7706 connect-back (servers on the host, N2): reads one line "MODE ip port [n]\n", closes,
#        then connects to ip:port. MODE echo: sends back what it receives; bye: sends b"bye"
#        and closes; upload: sends n bytes (i & 0xFF) and waits for the other side to close
#   7707 UDP echo: every datagram back to its sender
#   7708 TLS echo (N4), when $TLS_CERT_DIR holds server.pem and server.key (tests/tls_certs.sh:
#        a test CA, a certificate for localhost and 127.0.0.1)
import os
import ssl
import socket
import threading
import time

BIND = os.environ.get("SERVERS_BIND", "127.0.0.1")  # 0.0.0.0 for the companion on WiFi


def echo(c):
    with c:
        while True:
            b = c.recv(65536)
            if not b:
                return
            c.sendall(b)


def download(c):
    with c:
        line = b""
        while not line.endswith(b"\n"):
            b = c.recv(64)
            if not b:
                return
            line += b
        n = int(line)
        block = bytes(i & 0xFF for i in range(65536))
        while n > 0:
            k = min(n, len(block))
            c.sendall(block[:k])
            n -= k


def discard(c):
    with c:
        while c.recv(65536):
            pass


BODY = (b"0123456789abcdef" * 125)


def http(c):
    with c:
        req = b""
        while b"\r\n\r\n" not in req:
            b = c.recv(1024)
            if not b:
                return
            req += b
        c.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: %d\r\nDate: test\r\n\r\n" % len(BODY) + BODY)


def connect_back(c):
    with c:
        line = b""
        while not line.endswith(b"\n"):
            b = c.recv(64)
            if not b:
                return
            line += b
    w = line.split()
    mode, ip, port = w[0], w[1].decode(), int(w[2])
    time.sleep(0.05)
    try:
        d = socket.create_connection((ip, port), 5)
    except OSError as e:
        print("servers: connect-back to %s:%d failed: %s" % (ip, port, e), flush=True)
        return
    with d:
        d.settimeout(30)
        try:
            if mode == b"echo":
                while True:
                    b = d.recv(65536)
                    if not b:
                        return
                    d.sendall(b)
            elif mode == b"bye":
                d.sendall(b"bye")
            elif mode == b"upload":
                n = int(w[3])
                block = bytes(i & 0xFF for i in range(65536))
                while n > 0:
                    k = min(n, len(block))
                    d.sendall(block[:k])
                    n -= k
                while d.recv(4096):
                    pass
        except OSError as e:
            print("servers: connect-back %s: %s" % (mode.decode(), e), flush=True)


def udp_echo():
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.bind((BIND, 7707))
    while True:
        b, a = u.recvfrom(65536)
        u.sendto(b, a)


def serve(port, fn):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((BIND, port))
    s.listen(16)
    while True:
        c, _ = s.accept()
        threading.Thread(target=fn, args=(c,), daemon=True).start()


threading.Thread(target=serve, args=(7701, echo), daemon=True).start()
threading.Thread(target=serve, args=(7704, discard), daemon=True).start()
threading.Thread(target=serve, args=(7705, http), daemon=True).start()
threading.Thread(target=serve, args=(7706, connect_back), daemon=True).start()
threading.Thread(target=udp_echo, daemon=True).start()


def serve_tls(port, fn, cert_dir):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(os.path.join(cert_dir, "server.pem"), os.path.join(cert_dir, "server.key"))
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((BIND, port))
    s.listen(8)
    while True:
        c, _ = s.accept()

        def run(c=c):
            try:
                fn(ctx.wrap_socket(c, server_side=True))
            except (ssl.SSLError, OSError) as e:
                print("servers: tls %s" % e, flush=True)
                c.close()

        threading.Thread(target=run, daemon=True).start()


if os.environ.get("TLS_CERT_DIR"):
    threading.Thread(target=serve_tls, args=(7708, echo, os.environ["TLS_CERT_DIR"]), daemon=True).start()
print("servers: echo 7701, download 7702, discard 7704, http 7705, connect-back 7706, udp echo 7707",
      flush=True)
serve(7702, download)
