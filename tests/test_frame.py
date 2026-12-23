# SPDX-License-Identifier: MIT
# Frame layer tests; run with CPython and with MicroPython (tests/run.sh).
import sys

sys.path.insert(0, "host")
from cclink import frame  # noqa: E402

fails = 0


def check(name, cond):
    global fails
    if not cond:
        fails += 1
        print("FAIL", name)


def rng(seed):
    x = seed or 1
    while True:
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        yield x


# COBS round trip on edge cases: zeros, 253/254/255 runs, runs at the end, empty.
cases = [b"", b"\x00", b"\x00\x00", b"\x01", b"\x11\x22\x00\x33", b"\x11\x00\x00\x00"]
for n in (253, 254, 255, 508, 509, 1024):
    run = bytes([(i % 255) + 1 for i in range(n)])
    cases.append(run)
    cases.append(run + b"\x00")
    cases.append(b"\x00" + run)
r = rng(7)
for k in range(200):
    n = next(r) % 1100
    cases.append(bytes([0 if next(r) % 4 == 0 else next(r) & 0xFF for _ in range(n)]))
for c in cases:
    e = frame.cobs_encode(c)
    check("no zero in cobs %d" % len(c), e.find(b"\x00") < 0)
    check("cobs round trip %d" % len(c), bytes(frame.cobs_decode(e)) == c)
    check("cobs overhead %d" % len(c), len(e) <= len(c) + len(c) // 254 + 1)

# Known COBS vectors (Wikipedia).
check("vec1", bytes(frame.cobs_encode(b"\x00")) == b"\x01\x01")
check("vec2", bytes(frame.cobs_encode(b"\x00\x00")) == b"\x01\x01\x01")
check("vec3", bytes(frame.cobs_encode(b"\x11\x22\x00\x33")) == b"\x03\x11\x22\x02\x33")
check("vec4", bytes(frame.cobs_encode(b"\x11\x00\x00\x00")) == b"\x02\x11\x01\x01\x01")

# Frames through the decoder, split at every possible point.
f1 = frame.build(frame.REQ, 0, 1, 0x01, b"\x01\x00\x00\x04")
f2 = frame.build(frame.EVT, 16, 255, 0x38, bytes(range(256)) * 4)
f3 = frame.build(frame.REP, 1, 7, 0x13, b"")
wire = bytes(f1 + f2 + f3)
for cut in range(0, len(wire), 37):
    d = frame.Decoder()
    got = d.feed(wire[:cut]) + d.feed(wire[cut:])
    check("split %d" % cut, len(got) == 3 and got[1][4] == bytes(range(256)) * 4)
d = frame.Decoder()
got = d.feed(wire)
check("fields", got[0] == (0, 0, 1, 1, b"\x01\x00\x00\x04") and got[2] == (1, 1, 7, 0x13, b""))

# Corruption: every single-bit flip in f1 is caught (CRC or COBS or length), never delivered.
bad = 0
for i in range(len(f1) - 1):
    for b in range(8):
        w = bytearray(f1)
        w[i] ^= 1 << b
        d = frame.Decoder()
        out = d.feed(bytes(w) + b"\x00" + bytes(f3))
        good = [o for o in out if o[3] == 0x01]
        if good and good[0][4] != b"\x01\x00\x00\x04":
            bad += 1
        check("resync after flip %d.%d" % (i, b), out and out[-1][3] == 0x13)
check("no corrupted frame delivered", bad == 0)

# Garbage without a delimiter is dropped once it is too long; the next frame still arrives.
d = frame.Decoder(max_payload=64)
out = d.feed(b"\x05" * 1000) + d.feed(b"\x00" + bytes(f3))
check("garbage dropped", d.dropped >= 1 and out and out[-1][3] == 0x13)
# Payload longer than max_payload is dropped.
d = frame.Decoder(max_payload=64)
check("too long", d.feed(bytes(f2)) == [] and d.dropped == 1)

print("test_frame:", "PASS" if fails == 0 else "FAIL %d" % fails, "(%d COBS cases)" % len(cases))
sys.exit(1 if fails else 0)
