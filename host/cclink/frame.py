# SPDX-License-Identifier: MIT
# Frames of the link (docs/link.md section 2): COBS, a 6-byte header, CRC-32, 0x00 delimiter.
# Runs on MicroPython and CPython: the PC simulator imports it too.
import struct
from binascii import crc32

REQ, REP, EVT = 0, 1, 2
HDR = 6  # kind, chan, seq, op, len (u16)
_HDR_FMT = "<BBBBH"


def cobs_encode(data):
    """COBS of data (bytes or bytearray), without the trailing delimiter."""
    data = bytes(data)
    out = bytearray()
    n = len(data)
    start = 0
    while True:
        z = data.find(b"\x00", start)
        end = n if z < 0 else z
        while end - start >= 254:
            out.append(255)
            out += data[start:start + 254]
            start += 254
        out.append(end - start + 1)
        out += data[start:end]
        if z < 0:
            return out
        start = z + 1


def cobs_decode(enc):
    """Inverse of cobs_encode; raises ValueError on a malformed block."""
    enc = bytes(enc)
    out = bytearray()
    n = len(enc)
    i = 0
    while i < n:
        c = enc[i]
        if c == 0 or i + c > n:
            raise ValueError("cobs")
        out += enc[i + 1:i + c]
        i += c
        if c < 255 and i < n:
            out.append(0)
    return out


def build(kind, chan, seq, op, payload=b""):
    """The bytes to write on the wire for one frame, delimiter included."""
    body = bytearray(struct.pack(_HDR_FMT, kind, chan, seq & 0xFF, op, len(payload)))
    body += payload
    body += struct.pack("<I", crc32(body) & 0xFFFFFFFF)
    out = cobs_encode(body)
    out.append(0)
    return out


try:
    import micropython

    @micropython.viper
    def _cobs_into(src: ptr8, n: int, dst: ptr8, cap: int) -> int:
        # COBS-decode src[0:n] into dst; the decoded length, or -1 if malformed / too long
        i = 0
        o = 0
        while i < n:
            c = int(src[i])
            if c == 0 or i + c > n or o + c - 1 > cap:
                return -1
            j = i + 1
            e = i + c
            while j < e:
                dst[o] = src[j]
                o += 1
                j += 1
            i = e
            if c < 255 and i < n:
                if o >= cap:
                    return -1
                dst[o] = 0
                o += 1
        return o

    @micropython.viper
    def _find0(src: ptr8, i: int, end: int) -> int:
        while i < end:
            if src[i] == 0:
                return i
            i += 1
        return -1

except (ImportError, AttributeError):  # CPython: same functions in plain Python

    def _find0(src, i, end):
        z = bytes(src[i:end]).find(b"\x00")
        return -1 if z < 0 else i + z

    def _cobs_into(src, n, dst, cap):
        i = 0
        o = 0
        while i < n:
            c = src[i]
            if c == 0 or i + c > n or o + c - 1 > cap:
                return -1
            dst[o:o + c - 1] = src[i + 1:i + c]
            o += c - 1
            i += c
            if c < 255 and i < n:
                if o >= cap:
                    return -1
                dst[o] = 0
                o += 1
        return o


class Decoder:
    """Feed it the bytes read from the wire; frames come out as (kind, chan, seq, op, payload).

    Fixed buffers, so receiving does not feed the garbage collector (gate N1: a collection
    stops the V1.3 for 65-160 ms). With feed(data, cb) each frame is passed to
    cb(kind, chan, seq, op, payload) where payload is a memoryview into the decoder's buffer,
    valid only during the call. feed(data) without cb returns a list with bytes payloads.
    Bad frames are dropped and counted; nothing is answered for them (docs/link.md 2).
    """

    def __init__(self, max_payload=1024):
        self.max_payload = max_payload
        body_max = HDR + max_payload + 4
        self.enc = bytearray(body_max + body_max // 254 + 2)
        self.n = 0  # bytes of the current encoded frame
        self.over = False  # the current frame is longer than any valid frame
        self.body = bytearray(body_max)
        self.bmv = memoryview(self.body)
        self.frames = 0
        self.crc_errors = 0
        self.cobs_errors = 0
        self.dropped = 0  # wrong kind, wrong length, or too long

    def feed(self, data, cb=None):
        out = None
        if cb is None:
            out = []

            def cb(k, c, s, o, p):
                out.append((k, c, s, o, bytes(p)))

        mv = memoryview(data)
        total = len(mv)
        i = 0
        enc = self.enc
        cap = len(enc)
        while i < total:
            # copy up to the next delimiter into enc
            z = _find0(mv, i, total)
            end = total if z < 0 else z
            k = end - i
            if k:
                if self.n + k <= cap:
                    enc[self.n:self.n + k] = mv[i:end]
                    self.n += k
                else:
                    self.over = True
            if z < 0:
                break
            i = z + 1
            self._frame(cb)
        return out

    def _frame(self, cb):
        n = self.n
        self.n = 0
        if self.over:
            self.over = False
            self.dropped += 1
            return
        if not n:
            return  # empty frame: two delimiters in a row, used to resync
        m = _cobs_into(self.enc, n, self.body, len(self.body))
        if m < 0:
            self.cobs_errors += 1
            return
        if m < HDR + 4:
            self.dropped += 1
            return
        b = self.body
        if crc32(self.bmv[:m - 4]) & 0xFFFFFFFF != (b[m - 4] | b[m - 3] << 8 | b[m - 2] << 16 | b[m - 1] << 24):
            self.crc_errors += 1
            return
        ln = b[4] | b[5] << 8
        if b[0] > EVT or ln != m - HDR - 4 or ln > self.max_payload:
            self.dropped += 1
            return
        self.frames += 1
        cb(b[0], b[1], b[2], b[3], self.bmv[HDR:HDR + ln])
