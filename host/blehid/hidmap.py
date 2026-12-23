# SPDX-License-Identifier: MIT
# The HID report descriptor (the BLE "report map"): which bits of an input report are which
# button, axis, wheel or key. Pure Python, runs on CPython and MicroPython.
#
#   reports = hidmap.parse(report_map)        # {report id: Report}
#   for usage, value in reports[1].values(data): ...
#
# A usage is page << 16 | id (HID Usage Tables): 0x00010030 Generic Desktop X, 0x00090001
# button 1, 0x00070004 the "a" key, 0x000C00E9 volume up.

GD = 0x01  # Generic Desktop page
KEYS = 0x07  # Keyboard/Keypad page
BUTTONS = 0x09
CONSUMER = 0x0C

# application collections (page << 16 | usage)
APP_MOUSE = 0x00010002
APP_JOYSTICK = 0x00010004
APP_GAMEPAD = 0x00010005
APP_KEYBOARD = 0x00010006
APP_CONSUMER = 0x000C0001

# Input item flags
CONSTANT = 1
VARIABLE = 2
RELATIVE = 4


def _sval(b, n):
    v = int.from_bytes(b, "little")
    if n and v & (1 << (n * 8 - 1)):
        v -= 1 << (n * 8)
    return v


class Field:
    # One Input main item: count values of size bits from bit off. Variable: values[i] is the
    # value of usages[i]. Array: each value selects a usage (usages[v - lmin], or base + v - lmin).
    def __init__(self, off, size, count, flags, lmin, lmax, usages, base):
        self.off = off
        self.size = size
        self.count = count
        self.flags = flags
        self.lmin = lmin
        self.lmax = lmax
        self.usages = usages
        self.base = base  # array with a usage range: usage of value lmin

    def usage_of(self, v):
        i = v - self.lmin
        if self.usages:
            return self.usages[i] if 0 <= i < len(self.usages) else 0
        return self.base + i if self.base and i >= 0 else 0


class Report:
    def __init__(self, rid, app):
        self.id = rid
        self.app = app  # usage of the top-level application collection
        self.fields = []
        self.bits = 0
        self._ranges = None

    def ranges(self):
        """{usage: (logical min, logical max)} of the variable fields."""
        if self._ranges is None:
            d = {}
            for f in self.fields:
                if f.flags & VARIABLE and not f.flags & CONSTANT:
                    for u in f.usages:
                        d[u] = (f.lmin, f.lmax)
            self._ranges = d
        return self._ranges

    def values(self, data):
        """(usage, value) of every variable field and every pressed array entry of an input report
        (data without the report id byte, as a BLE report characteristic gives it)."""
        n = int.from_bytes(bytes(data), "little")
        nbits = len(data) * 8
        out = []
        for f in self.fields:
            if f.flags & CONSTANT:
                continue
            mask = (1 << f.size) - 1
            signed = f.lmin < 0
            for i in range(f.count):
                o = f.off + i * f.size
                if o + f.size > nbits:
                    break  # a short report
                v = (n >> o) & mask
                if signed and v & (1 << (f.size - 1)):
                    v -= 1 << f.size
                if f.flags & VARIABLE:
                    u = f.usages[i] if i < len(f.usages) else (f.usages[-1] if f.usages else 0)
                    out.append((u, v))
                elif v >= f.lmin and v <= f.lmax:
                    u = f.usage_of(v)
                    if u & 0xFFFF:
                        out.append((u, 1))
        return out


def parse(desc):
    """{report id: Report} of the input reports of a report descriptor (id 0: no report ids).
    A usage written without its page takes the usage page in force at the main item (Input,
    Collection) it belongs to, as Linux and Windows read it: a descriptor may give the page
    after the usages."""
    desc = bytes(desc)
    reports = {}
    g = {"page": 0, "lmin": 0, "lmax": 0, "size": 0, "count": 0, "id": 0}
    stack = []
    # the local items until the next main item: the usages in the order they are written, as
    # (first, last, with its page); a Usage Minimum / Maximum pair is one of them, and a main
    # item may have several (a keyboard that sends a bit per key: E0-E7, then 00-67)
    usages = []
    umin = None
    depth = 0
    app = 0
    i = 0
    while i < len(desc):
        b = desc[i]
        if b == 0xFE:  # long item: skip
            i += 3 + (desc[i + 1] if i + 1 < len(desc) else 0)
            continue
        n = (0, 1, 2, 4)[b & 3]
        typ = (b >> 2) & 3
        tag = b >> 4
        data = desc[i + 1:i + 1 + n]
        u = int.from_bytes(data, "little")
        i += 1 + n
        if typ == 1:  # global
            if tag == 0:
                g["page"] = u
            elif tag == 1:
                g["lmin"] = _sval(data, n)
            elif tag == 2:
                g["lmax"] = _sval(data, n)
                g["lmax_u"] = u
            elif tag == 7:
                g["size"] = u
            elif tag == 8:
                g["id"] = u
            elif tag == 9:
                g["count"] = u
            elif tag == 10:
                stack.append(dict(g))
            elif tag == 11 and stack:
                g = stack.pop()
        elif typ == 2:  # local
            if tag == 0:
                usages.append((u, u, n == 4))
            elif tag == 1:
                umin = (u, n == 4)
            elif tag == 2 and umin is not None:
                lo, ext = umin
                if ext and n != 4:
                    u |= lo & ~0xFFFF
                elif n == 4 and not ext:
                    lo |= u & ~0xFFFF
                usages.append((lo, u, ext or n == 4))
                umin = None
        elif typ == 0:  # main
            page = g["page"] << 16
            segs = [(lo, hi) if ext else (page | lo, page | hi) for lo, hi, ext in usages]
            if tag == 10:  # collection
                if depth == 0:
                    app = segs[0][0] if segs else 0
                depth += 1
            elif tag == 12:  # end collection
                depth = max(0, depth - 1)
            elif tag == 8:  # input
                rid = g["id"]
                r = reports.get(rid)
                if r is None:
                    r = reports[rid] = Report(rid, app)
                lmin = g["lmin"]
                lmax = g["lmax"]
                if lmin >= 0 and lmax < 0:  # max written as unsigned (25 FF with min 0: 255)
                    lmax = g.get("lmax_u", lmax)
                size, count = g["size"], g["count"]
                us = []
                base = 0
                if not u & VARIABLE and len(segs) == 1 and segs[0][0] != segs[0][1]:
                    base = segs[0][0]  # an array over one range: no list (it may be hundreds long)
                else:
                    # variable: one usage per value, no more are needed; array: one per index
                    most = count if u & VARIABLE else min(max(lmax - lmin + 1, 0), 1024)
                    for lo, hi in segs:
                        for x in range(lo, hi + 1):
                            if len(us) >= most:
                                break
                            us.append(x)
                r.fields.append(Field(r.bits, size, count, u, lmin, lmax, us, base))
                r.bits += size * count
            # input, output, feature, collection: the local items end here
            usages = []
            umin = None
    return reports


def kind(reports):
    """1 keyboard, 2 gamepad, 3 mouse, 0 other: what the device mostly is."""
    apps = [r.app for r in reports.values()]
    if APP_KEYBOARD in apps:
        return 1
    if APP_GAMEPAD in apps or APP_JOYSTICK in apps:
        return 2
    if APP_MOUSE in apps:
        return 3
    return 0


def decode(report, data):
    """An input report as an event:
    ("mouse", buttons, dx, dy, wheel, pan)   buttons: bit 0 left, 1 right, 2 middle, 3 back, 4 forward
    ("keys", modifiers, [usages])           modifiers: bit 0 left Ctrl .. bit 7 right GUI
    ("consumer", [usages])                  media keys pressed (page 0x0C ids)
    ("pad", [(usage, value)], {usage: (min, max)})   a gamepad or joystick: pad_state() maps it
    ("other", [(usage, value)])"""
    vals = report.values(data)
    app = report.app
    if app == APP_KEYBOARD:
        mods = 0
        keys = []
        for u, v in vals:
            if u >> 16 == KEYS:
                k = u & 0xFFFF
                if 0xE0 <= k <= 0xE7:
                    if v:
                        mods |= 1 << (k - 0xE0)
                elif k > 3 and v:  # 1-3: error codes (roll over, POST fail, undefined)
                    keys.append(k)
        return ("keys", mods, keys)
    if app == APP_MOUSE:
        b = dx = dy = w = pan = 0
        for u, v in vals:
            if u >> 16 == BUTTONS:
                k = u & 0xFFFF
                if 1 <= k <= 8 and v:
                    b |= 1 << (k - 1)
            elif u == 0x00010030:
                dx = v
            elif u == 0x00010031:
                dy = v
            elif u == 0x00010038:
                w = v
            elif u == 0x000C0238:  # AC Pan
                pan = v
        return ("mouse", b, dx, dy, w, pan)
    if app == APP_CONSUMER:
        return ("consumer", [u & 0xFFFF for u, v in vals if v and u >> 16 == CONSUMER])
    if app == APP_GAMEPAD or app == APP_JOYSTICK:
        return ("pad", vals, report.ranges())
    return ("other", vals)


# pad_state(): the state tuple of cclink.input.pad() (Bluepad32's, docs/link.md PAD)
DPAD_UP, DPAD_DOWN, DPAD_RIGHT, DPAD_LEFT = 1, 2, 4, 8
_HAT = (1, 1 | 4, 4, 2 | 4, 2, 2 | 8, 8, 1 | 8)  # N, NE, E, SE, S, SW, W, NW


def _scale(v, r, lo, hi):
    a, b = r
    if b <= a:
        return 0
    v = min(max(v, a), b)
    return lo + (v - a) * (hi - lo) // (b - a)


def pad_state(vals, ranges):
    """(dpad, buttons, misc, x, y, rx, ry, brake, throttle) from a gamepad report: hat -> dpad,
    button n -> bit n-1 (HID pads number their buttons in their own order), X Y -> x y, Z Rz (or
    Rx Ry) -> rx ry, all -512..511; Simulation Brake / Accelerator -> brake / throttle 0..1023;
    Consumer AC Home, Back -> misc bits 0, 1."""
    d = dict(vals)
    dpad = buttons = misc = 0
    hat = d.get(0x00010039)
    if hat is not None:
        lo, hi = ranges.get(0x00010039, (0, 7))
        if lo <= hat <= hi and hi - lo == 7:
            dpad = _HAT[hat - lo]
    for u, v in vals:
        if u >> 16 == BUTTONS and v:
            k = u & 0xFFFF
            if 1 <= k <= 16:
                buttons |= 1 << (k - 1)
    if d.get(0x000C0223):
        misc |= 1
    if d.get(0x000C0224):
        misc |= 2

    def axis(u):
        if u not in d:
            return 0
        return _scale(d[u], ranges.get(u, (0, 255)), -512, 511)

    x, y = axis(0x00010030), axis(0x00010031)
    if 0x00010032 in d or 0x00010035 in d:
        rx, ry = axis(0x00010032), axis(0x00010035)
    else:
        rx, ry = axis(0x00010033), axis(0x00010034)

    def trig(u):
        if u not in d:
            return 0
        return _scale(d[u], ranges.get(u, (0, 255)), 0, 1023)

    return (dpad, buttons, misc, x, y, rx, ry, trig(0x000200C5), trig(0x000200C4))
