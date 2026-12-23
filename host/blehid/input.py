# SPDX-License-Identifier: MIT
# cclink.input's API on an ESP32 host with its own BLE (path B): the same calls and callbacks,
# so cclink.pointer, the Studio's Gamepad and the applications work unchanged.
#
#   from blehid import input
#   input.start(keys=True, pad=True)   # BLE on, the bonded devices connect by themselves
#   mods, keys = input.keys()          # HID modifiers, tuple of HID usages held
#   p = input.pad()                    # (dpad, buttons, misc, x, y, rx, ry, brake, throttle)
#   input.enable(mouse=True)           # x, y, buttons = input.mouse(); input.wheel()
#   input.pair(60)                     # accept a new device for 60 s
#
#   input.terminal()                   # typed text to MicroPython's terminal (os.dupterm slot 0)
#
# Differences from the companion: BLE devices only (the S3 has no classic Bluetooth); the
# keyboard translation (blehid.keytext, the companion's C in Python) runs here; layout SWITCH
# means LAYOUT (there is no switch); no attention wire: Ctrl-C typed while nobody reads the
# terminal is raised in the program at once. State is held until the device reports a change or
# disconnects: a BLE device sends reports on change only, there is no lease to refresh.
#
# Where the code runs. The BLE events come in the NimBLE task (see blehid): the state above is
# updated there, at once. The callbacks (on_keys, on_pad, on_mouse, on_device, on_pairing,
# on_consumer) are not called there: they wait in a short queue and run in the program's thread,
# from MicroPython's scheduler or from poll(), whichever comes first, as cclink.input's run from
# the link's poll. So a callback may use LVGL, as it may with the companion.
import micropython

try:
    from io import IOBase
except ImportError:
    IOBase = object
from time import ticks_diff, ticks_ms

from . import hidmap, keytext

US, IT, SWITCH = 0, 1, 255
LAYOUT = [IT]  # what SWITCH means

_RING = 512
_ring = bytearray(_RING)
_st = [0, 0, 0, 0]  # ring head, ring tail, (unused), in terminal read
_term = [0, False, 0, None, None]  # tick of the last read, installed, slot, the stream before, ours
TERM_IDLE_MS = 100
_kt = [None]  # keytext.KeyText while text is on
dropped = [0]  # text bytes lost because the ring was full

_keys = [0, ()]  # modifiers, usages
_pad = [None]
_NEUTRAL_PAD = (0, 0, 0, 0, 0, 0, 0, 0, 0)
# mouse: x, y, buttons, (unused), wheel steps not yet taken, width, height, moves
_ms = [0, 0, 0, 0, 0, 800, 480, 0]
MOUSE_SPEED = [1]  # counts -> pixels; faster moves are doubled (a simple acceleration)
_on = [False]
_q = []  # callbacks waiting for the program's thread: (which, arguments)
_QMAX = 32
_sched = [False]  # _run is in MicroPython's scheduler
lost = [0]  # callbacks dropped because nothing ran them (the oldest goes)
consumer = [()]  # media keys held (Consumer page ids: 0xE9 volume up, 0xCD play/pause, ...)

on_keys = None  # f(modifiers, usages)
on_pad = None  # f(state tuple)
on_mouse = None  # f(dx, dy, wheel, buttons): every mouse report, before the position moves
on_device = None  # f(kind, connected, addr, name): kind 1 keyboard, 2 gamepad, 3 mouse
on_pairing = None  # f(state, addr or None): 0 stopped, 1 accepting, 3 paired, 4 failed
on_consumer = None  # f(usages): media keys (not in cclink.input)


def _core():
    import blehid

    if not _on[0]:
        _on[0] = True
        blehid.on_event = _event
        blehid.on_device = _device
        blehid.on_pairing = _pairing
    return blehid


def _post(which, *args):
    # from the NimBLE task: the callback `which` (an index of the tuple in _run) with args, later
    if len(_q) >= _QMAX:
        _q.pop(0)
        lost[0] += 1
    _q.append((which, args))
    if not _sched[0]:
        _sched[0] = True
        try:
            micropython.schedule(_run, None)
        except RuntimeError:  # the scheduler is full: poll(), or the next event, will do
            _sched[0] = False


def _run(_=None):
    """The callbacks that wait, in the caller's thread (MicroPython's scheduler, or poll())."""
    _sched[0] = False
    while _q:
        which, args = _q.pop(0)
        f = (on_keys, on_pad, on_mouse, on_device, on_pairing, on_consumer)[which]
        if f:
            f(*args)


def _event(dev, ev):
    k = ev[0]
    if k == "mouse":
        _, b, dx, dy, w, pan = ev
        if on_mouse:
            _post(2, dx, dy, w, b)
        _move(dx, dy)
        _ms[2] = b
        _ms[4] += w
    elif k == "keys":
        _keys[0], _keys[1] = ev[1], tuple(ev[2])
        kt = _kt[0]
        if kt is not None:
            _put_text(kt.feed(_keys[0], _keys[1], ticks_ms()))
        if on_keys:
            _post(0, _keys[0], _keys[1])
    elif k == "pad":
        _pad[0] = hidmap.pad_state(ev[1], ev[2])
        if on_pad:
            _post(1, _pad[0])
    elif k == "consumer":
        consumer[0] = tuple(ev[1])
        if on_consumer:
            _post(5, consumer[0])


def _device(kind, up, addr, name):
    if not up:
        if kind == 1:
            _keys[0], _keys[1] = 0, ()
            consumer[0] = ()
            if _kt[0] is not None:
                _kt[0].reset()
        elif kind == 2:
            _pad[0] = None
        elif kind == 3:
            _ms[2] = 0
    elif kind == 2 and _pad[0] is None:
        _pad[0] = _NEUTRAL_PAD
    if on_device:
        _post(3, kind, up, addr, name)


def _pairing(state, addr):
    if on_pairing:
        _post(4, state, addr)


def _schedule_intr():
    try:
        micropython.schedule(micropython.kbd_intr, None)
    except (RuntimeError, ValueError):
        pass


def _terminal_active():
    return _st[3] or (_term[1] and ticks_diff(ticks_ms(), _term[0]) < TERM_IDLE_MS)


def _put_text(p):
    if not p:
        return
    h, t = _st[0], _st[1]
    active = _terminal_active()
    for c in p:
        if c == 3 and not active:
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


def _tick():
    kt = _kt[0]
    if kt is not None and kt.repeat_key:
        _put_text(kt.tick(ticks_ms()))


def _axis(d):
    d *= MOUSE_SPEED[0]
    return d * 2 if d > 8 or d < -8 else d


def _move(dx, dy):
    if dx or dy:
        _ms[0] = min(max(_ms[0] + _axis(dx), 0), _ms[5] - 1)
        _ms[1] = min(max(_ms[1] + _axis(dy), 0), _ms[6] - 1)
        _ms[7] += 1


def start(text=False, keys=False, pad=False, layout=SWITCH, attn_pin=None, xterm=False, defer=False,
          mouse=False):
    """BLE on: the bonded devices connect by themselves, now and whenever they come back. text:
    a keyboard's keys become typed text (text_available, read_text, terminal()), in layout US, IT
    or SWITCH (LAYOUT); xterm: the full xterm key sequences. Key, pad and mouse state are always
    on. attn_pin, defer: cclink.input's, ignored."""
    if text:
        lay = LAYOUT[0] if layout == SWITCH else layout
        if _kt[0] is None or _kt[0].layout != lay or _kt[0].xterm != xterm:
            _kt[0] = keytext.KeyText(lay, xterm)
    _core().start()
    return _layout_name()


def enable(keys=False, pad=False, mouse=False):
    """BLE on if a device is bonded (every report kind is always on); with none, BLE stays off
    until pair() (the board's display_driver calls this at boot through cclink.pointer)."""
    c = _core()
    if c.devices():
        c.start()
    return None


def stop():
    """BLE off; the terminal, if terminal() put one, gives the slot back to what was there."""
    _kt[0] = None
    if _term[1]:
        _term[1] = False
        try:
            import os

            cur = os.dupterm(_term[3], _term[2])
            if cur is not _term[4]:  # somebody else's stream took the slot since: it stays
                os.dupterm(cur, _term[2])
        except (ImportError, AttributeError, ValueError, OSError):
            pass
        _term[3] = _term[4] = None
    if _on[0]:
        _core().stop()
    _run()  # the devices' ends, told by BLE off


def _layout_name():
    kt = _kt[0]
    return None if kt is None else ("IT" if kt.layout == IT else "US")


def layout():
    """ "US" or "IT" while text is on, else None."""
    return _layout_name()


def poll():
    """Run the callbacks that wait (they also run by themselves, from MicroPython's scheduler:
    a program need not call this)."""
    if _q:
        _run()


def keys():
    """(modifiers, usages held)."""
    return _keys[0], _keys[1]


def pad():
    """(dpad, buttons, misc, x, y, rx, ry, brake, throttle), or None with no gamepad."""
    return _pad[0]


def mouse():
    """(x, y, buttons): the pointer in the area of mouse_area(), buttons bit 0 left, 1 right,
    2 middle, 3 back, 4 forward."""
    return _ms[0], _ms[1], _ms[2]


def wheel():
    """Wheel steps since the last call (up positive)."""
    w = _ms[4]
    _ms[4] = 0
    return w


def mouse_moves():
    """How many mouse reports moved the pointer so far (a cursor shows after the first)."""
    return _ms[7]


def mouse_area(width, height, center=True):
    """The pointer stays inside width x height (the screen), from the centre."""
    _ms[5], _ms[6] = width, height
    if center:
        _ms[0], _ms[1] = width // 2, height // 2


def text_available():
    _tick()
    return (_st[0] - _st[1]) % _RING


def read_text(buf):
    """Copy typed bytes into buf; returns the count (0: none)."""
    _tick()
    h, t = _st[0], _st[1]
    n = 0
    while t != h and n < len(buf):
        buf[n] = _ring[t]
        t = (t + 1) % _RING
        n += 1
    _st[1] = t
    return n


def devices():
    """[(kind, addr, connected, name)] of the stored devices."""
    return _core().devices()


def pair(seconds=60):
    """Accept a new device for seconds (0 stops)."""
    c = _core()
    if seconds:
        c.pair(seconds)
    else:
        c.stop_pairing()


def forget(addr=None):
    """Forget one stored device (6-byte address), or all of them."""
    _core().forget(addr)


class Terminal(IOBase):
    """A stream for os.dupterm: typed text in; the output goes to out(bytes) if given (a
    console on the display), else nowhere."""

    def __init__(self, out=None):
        self._out = out

    def readinto(self, buf):
        _st[3] = 1
        _term[0] = ticks_ms()
        try:
            n = read_text(buf)
        except Exception:  # never leave dupterm with an exception: it drops the terminal
            n = 0
        finally:
            _st[3] = 0
        return n or None

    def write(self, buf):
        if self._out:
            try:
                self._out(buf)
            except Exception:
                pass
        return len(buf)

    def ioctl(self, req, arg):
        if req == 3:  # MP_STREAM_POLL
            _term[0] = ticks_ms()
            return arg & 1 if text_available() else 0
        return 0


def terminal(slot=0, layout=SWITCH, attn_pin=None, out=None, xterm=False, defer=False):
    """Typed text to MicroPython's terminal, on os.dupterm slot `slot` (the ESP32 port has one,
    0; WebREPL uses it too: it is put back by stop()). out(bytes) receives the terminal's
    output."""
    import os

    start(text=True, layout=layout, xterm=xterm)
    t = Terminal(out)
    prev = os.dupterm(t, slot)
    if not _term[1]:  # (a second terminal() keeps the first one's "before")
        _term[3] = prev
    _term[0], _term[1], _term[2], _term[4] = ticks_ms(), True, slot, t
    return t
