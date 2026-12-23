# SPDX-License-Identifier: MIT
# Bluetooth keyboard, gamepad and mouse through the companion (docs/link.md, channel 3, draft 0.8).
#
#   from cclink import input
#   input.start(text=True)           # typed text reaches the REPL (os.dupterm slot 1)
#   input.start(keys=True, pad=True) # key and gamepad state for a game
#   mods, keys = input.keys()        # HID modifiers, tuple of HID usages held
#   p = input.pad()                  # (dpad, buttons, misc, x, y, rx, ry, brake, throttle)
#   input.pair(60)                   # accept new devices for 60 s
#   input.enable(mouse=True)         # x, y, buttons = input.mouse(); input.wheel()
#   (cclink.pointer: the mouse as an LVGL pointer with a cursor, for every app)
#
# Ctrl-C: the byte 0x03 raises KeyboardInterrupt as on a serial console. While the program reads
# the terminal, MicroPython does it; otherwise this module schedules it when the byte arrives
# (the program must poll the link: sockets do), or at once on the attention wire (attn_pin).
import struct

import micropython

try:
    from io import IOBase
except ImportError:  # a port without io.IOBase: dupterm needs it, the rest works
    IOBase = object

from . import link as L

try:
    from time import ticks_diff, ticks_ms
except ImportError:
    ticks_ms, ticks_diff = L.ticks_ms, L.ticks_diff

LEASE_MS = 500  # held state without a refresh for this long is released (the bridge's lease)
F_TEXT, F_KEYS, F_PAD, F_ATTN, F_XTERM, F_MOUSE = 1, 2, 4, 8, 16, 32
US, IT, SWITCH = 0, 1, 255

_RING = 512
_ring = bytearray(_RING)
_st = [0, 0, 0, 0]  # ring head, ring tail, 0x03 to drop (attention wire), in terminal read
# the tick of the last terminal read: while MicroPython polls the terminal (the REPL waits for
# a line, input()), Ctrl-C is a byte for it and nothing is raised from here. Raising then
# reaches the REPL outside any handler: "FATAL: uncaught exception" (12-03).
_term = [0, False]  # tick, installed
TERM_IDLE_MS = 100
_mode = [0, SWITCH]
_layout = [None]
_keys = [0, (), 0]  # modifiers, usages, tick of the last KEYS
_pad = [None, 0]  # tuple, tick of the last PAD
_NEUTRAL_PAD = (0, 0, 0, 0, 0, 0, 0, 0, 0)
# mouse: x, y, buttons, tick of the last MOUSE, wheel steps not yet taken, width, height, moves
_ms = [0, 0, 0, 0, 0, 800, 480, 0]
MOUSE_SPEED = [1]  # counts -> pixels; faster moves are doubled (a simple acceleration)
_pin = [None]
# the attention wire: armed only while the companion has accepted a mode with F_ATTN (12-03:
# armed with no companion, the undriven wire raised Ctrl-C at boot -> FATAL); a pulse is a
# falling edge then a rising one within ATTN_MAX_MS (the companion's is 2 ms)
_edge = [0, 0]  # tick of the last falling edge, 1 while waiting for its rising edge
ATTN_MAX_MS = 20
_armed = [False]
_lk = [None]

# application callbacks, called from the link poll (keep them short, no link requests)
on_keys = None  # f(modifiers, usages)
on_pad = None  # f(state tuple)
on_mouse = None  # f(dx, dy, wheel, buttons): every MOUSE event, before the position moves
on_device = None  # f(kind, connected, addr, name): kind 1 keyboard, 2 gamepad, 3 mouse
on_pairing = None  # f(state, addr or None): 0 stopped, 1 accepting, 2 keyboard PIN, 3 paired, 4 failed
dropped = [0]  # text bytes lost because the ring was full
attn_pulses = [0]  # falling edges seen on the attention wire
text_in = [0, 0]  # TEXT bytes received, TEXT events after a gap in the event numbers


def _schedule_intr():
    try:
        micropython.schedule(micropython.kbd_intr, None)
    except (RuntimeError, ValueError):
        pass


def _terminal_active():
    return _st[3] or (_term[1] and ticks_diff(ticks_ms(), _term[0]) < TERM_IDLE_MS)


def _put_text(p):
    h, t = _st[0], _st[1]
    active = _terminal_active()
    for c in p:
        if c == 3:
            if _st[2]:
                _st[2] -= 1  # already raised by the attention wire
                continue
            if not active:
                # nobody reads the terminal now: raise it in the program (contract 1's way)
                _schedule_intr()
                continue
        nh = (h + 1) % _RING
        if nh == t:
            dropped[0] += 1
            continue
        _ring[h] = c
        h = nh
    _st[0] = h


def _handler(op, p, gap):
    if op == L.BT_TEXT:
        text_in[0] += len(p)
        if gap:
            text_in[1] += 1
        _put_text(p)
    elif op == L.BT_KEYS:
        _keys[0] = p[0]
        _keys[1] = tuple(p[1:])
        _keys[2] = ticks_ms()
        if on_keys:
            on_keys(_keys[0], _keys[1])
    elif op == L.BT_PAD:
        _pad[0] = struct.unpack("<BHBhhhhHH", p)
        _pad[1] = ticks_ms()
        if on_pad:
            on_pad(_pad[0])
    elif op == L.BT_MOUSE:
        dx, dy, w, b = struct.unpack("<hhbB", p)
        if on_mouse:
            on_mouse(dx, dy, w, b)
        _move(dx, dy)
        _ms[2] = b
        _ms[3] = ticks_ms()
        _ms[4] += w
    elif op == L.BT_DEVICE:
        name, _ = L.unpack_str(p, 8)
        if not p[1]:
            if p[0] == 1:
                _keys[0], _keys[1] = 0, ()
            elif p[0] == 2:
                _pad[0] = None
            elif p[0] == 3:
                _ms[2] = 0
        if on_device:
            on_device(p[0], bool(p[1]), bytes(p[2:8]), name.decode("utf-8", "replace"))
    elif op == L.BT_PAIRING:
        if on_pairing:
            on_pairing(p[0], bytes(p[1:7]) if len(p) >= 7 else None)


def _axis(d):
    d *= MOUSE_SPEED[0]
    return d * 2 if d > 8 or d < -8 else d


def _move(dx, dy):
    if dx or dy:
        _ms[0] = min(max(_ms[0] + _axis(dx), 0), _ms[5] - 1)
        _ms[1] = min(max(_ms[1] + _axis(dy), 0), _ms[6] - 1)
        _ms[7] += 1


def _link():
    lk = L.default()
    if _lk[0] is not lk:
        _lk[0] = lk
        lk.handlers[L.CH_BT] = _handler
        lk.after_hello.append(_again)
        lk.on_hello.append(_disarm)  # a HELLO or a lost link: the companion forgot the mode
    return lk


def _again():
    # a HELLO turns input off on the companion: ask again
    if _mode[0]:
        _send_mode()


def _send_mode():
    r = _link().request(L.CH_BT, L.INPUT_MODE, bytes((_mode[0], _mode[1])))
    _layout[0] = "IT" if r[0] else "US"
    _arm(bool(_mode[0] & F_ATTN))


def _arm(on):
    p = _pin[0]
    _armed[0] = bool(on and p)
    if p is None:
        return
    if on:
        _edge[1] = 0
        p.irq(trigger=p.IRQ_FALLING | p.IRQ_RISING, handler=_attn, hard=True)
    else:
        p.irq(handler=None)


def _disarm():
    _arm(False)


def attn_armed():
    """True while a pulse on the attention wire raises Ctrl-C."""
    return _armed[0]


def _attn(pin):
    # hard interrupt: no allocation
    t = ticks_ms()
    if not pin.value():
        _edge[0] = t
        _edge[1] = 1
        return
    if not _edge[1]:
        return
    _edge[1] = 0
    dt = ticks_diff(t, _edge[0])
    if dt < 1 or dt > ATTN_MAX_MS:
        return  # not the companion's pulse: a wire left low, noise
    if _terminal_active():
        return  # the 0x03 byte follows in TEXT, for whoever reads the terminal
    _st[2] += 1
    attn_pulses[0] += 1
    micropython.schedule(micropython.kbd_intr, None)


def start(text=True, keys=False, pad=False, layout=SWITCH, attn_pin=None, xterm=False, defer=False,
          mouse=False):
    """Ask the companion for input events. layout: US, IT or SWITCH (the companion's GP21).
    attn_pin: the host pin of the attention wire (V1.3: "G9", the pin PG9), for Ctrl-C while busy.
    xterm: the text has the full xterm key sequences (F1-F12, Alt+key, Shift+Tab, Ins,
    modifiers on arrows), for programs that read keys; off, only what the REPL's readline knows.
    defer: a companion that does not answer is not an error (at boot it may still be starting);
    the mode is sent after its HELLO, which the link asks for again every few seconds
    (Link.keepalive(), called by whoever reads the link: the terminal, the mouse pointer)."""
    try:
        ok = _link().has(L.CAP_KEYBOARD)
    except OSError:
        if not defer:
            raise
        ok = None  # the companion is not answering yet: the mode goes after its HELLO
    if ok is False:
        raise OSError(L.EOPNOTSUPP)
    f = (F_TEXT if text else 0) | (F_KEYS if keys else 0) | (F_PAD if pad else 0) | (F_XTERM if xterm else 0)
    f |= F_MOUSE if mouse else 0
    if attn_pin is not None:
        import machine

        if _pin[0]:
            _pin[0].irq(handler=None)
        _pin[0] = machine.Pin(attn_pin, machine.Pin.IN, machine.Pin.PULL_UP)  # armed by _send_mode
        f |= F_ATTN
    _mode[0], _mode[1] = f, layout
    if ok:
        try:
            _send_mode()
        except OSError:
            if not defer:
                raise
            _link().link_down()  # it answered HELLO and not this: from HELLO again, by keepalive()
    return _layout[0]


def enable(keys=False, pad=False, mouse=False):
    """Add KEYS, PAD and/or MOUSE events to what is already asked, keeping the rest (the V13LINK
    boot console's text, attention wire and xterm). A companion that does not answer yet gets the
    mode after its HELLO. For an application next to the console (a Studio app's Gamepad)."""
    _mode[0] |= (F_KEYS if keys else 0) | (F_PAD if pad else 0) | (F_MOUSE if mouse else 0)
    if not _link().up:
        return _layout[0]  # no companion yet: the mode goes after its HELLO, without a 2 s wait
    try:
        _send_mode()
    except OSError:
        pass
    return _layout[0]


def stop():
    _mode[0] = 0
    _term[1] = False
    _arm(False)
    _pin[0] = None
    _link().request(L.CH_BT, L.INPUT_MODE, b"\0\xff")


def layout():
    return _layout[0]


def poll():
    """Read the link now (a game loop that does not use sockets calls this once a frame)."""
    lk = _link()
    lk.poll(0)
    lk.keepalive()


def keys():
    """(modifiers, usages held). Released if the companion went silent for LEASE_MS."""
    if _keys[1] or _keys[0]:
        if ticks_diff(ticks_ms(), _keys[2]) > LEASE_MS:
            _keys[0], _keys[1] = 0, ()
    return _keys[0], _keys[1]


def pad():
    """(dpad, buttons, misc, x, y, rx, ry, brake, throttle), or None with no gamepad."""
    s = _pad[0]
    if s and (s[0] or s[1] or s[2]) and ticks_diff(ticks_ms(), _pad[1]) > LEASE_MS:
        s = _pad[0] = (0, 0, 0) + s[3:]
    return s


def mouse():
    """(x, y, buttons): the pointer in the area of mouse_area(), buttons bit 0 left, 1 right,
    2 middle, 3 back, 4 forward. Buttons released if the companion went silent for LEASE_MS."""
    if _ms[2] and ticks_diff(ticks_ms(), _ms[3]) > LEASE_MS:
        _ms[2] = 0
    return _ms[0], _ms[1], _ms[2]


def wheel():
    """Wheel steps since the last call (up positive)."""
    w = _ms[4]
    _ms[4] = 0
    return w


def mouse_moves():
    """How many MOUSE events moved the pointer so far (a cursor shows after the first)."""
    return _ms[7]


def mouse_area(width, height, center=True):
    """The pointer stays inside width x height (the screen), from the centre."""
    _ms[5], _ms[6] = width, height
    if center:
        _ms[0], _ms[1] = width // 2, height // 2


def text_available():
    return (_st[0] - _st[1]) % _RING


def read_text(buf):
    """Copy typed bytes into buf; returns the count (0: none)."""
    h, t = _st[0], _st[1]
    n = 0
    while t != h and n < len(buf):
        buf[n] = _ring[t]
        t = (t + 1) % _RING
        n += 1
    _st[1] = t
    return n


def devices():
    """[(kind, addr, connected, name)] of the connected keyboard, gamepad and mouse."""
    r = _link().request(L.CH_BT, L.BT_DEVICES)
    out = []
    i = 1
    for _ in range(r[0]):
        kind, addr, conn = r[i], bytes(r[i + 1:i + 7]), r[i + 7]
        name, i = L.unpack_str(r, i + 8)
        out.append((kind, addr, bool(conn), name.decode("utf-8", "replace")))
    return out


def pair(seconds=60):
    """Accept new devices for seconds (0 stops, 255 always)."""
    _link().request(L.CH_BT, L.BT_PAIR, bytes((min(seconds, 255),)))


def forget(addr=None):
    """Forget one stored device (6-byte address), or all of them."""
    _link().request(L.CH_BT, L.BT_FORGET, addr or b"")


class Terminal(IOBase):
    """A stream for os.dupterm: typed text in; the output goes to out(bytes) if given (a
    console on the display), else nowhere."""

    def __init__(self, out=None):
        self._lk = _link()
        self._out = out

    def readinto(self, buf):
        _st[3] = 1
        _term[0] = ticks_ms()
        try:
            if _st[0] == _st[1]:
                self._lk.poll(0)
                self._lk.keepalive()
            n = read_text(buf)
        except KeyboardInterrupt:
            # never leave dupterm with an exception: it would drop the terminal for good. Not
            # raised again either: the terminal's reader gets the 0x03 byte itself.
            n = 0
        except OSError:
            n = 0
        finally:
            _st[3] = 0
        return n or None

    def write(self, buf):
        if self._out:
            try:
                self._out(buf)
            except Exception:  # never leave dupterm with an exception: it drops the terminal
                pass
        return len(buf)

    def ioctl(self, req, arg):
        if req == 3:  # MP_STREAM_POLL
            _term[0] = ticks_ms()
            if _st[0] == _st[1]:
                _st[3] = 1
                try:
                    self._lk.poll(0)
                    self._lk.keepalive()  # a program that only polls stdin: the link comes back too
                except (OSError, KeyboardInterrupt):
                    pass
                finally:
                    _st[3] = 0
            return arg & 1 if _st[0] != _st[1] else 0
        return 0


def terminal(slot=1, layout=SWITCH, attn_pin=None, out=None, xterm=False, defer=False):
    """Typed text to MicroPython's terminal, on os.dupterm slot `slot`. out(bytes) receives
    the terminal's output (a console on the display). xterm, defer: as in start()."""
    import os

    start(text=True, keys=bool(_mode[0] & F_KEYS), pad=bool(_mode[0] & F_PAD), layout=layout,
          attn_pin=attn_pin, xterm=xterm, defer=defer)
    t = Terminal(out)
    _term[0], _term[1] = ticks_ms(), True
    os.dupterm(t, slot)
    return t
