# SPDX-License-Identifier: MIT
# The companion's TLS: root certificates and clock (docs/link.md channel 4, phase N4).
#   from cclink import tls
#   tls.info()                       {'max': 1, 'in_use': 0, 'clock': 'sntp', 'time': ..., ...}
#   tls.roots_put(open("roots.bin", "rb").read())   a bundle made by tools/roots_bundle.py
#   tls.roots_reset()                back to the built-in roots
import binascii
import struct

from . import link as L

CLOCK = ("none", "sntp", "host")


def info():
    r = L.default().request(L.CH_TLS, L.TLS_INFO)
    mx, used, clk, t, stored, count, n, crc = struct.unpack("<BBBIBBII", r[:17])
    return {"max": mx, "in_use": used, "clock": CLOCK[clk] if clk < 3 else clk, "time": t,
            "roots": "stored" if stored else "built-in", "count": count, "bytes": n, "crc": crc}


def _again(op, payload, tries=200):
    lk = L.default()
    for _ in range(tries):
        try:
            return lk.request(L.CH_TLS, op, payload)
        except OSError as e:
            if e.args[0] != L.EAGAIN:
                raise
            lk.poll(20)  # the companion is writing its flash
    raise OSError(L.ETIMEDOUT)


def roots_put(bundle, part=512):
    """Store a bundle of root certificates on the companion; returns how many it has."""
    bundle = bytes(bundle)
    for off in range(0, len(bundle), part):
        _again(L.TLS_ROOTS_PUT, struct.pack("<I", off) + bundle[off:off + part])
    r = _again(L.TLS_ROOTS_COMMIT, struct.pack("<II", len(bundle), binascii.crc32(bundle) & 0xFFFFFFFF))
    return r[0]


def roots_reset():
    _again(L.TLS_ROOTS_RESET, b"")


def time_set(seconds):
    """Give the companion the clock (Unix seconds) where SNTP cannot reach a server."""
    L.default().request(L.CH_TLS, L.TLS_TIME_SET, struct.pack("<I", int(seconds)))
