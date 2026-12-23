# SPDX-License-Identifier: MIT
# socket for applications, over the link (docs/link.md, socket channels).
# The calls weather.py, the photo frame, the HA panel and ntptime use: getaddrinfo, socket,
# connect, send, sendall, write, recv, read, readinto, readline, sendto, recvfrom, bind,
# listen, accept, settimeout, setblocking, setsockopt, close, and select.poll / asyncio
# streams through io.IOBase + ioctl.
import struct

try:
    import io

    _Base = io.IOBase
except (ImportError, AttributeError):  # pragma: no cover
    _Base = object

from . import link as L

AF_INET = 2
AF_INET6 = 10
SOCK_STREAM = 1
SOCK_DGRAM = 2
SOCK_RAW = 3
IPPROTO_TCP = 6
IPPROTO_UDP = 17
SOL_SOCKET = 1
SO_REUSEADDR = 4
SO_KEEPALIVE = 9
SO_BROADCAST = 0x20
TCP_NODELAY = 1

_POLL, _CLOSE = 3, 4  # MP_STREAM_POLL, MP_STREAM_CLOSE
_RD, _WR, _ERR, _HUP = 0x0001, 0x0004, 0x0008, 0x0010

RX_WINDOW = 16384  # receive window per socket (docs/link.md 7: to be measured in N1)
CREDIT_REPEAT_MS = 1000  # a socket waiting or polled this long with no data repeats its CREDIT
_M32 = 0xFFFFFFFF
_DGRAM_HDR = 9  # a datagram in the windows and the ring: u16 length, addr (docs/link.md 4)

_NOWAIT = []  # marker: a non-blocking call never waits
# Raised by the non-blocking calls polled at every tick of an application (accept, recv):
# one instance, not a new OSError each time (48 B -> 12 B per call, measured on the V1.3).
_EAGAIN = OSError(L.EAGAIN)


class _Ring:
    """Fixed receive buffer of one socket: the host's window guarantees it never overflows,
    and reading into the application's buffer allocates nothing (gate N1, GC pauses)."""

    def __init__(self, cap):
        self.b = bytearray(cap)
        self.mv = memoryview(self.b)
        self.cap = cap
        self.r = 0
        self.n = 0

    def __len__(self):
        return self.n

    def room(self):
        return self.cap - self.n

    def put(self, data):
        k = len(data)
        if k > self.cap - self.n:
            return False
        w = (self.r + self.n) % self.cap
        first = min(k, self.cap - w)
        self.mv[w:w + first] = data[:first]
        if first < k:
            self.mv[0:k - first] = data[first:k]
        self.n += k
        return True

    def get_into(self, buf, k):
        k = min(k, self.n)
        first = min(k, self.cap - self.r)
        buf[0:first] = self.mv[self.r:self.r + first]
        if first < k:
            buf[first:k] = self.mv[0:k - first]
        self.r = (self.r + k) % self.cap
        self.n -= k
        return k

    def skip(self, k):
        k = min(k, self.n)
        self.r = (self.r + k) % self.cap
        self.n -= k

    def take(self, k):
        out = bytearray(min(k, self.n))
        self.get_into(out, len(out))
        return bytes(out)

    def find_nl(self):
        """Offset of the first b"\n" from the read position, or -1."""
        end = self.r + self.n
        i = self.b.find(b"\n", self.r, min(end, self.cap))
        if i >= 0:
            return i - self.r
        if end > self.cap:
            i = self.b.find(b"\n", 0, end - self.cap)
            if i >= 0:
                return self.cap - self.r + i
        return -1


_open = {}  # slot -> socket, for each link (one link in practice)


def _link():
    return L.default()


def _reset_all():
    # HELLO or a dead link: every open socket is gone on the companion side.
    for s in list(_open.values()):
        s._dead(L.EIO)
    _open.clear()


_hooked = []


def _hook(lk):
    if lk not in _hooked:
        _hooked.append(lk)
        lk.on_hello.append(_reset_all)


def _free_slot(lk):
    if not lk.up:
        lk.hello()
    for i in range(lk.info["max_sockets"]):
        if i not in _open:
            return i
    raise OSError(L.EMFILE)


def getaddrinfo(host, port, af=0, type=0, proto=0, flags=0):
    """[(AF_INET, type, proto, '', (ip, port))], like the ESP32 port."""
    if isinstance(host, bytes):
        host = host.decode()
    parts = host.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        ip = host
    else:
        lk = _link()
        try:
            r = lk.request(L.CH_NAMES, L.RESOLVE, L.pack_str(host) + struct.pack("<H", 10000),
                           timeout_ms=11000)
        except OSError as e:
            if e.args[0] in (L.ETIMEDOUT, L.EIO, L.EPROTONOSUPPORT):
                raise
            raise OSError(-2)  # as socket.getaddrinfo on MicroPython ports (**verify** ESP32)
        ip = L.unpack_addr(r, 0)[0][0]
    type = type or SOCK_STREAM
    proto = proto or (IPPROTO_UDP if type == SOCK_DGRAM else IPPROTO_TCP)
    return [(AF_INET, type, proto, "", (ip, port))]


class socket(_Base):
    def __init__(self, af=AF_INET, type=SOCK_STREAM, proto=0, _slot=-1):
        if af != AF_INET or type not in (SOCK_STREAM, SOCK_DGRAM):
            raise OSError(L.EOPNOTSUPP)
        self.lk = _link()
        _hook(self.lk)
        self.udp = type == SOCK_DGRAM
        self.timeout = None  # None: blocking, 0: non-blocking, > 0: seconds
        self.rx = _Ring(RX_WINDOW)
        self.slot = -1
        self.err = 0  # errno that ends the socket, 0 while fine
        self.eof = False
        self.connected = False
        self.tls = False  # TLS_START done: the bytes are plain, TLS runs on the companion
        self.tls_flags = 0  # certificate verification flags of a refused handshake
        self.connecting = False  # a non-blocking CONNECT is outstanding
        self.listening = False
        self.waiting = 0  # connections waiting to be accepted (PENDING events)
        self.pend_seen = False
        self.peer = None  # UDP: the default peer of connect(); TCP: the peer of accept()
        self.W = 0  # send window from the companion's OPEN / ACCEPT reply
        self.sent = 0  # bytes sent since OPEN (u32)
        self.taken = 0  # bytes the companion has passed to its stack (WINDOW events)
        self.read_total = 0  # bytes the application has consumed since OPEN (u32)
        self.credited = 0  # read_total in the last CREDIT event
        self.quiet = L.ticks_ms()  # since when a wait or a poll has had nothing (_credit_again)
        self.dgram_drops = 0  # datagrams that did not fit (UDP may lose them)
        self._hdr = bytearray(_DGRAM_HDR)
        self._len2 = bytearray(2)
        if _slot < 0:
            self._open()
        else:
            self._claim(_slot)

    # -- slot and events --

    def _claim(self, slot):
        self.slot = slot
        _open[slot] = self
        self.lk.handlers[self._ch()] = self._event
        self.lk.reset_channel(self._ch())

    def _open(self):
        self._claim(_free_slot(self.lk))
        try:
            r = self.lk.request(self._ch(), L.OPEN, struct.pack("<BI", 2 if self.udp else 1, RX_WINDOW))
        except OSError:
            self._forget()
            raise
        self.W = struct.unpack("<I", r[:4])[0]

    def _ch(self):
        return L.CH_SOCK + self.slot

    def _forget(self):
        if self.slot >= 0 and _open.get(self.slot) is self:
            del _open[self.slot]
            self.lk.handlers.pop(self._ch(), None)
        self.slot = -1

    def _dead(self, err):
        if not self.err:
            self.err = err
        self.connecting = False
        self.lk.handlers.pop(self._ch(), None)

    def _event(self, op, payload, gap):
        if gap and not self.udp:
            # lost frame on this socket's channel: data may be missing (docs/link.md 4)
            self.err = L.ECONNRESET
            return
        if op == L.DATA:
            if not self.rx.put(payload):
                self.err = L.ECONNRESET  # more than the window: the companion broke it
        elif op == L.DATAGRAM:
            n = len(payload) - 7
            if n < 0 or self.rx.room() < n + _DGRAM_HDR:
                self.dgram_drops += 1
                return
            self._len2[0] = n & 0xFF
            self._len2[1] = n >> 8
            self.rx.put(self._len2)
            self.rx.put(payload)
        elif op == L.PENDING:
            self.waiting = payload[0]
            self.pend_seen = True
        elif op == L.CLOSED:
            e = struct.unpack("<h", payload[:2])[0]
            if e:
                self.err = e
            else:
                self.eof = True
        elif op == L.WINDOW:
            self.taken = struct.unpack("<I", payload[:4])[0]

    def _check(self):
        if self.slot < 0:
            raise OSError(L.EBADF)
        if not self.lk.up and not self.err:
            self.err = L.EIO
        if self.err and not self.rx:
            raise OSError(self.err)

    def _dl(self):
        """Deadline for this call: None blocks, _NOWAIT for non-blocking, else a tick."""
        if self.timeout is None:
            return None
        if self.timeout == 0:
            return _NOWAIT
        return L.ticks_add(L.ticks_ms(), int(self.timeout * 1000))

    def _credit_again(self):
        """Nothing for CREDIT_REPEAT_MS: say again what was read, in case a CREDIT was lost (the
        companion waits for it, and nothing else would send it again). From a wait and from a
        poll with nothing to read, so a socket used with select or asyncio is covered too."""
        now = L.ticks_ms()
        if L.ticks_diff(now, self.quiet) > CREDIT_REPEAT_MS:
            self.quiet = now
            if not self.udp and self.connected and not self.err and not self.eof and self.lk.up:
                self.credited = self.read_total
                self.lk.event(self._ch(), L.CREDIT, struct.pack("<I", self.read_total))

    def _wait(self, cond, dl):
        """Poll the link until cond() is true. False: non-blocking or timed out."""
        self.quiet = L.ticks_ms()
        while not cond():
            if dl is _NOWAIT:
                return False
            self._credit_again()
            if dl is None:
                self.lk.poll(50)
            else:
                left = L.ticks_diff(dl, L.ticks_ms())
                if left <= 0:
                    return False
                self.lk.poll(min(left, 50))
            self.lk.keepalive()
            if not self.lk.up:
                self.err = self.err or L.EIO
            if self.err and not self.rx:
                raise OSError(self.err)
        return True

    def _fail_wait(self):
        raise OSError(L.EAGAIN if self.timeout == 0 else L.ETIMEDOUT)

    def _take(self, n):
        b = self.rx.take(n)
        self._consumed(len(b))
        return b

    def _consumed(self, n):
        self.read_total = (self.read_total + n) & _M32
        self._credit()

    def _service(self):
        """What every call does first: read the link, keep it alive, see a lost link."""
        self.lk.poll(0)
        self.lk.keepalive()
        if not self.lk.up and not self.err:
            self.err = L.EIO
        self._connect_done()

    # -- API --

    def settimeout(self, t):
        self.timeout = t

    def setblocking(self, flag):
        self.timeout = None if flag else 0

    def setsockopt(self, level, opt, value):
        if level == SOL_SOCKET and opt == SO_KEEPALIVE:
            self.lk.request(self._ch(), L.SETOPT, struct.pack("<BI", 1, 1 if value else 0))
        elif level == IPPROTO_TCP and opt == TCP_NODELAY:
            self.lk.request(self._ch(), L.SETOPT, struct.pack("<BI", 2, 1 if value else 0))
        elif level == SOL_SOCKET and opt == SO_BROADCAST:
            self.lk.request(self._ch(), L.SETOPT, struct.pack("<BI", 3, 1 if value else 0))
        # SO_REUSEADDR and the rest: nothing to do (lwIP on the companion reuses the port)

    def bind(self, addr):
        self._check()
        r = self.lk.request(self._ch(), L.BIND, L.pack_addr(addr[0], addr[1]))
        self.local = L.unpack_addr(r, 0)[0]

    def listen(self, backlog=2):
        self._check()
        n = self.lk.info["max_sockets"]
        backlog = max(1, min(backlog, n))
        self.lk.request(self._ch(), L.LISTEN, bytes([backlog]))
        self.listening = True

    def accept(self):
        """(socket, (ip, port)) of a waiting connection; it gets a free socket channel."""
        self._check()
        if not self.listening:
            raise OSError(L.EINVAL)
        dl = self._dl()
        while True:
            self._service()
            if dl is _NOWAIT and not self.waiting:
                raise _EAGAIN  # the idle case of a server's poll: no closure, no new exception
            if not self._wait(lambda: self.waiting > 0, dl):
                self._fail_wait()
            new = socket(AF_INET, SOCK_STREAM, 0, _free_slot(self.lk))
            self.pend_seen = False
            try:
                r = self.lk.request(self._ch(), L.ACCEPT, struct.pack("<BI", new.slot, RX_WINDOW))
            except OSError as e:
                new._forget()
                if e.args[0] != L.EAGAIN:
                    raise
                self.waiting = 0  # taken back by the peer: wait for the next PENDING
                continue
            if not self.pend_seen:
                # the companion's PENDING follows its reply; on the UART it often arrives in
                # the same read and is already counted: only then is no guess needed
                self.waiting = max(0, self.waiting - 1)
            new.W = struct.unpack("<I", r[:4])[0]
            new.peer = L.unpack_addr(r, 4)[0]
            new.connected = True
            return new, new.peer

    def connect(self, addr):
        self._check()
        ip, port = addr[0], addr[1]
        if self.udp:
            self.peer = (ip, port)  # kept here: datagrams name their peer (docs/link.md 5)
            self.connected = True
            return
        if self.connected:
            raise OSError(127)  # EISCONN
        if self.connecting:
            raise OSError(L.EALREADY)
        tmo = 30000 if not self.timeout else max(100, int(self.timeout * 1000))
        pl = L.pack_addr(ip, port) + struct.pack("<H", min(tmo, 65535))
        if self.timeout == 0:
            # non-blocking, as asyncio.open_connection does: the reply is collected by poll
            self.lk.start(self._ch(), L.CONNECT, pl, timeout_ms=tmo + 2000)
            self.connecting = True
            raise OSError(L.EINPROGRESS)
        self.lk.request(self._ch(), L.CONNECT, pl, timeout_ms=tmo + 2000)
        self.connected = True

    def _connect_done(self):
        if not self.connecting:
            return
        try:
            r = self.lk.result(self._ch())
        except OSError as e:
            self.connecting = False
            self.err = self.err or e.args[0]
            return
        if r is not None:
            self.connecting = False
            self.connected = True

    def _tls_start(self, server_hostname=None, verify=True, timeout_ms=15000):
        """TLS on this connected TCP socket (docs/link.md TLS_START): the companion does the
        handshake and, with verify, checks the certificate against its roots. Raises
        OSError(-9984) for a refused certificate, as MicroPython's own ssl does."""
        self._check()
        if self.udp:
            raise OSError(L.EOPNOTSUPP)
        while self.connecting:  # asyncio wraps the socket while its connect is under way
            self._service()
            if self.err:
                raise OSError(self.err)
            if self.connecting:
                self.lk.poll(10)
        if not self.connected:
            raise OSError(L.ENOTCONN)
        if isinstance(server_hostname, str):
            server_hostname = server_hostname.encode()
        pl = L.pack_str(server_hostname or b"") + struct.pack("<BH", 1 if verify else 0, timeout_ms)
        self.lk.busy(timeout_ms + 2000)  # the handshake's arithmetic: seconds with no answer
        try:
            self.lk.request(self._ch(), L.TLS_START, pl, timeout_ms=timeout_ms + 2000)
        except OSError as e:
            p = self.lk.err_payload
            self.lk.err_payload = b""
            if e.args[0] != L.ETIMEDOUT and len(p) >= 8:
                code, self.tls_flags = struct.unpack("<iI", p[:8])
                if code:
                    raise OSError(code)
            raise
        finally:
            self.lk.busy(0)
        self.tls = True
        return self

    def _room(self):
        return self.W - ((self.sent - self.taken) & _M32)

    def send(self, data):
        """Send what the window allows now (at least one byte, waiting as the timeout says)."""
        if self.udp:
            if self.peer is None:
                raise OSError(L.ENOTCONN)
            return self.sendto(data, self.peer)
        self._check()
        self._service()
        if self.connecting and self.timeout == 0:
            raise OSError(L.EAGAIN)
        if not self.connected and not self.connecting:
            raise OSError(L.ENOTCONN)
        mv = memoryview(data)
        if not len(mv):
            return 0
        if not self._wait(lambda: self.connected and self._room() > 0, self._dl()):
            self._fail_wait()
        total = 0
        mp = self.lk.max_payload
        while len(mv) and self._room() > 0:
            n = min(len(mv), self._room(), mp)
            self.lk.event(self._ch(), L.SEND, mv[:n])
            self.sent = (self.sent + n) & _M32
            mv = mv[n:]
            total += n
        return total

    def sendall(self, data):
        mv = memoryview(data)
        while len(mv):
            n = self.send(mv)
            mv = mv[n:]

    def sendto(self, data, addr):
        if not self.udp:
            return self.send(data)
        self._check()
        n = len(data)
        if n > self.lk.max_payload - 7:
            raise OSError(L.EMSGSIZE)
        self._service()
        if not self._wait(lambda: self._room() >= n + _DGRAM_HDR, self._dl()):
            self._fail_wait()
        self.lk.event(self._ch(), L.SENDTO, L.pack_addr(addr[0], addr[1]) + bytes(data))
        self.sent = (self.sent + n + _DGRAM_HDR) & _M32
        return n

    def write(self, data):
        # stream write as in MicroPython: everything, or what fits when non-blocking
        if self.timeout == 0:
            try:
                return self.send(data)
            except OSError as e:
                if e.args[0] == L.EAGAIN:
                    return None
                raise
        if self.udp:
            return self.send(data)
        self.sendall(data)
        return len(data)

    def _credit(self):
        # cumulative: a lost CREDIT is repaired by the next one (docs/link.md 4)
        new = (self.read_total - self.credited) & _M32
        if new and (new >= RX_WINDOW // 4 or not self.rx) and not self.err and self.lk.up:
            self.credited = self.read_total
            self.lk.event(self._ch(), L.CREDIT, struct.pack("<I", self.read_total))

    def _ready(self):
        return self.rx or self.eof or self.err

    def _dgram_into(self, buf, want):
        """One datagram from the ring: its first `want` bytes into buf, the rest dropped as
        a datagram socket does. Returns (bytes copied, (ip, port))."""
        h = self._hdr
        self.rx.get_into(h, _DGRAM_HDR)
        n = h[0] | h[1] << 8
        addr = L.unpack_addr(h, 2)[0]
        k = self.rx.get_into(buf, min(n, want))
        self.rx.skip(n - k)
        self._consumed(n + _DGRAM_HDR)
        return k, addr

    def readinto(self, buf, nbytes=-1):
        if self.slot < 0:
            raise OSError(L.EBADF)
        want = len(buf) if nbytes < 0 else min(nbytes, len(buf))
        self._service()
        if not self._wait(self._ready, self._dl()):
            if self.timeout == 0:
                return None
            raise OSError(L.ETIMEDOUT)
        if not self.rx:
            if self.err:
                raise OSError(self.err)
            return 0  # orderly end of stream
        if self.udp:
            return self._dgram_into(buf, want)[0]
        n = self.rx.get_into(buf, want)
        self._consumed(n)
        return n

    def recv(self, n):
        if self.timeout == 0 and self.slot >= 0:
            self._service()
            if not self._ready():
                raise _EAGAIN  # polled at every tick: nothing allocated when nothing came
        if not self.udp and self.rx:
            n = min(n, len(self.rx))  # a stream returns what is there: no larger buffer
        buf = bytearray(n)
        r = self.readinto(buf)
        if r is None:
            raise _EAGAIN
        return bytes(buf) if r == n else bytes(memoryview(buf)[:r])

    def recvfrom(self, n):
        if not self.udp:
            return self.recv(n), self.peer
        if self.slot < 0:
            raise OSError(L.EBADF)
        self._service()
        if not self._wait(self._ready, self._dl()):
            self._fail_wait()
        if not self.rx:
            raise OSError(self.err or L.EIO)
        buf = bytearray(n)
        k, addr = self._dgram_into(buf, n)
        return bytes(buf[:k]), addr

    def read(self, n=-1):
        if self.udp:
            return self.recv(n if n >= 0 else self.lk.max_payload)
        if n >= 0:
            buf = bytearray(n)
            r = self.readinto(buf)
            return None if r is None else bytes(buf[:r])
        out = bytearray()
        buf = bytearray(1024)
        while True:
            r = self.readinto(buf)
            if r is None:
                return bytes(out) if out else None
            if r == 0:
                return bytes(out)
            out += buf[:r]

    def readline(self):
        self._service()
        ok = self._wait(lambda: self.rx.find_nl() >= 0 or self.eof or self.err, self._dl())
        i = self.rx.find_nl()
        if i >= 0:
            return self._take(i + 1)
        if not ok and self.timeout != 0:
            raise OSError(L.ETIMEDOUT)
        if not self.rx and self.err:
            raise OSError(self.err)
        return self._take(len(self.rx)) if (self.rx or self.eof) else None

    def makefile(self, mode="rb", buffering=0):
        return self

    def ioctl(self, req, arg):
        if req == _POLL:
            if self.slot >= 0:
                self._service()
            r = 0
            if arg & _RD:
                if self._ready() or (self.listening and self.waiting):
                    r |= _RD
                    self.quiet = L.ticks_ms()
                elif not self.listening:
                    self._credit_again()
            if arg & _WR and (self.connected or self.udp) and self._room() > 0:
                r |= _WR
            if self.err:
                r |= _ERR
            if self.eof:
                r |= _HUP
            return r
        if req == _CLOSE:
            self.close()
            return 0
        return -1

    def close(self):
        if self.slot < 0:
            return
        try:
            # also after an error (a refused connect, a reset): the companion holds the slot
            if self.lk.up and self.err != L.EIO:
                if self.connecting:
                    self.lk.pending.pop(self._ch(), None)  # its reply no longer matters
                self.lk.request(self._ch(), L.CLOSE)
        except OSError:
            pass
        self._forget()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def __del__(self):
        pass  # no network traffic from the GC
