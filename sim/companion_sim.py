#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# The companion's side of the link as a PC program, so that the host module
# has tests that run without hardware. The "UART" is a TCP connection on 127.0.0.1.
#
#   python3 sim/companion_sim.py [--port 7700] [--sockets 4]
#   python3 sim/companion_sim.py --serial /dev/ttyACM0   (a real host through a UART<->USB
#                                                       bridge with RTS/CTS at 3 Mbaud)
#
# Real TCP sockets on the PC stand in for the companion's lwIP; the WiFi is a fixed list of
# fake networks. Credentials sent with WIFI_SET are kept in memory and never printed.
# Simulator-only request SIM_CTL (channel 0, op 0x7F, not in docs/link.md) sets faults:
#   payload b"stall"       stop answering anything (link lost, R4)
#   payload b"corrupt N"   flip one bit in every Nth frame sent to the host
#   payload b"drop N"      do not send every Nth DATA event (a lost frame)
#   payload b"restart"     behave as a restarted companion: close all, send a HELLO event
#   payload b"reboot MS HOW"  off for MS (what the host sends is lost), then started again: its
#                          HELLO event sent (HOW ok), lost (lost) or damaged on the wire (bad)
#   payload b"typing N"    1: somebody types a "k" on the keyboard five times a second (TEXT, if
#                          the host has asked for it); 0: no more. Goes on after a reboot
#   payload b"deaf OP N"   the next N requests with this op (hex) are lost
#   payload b"hellos"      reply with the number of HELLO requests received, stalled or not
#   payload b"release F P" the firmware string (_ for a space) and the protocol number in HELLO
#   payload b"tlsbusy MS"  a TLS handshake takes MS more, with no answer to anything meanwhile
#                          (the firmware computing: 4.5 s on the Pico W with a slow chain)
#   payload b"scanlost"    the next WIFI_SCAN has no end: ETIMEDOUT, as the firmware answers then
#   payload b"clear"       no faults
#   payload b"mdns"        reply with the host name and the registered services, as text
#   payload b"bt OP HEX"   a Bluetooth input event on channel 3 (TEXT, KEYS and PAD only if the
#                          host asked for them with INPUT_MODE); b"bt mode" replies the mode
# Servers and UDP sockets bind on $SIM_BIND (default 127.0.0.1) when the host asks 0.0.0.0.
# TLS_START (phase N4) is done with Python's ssl; a checked handshake trusts $SIM_TLS_CA (a PEM
# file, for the tests' own CA) or the PC's roots. Channel 4 keeps an uploaded bundle in memory.
import argparse
import binascii
import re
import ssl
import errno
import os
import selectors
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host"))
from cclink import frame  # noqa: E402
from cclink import link as L  # noqa: E402

FIRMWARE = "sim 1"
BOARD = "PC simulator"
SNDWIN = 8192  # send window per socket
NETWORKS = [  # ssid, bssid, channel, rssi, security, hidden; "password" opens "Lab"
    (b"Lab", bytes.fromhex("020000000001"), 6, -48, 3, 0),
    (b"Guest", bytes.fromhex("020000000002"), 11, -71, 0, 0),
]
SIM_CTL = 0x7F
SIM_BIND = os.environ.get("SIM_BIND", "127.0.0.1")
DGRAM_HDR = 9  # docs/link.md 4: a datagram counts its length plus 9
MDNS_MAX = 4


TLS_MAX = 1  # TLS connections at once, as the firmware


def _builtin():
    # the firmware's built-in roots, read from its generated C source
    try:
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "companion", "src",
                                "roots_builtin.c")).read()
        body = src[src.index("{"):src.index("};")]
        return bytes(int(x, 16) for x in re.findall(r"0x([0-9a-f]{2})", body))
    except (OSError, ValueError):
        return b""


def bundle_count(b):
    i = n = 0
    while i < len(b):
        if i + 2 > len(b):
            return -1
        k = int.from_bytes(b[i:i + 2], "big")
        if k == 0 or i + 2 + k > len(b) or b[i + 2] != 0x30:
            return -1
        i += 2 + k
        n += 1
    return n


BUILTIN = _builtin()


def addr_bytes(ip, port=0):
    return L.pack_addr(ip, port)


M32 = 0xFFFFFFFF


class Sock:
    def __init__(self, rwin, udp=False):
        self.s = None
        self.udp = udp
        self.bound = False
        self.listening = False
        self.backlog = 0
        self.pending = []  # (OS socket, (ip, port)) waiting for ACCEPT
        self.pend_reported = 0
        self.state = "open"  # open, connecting, connected, listening, closed
        self.R = rwin  # host receive window
        self.data_sent = 0  # bytes sent to the host in DATA events (u32)
        self.read = 0  # host's cumulative read counter (CREDIT events)
        self.out = bytearray()  # bytes from SEND events not yet given to the OS socket
        self.taken = 0  # bytes given to the OS socket since OPEN (u32)
        self.reported = 0  # taken in the last WINDOW event
        self.hev = None  # last host event seq on this channel
        self.connect_seq = None
        self.connect_deadline = 0
        self.tls = False

    def credit(self):
        return self.R - ((self.data_sent - self.read) & M32)


class SerialHost:
    """A serial port (the UART<->USB bridge) used where the TCP host connection would be."""

    def __init__(self, path):
        import serial

        self.ser = serial.Serial(path, 115200, timeout=0)

    def fileno(self):
        return self.ser.fileno()

    def setblocking(self, flag):
        pass

    def recv(self, n):
        b = self.ser.read(min(n, max(1, self.ser.in_waiting)))
        if not b:
            raise BlockingIOError
        return b

    def sendall(self, b):
        self.ser.write(b)

    def close(self):
        self.ser.close()


class Sim:
    def __init__(self, port, nsock, verbose, serial_path=None):
        self.port = port
        self.nsock = nsock
        self.verbose = verbose
        self.serial_path = serial_path
        self.sel = selectors.DefaultSelector()
        self.lsock = None
        if not serial_path:
            self.lsock = socket.socket()
            self.lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.lsock.bind(("127.0.0.1", port))
            self.lsock.listen(1)
            self.sel.register(self.lsock, selectors.EVENT_READ, "listen")
        self.host = None
        self.dec = None
        self.ev_seq = {}
        self.stats = dict(rx=0, tx=0, crc=0, cobs=0, dropped=0)
        self.t0 = time.monotonic()
        self.ring = b"0 sim: starting: power on\n"  # LOG_READ
        self.off = None  # (until, how): switched off by b"reboot"
        self.typing = 0  # when the next key is typed, 0: nobody types
        self.deaf = [0, 0]
        self.hellos = 0
        self.release = (FIRMWARE, L.PROTOCOL)
        self.reset_state()
        self.wifi = {"ssid": b"", "pw": b"", "state": 0, "until": 0, "next": 0}
        self.hostname = b"cclink-51a000"
        self.tls_roots = {"stored": None, "up": None}  # channel 4: kept across HELLO, as flash

    def log(self, *a):
        if self.verbose:
            print("sim:", *a, flush=True)

    def reset_state(self):
        for s in getattr(self, "socks", {}).values():
            if s.s:
                try:
                    self.sel.unregister(s.s)
                except (KeyError, ValueError):
                    pass
                s.s.close()
            for c, _ in s.pending:
                c.close()
        self.socks = {}
        self.tls_used = 0
        self.mdns = {}  # id -> (instance, service, proto, port, [txt]): HELLO removes them
        self.bt_mode = 0  # channel 3: nothing is sent until INPUT_MODE
        self.bt_layout = 0
        self.bt_pair = 0  # no inquiry until a PAIR request (the real companion, 12-03)
        self.faults = {"stall": False, "corrupt": 0, "drop": 0}
        self.nframe = 0
        self.ndata = 0

    # -- sending --

    def send(self, kind, chan, seq, op, payload=b""):
        if not self.host or self.faults["stall"] or self.off:
            return
        w = frame.build(kind, chan, seq, op, payload)
        self.nframe += 1
        if self.faults["corrupt"] and self.nframe % self.faults["corrupt"] == 0:
            w[len(w) // 2] ^= 0x10 if w[len(w) // 2] != 0x10 else 0x20
        self.stats["tx"] += 1
        try:
            self.host.sendall(w)
        except OSError:
            self.drop_host()

    def reply(self, chan, seq, op, err=0, payload=b""):
        self.send(frame.REP, chan, seq, op, struct.pack("<h", err) + payload)

    def event(self, chan, op, payload=b""):
        seq = (self.ev_seq.get(chan, -1) + 1) & 0xFF
        self.ev_seq[chan] = seq
        if op == L.DATA and self.faults["drop"]:
            self.ndata += 1
            if self.ndata % self.faults["drop"] == 0:
                return  # lost on the wire
        self.send(frame.EVT, chan, seq, op, payload)

    def hello_fields(self):
        caps = (L.CAP_STA | L.CAP_TCP | L.CAP_TCP_SERVER | L.CAP_UDP | L.CAP_DNS | L.CAP_MDNS
                | L.CAP_TLS | L.CAP_STORED_WIFI | L.CAP_KEYBOARD | L.CAP_GAMEPAD | L.CAP_ATTN | L.CAP_MOUSE)
        return (struct.pack("<HHBI", self.release[1], 1024, self.nsock, caps)
                + L.pack_str(self.release[0]) + L.pack_str(BOARD))

    def restart(self, how="ok"):
        self.reset_state()
        self.t0 = time.monotonic()
        self.ring = b"0 sim: starting: restarted by SIM_CTL\n"
        self.ev_seq = {}
        if how == "bad":
            self.faults["corrupt"] = 1
        if how != "lost":
            self.event(L.CH_SYS, L.HELLO, self.hello_fields())
        self.faults["corrupt"] = 0

    # -- host connection --

    def accept(self):
        c, _ = self.lsock.accept()
        if self.host:
            self.drop_host()
        c.setblocking(False)
        self.host = c
        self.off, self.typing, self.deaf = None, 0, [0, 0]
        self.release = (FIRMWARE, L.PROTOCOL)
        self.dec = frame.Decoder(1024)
        self.sel.register(c, selectors.EVENT_READ, "host")
        self.log("host connected")
        self.restart()

    def drop_host(self):
        if self.host and self.serial_path:
            self.reset_state()
            self.log("serial host error, state reset")
            return
        if self.host:
            try:
                self.sel.unregister(self.host)
            except (KeyError, ValueError):
                pass
            self.host.close()
            self.host = None
        self.reset_state()
        self.log("host gone")

    def host_readable(self):
        try:
            b = self.host.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            b = b""
        if not b:
            self.drop_host()
            return
        if self.off:
            return
        frames = self.dec.feed(b)
        self.stats["crc"] = self.dec.crc_errors
        self.stats["cobs"] = self.dec.cobs_errors
        self.stats["dropped"] = self.dec.dropped
        for kind, chan, seq, op, payload in frames:
            self.stats["rx"] += 1
            self.hellos += kind == frame.REQ and chan == 0 and op == L.HELLO
            if self.faults["stall"] and not (kind == frame.REQ and chan == 0 and op == SIM_CTL):
                continue
            if kind == frame.REQ:
                self.request(chan, seq, op, payload)
            elif kind == frame.EVT:
                self.host_event(chan, seq, op, payload)

    # -- requests --

    def request(self, chan, seq, op, p):
        if self.deaf[1] and op == self.deaf[0]:
            self.deaf[1] -= 1
            return
        if chan == L.CH_SYS:
            if op == L.HELLO:
                self.reset_state()
                self.ev_seq = {}
                self.reply(chan, seq, op, 0, self.hello_fields())
            elif op == L.PING:
                self.reply(chan, seq, op, 0, p)
            elif op == L.STATS:
                st = self.stats
                up = int((time.monotonic() - self.t0) * 1000)
                self.reply(chan, seq, op, 0, struct.pack("<6I", st["rx"], st["tx"], st["crc"],
                                                         st["cobs"], st["dropped"], up))
            elif op == L.LOG_LEVEL:
                self.reply(chan, seq, op)
            elif op == L.LOG_READ:
                n = 256  # in pieces, as a long log goes
                part, self.ring = self.ring[:n], self.ring[n:]
                self.reply(chan, seq, op, 0, part)
            elif op == SIM_CTL:
                self.sim_ctl(chan, seq, op, bytes(p))
            else:
                self.reply(chan, seq, op, L.EOPNOTSUPP)
        elif chan == L.CH_WIFI:
            self.wifi_req(chan, seq, op, p)
        elif chan == L.CH_NAMES and op in (L.HOSTNAME, L.MDNS_ADD, L.MDNS_DEL):
            self.mdns_req(chan, seq, op, bytes(p))
        elif chan == L.CH_NAMES and op == L.RESOLVE:
            name, i = L.unpack_str(p, 0)
            try:
                ai = socket.getaddrinfo(name.decode(), 0, socket.AF_INET, socket.SOCK_STREAM)
                self.reply(chan, seq, op, 0, addr_bytes(ai[0][4][0]))
            except (OSError, UnicodeError):
                self.reply(chan, seq, op, L.EHOSTUNREACH)  # host maps it to OSError(-2)
        elif chan == L.CH_BT:
            self.bt_req(chan, seq, op, bytes(p))
        elif chan == L.CH_TLS:
            self.tls_req(chan, seq, op, bytes(p))
        elif L.CH_SOCK <= chan < L.CH_SOCK + self.nsock:
            self.sock_req(chan, seq, op, p)
        else:
            self.reply(chan, seq, op, L.EOPNOTSUPP)

    def bt_req(self, chan, seq, op, p):
        if op == L.INPUT_MODE:
            if len(p) < 2:
                return self.reply(chan, seq, op, L.EINVAL)
            self.bt_mode = p[0] & 0x3F
            self.bt_layout = 1 if p[1] == 1 else 0  # the simulator's "switch" is US
            self.reply(chan, seq, op, 0, bytes((self.bt_layout,)))
        elif op == L.BT_DEVICES:
            self.reply(chan, seq, op, 0, b"\0")
        elif op == L.BT_PAIR and p:
            self.bt_pair = p[0]
            self.reply(chan, seq, op)
            self.event(chan, L.BT_PAIRING, bytes((1 if p[0] else 0,)))
        elif op == L.BT_FORGET:
            self.reply(chan, seq, op)
        else:
            self.reply(chan, seq, op, L.EOPNOTSUPP if op not in (L.BT_PAIR,) else L.EINVAL)

    def bt_event(self, op, payload):
        need = {L.BT_TEXT: 1, L.BT_KEYS: 2, L.BT_PAD: 4, L.BT_MOUSE: 32}.get(op, 0)
        if need and not self.bt_mode & need:
            return False
        self.event(L.CH_BT, op, payload)
        return True

    def sim_ctl(self, chan, seq, op, p):
        w = p.split()
        if w[0] == b"stall":
            self.faults["stall"] = True
            return  # no reply: the link is lost from now on
        if w[0] in (b"corrupt", b"drop"):
            # answer first, then start the fault: the reply itself is never damaged
            self.reply(chan, seq, op)
            self.nframe = 0
            self.ndata = 0
            self.faults[w[0].decode()] = int(w[1])
            return
        elif w[0] == b"scanlost":
            self.faults["scanlost"] = 1
        elif w[0] == b"tlsbusy":
            self.faults["tlsbusy"] = int(w[1])
        elif w[0] == b"clear":
            self.faults = {"stall": False, "corrupt": 0, "drop": 0}
        elif w[0] == b"mdns":
            lines = [self.hostname]
            for k in sorted(self.mdns):
                inst, svc, proto, port, txt = self.mdns[k]
                lines.append(b"%d %s.%s.%s:%d %s" % (k, inst, svc, b"_tcp" if proto else b"_udp",
                                                     port, b",".join(txt)))
            self.reply(chan, seq, op, 0, b"\n".join(lines))
            return
        elif w[0] == b"reboot":
            self.reply(chan, seq, op)
            self.off = (time.monotonic() + int(w[1]) / 1000, w[2].decode())
            return
        elif w[0] == b"typing":
            self.typing = time.monotonic() if int(w[1]) else 0
        elif w[0] == b"deaf":
            self.deaf = [int(w[1], 16), int(w[2])]
        elif w[0] == b"hellos":
            self.reply(chan, seq, op, 0, struct.pack("<I", self.hellos))
            return
        elif w[0] == b"release":
            self.release = (w[1].decode().replace("_", " "), int(w[2]))
        elif w[0] == b"restart":
            self.reply(chan, seq, op)
            self.restart()
            return
        elif w[0] == b"bt":
            if w[1] == b"mode":
                return self.reply(chan, seq, op, 0, bytes((self.bt_mode, self.bt_layout)))
            self.reply(chan, seq, op)
            self.bt_event(int(w[1], 16), bytes.fromhex(w[2].decode()) if len(w) > 2 else b"")
            return
        self.reply(chan, seq, op)

    # -- mDNS --

    def mdns_req(self, chan, seq, op, p):
        try:
            if op == L.HOSTNAME:
                name, _ = L.unpack_str(p, 0)
                if name:
                    self.hostname = name
                    self.log("hostname set, %d chars" % len(name))
                self.reply(chan, seq, op, 0, L.pack_str(self.hostname))
            elif op == L.MDNS_ADD:
                inst, i = L.unpack_str(p, 0)
                svc, i = L.unpack_str(p, i)
                proto, port, n = p[i], struct.unpack("<H", p[i + 1:i + 3])[0], p[i + 3]
                i += 4
                txt = []
                for _ in range(n):
                    t, i = L.unpack_str(p, i)
                    txt.append(t)
                if not inst or not svc.startswith(b"_") or proto > 1 or sum(len(t) + 1 for t in txt) > 255:
                    self.reply(chan, seq, op, L.EINVAL)
                    return
                free = [k for k in range(MDNS_MAX) if k not in self.mdns]
                if not free:
                    self.reply(chan, seq, op, L.ENOMEM)
                    return
                self.mdns[free[0]] = (inst, svc, proto, port, txt)
                self.log("mdns: service %d %s" % (free[0], svc.decode()))
                self.reply(chan, seq, op, 0, bytes([free[0]]))
            elif op == L.MDNS_DEL:
                if self.mdns.pop(p[0], None) is None:
                    self.reply(chan, seq, op, L.EINVAL)
                else:
                    self.reply(chan, seq, op)
        except (IndexError, struct.error):
            self.reply(chan, seq, op, L.EINVAL)

    # -- WiFi --

    def wifi_req(self, chan, seq, op, p):
        wf = self.wifi
        if op == L.WIFI_SET:
            ssid, i = L.unpack_str(p, 0)
            pw, i = L.unpack_str(p, i)
            wf["ssid"], wf["pw"] = ssid, pw
            self.log("WIFI_SET ssid_len=%d pass_len=%d" % (len(ssid), len(pw)))
            self.reply(chan, seq, op)
        elif op == L.WIFI_JOIN:
            if not wf["ssid"]:
                self.reply(chan, seq, op, L.EINVAL)
                return
            wf["state"] = 1
            wf["next"] = time.monotonic() + 0.3
            self.reply(chan, seq, op)
            self.event(L.CH_WIFI, L.WIFI_STATE, bytes([1]))
        elif op == L.WIFI_LEAVE:
            wf["state"] = 0
            self.reply(chan, seq, op)
            self.event(L.CH_WIFI, L.WIFI_STATE, bytes([0]))
        elif op == L.WIFI_STATUS:
            up = wf["state"] == 3
            ip = "192.168.4.2" if up else "0.0.0.0"
            pl = (bytes([wf["state"]]) + struct.pack("<b", -48 if up else 0) + addr_bytes(ip)
                  + addr_bytes("255.255.255.0") + addr_bytes("192.168.4.1" if up else "0.0.0.0")
                  + addr_bytes("192.168.4.1" if up else "0.0.0.0")
                  + L.pack_str(wf["ssid"] if up else b""))
            self.reply(chan, seq, op, 0, pl)
        elif op == L.WIFI_SCAN:
            wf["scan"] = seq  # as companion/src/scan.h: it waits for a join that is on
            self.wifi_scan()
        elif op == L.WIFI_FORGET:
            wf["ssid"] = wf["pw"] = b""
            self.reply(chan, seq, op)
        else:
            self.reply(chan, seq, op, L.EOPNOTSUPP)

    def wifi_scan(self):
        wf = self.wifi
        if wf.get("scan") is None or wf["state"] == 1:
            return
        seq, wf["scan"] = wf["scan"], None
        if self.faults.get("scanlost"):  # the scan had no end and was given up
            self.faults["scanlost"] = 0
            return self.reply(L.CH_WIFI, seq, L.WIFI_SCAN, L.ETIMEDOUT)
        pl = bytearray([len(NETWORKS)])
        for ssid, bssid, ch, rssi, sec, hid in NETWORKS:
            pl += L.pack_str(ssid) + bssid + struct.pack("<BbBB", ch, rssi, sec, hid)
        self.reply(L.CH_WIFI, seq, L.WIFI_SCAN, 0, bytes(pl))

    def wifi_tick(self):
        wf = self.wifi
        if wf["state"] == 1 and time.monotonic() >= wf["next"]:
            names = {n[0]: n for n in NETWORKS}
            if wf["ssid"] not in names:
                wf["state"] = 5
            elif names[wf["ssid"]][4] and wf["pw"] != b"password":
                wf["state"] = 6
            else:
                wf["state"] = 3
            self.event(L.CH_WIFI, L.WIFI_STATE, bytes([wf["state"]]))
        self.wifi_scan()

    # -- sockets --

    def sock_req(self, chan, seq, op, p):
        slot = chan - L.CH_SOCK
        s = self.socks.get(slot)
        if op == L.OPEN:
            if s:
                self.close_sock(slot, s)  # the host thinks it is free: it is (as the firmware)
            typ, win = struct.unpack("<BI", p[:5])
            if typ not in (1, 2):
                self.reply(chan, seq, op, L.EOPNOTSUPP)
                return
            s = Sock(win, typ == 2)
            if s.udp:
                s.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.s.setblocking(False)
                s.state = "connected"  # a datagram socket can send at once
            self.socks[slot] = s
            self.ev_seq.pop(chan, None)  # OPEN resets both event counters of the channel
            self.reply(chan, seq, op, 0, struct.pack("<I", SNDWIN))
            return
        if not s:
            self.reply(chan, seq, op, L.EBADF)
            return
        if op == L.BIND:
            self.sock_bind(chan, seq, op, slot, s, p)
            return
        if op == L.LISTEN:
            if s.udp or not s.bound or s.state != "open":
                self.reply(chan, seq, op, L.EINVAL)
                return
            s.backlog = max(1, min(p[0], self.nsock))
            s.s.listen(s.backlog)
            s.listening = True
            s.state = "listening"
            self.sel.register(s.s, selectors.EVENT_READ, ("listen", slot))
            self.reply(chan, seq, op)
            return
        if op == L.ACCEPT:
            self.sock_accept(chan, seq, op, slot, s, p)
            return
        if op == L.TLS_START:
            self.tls_start(chan, seq, op, slot, s, bytes(p))
            return
        if op == L.CONNECT:
            if s.udp:
                self.reply(chan, seq, op, L.EOPNOTSUPP)  # the host keeps a UDP peer itself
                return
            (ip, port), i = L.unpack_addr(p, 0)
            tmo = struct.unpack("<H", p[i:i + 2])[0]
            if self.wifi["state"] != 3:
                self.reply(chan, seq, op, L.EHOSTUNREACH)
                return
            so = s.s or socket.socket()  # bound already, or a new one
            so.setblocking(False)
            try:
                so.connect((ip, port))
            except BlockingIOError:
                pass
            except OSError as e:
                so.close()
                self.reply(chan, seq, op, e.errno or L.EIO)
                return
            s.s = so
            s.state = "connecting"
            s.connect_seq = seq
            s.connect_deadline = time.monotonic() + tmo / 1000
            self.sel.register(so, selectors.EVENT_WRITE, ("sock", slot))
        elif op == L.CLOSE:
            self.close_sock(slot, s)
            self.reply(chan, seq, op)
        elif op == L.SETOPT:
            if p[:1] == b"\x03" and s.udp:
                s.s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1 if struct.unpack("<I", p[1:5])[0] else 0)
            self.reply(chan, seq, op)
        else:
            self.reply(chan, seq, op, L.EOPNOTSUPP)

    def host_event(self, chan, seq, op, p):
        slot = chan - L.CH_SOCK
        s = self.socks.get(slot)
        if not s or s.state == "closed":
            return
        gap = s.hev is not None and ((s.hev + 1) & 0xFF) != seq
        s.hev = seq
        if gap:
            self.log("host event gap on socket", slot)
            self.sock_closed(slot, s, L.ECONNRESET)
            return
        if op == L.SENDTO and s.udp:
            try:
                (ip, port), i = L.unpack_addr(p, 0)
                s.s.sendto(bytes(p[i:]), (ip, port))
                if not s.bound:
                    s.bound = True
                    self.update_interest(slot, s)
            except OSError as e:
                self.log("sendto:", e)  # UDP: the datagram is lost, the socket stays
            s.taken = (s.taken + len(p) - 7 + DGRAM_HDR) & M32
            self.flush(slot, s)
            return
        if op == L.SEND:
            if s.state != "connected":
                self.sock_closed(slot, s, L.ENOTCONN)
                return
            s.out += p
            if len(s.out) > SNDWIN:
                self.sock_closed(slot, s, L.ECONNRESET)  # the host broke the window
                return
            self.flush(slot, s)
        elif op == L.CREDIT:
            s.read = struct.unpack("<I", p[:4])[0]
            self.update_interest(slot, s)

    # -- TLS (phase N4) --

    def tls_start(self, chan, seq, op, slot, s, p):
        try:
            name, i = L.unpack_str(p, 0)
            flags, tmo = p[i], struct.unpack("<H", p[i + 1:i + 3])[0]
        except (IndexError, struct.error):
            return self.reply(chan, seq, op, L.EINVAL)
        if s.udp or s.state != "connected" or s.tls or s.out or ((flags & 1) and not name):
            return self.reply(chan, seq, op, L.EINVAL)
        if self.tls_used >= TLS_MAX:
            return self.reply(chan, seq, op, L.ENOMEM)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if flags & 1:
            if os.environ.get("SIM_TLS_CA"):
                ctx.load_verify_locations(cafile=os.environ["SIM_TLS_CA"])
            else:
                ctx.load_default_certs()
        else:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        try:
            self.sel.unregister(s.s)
        except (KeyError, ValueError):
            pass
        s.s.setblocking(True)
        s.s.settimeout((tmo or 15000) / 1000)
        self.tls_used += 1
        s.tls = True  # counted until the socket is closed, as the firmware
        if self.faults.get("tlsbusy"):
            time.sleep(self.faults["tlsbusy"] / 1000)  # nothing is read or answered meanwhile
        try:
            ss = ctx.wrap_socket(s.s, server_hostname=name.decode() or None)
        except ssl.SSLCertVerificationError as e:
            vflags = 0x04 if e.verify_code == 62 else (0x01 if e.verify_code == 10 else 0x08)
            self.log("TLS certificate refused:", e.verify_message)
            self.reply(chan, seq, op, L.ECONNABORTED, struct.pack("<iI", -9984, vflags))
            return self.sock_closed(slot, s, L.ECONNABORTED)
        except (ssl.SSLError, OSError) as e:
            err = L.ETIMEDOUT if isinstance(e, TimeoutError) else L.ECONNABORTED
            self.log("TLS handshake failed:", e)
            self.reply(chan, seq, op, err, struct.pack("<iI", 0, 0))
            return self.sock_closed(slot, s, err)
        ss.setblocking(False)
        s.s = ss
        self.log("TLS up on socket", slot, ss.version())
        self.reply(chan, seq, op)
        self.update_interest(slot, s)

    def tls_req(self, chan, seq, op, p):
        t = self.tls_roots
        if op == L.TLS_INFO:
            stored = t["stored"]
            b = stored if stored is not None else BUILTIN
            pl = struct.pack("<BBBIBBII", TLS_MAX, self.tls_used, 1, int(time.time()),
                             1 if stored is not None else 0, bundle_count(b), len(b),
                             binascii.crc32(b) & M32)
            self.reply(chan, seq, op, 0, pl)
        elif op == L.TLS_ROOTS_PUT:
            off = struct.unpack("<I", p[:4])[0]
            part = p[4:]
            if off == 0:
                t["up"] = bytearray()
                t["stored"] = None
            if t["up"] is None or off != len(t["up"]) or not part or len(t["up"]) + len(part) > 32768:
                return self.reply(chan, seq, op, L.EINVAL)
            t["up"] += part
            self.reply(chan, seq, op)
        elif op == L.TLS_ROOTS_COMMIT:
            n, crc = struct.unpack("<II", p[:8])
            up, t["up"] = t["up"], None
            if up is None or n != len(up) or crc != binascii.crc32(up) & M32 or bundle_count(bytes(up)) <= 0:
                return self.reply(chan, seq, op, L.EINVAL)
            t["stored"] = bytes(up)
            self.reply(chan, seq, op, 0, bytes([bundle_count(t["stored"])]))
        elif op == L.TLS_ROOTS_RESET:
            t["stored"] = t["up"] = None
            self.reply(chan, seq, op)
        elif op == L.TLS_TIME_SET:
            self.reply(chan, seq, op)  # the PC has its clock
        else:
            self.reply(chan, seq, op, L.EOPNOTSUPP)

    def close_sock(self, slot, s):
        for c, _ in s.pending:
            c.close()
        s.pending = []
        if s.tls:
            self.tls_used -= 1
            s.tls = False
        if s.s:
            try:
                self.sel.unregister(s.s)
            except (KeyError, ValueError):
                pass
            s.s.close()
        self.socks.pop(slot, None)

    def update_interest(self, slot, s):
        if not s.s or s.state != "connected":
            return
        ev = 0
        if s.udp:
            ev = selectors.EVENT_READ if s.bound else 0  # datagrams without room are dropped
        elif s.credit() > 0:
            ev |= selectors.EVENT_READ
        if s.out:
            ev |= selectors.EVENT_WRITE
        try:
            if ev:
                self.sel.modify(s.s, ev, ("sock", slot))
            else:
                self.sel.unregister(s.s)
        except KeyError:
            if ev:
                self.sel.register(s.s, ev, ("sock", slot))

    def flush(self, slot, s):
        if s.out and s.s and not s.udp:
            try:
                n = s.s.send(s.out)
                del s.out[:n]
                s.taken = (s.taken + n) & M32
            except (BlockingIOError, ssl.SSLWantWriteError, ssl.SSLWantReadError):
                pass
            except OSError as e:
                self.sock_closed(slot, s, e.errno or L.ECONNRESET)
                return
        grown = (s.taken - s.reported) & M32
        if grown and (grown >= SNDWIN // 4 or not s.out):
            s.reported = s.taken
            self.event(L.CH_SOCK + slot, L.WINDOW, struct.pack("<I", s.taken))
        self.update_interest(slot, s)

    def sock_closed(self, slot, s, err):
        self.event(L.CH_SOCK + slot, L.CLOSED, struct.pack("<h", err))
        if s.s:
            try:
                self.sel.unregister(s.s)
            except (KeyError, ValueError):
                pass
            s.s.close()
            s.s = None
        s.state = "closed"

    def sock_event(self, slot, mask):
        s = self.socks.get(slot)
        if not s or not s.s:
            return
        if s.state == "connecting":
            err = s.s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            chan = L.CH_SOCK + slot
            if err:
                self.sel.unregister(s.s)
                s.s.close()
                s.s = None
                s.state = "open"
                self.reply(chan, s.connect_seq, L.CONNECT, err)
            else:
                s.state = "connected"
                self.reply(chan, s.connect_seq, L.CONNECT)
                self.update_interest(slot, s)
            return
        if s.udp:
            try:
                b, (ip, port) = s.s.recvfrom(65536)
            except (BlockingIOError, OSError):
                return
            n = len(b)
            if n > 1024 - 7 or s.credit() < n + DGRAM_HDR:
                self.log("datagram of %d bytes dropped" % n)
                return
            s.data_sent = (s.data_sent + n + DGRAM_HDR) & M32
            self.event(L.CH_SOCK + slot, L.DATAGRAM, addr_bytes(ip, port) + b)
            return
        if mask & selectors.EVENT_WRITE:
            self.flush(slot, s)
        if mask & selectors.EVENT_READ and s.credit() > 0 and s.state == "connected":
            try:
                b = s.s.recv(min(s.credit(), 1024))
            except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError):
                return
            except OSError as e:
                self.sock_closed(slot, s, e.errno or L.ECONNRESET)
                return
            if not b:
                self.sock_closed(slot, s, 0)
                return
            s.data_sent = (s.data_sent + len(b)) & M32
            self.event(L.CH_SOCK + slot, L.DATA, b)
            self.update_interest(slot, s)

    def sock_bind(self, chan, seq, op, slot, s, p):
        try:
            (ip, port), _ = L.unpack_addr(p, 0)
        except (OSError, IndexError):
            self.reply(chan, seq, op, L.EINVAL)
            return
        if s.bound or s.state not in ("open", "connected") or (not s.udp and s.state != "open"):
            self.reply(chan, seq, op, L.EINVAL)
            return
        if not s.s:
            s.s = socket.socket()
            s.s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.s.setblocking(False)
        try:
            s.s.bind((SIM_BIND if ip == "0.0.0.0" else ip, port))
        except OSError as e:
            self.reply(chan, seq, op, L.EADDRINUSE if e.errno == errno.EADDRINUSE else L.EINVAL)
            return
        s.bound = True
        self.update_interest(slot, s)
        self.reply(chan, seq, op, 0, addr_bytes(ip, s.s.getsockname()[1]))

    def listen_ready(self, slot):
        s = self.socks.get(slot)
        if not s or not s.listening:
            return
        try:
            c, a = s.s.accept()
        except OSError:
            return
        if len(s.pending) >= s.backlog:
            c.close()  # as a full backlog: refused
            self.log("listen %d: backlog full" % slot)
            return
        c.setblocking(False)
        s.pending.append((c, a))
        self.report_pending(slot, s)

    def report_pending(self, slot, s):
        if len(s.pending) != s.pend_reported:
            s.pend_reported = len(s.pending)
            self.event(L.CH_SOCK + slot, L.PENDING, bytes([len(s.pending)]))

    def sock_accept(self, chan, seq, op, slot, s, p):
        if not s.listening or len(p) < 5:
            self.reply(chan, seq, op, L.EINVAL)
            return
        n, win = struct.unpack("<BI", p[:5])
        if not (0 <= n < self.nsock) or n == slot:
            self.reply(chan, seq, op, L.EINVAL)
            return
        if not s.pending:
            self.reply(chan, seq, op, L.EAGAIN)
            return
        c, (ip, port) = s.pending.pop(0)
        old = self.socks.get(n)
        if old:
            self.close_sock(n, old)  # the host thinks it is free: it is, as with OPEN
        ns = Sock(win)
        ns.s = c
        ns.state = "connected"
        self.socks[n] = ns
        self.ev_seq.pop(L.CH_SOCK + n, None)  # ACCEPT resets the new channel as OPEN does
        self.reply(chan, seq, op, 0, struct.pack("<I", SNDWIN) + addr_bytes(ip, port))
        self.update_interest(n, ns)
        self.report_pending(slot, s)

    def tick(self):
        now = time.monotonic()
        if self.off:
            if now < self.off[0]:
                return
            how, self.off = self.off[1], None
            self.dec = frame.Decoder(1024)
            self.restart(how)
        if self.typing and now >= self.typing:
            self.typing = now + 0.2
            self.bt_event(L.BT_TEXT, b"k")
        self.wifi_tick()
        for slot, s in list(self.socks.items()):
            if s.tls and s.s and s.state == "connected" and s.credit() > 0 and s.s.pending():
                self.sock_event(slot, selectors.EVENT_READ)  # decrypted bytes the selector cannot see
            if s.state == "connecting" and now > s.connect_deadline:
                self.sel.unregister(s.s)
                s.s.close()
                s.s = None
                s.state = "open"
                self.reply(L.CH_SOCK + slot, s.connect_seq, L.CONNECT, L.ETIMEDOUT)

    def run(self):
        if self.serial_path:
            self.host = SerialHost(self.serial_path)
            self.dec = frame.Decoder(1024)
            self.sel.register(self.host, selectors.EVENT_READ, "host")
            print("sim: on %s, %d sockets" % (self.serial_path, self.nsock), flush=True)
            self.restart()
        else:
            print("sim: listening on 127.0.0.1:%d, %d sockets" % (self.port, self.nsock), flush=True)
        while True:
            for key, mask in self.sel.select(0.02):
                d = key.data
                if d == "listen":
                    self.accept()
                elif d == "host":
                    self.host_readable()
                elif d[0] == "listen":
                    self.listen_ready(d[1])
                else:
                    self.sock_event(d[1], mask)
            self.tick()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7700)
    ap.add_argument("--sockets", type=int, default=4)
    ap.add_argument("--serial", help="serial port of a UART<->USB bridge instead of TCP")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    try:
        Sim(a.port, a.sockets, a.v, a.serial).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
