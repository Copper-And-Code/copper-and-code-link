# SPDX-License-Identifier: MIT
# Host side of the link (docs/link.md): transport, requests with timeouts, events.
# MicroPython first; also runs on CPython for the tests.
import struct
import sys

try:
    import select
except ImportError:  # pragma: no cover
    select = None

from . import frame

try:
    from time import ticks_ms, ticks_diff, ticks_add, sleep_ms
except ImportError:  # CPython
    import time as _t

    def ticks_ms():
        return int(_t.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b

    def ticks_add(a, b):
        return a + b

    def sleep_ms(ms):
        _t.sleep(ms / 1000)


PROTOCOL = 1  # what is on the wire (docs/link.md): both sides must have the same
VERSION = "0.7.0"  # this release; the companion's is FW_VERSION in companion/src/companion.h

# errno values (docs/link.md section 6)
EIO, EBADF, EAGAIN, ENOMEM, EINVAL, EMFILE = 5, 9, 11, 12, 22, 24
EMSGSIZE, EOPNOTSUPP, EADDRINUSE, ECONNRESET, ENOTCONN, ETIMEDOUT = 90, 95, 98, 104, 107, 110
ECONNABORTED, EPROTONOSUPPORT = 103, 93
WRITE_STALL_MS = 5000  # CTS held longer than this while writing a frame: the link is lost
write_stalls = [0, 0]  # frames that had to wait for CTS, frames given up (bench counters)
ECONNREFUSED, EHOSTUNREACH, EALREADY, EINPROGRESS = 111, 113, 114, 115

# channels
CH_SYS, CH_WIFI, CH_NAMES, CH_BT, CH_TLS, CH_SOCK = 0, 1, 2, 3, 4, 16

# ops
HELLO, PING, STATS, LOG_LEVEL, LOG_READ = 0x01, 0x02, 0x03, 0x04, 0x05
WIFI_SET, WIFI_JOIN, WIFI_LEAVE, WIFI_STATUS, WIFI_SCAN, WIFI_FORGET = 0x10, 0x11, 0x12, 0x13, 0x14, 0x15
WIFI_STATE = 0x18
RESOLVE, HOSTNAME, MDNS_ADD, MDNS_DEL = 0x20, 0x21, 0x22, 0x23
OPEN, CONNECT, SEND, CREDIT, CLOSE, SETOPT, BIND, LISTEN = 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37
DATA, CLOSED, PENDING, WINDOW, ACCEPT, SENDTO, DATAGRAM = 0x38, 0x39, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E
TLS_START = 0x3F
TLS_INFO, TLS_ROOTS_PUT, TLS_ROOTS_COMMIT, TLS_ROOTS_RESET, TLS_TIME_SET = 0x50, 0x51, 0x52, 0x53, 0x54
INPUT_MODE, BT_DEVICES, BT_PAIR, BT_FORGET = 0x40, 0x41, 0x42, 0x43
BT_TEXT, BT_KEYS, BT_PAD, BT_DEVICE, BT_PAIRING, BT_MOUSE = 0x48, 0x49, 0x4A, 0x4B, 0x4C, 0x4D

# capability bits
CAP_STA, CAP_AP, CAP_TCP, CAP_TCP_SERVER, CAP_UDP, CAP_DNS = 1, 2, 4, 8, 16, 32
CAP_MDNS, CAP_TLS, CAP_KEYBOARD, CAP_GAMEPAD, CAP_STORED_WIFI = 64, 128, 256, 512, 1024
CAP_ATTN, CAP_MOUSE = 2048, 4096


def pack_str(s):
    if isinstance(s, str):
        s = s.encode()
    if len(s) > 255:
        raise OSError(EINVAL)
    return bytes([len(s)]) + s


def unpack_str(b, i):
    n = b[i]
    return bytes(b[i + 1:i + 1 + n]), i + 1 + n


def pack_addr(ip, port):
    """('a.b.c.d', port) as an addr field (IPv4 only in version 1)."""
    parts = [int(p) for p in ip.split(".")]
    if len(parts) != 4:
        raise OSError(EINVAL)
    return bytes([4] + parts) + struct.pack("<H", port)


def unpack_addr(b, i):
    fam = b[i]
    if fam == 4:
        ip = "%d.%d.%d.%d" % tuple(b[i + 1:i + 5])
        port = struct.unpack("<H", b[i + 5:i + 7])[0]
        return (ip, port), i + 7
    raise OSError(EINVAL)


# ---- transports ---------------------------------------------------------------------

class UARTTransport:
    """machine.UART with RTS/CTS. uart must be created with timeout=0. cts: a function that
    reads the level of the CTS pin (None: not known)."""

    def __init__(self, uart, cts=None):
        self.u = uart
        self.cts = cts
        self.p = select.poll()
        self.p.register(uart, select.POLLIN)
        self.busy_until = None  # Link.busy(): CTS held until this tick is not a lost link

    def ready(self):
        """False: the companion holds CTS, or is not there (the pin has a pull-up). Nothing can
        be sent now, and on the STM32H7 a write would wait 34 ms for its FIFO to empty."""
        return self.cts is None or not self.cts()

    def write(self, b):
        # With timeout=0 and CTS held by the companion (busy: a TLS record is decrypted in tens
        # of ms), UART.write() writes part of a frame, or nothing at all and returns None. A
        # frame is written whole or the link is lost (12-04: lost CREDIT events stopped TLS
        # downloads at a record boundary, 6 in 20).
        mv = memoryview(b)
        t0 = ticks_ms()
        waited = False
        while len(mv):
            n = self.u.write(mv)
            if n:
                mv = mv[n:]
                t0 = ticks_ms()
                continue
            if not waited:
                waited = True
                write_stalls[0] += 1
            now = ticks_ms()
            if ticks_diff(now, t0) > WRITE_STALL_MS and (
                    self.busy_until is None or ticks_diff(self.busy_until, now) <= 0):
                write_stalls[1] += 1
                raise OSError(EIO)  # CTS held for this long: the companion is gone or stuck

    def readinto(self, buf):
        return self.u.readinto(buf)

    def wait(self, ms):
        return bool(self.p.poll(ms))


class SocketTransport:
    """A TCP stream standing in for the UART: the PC simulator (sim/companion_sim.py)."""

    def __init__(self, sock):
        self.s = sock
        self.s.setblocking(False)
        self.p = select.poll()
        self.p.register(sock, select.POLLIN)

    def ready(self):
        return True

    def write(self, b):
        mv = memoryview(b)
        while len(mv):
            try:
                n = self.s.send(mv)
            except OSError as e:
                if e.args[0] != EAGAIN:
                    raise
                n = 0
            if not n:
                sleep_ms(1)
                continue
            mv = mv[n:]

    def readinto(self, buf):
        try:
            if hasattr(self.s, "readinto"):
                n = self.s.readinto(buf)
            else:
                n = self.s.recv_into(buf)
        except OSError as e:
            if e.args[0] == EAGAIN:
                return None
            raise
        if n == 0:
            raise OSError(EIO)  # simulator went away: same as a dead link
        return n

    def wait(self, ms):
        return bool(self.p.poll(ms))


# ---- the link -----------------------------------------------------------------------

class Link:
    """One link to one companion. Not thread safe: use it from one task."""

    def __init__(self, transport, max_payload=1024, timeout_ms=2000):
        self.t = transport
        self.timeout_ms = timeout_ms
        self.host_max_payload = max_payload
        self.dec = frame.Decoder(max_payload)
        self.rbuf = bytearray(2048)
        self.rmv = memoryview(self.rbuf)
        self._cb = self._on_frame  # bound once: no allocation per poll
        self.seq = 0
        self.pending = {}  # chan -> (seq, op)
        self.deadline = {}  # chan -> tick by which the reply must have come
        self.replies = {}  # chan -> payload
        self.handlers = {}  # chan -> f(op, seq, payload) for events
        self.ev_seq = {}  # chan -> last event seq seen from the companion
        self.hev_seq = {}  # chan -> last event seq sent by the host (socket channels)
        self.timeouts = 0
        self.err_payload = b""
        self.polling = False
        self.last_rx = ticks_ms()  # tick of the last whole frame (noise on the wire is none)
        # the keepalive's own request on CH_SYS, (seq, op, tick), apart from pending: it never
        # blocks a request of the program, and one never answered does not stay for ever
        self.own = None
        self.uptime = None  # (companion's uptime in ms, tick of that reply)
        self._ask = False  # ask for the uptime at the next keepalive
        self.retry_at = None  # link down: tick of the next HELLO of keepalive()
        self.retry_ms = self.RETRY_MS
        self.held = None  # CTS found held by keepalive(), since this tick
        self.sending = False
        self.hellos = 0  # how many times the companion has started or been reset by HELLO
        self.busy_until = None  # busy(): no verdict on the companion's silence before this tick
        self.up = False
        self.info = None  # the companion's HELLO fields
        self.max_payload = 256
        self.on_hello = []  # called when the companion restarts or HELLO resets
        # called after a HELLO, from keepalive(), never from inside a frame callback: may send
        # requests (mDNS services and the host name are registered again)
        self.after_hello = []
        self._redo = False

    # -- low level --

    def _send(self, kind, chan, seq, op, payload=b""):
        self.sending = True
        try:
            self.t.write(frame.build(kind, chan, seq, op, payload))
        finally:
            self.sending = False

    def event(self, chan, op, payload=b""):
        """Send a host event (socket channels only: SEND, CREDIT). No answer."""
        seq = (self.hev_seq.get(chan, -1) + 1) & 0xFF
        self.hev_seq[chan] = seq
        self._send(frame.EVT, chan, seq, op, payload)

    def reset_channel(self, chan):
        """OPEN resets both event counters of a socket channel (docs/link.md 4)."""
        self.ev_seq.pop(chan, None)
        self.hev_seq.pop(chan, None)

    def poll(self, ms=0):
        """Read what has arrived, dispatch replies and events. Wait up to ms for data."""
        if self.polling:
            return False  # a read inside a read (the mouse pointer from LVGL's timer): the outer one reads
        got = False
        if ms and not self.t.wait(ms):
            return False
        self.polling = True
        try:
            while True:
                n = self.t.readinto(self.rbuf)
                if not n:
                    return got
                got = True
                self.dec.feed(self.rmv[:n], self._cb)
        finally:
            self.polling = False

    def _on_frame(self, kind, chan, seq, op, payload):
        # payload is a memoryview into the decoder: copy what must outlive this call
        self.last_rx = ticks_ms()
        if kind == frame.REP:
            p = self.pending.get(chan)
            if p and p[0] == seq and p[1] == op:
                del self.pending[chan]
                self.replies[chan] = bytes(payload)
            elif chan == CH_SYS and op == HELLO:
                # nobody waits for it: keepalive()'s, or an answer that comes late. Whoever asked,
                # the companion has just closed its sockets and turned its input off.
                if not (payload[0] or payload[1]):
                    self._hello_done(payload[2:])
            elif chan == CH_SYS and self.own and self.own[0] == seq:
                sent = self.own[2]
                self.own = None
                if op == STATS and len(payload) >= 26 and not (payload[0] or payload[1]):
                    self._uptime(struct.unpack("<I", payload[22:26])[0], sent)
        elif kind == frame.EVT:
            self._event(chan, seq, op, payload)

    def _event(self, chan, seq, op, payload):
        last = self.ev_seq.get(chan)
        self.ev_seq[chan] = seq
        gap = last is not None and ((last + 1) & 0xFF) != seq
        if chan == CH_SYS and op == HELLO:
            self._hello_done(payload)
            self.ev_seq[chan] = seq
            return
        h = self.handlers.get(chan)
        if h:
            h(op, payload, gap)

    def _hello_fields(self, b):
        ver = struct.unpack("<H", b[:2])[0]
        if ver != PROTOCOL:  # nothing is sent to it but HELLO (note()); the rest may have moved
            self.up = False
            try:
                fw = unpack_str(b, 9)[0].decode()
            except (IndexError, ValueError):
                fw = "?"
            self.info = {"protocol": ver, "max_sockets": 0, "caps": 0, "firmware": fw}
            return
        ver, mp, ms, caps = struct.unpack("<HHBI", b[:9])
        fw, i = unpack_str(b, 9)
        board, i = unpack_str(b, i)
        self.info = {"protocol": ver, "max_payload": mp, "max_sockets": ms, "caps": caps,
                     "firmware": fw.decode(), "board": board.decode()}
        self.max_payload = min(mp, self.host_max_payload)
        self.up = True

    def _hello_done(self, b):
        """The companion has started, or a HELLO has reset it: it has no socket, no input mode
        and no mDNS service of ours. May run inside a frame callback."""
        self.ev_seq = {}
        self.hev_seq = {}
        self._hello_fields(b)
        self.hellos += 1
        self.timeouts = 0
        self.own = None
        self.uptime = None
        if self.up:
            self._ask = self._redo = True
            self.retry_at = None
            self.retry_ms = self.RETRY_MS
        for f in self.on_hello:
            f()

    def _uptime(self, up, sent):
        """The companion's uptime, asked at tick sent. Less of it than the time gone by: the
        companion has restarted and its HELLO event was lost. It answers every request, but its
        input is off and its sockets are gone, and nothing else would tell."""
        last, self.uptime = self.uptime, (up, ticks_ms())
        if last is None:
            return
        grown = (up - last[0]) & 0xFFFFFFFF
        gone = ticks_diff(sent, last[1])
        if grown >= 0x80000000 or grown + 2000 + (gone >> 10) < gone:  # 0.1 %: the two clocks
            self.link_down()
            self.retry_at = ticks_ms()

    # -- requests --

    def request(self, chan, op, payload=b"", timeout_ms=None):
        """Send a request, wait for its reply; returns the reply payload after err.

        Raises OSError(err) for a companion error, OSError(ETIMEDOUT) on timeout (R4).
        """
        self.start(chan, op, payload, timeout_ms)
        while True:
            r = self.result(chan)
            if r is not None:
                return r
            left = ticks_diff(self.deadline[chan], ticks_ms())
            self.poll(max(1, min(left, 50)))

    def start(self, chan, op, payload=b"", timeout_ms=None):
        """Send a request without waiting: result(chan) gives the reply later."""
        if chan in self.pending:
            raise OSError(EALREADY)
        if not self.up and op != HELLO:
            self.hello()
        self.seq = (self.seq + 1) & 0xFF
        self.pending[chan] = (self.seq, op)
        self.replies.pop(chan, None)
        tmo = self.timeout_ms if timeout_ms is None else timeout_ms
        self.deadline[chan] = ticks_add(ticks_ms(), tmo)
        self._send(frame.REQ, chan, self.seq, op, payload)

    def result(self, chan):
        """The reply payload after err of the request started on chan, None while it is
        outstanding; raises OSError(err), or OSError(ETIMEDOUT) past its deadline (R4)."""
        if chan not in self.replies:
            if chan not in self.pending:
                raise OSError(EIO if not self.up else EBADF)  # never started, or link reset
            if ticks_diff(self.deadline[chan], ticks_ms()) > 0:
                return None
            self.pending.pop(chan, None)
            self.timeouts += 1
            if self.timeouts >= 3:
                self.link_down()
            raise OSError(ETIMEDOUT)
        self.timeouts = 0
        r = self.replies.pop(chan)
        err = struct.unpack("<h", r[:2])[0]
        if err:
            self.err_payload = bytes(r[2:])  # what follows err in a failed reply (TLS_START)
            raise OSError(err)
        return r[2:]

    KEEPALIVE_MS = 1500
    LOST_MS = 3000
    # link down: HELLO again after 1 s, 2 s, 4 s, then every 5 s, for as long as it takes
    RETRY_MS = 1000
    RETRY_MAX_MS = 5000
    AFTER_MS = 500  # the requests made again after a HELLO

    def keepalive(self):
        """Never waits for an answer of a silent companion. After KEEPALIVE_MS with no frame the
        companion is asked for its STATS; if no frame at all arrives within LOST_MS after that,
        the link is down and every socket sees EIO, blocking or not (R4: a lost companion is an
        OSError, not a hang). While the link is down, HELLO again every few seconds: the
        companion's own HELLO event, when it starts, is one frame and can be lost (2026-12-04:
        the keyboard console off for 82 minutes)."""
        if self.polling or self.sending:
            return  # called from LVGL's timer in the middle of a read or of a frame
        now = ticks_ms()
        if not self.up:
            self._hello_again(now)
            return
        if self._redo:
            self._after_hello()
            if not self.up:
                return
            now = ticks_ms()
        o = self.own
        if o is not None:
            if ticks_diff(now, o[2]) <= self.LOST_MS or self._busy(now):
                return
            self.own = None
            if ticks_diff(self.last_rx, o[2]) <= 0:
                self.link_down()
                return
        if not self._ask and ticks_diff(now, self.last_rx) < self.KEEPALIVE_MS:
            self.held = None
            return
        if CH_SYS in self.pending:
            return
        if not self.t.ready():  # a write would wait
            if self.held is None:
                self.held = now
            elif (ticks_diff(now, self.held) > self.LOST_MS and ticks_diff(now, self.last_rx) > self.LOST_MS
                  and not self._busy(now)):
                self.link_down()
            return
        self.held = None
        self._ask = False
        self._send_own(STATS, b"", now)

    def _busy(self, now):
        """True: computing, as it said it would (busy()): silent, not lost."""
        return self.busy_until is not None and ticks_diff(self.busy_until, now) > 0

    def _after_hello(self):
        # The companion answers these at once; one that does not is not waited for as long as a
        # request of the program (this may run in LVGL's timer).
        self._redo = False
        tmo, self.timeout_ms = self.timeout_ms, min(self.timeout_ms, self.AFTER_MS)
        try:
            for f in self.after_hello:
                try:
                    f()
                except OSError as e:
                    if e.args[0] in (ETIMEDOUT, EALREADY) and self.up:
                        self.link_down()  # from HELLO again: nothing else would ask for it again
                if not self.up:
                    return
        finally:
            self.timeout_ms = tmo

    def _send_own(self, op, payload, now):
        self.seq = (self.seq + 1) & 0xFF
        self.own = (self.seq, op, now)
        self._send(frame.REQ, CH_SYS, self.seq, op, payload)

    def _hello_again(self, now):
        if self.retry_at is None:
            self.retry_at = ticks_add(now, self.retry_ms)
        if ticks_diff(self.retry_at, now) > 0 or CH_SYS in self.pending:
            return
        self.retry_ms = min(self.retry_ms * 2, self.RETRY_MAX_MS)
        self.retry_at = ticks_add(now, self.retry_ms)
        if self.t.ready():
            try:
                self._send_own(HELLO, self._hello_request(), now)
            except OSError:
                pass  # still not there

    def busy(self, ms):
        """The request being sent makes the companion compute for up to ms with no answer to
        anything, PING included: a TLS handshake (2026-12-04: 4.5 s of silence on the Pico W
        with api.open-meteo.com, and the keepalive of the keyboard console took it for a lost
        link, EIO). Until then its silence, and CTS held, are not a lost link: the request's own
        timeout decides. busy(0) when the request has ended."""
        self.busy_until = ticks_add(ticks_ms(), ms) if ms else None
        self.t.busy_until = self.busy_until  # (the UART's write, for CTS held)

    def link_down(self):
        """Every user of the link must see EIO from now on (R4); HELLO starts it again, from the
        next request or from keepalive()."""
        self.up = False
        self.pending = {}
        self.own = self.held = None
        self._redo = False
        for f in self.on_hello:
            f()

    def _hello_request(self):
        return struct.pack("<HH", PROTOCOL, self.host_max_payload) + pack_str("cclink " + VERSION)

    def hello(self):
        n = self.hellos
        self.own = None
        try:
            t0 = ticks_ms()
            while not self.t.ready():  # no companion, or one that is starting
                self.poll(1)
                if ticks_diff(ticks_ms(), t0) > self.timeout_ms:
                    raise OSError(ETIMEDOUT)
            r = self.request(CH_SYS, HELLO, self._hello_request())
        except OSError:
            if self.hellos == n:
                if self.up:
                    self.link_down()
                raise
            # it started while we asked: the request was lost, its own HELLO event was not
        else:
            self._hello_done(r)
        if not self.up:
            raise OSError(EPROTONOSUPPORT, self.note())
        return self.info

    def note(self):
        """One line for the user when the two firmwares are of different releases, else None."""
        i = self.info
        if not i:
            return None
        if i["protocol"] != PROTOCOL:
            return ("the companion (%s) speaks link protocol %d, this board (cclink %s) protocol %d: no "
                    "network, keyboard or mouse until both have the same release"
                    % (i["firmware"], i["protocol"], VERSION, PROTOCOL))
        fw = i["firmware"].split(" ")
        if fw[0] == "cclink" and len(fw) > 1 and fw[1].split(".")[:2] != VERSION.split(".")[:2]:
            return ("the companion has cclink %s, this board cclink %s: they work together, but "
                    "write the same release on both when you can" % (fw[1], VERSION))
        return None

    def ping(self, data=b"ping"):
        t0 = ticks_ms()
        r = self.request(CH_SYS, PING, data)
        if r != data:
            raise OSError(EIO)
        return ticks_diff(ticks_ms(), t0)

    def stats(self):
        r = self.request(CH_SYS, STATS)
        names = ("rx", "tx", "crc", "cobs", "dropped", "uptime_ms")
        d = dict(zip(names, struct.unpack("<6I", r[:24])))
        if len(r) >= 44:  # draft 0.4: memory of the companion
            more = ("heap_free", "lwip_mem", "lwip_mem_max", "tcp_pcbs", "pbufs")
            d.update(zip(more, struct.unpack("<5I", r[24:44])))
        return d

    def log(self):
        """The companion's log not read yet, as bytes; each line starts with its uptime in ms."""
        out = b""
        while True:
            r = self.request(CH_SYS, LOG_READ)
            if not r:
                return out
            out += r

    def has(self, cap):
        if not self.up:
            self.hello()
        return bool(self.info["caps"] & cap)


_default = None


def default():
    """The board's link, created on first use.

    STM32 boards: UART(2) at 3 Mbaud with RTS/CTS (gate N0). Unix port: the PC
    simulator at $CCLINK_SIM (host:port, default 127.0.0.1:7700).
    """
    global _default
    if _default is None:
        if sys.platform in ("pyboard", "stm32"):
            from machine import UART, Pin

            u = UART(2, 3000000, bits=8, parity=None, stop=1, flow=UART.RTS | UART.CTS,
                     rxbuf=8192, timeout=0, timeout_char=2)
            _default = Link(UARTTransport(u, Pin("D3").value))  # CTS: read, not configured again
        else:
            import os
            import socket as _s

            hp = (os.getenv("CCLINK_SIM") or "127.0.0.1:7700").split(":")
            ai = _s.getaddrinfo(hp[0], int(hp[1]))[0][-1]
            s = _s.socket()
            s.connect(ai)
            _default = Link(SocketTransport(s))
    return _default


def set_default(link):
    global _default
    _default = link
