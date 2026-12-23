# SPDX-License-Identifier: MIT
# Plan B, phase B0: a BLE HID device straight on an ESP32-S3 host (no companion). Scans for HID
# devices (service 0x1812 or a HID appearance), connects to the first, pairs ("Just Works",
# bonding), reads the HID service (report map, reports) and prints the input reports while the
# owner uses the device. Bonds only in RAM: nothing is written to the board's filesystems.
#   mcu-boards: scripts/uart_run.py tests/ble_probe_esp32.py --port /dev/ttyUSB1 --dtr 0 \
#       --boot-wait 5 --timeout 300
import struct
import time

import bluetooth

DURATION = 60  # seconds of reports after the setup
BOOT_AT = 25  # seconds into them, switch the device to the boot protocol
SCAN_S = 180
KNOWN = (bytes.fromhex("c36072ac1e2a"),)  # the bench mouse (EM01 NL), static random address
UUID_HID = bluetooth.UUID(0x1812)
UUID = {0x2A4B: "report map", 0x2A4D: "report", 0x2A4E: "protocol mode", 0x2A4A: "hid info",
        0x2A22: "boot kbd in", 0x2A32: "boot kbd out", 0x2A33: "boot mouse in", 0x2A4C: "control point"}

ev = []  # (irq, data) copied out of the IRQ
trace = []  # IRQ numbers, printed by step()
TRACE = True
PAIR_FIRST = False  # pair before the GATT discovery (the 12-04 crash came after it)
secrets = {}


def _copy(x):
    # The handler's arguments point into buffers NimBLE reuses: a memoryview or a UUID kept
    # after the handler returns reads freed memory (12-04: a kept UUID crashed the board,
    # InstrFetchProhibited at 0xa5a5a5a5). Copy them.
    if isinstance(x, memoryview):
        return bytes(x)
    if isinstance(x, bluetooth.UUID):
        return bluetooth.UUID(bytes(x))
    return x


def irq(e, d):
    if e == 29:  # _IRQ_GET_SECRET: (type, index, key) -> value or None
        t, i, k = d
        if k is None:
            n = 0
            for (tt, kk), v in secrets.items():
                if tt == t:
                    if n == i:
                        return v
                    n += 1
            return None
        return secrets.get((t, bytes(k)))
    if e == 30:  # _IRQ_SET_SECRET
        t, k, v = d
        if v is None:
            secrets.pop((t, bytes(k)), None)
        else:
            secrets[(t, bytes(k))] = bytes(v)
        return True
    if e == 5:  # scan result: keep only HID devices
        at, a, adv_type, rssi, adv = d
        ev.append((e, (at, bytes(a), adv_type, rssi, bytes(adv))))
        return
    if TRACE:
        trace.append(e)
    ev.append((e, tuple(_copy(x) for x in d) if d else d))


def fields(adv):
    i, out = 0, {}
    while i + 1 < len(adv):
        n = adv[i]
        if n == 0:
            break
        out.setdefault(adv[i + 1], []).append(adv[i + 2:i + 1 + n])
        i += 1 + n
    return out


def is_hid(adv):
    f = fields(adv)
    for t in (2, 3):
        for v in f.get(t, []):
            for j in range(0, len(v) - 1, 2):
                if v[j] | v[j + 1] << 8 == 0x1812:
                    return True
    for v in f.get(0x19, []):  # appearance: 0x03C0..0x03CF HID
        if len(v) >= 2 and (v[0] | v[1] << 8) >> 6 == 0x0F:
            return True
    return False


def name_of(adv):
    f = fields(adv)
    for t in (9, 8):
        if t in f:
            return bytes(f[t][0]).decode("utf-8", "replace")
    return "?"


def step(what):
    if trace:
        print("  irqs:", trace[:])
        trace[:] = []
    print("STEP", what)
    time.sleep_ms(50)  # let the UART drain before the next call, in case it crashes


def wait(e_want, ms=10000, match=None):
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < ms:
        for i, (e, d) in enumerate(ev):
            if e == e_want and (match is None or match(d)):
                ev.pop(i)
                return d
        time.sleep_ms(10)
    raise OSError(110)


def take(e_want):
    out = [d for (e, d) in ev if e == e_want]
    ev[:] = [(e, d) for (e, d) in ev if e != e_want]
    return out


ble = bluetooth.BLE()
ble.active(True)
ble.irq(irq)
ble.config(bond=True, le_secure=True, mitm=False, io=3, mtu=247)  # io 3: no input, no output
print("BLE on, own address", ble.config("mac"))
print("SCAN %d s: put the mouse in pairing mode now" % SCAN_S)
ble.gap_scan(SCAN_S * 1000, 30000, 30000, True)
t0 = time.ticks_ms()
seen = {}
everyone = {}  # every advertiser: (addr_type, addr) -> name
target = None
while time.ticks_diff(time.ticks_ms(), t0) < SCAN_S * 1000 and target is None:
    for at, a, adv_type, rssi, adv in take(5):
        key = (at, a)
        nm = name_of(adv)
        if key not in everyone or (everyone[key] == "?" and nm != "?"):
            everyone[key] = nm
        if is_hid(adv) or key in seen or a in KNOWN:
            nm = name_of(adv)
            if nm != "?" or key not in seen:
                seen[key] = nm
            print("HID adv: addr_type %d %s rssi %d type %d name %r" % (
                at, ":".join("%02x" % b for b in a), rssi, adv_type, seen[key]))
            if adv_type in (0, 1):  # connectable
                target = key
                break
    time.sleep_ms(20)
ble.gap_scan(None)
print("advertisers seen: %d (named: %s)" % (len(everyone), sorted(set(v for v in everyone.values() if v != "?"))))
if target is None:
    print("RESULT: FAILED no connectable HID device seen")
    raise SystemExit
at, a = target
print("CONNECT to %s (addr_type %d)" % (":".join("%02x" % b for b in a), at))
t_c = time.ticks_ms()
ble.gap_connect(at, a)
conn = wait(7, 10000)[0]
print("connected, handle %d, %d ms" % (conn, time.ticks_diff(time.ticks_ms(), t_c)))
ble.gattc_exchange_mtu(conn)
try:
    print("MTU", wait(21, 3000)[1])
except OSError:
    print("MTU exchange: no answer")


def pair():
    step("pair")
    try:
        ble.gap_pair(conn)
    except OSError as e:  # the mouse may have started it already
        print("gap_pair:", e)
    d = wait(28, 30000)
    print("encryption: encrypted %s authenticated %s bonded %s key size %d" % d[1:])
    print("secrets stored:", len(secrets))


if PAIR_FIRST:
    pair()
step("discover services")
ble.gattc_discover_services(conn)
wait(10, 10000)
svcs = take(9)
hid = [s for s in svcs if s[3] == UUID_HID]
print("services:", ["%s %d-%d" % (s[3], s[1], s[2]) for s in svcs])
if not hid:
    raise SystemExit("no HID service")
_, start, end, _ = hid[0]
step("discover characteristics")
ble.gattc_discover_characteristics(conn, start, end)
wait(12, 10000)
chars = take(11)  # (conn, def_handle, value_handle, properties, uuid)
step("discover descriptors")
ble.gattc_discover_descriptors(conn, start, end)
wait(14, 10000)
dscs = take(13)  # (conn, handle, uuid)
vh = sorted(c[2] for c in chars)


def owner(h):
    o = None
    for v in vh:
        if v < h:
            o = v
    return o


def read(h):
    # a long value comes in pieces (patch 0004 of mcu-boards: gattc_read reads long values)
    ble.gattc_read(conn, h)
    done = wait(16, 10000, lambda d: d[1] == h)
    parts = [d[2] for d in take(15) if d[1] == h]
    if done[2]:
        raise OSError("read %d: status %d" % (h, done[2]))
    return b"".join(parts)


print("characteristics %d, descriptors %d" % (len(chars), len(dscs)))
if not PAIR_FIRST:
    pair()
step("read")
reports = {}
for c in chars:
    u = c[4]
    try:
        uv = struct.unpack("<H", bytes(u))[0] if len(bytes(u)) == 2 else None
    except Exception:
        uv = None
    print("char %s %s value %d props %02x" % (u, UUID.get(uv, ""), c[2], c[3]))
    if uv == 0x2A4B:
        m = read(c[2])
        print("  report map %d B: %s" % (len(m), m.hex()))
for h, u in [(x[1], x[2]) for x in dscs]:
    if u == bluetooth.UUID(0x2908):
        r = read(h)
        reports[owner(h)] = (r[0], r[1])
        print("  report reference at %d for value %d: id %d type %d" % (h, owner(h), r[0], r[1]))
for h, u in [(x[1], x[2]) for x in dscs]:
    if u == bluetooth.UUID(0x2902):
        ble.gattc_write(conn, h, b"\x01\x00", 1)
        try:
            w = wait(17, 5000, lambda d: d[1] == h)
            print("  notify on for value %d (status %d)" % (owner(h), w[2]))
        except OSError:
            print("  notify on for value %d: no answer" % owner(h))

pm = [c[2] for c in chars if bytes(c[4]) == b"\x4e\x2a"]  # protocol mode value handle
step("running")
print("RUNNING %d s: move the mouse, click, turn the wheel; report mode, then boot mode at %d s" % (
    DURATION, BOOT_AT))
t0 = time.ticks_ms()
n = 0
last = 0
boot = False
per = {}  # reports per value handle
while time.ticks_diff(time.ticks_ms(), t0) < DURATION * 1000:
    if not boot and pm and time.ticks_diff(time.ticks_ms(), t0) > BOOT_AT * 1000:
        boot = True
        ble.gattc_write(conn, pm[0], b"\x00", 0)  # 0 = boot protocol, write without response
        print("BOOT PROTOCOL from now; reports so far: %d" % n)
        time.sleep_ms(200)
        print("protocol mode now", read(pm[0]))
    for c, h, data in take(18):
        n += 1
        now = time.ticks_ms()
        per[h] = per.get(h, 0) + 1
        if per[h] <= 25 or time.ticks_diff(now, last) > 500:
            print("NOTIFY value %d %s %s" % (h, reports.get(h, ""), data.hex()))
            last = now
    for dd in take(8):
        print("DISCONNECTED", dd)
        raise SystemExit
    time.sleep_ms(5)
print("reports received: %d in %d s, per value handle %s" % (n, DURATION, per))
ble.gap_disconnect(conn)
ble.active(False)
