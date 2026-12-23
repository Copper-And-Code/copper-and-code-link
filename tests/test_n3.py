# SPDX-License-Identifier: MIT
# Phase N3 tests on the unix port + simulator: Bluetooth input events (channel 3) through
# cclink.input. The simulator injects the events (SIM_CTL "bt OP HEX"); the real keyboard and
# gamepad are tested on the board with tests/input_v13.py.
import struct
import sys
import time

sys.path.insert(0, "host")
from cclink import input as I  # noqa: E402
from cclink import link as L  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        fails.append(name)


lk = L.default()
info = lk.hello()
need = L.CAP_KEYBOARD | L.CAP_GAMEPAD
check("caps: keyboard, gamepad", info["caps"] & need == need, hex(info["caps"]))


def inject(op, payload=b""):
    lk.request(L.CH_SYS, 0x7F, b"bt %02x %s" % (op, payload.hex().encode()))
    lk.poll(100)


def mode():
    return lk.request(L.CH_SYS, 0x7F, b"bt mode")


inject(L.BT_TEXT, b"lost")
check("nothing before INPUT_MODE", I.text_available() == 0)

check("start(text): layout", I.start(text=True, layout=I.US) == "US")
inject(L.BT_TEXT, b"print(1)\r")
buf = bytearray(64)
n = I.read_text(buf)
check("TEXT reaches the ring", bytes(buf[:n]) == b"print(1)\r", repr(buf[:n]))
inject(L.BT_KEYS, b"\x00\x04")
check("KEYS not asked: not sent", I.keys() == (0, ()))

t = I.Terminal()
inject(L.BT_TEXT, "è\x1b[A".encode())
check("Terminal.readinto: UTF-8 and escapes", t.readinto(buf) == 5 and bytes(buf[:5]) == "è\x1b[A".encode())
check("Terminal.readinto: nothing -> None", t.readinto(buf) is None)
check("Terminal.write discards", t.write(b"hello") == 5)

# Ctrl-C while nobody reads the terminal: KeyboardInterrupt in the program
import micropython  # noqa: E402

try:
    micropython.schedule(micropython.kbd_intr, None)  # needs MICROPY_SCHEDULER_STATIC_NODES
    CAN_INTR = True
except ValueError:
    CAN_INTR = False  # the unix port: the byte is dropped, nothing raised
got = None
try:
    for _ in range(50):
        time.sleep_ms(1)
    inject(L.BT_TEXT, b"\x03")
    for _ in range(1000):
        time.sleep_ms(1)
except KeyboardInterrupt:
    got = "KeyboardInterrupt"
if CAN_INTR:
    check("Ctrl-C outside the terminal -> KeyboardInterrupt", got == "KeyboardInterrupt", repr(got))
else:
    print("SKIP Ctrl-C outside the terminal (no kbd_intr scheduling on this port)")
check("... and the 0x03 is not left in the ring", I.text_available() == 0)

# Ctrl-C while the terminal reads: the byte goes to MicroPython (dupterm raises it)
lk.start(L.CH_SYS, 0x7F, b"bt %02x 03" % L.BT_TEXT)  # reply and event read inside readinto
r = None
t0 = time.ticks_ms()
while r is None and time.ticks_diff(time.ticks_ms(), t0) < 500:
    r = t.readinto(buf)
lk.result(L.CH_SYS)
check("Ctrl-C inside the terminal read -> byte 0x03", r == 1 and buf[0] == 3, repr(r))

# keys and gamepad
I.start(text=True, keys=True, pad=True, layout=I.IT)
check("mode on the companion", mode() == bytes((7, 1)), repr(mode()))
I.start(text=True, keys=True, pad=True, layout=I.IT, xterm=True)
check("xterm: mode bit 4", mode() == bytes((0x17, 1)), repr(mode()))
I.start(text=True, keys=True, pad=True, layout=I.IT)
seen = []
I.on_keys = lambda m, k: seen.append((m, k))
inject(L.BT_KEYS, b"\x02\x04\x05")
check("KEYS: modifiers and usages", I.keys() == (2, (4, 5)) and seen == [(2, (4, 5))], repr(I.keys()))
time.sleep_ms(I.LEASE_MS + 100)
check("KEYS: released after the lease", I.keys() == (0, ()))
I.on_keys = None
state = (1, 0x0003, 0, -100, 50, 0, 0, 0, 1023)
inject(L.BT_PAD, struct.pack("<BHBhhhhHH", *state))
check("PAD: state", I.pad() == state, repr(I.pad()))
time.sleep_ms(I.LEASE_MS + 100)
check("PAD: buttons released after the lease, axes kept", I.pad() == (0, 0, 0) + state[3:], repr(I.pad()))

ev = []
I.on_device = lambda *a: ev.append(a)
addr = bytes.fromhex("e417d8112233")
inject(L.BT_DEVICE, b"\x02\x01" + addr + L.pack_str("8BitDo SN30 Pro+"))
inject(L.BT_DEVICE, b"\x02\x00" + addr + L.pack_str("8BitDo SN30 Pro+"))
check("DEVICE events", ev == [(2, True, addr, "8BitDo SN30 Pro+"), (2, False, addr, "8BitDo SN30 Pro+")], repr(ev))
check("gamepad gone -> pad() None", I.pad() is None)

pe = []
I.on_pairing = lambda s, a: pe.append((s, a))
I.pair(30)
lk.poll(100)
check("pair(30) -> PAIRING accepting", pe == [(1, None)], repr(pe))
check("devices() with none", I.devices() == [])
I.forget()

# the `bt` utility (cclink/bt.py)
from cclink import bt as BT  # noqa: E402

check("bt: address format and parse", BT.fmt(addr) == "e4:17:d8:11:22:33" and BT.parse("E4-17-D8-11-22-33") == addr)
try:
    BT.parse("e4:17")
    check("bt: a short address refused", False)
except ValueError:
    check("bt: a short address refused", True)
BT.main([])
BT.main(["forget", "e4:17:d8:11:22:33"])
BT.main(["forget", "bad"])
BT.main(["layout"])
pe.clear()
st = BT.pair(1)
check("bt pair 1: accepting, then timeout and stop (the handler back)", st == 0 and pe in ([], [(0, None)]),
      "%r %r" % (st, pe))
BT.main(["nonsense"])

# a restarted companion forgets the mode; the module asks again from keepalive()
lk.request(L.CH_SYS, 0x7F, b"restart")
lk.poll(200)
lk.keepalive()
check("mode asked again after a restart", mode() == bytes((7, 1)), repr(mode()))
I.stop()
check("stop()", mode()[0] == 0)

# defer (the V13LINK boot console): a companion that does not answer yet is not an error; the
# mode is sent when its HELLO event arrives
real_hello = lk.hello


def dead_hello():
    raise OSError(110)


lk.hello, lk.up = dead_hello, False
try:
    I.start(text=True, xterm=True, defer=True)
    check("start(defer), companion silent: no error", True)
except OSError as e:
    check("start(defer), companion silent: no error", False, repr(e))
try:
    I.start(text=True)
    check("start() without defer, companion silent: OSError", False)
except OSError:
    check("start() without defer, companion silent: OSError", True)
lk.hello, lk.up = real_hello, True
check("defer: mode not sent yet", mode()[0] == 0, repr(mode()))
lk.request(L.CH_SYS, 0x7F, b"restart")  # the companion starts: its HELLO event
lk.poll(200)
lk.keepalive()
check("defer: mode sent after the companion's HELLO", mode()[0] == I.F_TEXT | I.F_XTERM,
      repr(mode()))
I.stop()

# the attention wire is armed only while the companion has accepted the mode (12-03: armed
# with no companion, the undriven wire raised Ctrl-C at boot -> FATAL), and only a real pulse
# (falling then rising within ATTN_MAX_MS) counts
class FakePin:
    IN, PULL_UP, IRQ_FALLING, IRQ_RISING = 1, 2, 4, 8

    def __init__(self, *a, **k):
        self.v, self.handler, self.trigger = 1, None, 0

    def irq(self, trigger=0, handler=None, hard=False):
        self.handler, self.trigger = handler, trigger

    def value(self):
        return self.v


class FakeMicropython:
    kbd_intr = None
    scheduled = []

    def schedule(self, f, a):
        self.scheduled.append(f)


class fake_machine:  # stands in for the module: import finds it in sys.modules
    Pin = FakePin


real_machine = sys.modules.get("machine")
sys.modules["machine"] = fake_machine
real_mp, fake_mp = I.micropython, FakeMicropython()
I.micropython = fake_mp
lk.hello, lk.up = dead_hello, False
I.start(text=True, attn_pin="G9", defer=True)
pin = I._pin[0]
check("attention: not armed while the companion is silent", not I.attn_armed() and pin.handler is None)
lk.hello, lk.up = real_hello, True
lk.request(L.CH_SYS, 0x7F, b"restart")
lk.poll(200)
lk.keepalive()
check("attention: armed after the companion's HELLO and the mode", I.attn_armed() and pin.handler is not None
      and pin.trigger == FakePin.IRQ_FALLING | FakePin.IRQ_RISING)


def edge(level, wait_ms=0):
    time.sleep_ms(wait_ms) if hasattr(time, "sleep_ms") else time.sleep(wait_ms / 1000)
    pin.v = level
    pin.handler(pin)


n0 = I.attn_pulses[0]
edge(0)
edge(1, 3)
check("attention: a 3 ms pulse -> Ctrl-C", I.attn_pulses[0] == n0 + 1 and len(fake_mp.scheduled) == 1)
edge(0)
edge(1, 40)
edge(1, 1)
check("attention: low for 40 ms, a lone rising edge -> nothing", I.attn_pulses[0] == n0 + 1, repr(I.attn_pulses))
I._st[2] = 0  # the 0x03 that would follow the pulse in TEXT
lk.link_down()
check("attention: disarmed when the link is lost", not I.attn_armed() and pin.handler is None)
lk.hello()
I.stop()
I.micropython = real_mp
if real_machine:
    sys.modules["machine"] = real_machine
else:
    del sys.modules["machine"]

# enable(): adds KEYS/PAD to the console's mode, keeps text and xterm
I.start(text=True, xterm=True)
I.enable(keys=True, pad=True)
check("enable(keys, pad) keeps text and xterm", mode()[0] == I.F_TEXT | I.F_XTERM | I.F_KEYS | I.F_PAD, repr(mode()))
I.stop()

print("test_n3:", "PASS" if not fails else "FAIL %s" % fails)
sys.exit(1 if fails else 0)
