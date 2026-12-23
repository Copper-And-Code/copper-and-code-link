# SPDX-License-Identifier: MIT
# host/blehid/__init__.py (pairing, bonds, coming back) on the MicroPython unix port, with a
# stand-in for the bluetooth module that plays the BLE events of a device: the real ones need an
# ESP32 and a device in the owner's hand.
#   micropython tests/test_blehid_core.py   (tests/run.sh)
# The stand-in does what MicroPython's NimBLE binding does where the module depends on it: the
# end of a scan comes inside gap_scan(None) and inside gap_connect(), a second scan is refused,
# an attempt that reaches nobody ends as a disconnection of handle 0xffff. A scan with a duration
# stays on until the test ends it (scan_over()).
import json
import os
import sys

try:
    os.mkdir("tests/_gen")
except OSError:
    pass


class _UUID:
    def __init__(self, v):
        self.v = v if isinstance(v, int) else int.from_bytes(bytes(v), "little")

    def __eq__(self, o):
        return isinstance(o, _UUID) and o.v == self.v


class _BLE:
    def __init__(self):
        self.calls = []
        self.handler = None
        self.scanning = False
        self.connecting = False
        self.fail = set()  # names of the calls that raise

    def take(self):
        c, self.calls = self.calls, []
        return c

    def active(self, *a):
        self.calls.append(("active",) + a)
        return True

    def config(self, **k):
        pass

    def irq(self, f):
        self.handler = f

    def gap_scan(self, *a):
        if a == (None,):
            self.calls.append(("scan_stop",))
            if self.scanning:
                self.scanning = False
                self.handler(6, ())
            return
        if "gap_scan" in self.fail or self.scanning:
            raise OSError(114)
        self.calls.append(("scan",) + a)
        self.scanning = True

    def gap_connect(self, *a):
        if a == (None,):
            self.calls.append(("connect_cancel",))
            if not self.connecting:
                raise OSError(114)
            self.connecting = False
            return
        if self.scanning:
            self.scanning = False
            self.handler(6, ())
        if "gap_connect" in self.fail:
            raise OSError(16)
        self.calls.append(("connect",) + a)
        self.connecting = True

    def gap_disconnect(self, conn):
        self.calls.append(("disconnect", conn))

    def gap_pair(self, conn):
        self.calls.append(("pair", conn))

    def gattc_discover_services(self, conn):
        self.calls.append(("services", conn))

    def gattc_discover_characteristics(self, conn, a, b):
        self.calls.append(("characteristics", conn, a, b))

    def gattc_discover_descriptors(self, conn, a, b):
        self.calls.append(("descriptors", conn, a, b))

    def gattc_read(self, conn, h):
        self.calls.append(("read", conn, h))

    def gattc_write(self, conn, h, data, mode):
        self.calls.append(("write", conn, h, bytes(data)))


ble = _BLE()


class _BT:
    UUID = _UUID

    @staticmethod
    def BLE():
        return ble


class _Timer:
    PERIODIC = 1
    ONE_SHOT = 0
    on = False

    def __init__(self, n):
        pass

    def init(self, **k):
        _Timer.on = True

    def deinit(self):
        _Timer.on = False


class _Machine:
    Timer = _Timer


sys.modules["bluetooth"] = _BT
sys.modules["machine"] = _Machine
sys.path.insert(0, "host")
import blehid as B  # noqa: E402

B.BONDS = "tests/_gen/test_core_bonds.json"
clock = [1000]
B._now = lambda: clock[0]
fails = []
logs = []
B.log = logs.append


def check(name, ok, detail=""):
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        fails.append(name)


def ev(event, *data):
    return ble.handler(event, data)


def names(calls=None):
    return [c[0] for c in (ble.calls if calls is None else calls)]


def fresh(bonds=None):
    """BLE off and the store as the file `bonds` would give it (None: no file)."""
    B.stop()
    for f in (B.BONDS, B.BONDS + ".new"):
        try:
            os.remove(f)
        except OSError:
            pass
    if bonds is not None:
        with open(B.BONDS, "w") as f:
            f.write(bonds)
    B._st["loaded"] = False
    B._st["dirty"] = False
    B._store["keys"] = []
    B._store["devices"] = []
    B._hold.clear()
    ble.fail = set()
    ble.scanning = ble.connecting = False
    ble.take()
    del pairing[:], devs[:], events[:], logs[:]


def stored():
    with open(B.BONDS) as f:
        return json.load(f)


MOUSE = bytes.fromhex("05010902a10185010901a1000509190129051500250195057501810295017503810105010930093116018026"
                      "ff7f75109502810609381581257f750895018106c0c0")
A1 = bytes.fromhex("c200000000ec")  # invented, a random static address (type 1)
A2 = bytes.fromhex("c200000000ed")  # the same mouse after another pairing
A3 = bytes.fromhex("c0ffee000001")
HID = b"\x02\x01\x06\x03\x03\x12\x18"
NAME = b"\x08\x09EM01 NL"
OTHER = b"\x02\x01\x06\x03\x03\x0f\x18"  # a battery service: not HID


def adv(addr, data, rssi=-59, adv_type=0, addr_type=1):
    ev(5, addr_type, memoryview(addr), adv_type, rssi, memoryview(data))


def key(addr):
    return b"\x01" + bytes(reversed(addr))


def secrets(addr):
    ev(30, 1, key(addr), b"ours" + addr)
    ev(30, 2, key(addr), b"peer" + addr)


def connected(conn, addr, addr_type=1):
    ble.connecting = False
    ev(7, conn, addr_type, addr)


def nobody():
    ble.connecting = False
    ev(8, 0xFFFF, 0xFF, bytes(6))


def scan_over():
    """The time of a scan is up."""
    ble.scanning = False
    ev(6)


LOOK = ("scan", 300, 30000, 30000, False)  # SCAN_MS of passive scan, listening all the time


def discover(conn, cccd_status=0):
    """A device seen for the first time, after its encryption: services, characteristics,
    descriptors, the report map in two pieces, the report reference, notifications on."""
    ev(9, conn, 1, 9, b"\x00\x18")
    ev(9, conn, 10, 30, b"\x12\x18")
    ev(10, conn, 0)
    ev(11, conn, 11, 12, 0x02, b"\x4b\x2a")
    ev(11, conn, 14, 15, 0x12, b"\x4d\x2a")
    ev(12, conn, 0)
    ev(13, conn, 16, b"\x02\x29")
    ev(13, conn, 17, b"\x08\x29")
    ev(14, conn, 0)
    ev(15, conn, 12, MOUSE[:22])
    ev(15, conn, 12, MOUSE[22:])
    ev(16, conn, 12, 0)
    ev(15, conn, 17, b"\x01\x01")
    ev(16, conn, 17, 0)
    ev(17, conn, 16, cccd_status)


def pair_mouse(conn, addr, name=NAME):
    """pair(), the mouse advertises, connects and is set up."""
    B.pair(60)
    adv(addr, HID + name)
    if not name:
        adv(addr, HID)
    connected(conn, addr)
    secrets(addr)
    ev(28, conn, True, False, True, 16)
    discover(conn)


pairing = []
devs = []
events = []
B.on_pairing = lambda s, a: pairing.append((s, a))
B.on_device = lambda k, up, a, n: devs.append((k, up, a, n))
B.on_event = lambda d, e: events.append(e)

# --- nothing bonded ---
fresh()
check("no file: no device", B.devices() == [])
B.start()
check("start with nothing bonded: BLE on, the tick on, no scan, no attempt",
      names() == ["active"] and _Timer.on, str(ble.calls))

# --- pairing: a weak device, one that is not HID, then the mouse, named in its scan response ---
ble.take()
B.pair(60)
check("pair: an active scan for 60 s", ble.calls == [("scan", 60000, 30000, 30000, True)], str(ble.calls))
ble.take()
check("pair: on_pairing 1", pairing == [(1, None)], str(pairing))
adv(A3, OTHER + NAME)
adv(A3, OTHER + NAME)
check("pair: a device that is not HID is left", "connect" not in names(), str(ble.calls))
adv(A1, HID + NAME, rssi=-90)
adv(A1, HID + NAME, rssi=-90)
check("pair: an HID device too far is left (PAIR_MIN_RSSI)", "connect" not in names(), str(ble.calls))
check("and the log says so, once", sum("too far" in t for t in logs) == 1, str(logs))
B._st["cand"] = {}
adv(A1, HID)
check("pair: an HID device with no name yet waits for its scan response", "connect" not in names())
adv(A1, NAME, adv_type=4)
check("pair: named by the scan response, connected", ble.calls[-1] == ("connect", 1, A1, 5000) and
      not ble.scanning, str(ble.calls))
connected(64, A1)
check("connected: pairing asked for", ble.calls[-1] == ("pair", 64), str(ble.calls))
secrets(A1)
ev(28, 64, True, False, True, 16)
check("encrypted: a device never seen is discovered", ble.calls[-1] == ("services", 64))
ble.take()
discover(64)
check("discovery: the map read, the reference read, notifications on",
      ble.take() == [("characteristics", 64, 10, 30), ("descriptors", 64, 10, 30), ("read", 64, 12),
                     ("read", 64, 17), ("write", 64, 16, b"\x01\x00")], str(ble.calls))
check("ready: on_pairing 3 with the address, on_device up with the name",
      pairing[-1] == (3, A1) and devs == [(3, True, A1, "EM01 NL")], "%s %s" % (pairing, devs))
check("stored and connected", B.devices() == [(3, A1, True, "EM01 NL")], str(B.devices()))
check("the BLE events write no file", B._st["dirty"] and "test_core_bonds.json" not in os.listdir("tests/_gen"))
B._tick()
d = stored()
check("the tick writes it: the device, its map and handles, its keys",
      len(d["devices"]) == 1 and d["devices"][0]["map"] == "".join("%02x" % b for b in MOUSE) and
      d["devices"][0]["refs"] == {"15": 1} and d["devices"][0]["cccd"] == [16] and len(d["keys"]) == 2 and
      not B._st["dirty"], str(d)[:200])
check("no half-written file left", "test_core_bonds.json.new" not in os.listdir("tests/_gen"))
check("the keys NimBLE asks for come back", ev(29, 2, None, key(A1)) == b"peer" + A1 and
      ev(29, 1, 0, None) == b"ours" + A1 and ev(29, 1, 1, None) is None)
ev(18, 64, 15, bytes.fromhex("010300ffff00"))
check("a report: decoded to on_event", events == [("mouse", 1, 3, -1, 0, 0)], str(events))
ev(18, 64, 99, b"\x00")
check("a notification of another characteristic is not a report", len(events) == 1)
check("all the bonded devices here: no scan", not ble.scanning)

# --- the mouse sleeps and comes back ---
ble.take()
ev(8, 64, 1, A1)
check("gone: on_device down", devs[-1] == (3, False, A1, "EM01 NL") and B.devices()[0][2] is False)
check("gone: looked for at once, 300 ms of passive scan", ble.take() == [("scan_stop",), LOOK], str(ble.calls))
clock[0] += 300
scan_over()
check("the look is over: nothing more now", ble.take() == [] and B._st["scan"] == 0, str(ble.calls))
clock[0] += 700
B._tick()
check("the tick 1 s after a look starts none (WiFi has the radio)", ble.take() == [], str(ble.calls))
clock[0] += 995
B._tick()
check("the tick 2 s after it, a moment early: the next look", ble.take() == [("scan_stop",), LOOK], str(ble.calls))
B._tick()
check("a look in progress is not started again", ble.take() == [])
adv(A3, OTHER)
adv(A2, HID + NAME)
check("another device's advertisements start nothing", ble.take() == [])
adv(A1, HID, adv_type=4)
check("a scan response is not a reason to connect", ble.take() == [])
adv(A1, b"", adv_type=1)
check("heard: connected at once", ble.take() == [("connect", 1, A1, 5000)] and not ble.scanning, str(ble.calls))
adv(A1, HID)
check("while the attempt runs nothing else starts", ble.take() == [])
connected(65, A1)
ev(28, 65, True, False, True, 16)
check("a device seen before: no discovery, notifications on at the stored handles",
      ble.take() == [("pair", 65), ("write", 65, 16, b"\x01\x00")], str(ble.calls))
ev(17, 65, 16, 0)
check("back: on_device up", devs[-1] == (3, True, A1, "EM01 NL") and B.devices()[0][2])
check("coming back changes nothing in the store: no write", not B._st["dirty"])
ev(28, 65, True, False, True, 16)
check("encrypted again on a link already set up: nothing", ble.take() == [])

# --- the stored handles are refused: discovered again ---
ev(8, 65, 1, A1)
adv(A1, HID)
connected(66, A1)
ev(28, 66, True, False, True, 16)
ble.take()
ev(17, 66, 16, 3)
check("stored handles refused: the map forgotten, disconnected", ble.take() == [("disconnect", 66)] and
      "map" not in B._store["devices"][0] and B._st["dirty"], str(ble.calls))
n = len(devs)
ev(8, 66, 1, A1)
check("not ready: no on_device down", len(devs) == n)
adv(A1, HID)
check("a device that could not be set up is left alone for 2 s", "connect" not in names(ble.take()))
clock[0] += 2100
adv(A1, HID)
connected(67, A1)
ev(28, 67, True, False, True, 16)
check("then discovered again", ble.calls[-1] == ("services", 67), str(ble.calls))
discover(67)
check("and ready, the map stored again", B.devices()[0][2] and "map" in B._store["devices"][0])
B._tick()

# --- heard but not reached: later and later ---
ev(8, 67, 1, A1)
waits = []
adv(A1, HID)
for i in range(7):
    nobody()  # the attempt reached nobody: when is the next one?
    t = clock[0]
    ble.take()
    while not ble.calls:
        clock[0] += 500
        adv(A1, HID)
    waits.append((clock[0] - t) // 1000)
check("the wait doubles from 2 s to 60 s", waits == [2, 4, 8, 16, 32, 60, 60], str(waits))
nobody()
B.start()
check("start() again forgets the waits and makes a direct attempt at once",
      B._hold == {} and ble.calls[-1] == ("connect", 1, A1, 5000), str(ble.calls[-1]))
nobody()

# --- the direct attempt every SWEEP_MS ---
ble.take()
clock[0] += 61000
B._tick()
check("a direct attempt every 60 s", ble.take()[-1] == ("connect", 1, A1, 5000), str(ble.calls))
nobody()
check("nobody there is not a failure: no wait, the scan again", B._hold == {} and ble.scanning)
B._tick()
check("the next tick makes no attempt", "connect" not in names(ble.take()))

# --- the encryption fails (the device lost the bond) ---
adv(A1, HID)
connected(68, A1)
ble.take()
ev(28, 68, False, False, False, 0)
check("not encrypted: disconnected", ble.take() == [("disconnect", 68)])
ev(8, 68, 1, A1)
check("and left alone for a while", B._hold[B._store["devices"][0]["addr"]][0] == 1)
clock[0] += 2100
B._tick()
check("the looks go on meanwhile", ble.scanning)

# --- connected, then nothing: the tick ends it ---
adv(A1, HID)
connected(69, A1)
ble.take()
clock[0] += 19000
B._tick()
check("19 s without being ready: still waiting", "disconnect" not in names(ble.take()))
clock[0] += 2000
B._tick()
check("more than 20 s: disconnected", ("disconnect", 69) in ble.take())
ev(8, 69, 1, A1)
B._hold.clear()

# --- an attempt whose end never comes ---
adv(A1, HID)
ble.take()
clock[0] += 11000
B._tick()
check("an attempt with no end after 10 s is given up, the looks go on",
      ble.calls[0] == ("connect_cancel",) and B._st["connecting"] is None and ble.scanning, str(ble.calls))
nobody()
check("its late end is nobody's failure", B._hold == {})

# --- pair() while an attempt is in progress, and a scan that will not start ---
adv(A1, HID)
ble.take()
n = len(pairing)
B.pair(30)
check("pair: the attempt in progress is cancelled, then the pairing scan",
      ble.calls == [("connect_cancel",), ("scan", 30000, 30000, 30000, True)], str(ble.calls))
ble.take()
adv(A2, HID + NAME)
check("pair: nothing is connected before the cancelled attempt has ended", "connect" not in names(ble.take()))
nobody()
check("pair: the end of the cancelled attempt is not a failed pairing",
      pairing[n:] == [(1, None)] and B._hold == {}, str(pairing[n:]))
clock[0] += 5000
B.stop_pairing()
check("stop_pairing: on_pairing 0, the looks for the bonded device again", pairing[-1] == (0, None) and
      ble.calls[-1] == LOOK, str(ble.calls))
ble.fail.add("gap_scan")
try:
    B.pair(30)
    raised = False
except OSError:
    raised = True
check("pair: a scan that will not start raises and leaves no pairing in progress",
      raised and B._st["pairing"] == 0)
ble.take()
clock[0] += 2000
B._tick()
check("a look that will not start", ble.take() == [("scan_stop",)] and not ble.scanning, str(ble.calls))
ble.fail = set()
B._tick()
check("is tried again by the next tick", ble.take() == [("scan_stop",), LOOK] and ble.scanning, str(ble.calls))

# --- pairing time is up ---
B.pair(30)
clock[0] += 30000
scan_over()
check("pairing time is up: on_pairing 0, the looks for the bonded device again", pairing[-1] == (0, None) and
      B._st["pairing"] == 0 and ble.calls[-1] == LOOK and ble.scanning, str(ble.calls[-2:]))

# --- the same mouse paired again under a new address replaces its old entry ---
n = len(B._store["keys"])
pair_mouse(70, A2)
check("paired again under a new address: one entry, the new one", B.devices() == [(3, A2, True, "EM01 NL")],
      str(B.devices()))
check("the old address's keys are gone", n == 2 and len(B._store["keys"]) == 2 and
      all(k[1] == "".join("%02x" % b for b in key(A2)) for k in B._store["keys"]), str(B._store["keys"]))
check("nothing left to reach for: no scan", not ble.scanning)
ble.take()
clock[0] += 5000
B._tick()
check("and none at the ticks", ble.take() == [])
B._tick()
check("the file says the same", [e["addr"] for e in stored()["devices"]] == ["c200000000ed"])

# --- a second device of the same model, paired while the first is connected ---
pair_mouse(71, A1)
check("the same model while the first is connected: both stay", len(B.devices()) == 2, str(B.devices()))

# --- a pairing where every notification is refused ---
ev(8, 71, 1, A1)
B.forget(A1)
B.pair(60)
adv(A3, HID + NAME)
connected(72, A3)
ev(28, 72, True, False, True, 16)
ble.take()
discover(72, cccd_status=3)
check("notifications refused at the first set-up: not ready, disconnected",
      ble.calls[-1] == ("disconnect", 72) and len(B.devices()) == 1, str(ble.calls[-2:]))
ev(8, 72, 1, A3)
check("and the pairing failed", pairing[-1] == (0, None) and (4, A3) in pairing[-2:], str(pairing[-2:]))

# --- forget ---
pair_mouse(73, A1)
ble.take()
B.forget("c2:00:00:00:00:ec")
check("forget(addr): disconnected, its entry and its keys gone, the file written",
      ("disconnect", 73) in ble.take() and B.devices() == [(3, A2, True, "EM01 NL")] and
      len(B._store["keys"]) == 2 and len(stored()["devices"]) == 1, str(B._store["keys"]))
ev(8, 73, 1, A1)
check("a forgotten device is not reached for", not ble.scanning and B._watch == [])
B.forget()
check("forget(): nothing left", B.devices() == [] and stored() == {"keys": [], "devices": []})
ev(8, 70, 1, A2)

# --- more devices than MAX_DEVICES: the oldest that is away goes, with its keys ---
fresh()
B.start()
for i in range(5):
    a = bytes([0xC0, 0, 0, 0, 0, i])
    if i == 4:  # the first is connected, the second is away
        ev(8, 81, 0, bytes([0xC0, 0, 0, 0, 0, 1]))
    B.pair(60)
    adv(a, HID + bytes([5, 9]) + b"pad%d" % i, addr_type=0)
    connected(80 + i, a, 0)
    secrets(a)
    ev(28, 80 + i, True, False, True, 16)
    discover(80 + i)
check("five paired: four kept, the oldest that is away gone with its keys",
      [d[3] for d in B.devices()] == ["pad0", "pad2", "pad3", "pad4"] and len(B._store["keys"]) == 8 and
      all(d[2] for d in B.devices()), "%s %d" % ([d[3] for d in B.devices()], len(B._store["keys"])))

# --- BLE off ---
n = len(devs)
B.stop()
check("stop: on_device down for each device, the tick off, the file written",
      sorted((d[1], d[3]) for d in devs[n:]) == [(False, "pad0"), (False, "pad2"), (False, "pad3"), (False, "pad4")]
      and not _Timer.on and len(stored()["devices"]) == 4, str(devs[n:]))
check("stop: nothing connected", all(d[2] is False for d in B.devices()))

# --- start with bonded devices: one direct attempt at once, then the looks ---
B._st["loaded"] = False
ble.take()
B.start()
check("start: a direct attempt to a bonded device at once, before any scan",
      names() == ["active", "connect"] and ble.calls[1][2][:5] == bytes([0xC0, 0, 0, 0, 0]), str(ble.calls))
nobody()
check("nobody: a look at once", ble.calls[-1] == LOOK and ble.scanning, str(ble.calls[-2:]))
B.SCAN_MS = 0
scan_over()
clock[0] += 5000
ble.take()
B._tick()
check("SCAN_MS 0: no looks, the direct attempts only", ble.take() == [], str(ble.calls))
clock[0] += 60000
B._tick()
check("the direct attempt of SWEEP_MS", names(ble.take()) == ["connect"], str(ble.calls))
nobody()
B.SCAN_MS = 300

# --- a bond file that is not whole ---
for name, text in (("cut short", '{"keys": [[1, "01ec07f03651f7", "6f"]], "devi'), ("not a store", "[1, 2]"),
                   ("devices that are not devices", '{"keys": [], "devices": [5]}'), ("empty", "")):
    fresh(text)
    try:
        ok = B.devices() == []
        B.start()
    except Exception as e:
        ok = False
        print(repr(e))
    check("a bond file %s: no device, no exception" % name, ok)
fresh('{"keys": [], "devices": [{"addr_type": 1, "addr": "c200000000ec", "name": "x", "kind": 3, "map": "zz"}]}')
B.start()
adv(A1, HID)
connected(90, A1)
ev(28, 90, True, False, True, 16)
check("a stored entry that is not whole is discovered again", ble.calls[-1] == ("services", 90), str(ble.calls[-1]))

fresh()
print("test_blehid_core:", "FAIL %s" % fails if fails else "PASS")
sys.exit(1 if fails else 0)
