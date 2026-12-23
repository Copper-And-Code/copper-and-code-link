# SPDX-License-Identifier: MIT
# host/blehid/keytext.py: the companion's key translation in Python.
#   KEYTEXT_C=<output of tests/keytext_dump.c> python3 -I tests/test_keytext.py   (tests/run.sh)
# With KEYTEXT_C, every input (layout, Caps, Num, xterm, 256 usages x 256 modifiers) must give
# the bytes the C gives (STEP: every n-th modifier, for a slower interpreter). Then the
# behaviour of companion/tests/test_repl_input.c: arming, duplicates, repeat, Caps, roll over.
import os
import sys

sys.path.insert(0, "host/blehid")
import keytext as K  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        print("FAIL %s %s" % (name, detail))
        fails.append(name)


def getenv(k, d=None):
    try:
        return os.getenv(k, d)
    except AttributeError:  # MicroPython unix without os.getenv
        return d


path = getenv("KEYTEXT_C")
if path:
    step = int(getenv("STEP", "1"))
    c = {}
    with open(path) as f:
        for ln in f:
            a = ln.split()
            c[tuple(int(v) for v in a[:6])] = bytes.fromhex(a[6])
    bad = 0
    n = 0
    for x in (0, 1):
        for layout in (0, 1):
            for caps in (0, 1):
                for num in (0, 1):
                    for k in range(256):
                        for mods in range(0, 256, step):
                            n += 1
                            p = K.key(layout, k, mods, bool(caps), bool(num), bool(x))
                            if p != c.get((x, layout, caps, num, k, mods), b""):
                                bad += 1
    check("the same bytes as the C translation", bad == 0, "%d of %d differ" % (bad, n))
    print("equivalence with the C: %d inputs, %d differences" % (n, bad))

# single keys (from test_repl_input.c)
check("a / Shift A / Caps A / Ctrl-a", (K.key(K.US, 4, 0), K.key(K.IT, 4, 2), K.key(K.US, 4, 0, caps=True),
                                        K.key(K.US, 4, 1)) == (b"a", b"A", b"A", b"\x01"))
check("IT accents", (K.key(K.IT, 47, 0), K.key(K.IT, 47, 2), K.key(K.IT, 51, 0)) ==
      ("è".encode(), "é".encode(), "ò".encode()))
check("IT AltGr", (K.key(K.IT, 47, 64), K.key(K.IT, 51, 64), K.key(K.IT, 8, 64), K.key(K.IT, 8, 5)) ==
      (b"[", b"@", "€".encode(), "€".encode()))
check("Enter, Backspace, arrows", (K.key(K.US, 40, 0), K.key(K.US, 42, 0), K.key(K.US, 82, 0)) ==
      (b"\r", b"\x08", b"\x1b[A"))
check("Ctrl-Space is NUL, GUI nothing", (K.key(K.US, 44, 1), K.key(K.US, 4, 8)) == (b"\x00", b""))
check("xterm: Ctrl-Left, F5, Alt-f, Shift-Tab", (K.key(K.US, 80, 1, xterm=True), K.key(K.US, 62, 0, xterm=True),
                                                 K.key(K.US, 9, 4, xterm=True), K.key(K.US, 43, 2, xterm=True)) ==
      (b"\x1b[1;5D", b"\x1b[15~", b"\x1bf", b"\x1b[Z"))

# the report sequence
s = K.KeyText(K.US)
check("a key held at connection is not typed", s.feed(0, (4,), 0) == b"" and not s.armed)
check("armed by a neutral report", s.feed(0, (), 1) == b"" and s.armed)
check("a press types once, a repeated report adds nothing", s.feed(0, (4,), 2) + s.feed(0, (4,), 3) == b"a")
check("no repeat before 500 ms", s.tick(501) == b"")
check("repeat at 500 ms, then every 50 ms", s.tick(502) + s.tick(551) + s.tick(552) == b"aa")
s.feed(0, (), 553)
check("released: no repeat", s.tick(900) == b"")
check("Ctrl-C", s.feed(1, (6,), 901) == b"\x03")
check("Ctrl-C is not repeated", s.tick(1500) == b"")
s.feed(0, (), 1501)
check("Ctrl-M is CR", s.feed(1, (16,), 1502) == b"\r")
s.feed(0, (), 1503)
s.feed(0, (57,), 1504)
s.feed(0, (), 1505)
check("Caps Lock: A, Shift with Caps: a", s.feed(0, (4,), 1506) + s.feed(0, (), 1507) + s.feed(2, (4,), 1508) == b"Aa")
s = K.KeyText(K.US)
s.feed(0, (), 0)
check("press, release, press, release in a row", s.feed(0, (4,), 1) + s.feed(0, (), 2) + s.feed(0, (5,), 3) +
      s.feed(0, (), 4) == b"ab")
check("two keys in one report, in order", s.feed(0, (6, 7), 5) == b"cd")
check("roll over drops and disarms", s.feed(0, (1, 1, 1, 1, 1, 1), 6) == b"" and not s.armed)
check("held after roll over: nothing until all released",
      s.feed(0, (6,), 7) + s.feed(0, (), 8) + s.feed(0, (6,), 9) == b"c")
s = K.KeyText(K.IT, xterm=True)
s.feed(0, (), 0)
check("xterm text: Alt-f, F5", s.feed(4, (9,), 1) + s.feed(0, (), 2) + s.feed(0, (62,), 3) == b"\x1bf\x1b[15~")
check("ticks wrap", K.KeyText(K.US).tick(0) == b"")

print("test_keytext:", "FAIL %s" % fails if fails else "PASS")
sys.exit(1 if fails else 0)
