# SPDX-License-Identifier: MIT
# blehid.input on the MicroPython unix port, with a stand-in for the bluetooth module (the real
# one is on the ESP32): typed text, repeat, Ctrl-C, the dupterm terminal, pad, mouse, devices.
#   micropython tests/test_blehid_input.py   (tests/run.sh)
import sys
import time

try:
    import os

    os.mkdir("tests/_gen")
except OSError:
    pass


class _UUID:
    def __init__(self, v):
        self.v = v if isinstance(v, int) else int.from_bytes(bytes(v), "little")

    def __eq__(self, o):
        return isinstance(o, _UUID) and o.v == self.v

    def __bytes__(self):
        return self.v.to_bytes(2, "little")


class _BLE:
    def active(self, *a):
        return True

    def config(self, **k):
        pass

    def irq(self, f):
        pass

    def gap_scan(self, *a):
        pass

    def gap_connect(self, *a):
        pass

    def gap_disconnect(self, *a):
        pass


class _BT:
    UUID = _UUID
    BLE = _BLE


class _Timer:
    PERIODIC = 1

    def __init__(self, n):
        pass

    def init(self, **k):
        pass

    def deinit(self):
        pass


class _Machine:
    Timer = _Timer


sys.modules["bluetooth"] = _BT
sys.modules["machine"] = _Machine
sys.path.insert(0, "host")
import blehid  # noqa: E402
from blehid import input as I  # noqa: E402

blehid.BONDS = "tests/_gen/test_bonds.json"
fails = []


def check(name, ok, detail=""):
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        fails.append(name)


def typed():
    b = bytearray(64)
    return bytes(b[:I.read_text(b)])


intr = [0]


def _count_intr():
    intr[0] += 1


I._schedule_intr = _count_intr

blehid.forget()
check("start(text=True, US) gives the layout", I.start(text=True, layout=I.US) == "US")
check("no devices stored", I.devices() == [])
devs = []
I.on_device = lambda k, up, a, n: devs.append((k, up, n))
I._sched[0] = True  # as with MicroPython's scheduler busy: nothing runs the callbacks but poll()
I._device(1, True, b"\x01" * 6, "kbd")
check("a callback is not called inside the BLE event", devs == [] and len(I._q) == 1)
I.poll()
check("poll() runs it: on_device passes through", devs == [(1, True, "kbd")] and I._q == [])
I._device(3, True, b"\x03" * 6, "mouse")
for i in range(200):  # (MicroPython's scheduler runs between two of these)
    pass
check("with no poll() MicroPython's scheduler runs it", devs[-1] == (3, True, "mouse"), str(devs))
seen = []
I.on_keys = lambda m, k: seen.append(("keys", m, k))
I.on_mouse = lambda dx, dy, w, b: seen.append(("mouse", dx, dy, w, b))
I.on_pad = lambda p: seen.append(("pad", p[1]))
I.on_consumer = lambda u: seen.append(("consumer", u))
I.on_pairing = lambda st, a: seen.append(("pairing", st, a))
I._sched[0] = True
I._event(None, ("keys", 2, [4]))
I._event(None, ("mouse", 1, 5, -3, 2, 0))
I._event(None, ("pad", [(0x90001, 1)], {}))
I._event(None, ("consumer", [0xE9]))
I._pairing(3, b"\x01" * 6)
check("the state is there at once, the callbacks wait", I.keys() == (2, (4,)) and seen == [])
I.poll()
check("every callback, in the order of the events", seen == [
    ("keys", 2, (4,)), ("mouse", 5, -3, 2, 1), ("pad", 1), ("consumer", (0xE9,)), ("pairing", 3, b"\x01" * 6)],
    str(seen))
del seen[:]
I._sched[0] = True
for i in range(40):
    I._event(None, ("mouse", 0, i, 0, 0, 0))
I.poll()
check("nothing runs them: the last 32 are kept, the lost are counted",
      [e[1] for e in seen] == list(range(8, 40)) and I.lost[0] == 8, "%d %d" % (len(seen), I.lost[0]))
bad = []


def _raises(m, k):
    bad.append(1)
    raise ValueError("the application's")


I.on_keys = _raises
I._sched[0] = True
I._event(None, ("keys", 0, []))
I._event(None, ("keys", 0, []))
try:
    I.poll()
    raised = False
except ValueError:
    raised = True
I.poll() if not raised else None
check("a callback that raises: poll() raises it, the next poll() goes on with the rest", raised and len(I._q) == 1)
I.on_keys = I.on_mouse = I.on_pad = I.on_consumer = I.on_pairing = None
I.poll()
I._keys[0], I._keys[1] = 0, ()  # as before these events
I._ms[4] = 0
I._pad[0] = None
I.consumer[0] = ()
I._kt[0].reset()
typed()
I._device(3, False, b"\x03" * 6, "mouse")
I.poll()
del devs[:]
I._event(None, ("keys", 0, [4]))
check("a key held at connection is not typed", typed() == b"")
I._event(None, ("keys", 0, []))
I._event(None, ("keys", 2, [4]))
I._event(None, ("keys", 0, []))
I._event(None, ("keys", 0, [0x0B]))
I._event(None, ("keys", 0, []))
check("Shift a, h", typed() == b"Ah")
check("keys() follows the reports", I.keys() == (0, ()))
I._event(None, ("keys", 0, [4]))
time.sleep_ms(560)
n = I.text_available()
check("held 560 ms: a, then repeats", n >= 2 and typed().startswith(b"aa"), str(n))
I._event(None, ("keys", 0, []))
I._event(None, ("keys", 1, [6]))
check("Ctrl-C with nobody reading the terminal: raised, not typed", intr[0] == 1 and typed() == b"")
I._event(None, ("keys", 0, []))
t = I.Terminal()
I._term[1] = True  # as terminal() does, without os.dupterm (it would take this test's output)
buf = bytearray(8)
check("terminal: nothing to read gives None", t.readinto(buf) is None)
t.ioctl(3, 1)  # MicroPython polls the terminal: it is being read now
I._event(None, ("keys", 1, [6]))
check("Ctrl-C while the terminal is read: the byte, for whoever reads", t.ioctl(3, 1) == 1 and
      t.readinto(buf) == 1 and buf[0] == 3 and intr[0] == 1)
I._event(None, ("keys", 0, []))
I._event(None, ("keys", 0, [0x28]))
check("Enter is CR", t.readinto(buf) == 1 and buf[0] == 13)
I._event(None, ("keys", 0, []))
I._device(1, False, b"\x01" * 6, "kbd")
check("keyboard gone: keys released, text disarmed", I.keys() == (0, ()) and not I._kt[0].armed)
I.poll()
check("and on_device says so", devs[-1] == (1, False, "kbd"), str(devs))
I.stop()
I.start(text=True, layout=I.IT, xterm=True)
I._event(None, ("keys", 0, []))
I._event(None, ("keys", 0, [47]))
I._event(None, ("keys", 0, []))
I._event(None, ("keys", 0, [62]))
check("IT and xterm: e grave, F5", typed() == "è".encode() + b"\x1b[15~", repr(typed()))
check("layout() IT", I.layout() == "IT")

# pad and mouse
I._device(2, True, b"\x02" * 6, "pad")
check("a gamepad connects: neutral state", I.pad() == (0,) * 9)
I._event(None, ("pad", [(0x90001, 1), (0x10030, 255), (0x10039, 0)], {0x10030: (0, 255), 0x10039: (0, 7)}))
p = I.pad()
check("pad: button 1, x right, dpad up", p[0] == 1 and p[1] == 1 and p[3] == 511, str(p))
I._device(2, False, b"\x02" * 6, "pad")
check("gamepad gone: None", I.pad() is None)
I.mouse_area(480, 480)
moves = I.mouse_moves()
I._event(None, ("mouse", 1, 5, -3, 2, 0))
x, y, b = I.mouse()
check("mouse: moved from the centre, left button", (x, y, b) == (245, 237, 1) and I.mouse_moves() == moves + 1,
      str((x, y, b)))
check("wheel steps taken once", I.wheel() == 2 and I.wheel() == 0)
I._event(None, ("mouse", 0, 1000, 1000, 0, 0))
check("mouse stays on the screen", I.mouse()[:2] == (479, 479))
I._event(None, ("consumer", [0xE9]))
check("media keys", I.consumer[0] == (0xE9,))
I.stop()
print("test_blehid_input:", "FAIL %s" % fails if fails else "PASS")
sys.exit(1 if fails else 0)
