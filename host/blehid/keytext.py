# SPDX-License-Identifier: MIT
# Keyboard reports -> typed text, as the companion does (companion/src/repl_input.c, the
# translation of bt-usb-gamepad-bridge): US or Italian layout, Caps and Num Lock, terminal
# control codes, the cursor keys MicroPython's readline knows and, with xterm, the full xterm
# key sequences. Auto-repeat after 500 ms, every 50 ms. Pure Python (CPython and MicroPython).
#
#   kt = KeyText(IT)
#   text = kt.feed(modifiers, usages, ticks_ms())   # bytes typed by this report
#   text = kt.tick(ticks_ms())                      # bytes of the auto-repeat, if due
try:
    from time import ticks_add, ticks_diff
except ImportError:  # CPython (the PC tests): plain numbers
    def ticks_add(a, b):
        return a + b

    def ticks_diff(a, b):
        return a - b

US, IT = 0, 1
REPEAT_FIRST_MS = 500
REPEAT_MS = 50

_US_SHIFT = "!@#$%^&*()"
_IT_SHIFT = '!"£$%&/()='
_KEYPAD = "1234567890."
_FNUM = (15, 17, 18, 19, 20, 21, 23, 24)  # F5..F12
# keypad without Num Lock: usage -> sequence
_KEYPAD_NAV = {90: b"\x1b[B", 92: b"\x1b[D", 94: b"\x1b[C", 96: b"\x1b[A", 95: b"\x1b[H",
               89: b"\x1b[F", 99: b"\x1b[3~", 97: b"\x1b[5~", 91: b"\x1b[6~"}
_NAV = {74: b"\x1b[H", 75: b"\x1b[5~", 78: b"\x1b[6~", 77: b"\x1b[F", 76: b"\x1b[3~",
        79: b"\x1b[C", 80: b"\x1b[D", 81: b"\x1b[B", 82: b"\x1b[A"}
# US punctuation 45..56: (plain, shifted)
_US_PUNCT = {45: "-_", 46: "=+", 47: "[{", 48: "]}", 49: "\\|", 50: "\\|", 51: ";:", 52: "'\"",
             53: "`~", 54: ",<", 55: ".>", 56: "/?"}
_IT_PUNCT = {45: "'?", 46: "ì^", 47: "èé", 48: "+*", 49: "ù§", 50: "ù§",
             51: "òç", 52: "à°", 53: "\\|", 54: ",;", 55: ".:", 56: "-_"}
_IT_ALTGR = {45: "``", 46: "~~", 47: "[{", 48: "]}", 51: "@@", 52: "##", 54: "<<", 55: ">>"}
_IT_CAPS = {0xEC: 0xCC, 0xE9: 0xC9, 0xE8: 0xC8, 0xF9: 0xD9, 0xE7: 0xC7, 0xF2: 0xD2, 0xE0: 0xC0}
_CTRL = {" ": 0, "@": 0, "2": 0, "[": 27, "\\": 28, "]": 29, "^": 30, "6": 30, "_": 31, "-": 31,
         "?": 127, "8": 127}


def _altgr(layout, mods):
    return layout == IT and bool(mods & 0x40 or (mods & 0x11 and mods & 0x04))


def _plain(layout, k, mods, caps, num):
    sh = bool(mods & 0x22)
    ctrl = bool(mods & 0x11)
    altgr = _altgr(layout, mods)
    if mods & 0x88 or (mods & 0x44 and not altgr):
        return b""  # Alt / GUI shortcuts are not text; IT RightAlt or Ctrl+Alt is AltGr
    c = 0
    if 4 <= k <= 29:
        c = ord("a") + k - 4
        if altgr:
            c = 0x20AC if k == 8 else 0  # AltGr+E: euro
        elif ctrl:
            return bytes((k - 3,))
        elif sh != caps:
            c -= 32
    elif 30 <= k <= 39:
        if altgr:
            c = {34: 0x20AC, 36: ord("{"), 37: ord("["), 38: ord("]"), 39: ord("}")}.get(k, 0)
        elif sh:
            c = ord((_IT_SHIFT if layout == IT else _US_SHIFT)[k - 30])
        else:
            c = ord("1234567890"[k - 30])
    else:
        if k in (40, 88):
            return b"\r"
        if k == 41:
            return b"\x1b"
        if k == 42:
            return b"\x08"
        if k == 43:
            return b"\t"
        if k == 44:
            c = 32
        elif k in _NAV:
            return _NAV[k]
        elif 84 <= k <= 87:
            c = ord("/*-+"[k - 84])
        elif k == 100:
            c = ord(">" if sh else "<")  # the ISO extra key
        if 89 <= k <= 99:
            if num:
                c = ord(_KEYPAD[k - 89])
            elif k in _KEYPAD_NAV:
                return _KEYPAD_NAV[k]
        if 45 <= k <= 56:
            if layout == US:
                c = ord(_US_PUNCT[k][1 if sh else 0])
            elif altgr:
                p = _IT_ALTGR.get(k)
                c = ord(p[1 if sh else 0]) if p else 0
            else:
                c = ord(_IT_PUNCT[k][1 if sh else 0])
                if caps:
                    c = _IT_CAPS.get(c, c)
    if ctrl and not altgr:
        # the standard terminal control codes, Ctrl+Space / Ctrl+@ = NUL
        v = _CTRL.get(chr(c)) if c else None
        return bytes((v,)) if v is not None else b""
    return chr(c).encode() if c else b""


def _csi_letter(final, m):
    return ("\x1b[1;%d%s" % (m, final) if m > 1 else "\x1b[" + final).encode()


def _csi_tilde(n, m):
    return ("\x1b[%d;%d~" % (n, m) if m > 1 else "\x1b[%d~" % n).encode()


_XLETTER = {82: "A", 81: "B", 79: "C", 80: "D", 74: "H", 77: "F"}
_XTILDE = {73: 2, 76: 3, 75: 5, 78: 6}


def key(layout, k, mods, caps=False, num=True, xterm=False):
    """The bytes one key gives. xterm: F1-F4 ESC O P..S, F5-F12 ESC [ 15~..24~, Ins ESC [ 2~,
    Shift+Tab ESC [ Z, Alt+key ESC and the key, modifiers on the navigation and function keys
    as the parameter 1 + Shift 1 + Alt 2 + Ctrl 4 (ESC [ 1;5D is Ctrl+Left)."""
    if not xterm:
        return _plain(layout, k, mods, caps, num)
    sh = bool(mods & 0x22)
    ctrl = bool(mods & 0x11)
    altgr = _altgr(layout, mods)
    alt = bool(mods & 0x44) and not altgr
    if mods & 0x88:
        return b""  # GUI: the host system's shortcuts, never text
    m = 1 + (1 if sh else 0) + (2 if alt else 0) + (4 if ctrl else 0)
    if k in _XLETTER:
        return _csi_letter(_XLETTER[k], m)
    if k in _XTILDE:
        return _csi_tilde(_XTILDE[k], m)
    if 58 <= k <= 61:
        f = chr(ord("P") + k - 58)
        return _csi_letter(f, m) if m > 1 else ("\x1bO" + f).encode()
    if 62 <= k <= 69:
        return _csi_tilde(_FNUM[k - 62], m)
    if k == 43 and sh and not ctrl and not alt:
        return b"\x1b[Z"
    if alt:
        inner = _plain(layout, k, mods & ~0x44, caps, num)
        return b"\x1b" + inner if inner else b""
    return _plain(layout, k, mods, caps, num)


def _repeatable(k, mods):
    return not (mods & 0xDD) and (4 <= k <= 39 or k in (42, 44) or 45 <= k <= 56 or 74 <= k <= 87
                                  or 89 <= k <= 100)


class KeyText:
    def __init__(self, layout=US, xterm=False):
        self.layout = layout
        self.xterm = xterm
        self.caps = False
        self.num = True
        self.reset()

    def reset(self):
        """Forget the keys held: text starts again after a report with nothing pressed (a key
        held when the keyboard connects is not typed)."""
        self.armed = False
        self.previous = ()
        self.mods = 0
        self.repeat_key = 0
        self.repeat_at = 0

    def feed(self, mods, keys, now):
        """The bytes typed by a keyboard report (modifiers, usages held) at ticks_ms() now."""
        if any(1 <= k <= 3 for k in keys):  # roll over: nothing reliable until all released
            self.reset()
            return b""
        self.mods = mods
        if not self.armed:
            if not mods and not any(keys):
                self.armed = True
                self.previous = ()
            return b""
        if self.repeat_key and self.repeat_key not in keys:
            self.repeat_key = 0
        out = b""
        seen = []
        for k in keys:
            if not k or k in self.previous or k in seen:
                continue
            seen.append(k)
            if k == 57:
                self.caps = not self.caps
                continue
            if k == 83:
                self.num = not self.num
                continue
            b = key(self.layout, k, mods, self.caps, self.num, self.xterm)
            out += b
            if b and _repeatable(k, mods):
                self.repeat_key = k
                self.repeat_at = ticks_add(now, REPEAT_FIRST_MS)
        self.previous = tuple(keys)
        return out

    def tick(self, now):
        """The bytes of the auto-repeat at ticks_ms() now, if one is due (call it often)."""
        if not self.armed or not self.repeat_key or ticks_diff(now, self.repeat_at) < 0:
            return b""
        self.repeat_at = ticks_add(now, REPEAT_MS)  # no catch-up burst after a gap
        if not _repeatable(self.repeat_key, self.mods):
            return b""
        return key(self.layout, self.repeat_key, self.mods, self.caps, self.num, self.xterm)

