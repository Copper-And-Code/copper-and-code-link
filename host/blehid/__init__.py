# SPDX-License-Identifier: MIT
# BLE mice, keyboards and gamepads straight on an ESP32 host (path B: no companion). The board
# is the BLE central: it pairs a device once, keeps the bond in a file and connects again by
# itself whenever the device is on. Reports come decoded (blehid.hidmap) to on_event.
#
#   import blehid
#   blehid.on_event = lambda dev, ev: print(dev.name, ev)   # ("mouse", buttons, dx, dy, wheel, pan) ...
#   blehid.start()            # connects to the bonded devices, now and whenever they come back
#   blehid.pair(60)           # accept a new device in pairing mode for 60 s
#   blehid.devices()          # [(kind, addr, connected, name)]: kind 1 keyboard, 2 gamepad, 3 mouse
#   blehid.forget()           # forget every device (or forget(addr), 6 bytes or "aa:bb:..")
# The same shapes as cclink.input (the companion's): blehid.input is its API on top of this.
#
# Nothing blocks: everything runs from the BLE events and a 1 s tick, the program goes on.
#
# Where the code runs. On the ESP32 MicroPython calls the BLE handler from the NimBLE task, not
# from the program's thread: it holds the GIL, has about 5 KB of stack and is not the thread
# LVGL runs in. on_event, on_device, on_pairing and log are called from there: keep them short,
# no LVGL, no files. blehid.input hands its own callbacks over to the program's thread. The tick
# (a machine.Timer) and the API calls run in the program's thread; the bond file is written
# there only.
#
# Coming back. While a bonded device is away the radio looks for it for SCAN_MS every
# SCAN_EVERY_MS (a passive scan) and connects the moment the device is heard; every SWEEP_MS one
# direct attempt is made as well, and one at start(). A device that is heard but cannot be set
# up (it lost the bond, it refuses the encryption) is left alone for a while, 2 s doubling to
# 60 s: forget() it and pair() it again.
# Short looks, because of WiFi: the ESP32 has one radio, and for as long as a BLE scan is on a
# WiFi download runs at little more than half its speed, whatever the scan's window (measured
# 2026-12-04, docs/log/2026-12-04-review.md: 43 to 47 % slower, with 11 ms in every 1280 as with
# 30 in every 30). What counts is for how long a scan is on.
#
# stop() turns BLE off. ESP-IDF 5.5.2 has a race there (a NimBLE timer that fires while it is
# taken down) which restarted the board once on 2026-12-04, in some 200 times; the firmwares of
# mcu-boards patch it (patches/esp-nimble). Where no input is wanted for a while, BLE can stay on.
#
# Needs MicroPython with mcu-boards patch 0004 (gattc_read reads long values): without it a
# report map longer than 22 bytes comes cut.
import json
import os
from time import ticks_add, ticks_diff, ticks_ms

import bluetooth
from micropython import const

from . import hidmap

BONDS = "/blehid_bonds.json"  # bond keys and the devices
TIMER_ID = 1  # display_driver uses 0
TICK_MS = 1000
CONNECT_SCAN_MS = 5000  # one attempt to reach a device
SCAN_MS = 300  # while a bonded device is away: a passive scan this long (0: none, the direct
SCAN_EVERY_MS = 2000  # attempts only) every SCAN_EVERY_MS, to the tick
SWEEP_MS = 60000  # and one direct attempt this often (0: never; the first is at start())
SETUP_MS = 20000  # connected but not ready after this: disconnected
HOLD_FIRST_MS = 2000  # a device that was there but could not be set up: not again before
HOLD_MAX_MS = 60000  # this, doubling up to HOLD_MAX_MS
PAIR_MIN_RSSI = -75  # pairing takes a device at least this strong, dBm (None: any)
MAX_DEVICES = 4

_IRQ_SCAN_RESULT = const(5)
_IRQ_SCAN_DONE = const(6)
_IRQ_PERIPHERAL_CONNECT = const(7)
_IRQ_PERIPHERAL_DISCONNECT = const(8)
_IRQ_SERVICE_RESULT = const(9)
_IRQ_SERVICE_DONE = const(10)
_IRQ_CHARACTERISTIC_RESULT = const(11)
_IRQ_CHARACTERISTIC_DONE = const(12)
_IRQ_DESCRIPTOR_RESULT = const(13)
_IRQ_DESCRIPTOR_DONE = const(14)
_IRQ_READ_RESULT = const(15)
_IRQ_READ_DONE = const(16)
_IRQ_WRITE_DONE = const(17)
_IRQ_NOTIFY = const(18)
_IRQ_ENCRYPTION_UPDATE = const(28)
_IRQ_GET_SECRET = const(29)
_IRQ_SET_SECRET = const(30)

_UUID_HID = bluetooth.UUID(0x1812)
_UUID_REPORT_MAP = bluetooth.UUID(0x2A4B)
_UUID_REPORT = bluetooth.UUID(0x2A4D)
_UUID_REPORT_REF = bluetooth.UUID(0x2908)
_UUID_CCCD = bluetooth.UUID(0x2902)
_NOTIFY = const(0x10)
_CANDIDATES = const(12)  # devices remembered while pairing looks for one

on_event = None  # f(dev, event): every input report, decoded (hidmap.decode)
on_device = None  # f(kind, connected, addr, name): addr 6 bytes
on_pairing = None  # f(state, addr or None): 0 stopped, 1 accepting, 3 paired, 4 failed; addr 6 bytes
log = None  # f(text): what happens, for the bench (print)

_ble = None
_store = {"keys": [], "devices": []}  # keys: [type, key hex, value hex]; devices: dicts
_conns = {}  # conn handle -> Device
_watch = []  # (addr, entry) of the bonded devices that are away
_hold = {}  # addr hex -> [failed attempts, not again before (ticks)]
# pairing: 0 no, 1 looking for a device, 2 one found; scan: 0 none, 1 a look for the devices
# that are away, 2 the pairing scan; connecting: the Device of the attempt in progress
_st = {"loaded": False, "dirty": False, "pairing": 0, "scan": 0, "connecting": None, "rr": 0,
       "sweep_at": 0, "scan_at": 0, "timer": None, "cand": {}}

_now = ticks_ms  # (the PC tests put their own clock here)


def _log(*a):
    if log:
        log(" ".join(str(x) for x in a))


def _hex(b):
    return "".join("%02x" % x for x in b)


class Device:
    def __init__(self, addr_type, addr, entry=None):
        self.addr_type = addr_type
        self.addr = addr  # bytes(6)
        self.entry = entry  # the stored dict once bonded
        self.name = entry["name"] if entry else ""
        self.kind = entry["kind"] if entry else 0
        self.conn = None
        self.ready = False
        self.sweep = False  # a direct attempt: nobody there is not a failure
        self.cancelled = False  # an attempt given up for pair(): its end is not a failure
        self.t0 = _now()  # the attempt, then the connection
        self.reports = {}  # value handle -> hidmap.Report
        self._step = ""
        self._hid = None
        self._chars = []  # (value handle, properties, uuid)
        self._dscs = []  # (handle, uuid)
        self._todo = []  # GATT operations left: ("read", handle, what) / ("cccd", handle)
        self._buf = []
        self._map = None
        self._refs = {}  # value handle -> report id
        self._cccd = []  # descriptors that turn on the input reports
        self._refused = 0  # of them, how many the device refused

    def addr_str(self):
        return ":".join("%02x" % b for b in self.addr)


def _find_entry(addr):
    for e in _store["devices"]:
        if e["addr"] == _hex(addr):
            return e
    return None


# --- the bond file ---

def _flush():
    """The store to the file if it changed: written beside it and renamed, so a power cut leaves
    the old file or the new one, never half of one. In the program's thread only."""
    if not _st["dirty"]:
        return
    _st["dirty"] = False
    tmp = BONDS + ".new"
    try:
        with open(tmp, "w") as f:
            json.dump(_store, f)
        try:
            os.rename(tmp, BONDS)
        except OSError:  # a file system that does not rename over a file
            os.remove(BONDS)
            os.rename(tmp, BONDS)
    except OSError as e:
        _st["dirty"] = True  # the tick tries again
        _log("blehid: bonds not saved:", e)


def _load():
    if _st["loaded"]:
        return
    _st["loaded"] = True
    try:
        with open(BONDS) as f:
            d = json.load(f)
    except OSError:
        return  # no file: nothing bonded
    except ValueError:
        d = None
    try:
        keys = [k for k in d["keys"] if len(k) == 3]
        devs = [e for e in d["devices"] if e["addr"] and e["addr_type"] is not None]
    except (TypeError, KeyError, AttributeError):
        _log("blehid: the bond file is not readable: no device bonded")
        return
    _store["keys"] = keys
    _store["devices"] = devs


def _key_addr(addr_hex):
    # a bond key starts with the peer's ble_addr_t: its type, then the address, last byte first
    return "".join(addr_hex[i:i + 2] for i in range(10, -2, -2))


def _drop(e):
    """A stored device and its bond keys out of the store."""
    if e in _store["devices"]:
        _store["devices"].remove(e)
    a = _key_addr(e["addr"])
    _store["keys"] = [k for k in _store["keys"] if k[1][2:14] != a]
    _hold.pop(e["addr"], None)
    _st["dirty"] = True


# --- secrets (NimBLE asks for and gives the bond keys through these) ---

def _get_secret(t, index, key):
    if key is None:
        n = 0
        for kt, _, v in _store["keys"]:
            if kt == t:
                if n == index:
                    return bytes.fromhex(v)
                n += 1
        return None
    k = _hex(key)
    for kt, kk, v in _store["keys"]:
        if kt == t and kk == k:
            return bytes.fromhex(v)
    return None


def _set_secret(t, key, value):
    k = _hex(key)
    v = None if value is None else _hex(value)
    keys = _store["keys"]
    for i in range(len(keys)):
        x = keys[i]
        if x[0] == t and x[1] == k:
            if v is None:
                del keys[i]
            elif x[2] == v:
                return True  # the same key again: nothing to write
            else:
                x[2] = v
            break
    else:
        if v is None:
            return True
        keys.append([t, k, v])
    _st["dirty"] = True  # written by the tick, in the program's thread
    return True


# --- the connection steps ---

def _fail(dev, why):
    _log("blehid:", dev.addr_str(), why)
    try:
        if dev.conn is not None:
            _ble.gap_disconnect(dev.conn)
    except OSError:
        pass


def _next_op(dev):
    while dev._todo:
        op = dev._todo[0]
        try:
            if op[0] == "read":
                dev._buf = []
                _ble.gattc_read(dev.conn, op[1])
            else:  # cccd: notifications on
                _ble.gattc_write(dev.conn, op[1], b"\x01\x00", 1)
            return
        except OSError as e:
            _fail(dev, "GATT %s %d: %s" % (op[0], op[1], e))
            return
    _ready(dev)


def _plan_reads(dev):
    # report map, then each report reference, then notifications on for each input report
    hs = sorted(c[0] for c in dev._chars)

    def owner(h):
        o = None
        for v in hs:
            if v < h:
                o = v
        return o

    todo = []
    for vh, props, uuid in dev._chars:
        if uuid == _UUID_REPORT_MAP:
            todo.append(("read", vh, "map"))
    notify = [vh for vh, props, uuid in dev._chars if uuid == _UUID_REPORT and props & _NOTIFY]
    for h, uuid in dev._dscs:
        if uuid == _UUID_REPORT_REF and owner(h) in notify:
            todo.append(("read", h, "ref", owner(h)))
    dev._cccd = [h for h, uuid in dev._dscs if uuid == _UUID_CCCD and owner(h) in notify]
    todo += [("cccd", h) for h in dev._cccd]
    dev._todo = todo
    if not any(t[0] == "read" and t[2] == "map" for t in todo):
        _fail(dev, "no report map")
        return
    _next_op(dev)


def _cached(dev):
    # a bonded device seen before: no discovery, the stored map and handles
    e = dev.entry
    if not e or "map" not in e:
        return False
    try:
        dev._map = bytes.fromhex(e["map"])
        dev._refs = {int(k): v for k, v in e["refs"].items()}
        dev._cccd = list(e["cccd"])
    except (KeyError, ValueError, TypeError, AttributeError):
        return False  # a stored entry that is not whole: discover
    dev._todo = [("cccd", h) for h in dev._cccd]
    _next_op(dev)
    return True


def _is_up(e):
    for d in _conns.values():
        if d.entry is e:
            return True
    return False


def _ready(dev):
    try:
        parsed = hidmap.parse(dev._map)
    except Exception as e:
        _fail(dev, "report map: %r" % e)
        return
    if dev._cccd and dev._refused >= len(dev._cccd):
        _fail(dev, "notifications refused")
        return
    dev.reports = {}
    for vh, rid in dev._refs.items():
        r = parsed.get(rid) or parsed.get(0)
        if r is not None:
            dev.reports[vh] = r
    dev.kind = hidmap.kind(parsed)
    m = _hex(dev._map)
    new = dev.entry is None
    if new:
        # the same device paired again under a new address (a mouse that takes a new random
        # address at every pairing): the old entry goes, it would be reached for for ever
        for e in list(_store["devices"]):
            if (e.get("map") == m and e.get("name", "") == dev.name and e["addr_type"] and
                    dev.addr_type and not _is_up(e)):
                _log("blehid: replaces the stored", e["addr"])
                _drop(e)
        while len(_store["devices"]) >= MAX_DEVICES:  # the oldest that is away makes room
            old = None
            for e in _store["devices"]:
                if not _is_up(e):
                    old = e
                    break
            if old is None:
                old = _store["devices"][0]
                for conn, d in list(_conns.items()):
                    if d.entry is old:
                        _fail(d, "forgotten: more than %d devices" % MAX_DEVICES)
            _drop(old)
        dev.entry = {"addr_type": dev.addr_type, "addr": _hex(dev.addr), "name": dev.name}
        _store["devices"].append(dev.entry)
        _st["dirty"] = True
    e = dev.entry
    for k, v in (("kind", dev.kind), ("map", m), ("refs", {str(k): v for k, v in dev._refs.items()}),
                 ("cccd", list(dev._cccd))):
        if e.get(k) != v:  # a reconnection changes nothing: no write
            e[k] = v
            _st["dirty"] = True
    _hold.pop(e["addr"], None)
    dev.ready = True
    _log("blehid:", dev.addr_str(), "ready, kind", dev.kind, "reports", sorted(dev._refs.values()))
    if new and _st["pairing"]:
        _pairing_state(3, dev.addr)
        _stop_pairing(False)
    if on_device:
        on_device(dev.kind, True, dev.addr, dev.name)
    _update()


def _secure(dev):
    try:
        _ble.gap_pair(dev.conn)
    except OSError as e:  # the device may have started it already
        _log("blehid: gap_pair", e)


# --- reaching for the devices ---

def _held(e, now):
    h = _hold.get(e["addr"])
    return h is not None and ticks_diff(h[1], now) > 0


def _failed(e):
    """A device that was there and could not be connected or set up: later, and later still."""
    h = _hold.get(e["addr"])
    if h is None:
        h = _hold[e["addr"]] = [0, 0]
    wait = min(HOLD_FIRST_MS << min(h[0], 8), HOLD_MAX_MS)
    h[0] += 1
    h[1] = ticks_add(_now(), wait)
    _log("blehid:", e["addr"], "failed %d time(s): not before %d s" % (h[0], wait // 1000))


def _scan_stop():
    if _st["scan"]:
        _st["scan"] = 0  # first: the scan's end comes inside gap_scan(None)
        try:
            _ble.gap_scan(None)
        except OSError:
            pass


def _connect(addr_type, addr, entry, sweep=False, dev=None):
    if dev is None:
        dev = Device(addr_type, addr, entry)
    dev.sweep = sweep
    dev.t0 = _now()
    _st["connecting"] = dev  # before the call: gap_connect stops the scan, and its end comes at once
    _st["scan"] = 0
    try:
        _ble.gap_connect(addr_type, addr, CONNECT_SCAN_MS)
        return True
    except OSError as e:
        _st["connecting"] = None
        _log("blehid: connect", dev.addr_str(), e)
        return False


def _rewatch():
    global _watch
    up = [d.entry for d in _conns.values()]
    _watch = [(bytes.fromhex(e["addr"]), e) for e in _store["devices"] if e not in up]


def _update():
    """The list of the bonded devices that are away and, while there is one, a look for them
    when the next is due (nothing to do while pairing or while an attempt is in progress)."""
    if _ble is None:
        return
    _rewatch()
    if _st["pairing"] or _st["connecting"] is not None:
        return
    now = _now()
    if _watch and SCAN_MS:
        if not _st["scan"] and ticks_diff(now, _st["scan_at"]) >= 0:
            try:
                _ble.gap_scan(None)  # (one may be left by an attempt that failed at once)
                _ble.gap_scan(SCAN_MS, 30000, 30000, False)  # listening all the time it lasts
                _st["scan"] = 1
                # (half a tick less: the tick that is due may come a moment early)
                _st["scan_at"] = ticks_add(now, SCAN_EVERY_MS - TICK_MS // 2)
            except OSError as e:
                _log("blehid: scan", e)  # the tick tries again
    else:
        _st["scan_at"] = now  # a device that goes away is looked for at once
        if _st["scan"] == 1:
            _scan_stop()


def _tick(_=None):
    """Every TICK_MS, in the program's thread: what no BLE event would end, the direct attempts,
    the bond file."""
    if _ble is None:
        return
    now = _now()
    for dev in list(_conns.values()):
        if not dev.ready and ticks_diff(now, dev.t0) > SETUP_MS:
            dev.t0 = now
            _fail(dev, "not ready after %d s" % (SETUP_MS // 1000))
    c = _st["connecting"]
    if c is not None and ticks_diff(now, c.t0) > CONNECT_SCAN_MS + 5000:
        # the end of the attempt never came
        c.cancelled = True
        _st["connecting"] = None
        try:
            _ble.gap_connect(None)
        except OSError:
            pass
        if c.entry is None and _st["pairing"]:
            _pairing_state(4, c.addr)
            _stop_pairing()
    if (SWEEP_MS and not _st["pairing"] and _st["connecting"] is None and
            ticks_diff(now, _st["sweep_at"]) >= 0):
        _st["sweep_at"] = ticks_add(now, SWEEP_MS)
        _rewatch()
        away = [e for a, e in _watch if not _held(e, now)]
        if away:
            e = away[_st["rr"] % len(away)]
            _st["rr"] += 1
            _connect(e["addr_type"], bytes.fromhex(e["addr"]), e, sweep=True)
    _flush()
    _update()


def _timer_on():
    from machine import Timer

    if _st["timer"] is None:
        _st["timer"] = Timer(TIMER_ID)
    _st["timer"].init(period=TICK_MS, mode=Timer.PERIODIC, callback=_tick)


# --- pairing ---

def _pairing_state(s, addr=None):
    if on_pairing:
        on_pairing(s, bytes(addr) if addr else None)


def _stop_pairing(report=True):
    if _st["pairing"]:
        _st["pairing"] = 0
        _st["cand"] = {}
        _scan_stop()
        if report:
            _pairing_state(0)


def _is_hid(adv):
    i = 0
    name = ""
    hid = False
    while i + 1 < len(adv):
        n = adv[i]
        if n == 0:
            break
        t = adv[i + 1]
        v = adv[i + 2:i + 1 + n]
        if t in (2, 3):
            for j in range(0, len(v) - 1, 2):
                if v[j] | v[j + 1] << 8 == 0x1812:
                    hid = True
        elif t == 0x19 and len(v) >= 2 and (v[0] | v[1] << 8) >> 6 == 0x0F:
            hid = True
        elif t in (8, 9):
            name = bytes(v).decode("utf-8", "replace")
        i += 1 + n
    return hid, name


def _pair_result(addr_type, addr, adv_type, rssi, adv):
    # One device may say what it is in its advertisement and its name in the scan response, or
    # the other way round: what is known of each is kept, and an HID device is taken once its
    # name has had its chance (a scan response, or a second advertisement).
    if adv_type > 4:
        return
    cand = _st["cand"]
    c = cand.get(addr)
    if c is None:
        if len(cand) >= _CANDIDATES:
            return
        c = cand[addr] = [False, "", 0]  # HID, name, connectable advertisements seen
    hid, name = _is_hid(adv)
    c[0] = c[0] or hid
    c[1] = name or c[1]
    if adv_type < 2:
        c[2] += 1
    if not (c[0] and c[2] and (c[1] or adv_type == 4 or c[2] >= 2)):
        return
    if _find_entry(addr) is not None or _st["connecting"] is not None:
        return
    if PAIR_MIN_RSSI is not None and rssi < PAIR_MIN_RSSI:
        if len(c) == 3:  # too far to be the one on the desk: said once
            c.append(True)
            _log("blehid: not pairing with", c[1] or "?", "at", rssi, "dBm: too far, bring it nearer")
        return
    _log("blehid: pairing with", c[1] or "?", ":".join("%02x" % b for b in addr), rssi, "dBm")
    _st["pairing"] = 2  # found: no second one
    _st["cand"] = {}
    dev = Device(addr_type, addr)
    dev.name = c[1]
    if not _connect(addr_type, addr, None, dev=dev):
        _pairing_state(4, addr)
        _stop_pairing()
        _update()


# --- the BLE events ---

def _irq(event, data):
    if event == _IRQ_GET_SECRET:
        t, index, key = data
        return _get_secret(t, index, bytes(key) if key is not None else None)
    if event == _IRQ_SET_SECRET:
        t, key, value = data
        return _set_secret(t, bytes(key), bytes(value) if value is not None else None)

    if event == _IRQ_NOTIFY:
        conn, vh, payload = data
        dev = _conns.get(conn)
        if dev is None or not dev.ready:
            return
        r = dev.reports.get(vh)
        if r is not None and on_event:
            on_event(dev, hidmap.decode(r, bytes(payload)))
        return

    if event == _IRQ_SCAN_RESULT:
        addr_type, addr, adv_type, rssi, adv = data
        p = _st["pairing"]
        if p == 1:
            _pair_result(addr_type, bytes(addr), adv_type, rssi, bytes(adv))
        elif p == 0 and adv_type < 2 and _st["connecting"] is None:
            # a look for the devices that are away: every advertisement around comes here, so
            # nothing is copied or built until the address is one of ours
            for a, e in _watch:
                if addr == a:
                    if not _held(e, _now()):
                        _log("blehid: heard", e["addr"], rssi, "dBm")
                        if not _connect(e["addr_type"], a, e):
                            _failed(e)
                            _update()
                    break
        return

    if event == _IRQ_SCAN_DONE:
        mode = _st["scan"]
        _st["scan"] = 0
        if mode == 2 and _st["pairing"] == 1:  # time is up, nothing found
            _st["pairing"] = 0
            _st["cand"] = {}
            _pairing_state(0)
            _update()
        return

    if event == _IRQ_PERIPHERAL_CONNECT:
        conn, addr_type, addr = data
        dev = _st["connecting"]
        _st["connecting"] = None
        if dev is None:
            dev = Device(addr_type, bytes(addr), _find_entry(bytes(addr)))
        dev.conn = conn
        dev.t0 = _now()
        _conns[conn] = dev
        _log("blehid: connected", dev.addr_str(), dev.name)
        dev._step = "secure"
        _secure(dev)
        _update()
        return

    if event == _IRQ_PERIPHERAL_DISCONNECT:
        conn, addr_type, addr = data
        dev = _conns.pop(conn, None)
        if dev is None:  # an attempt that reached nobody, or one given up
            pend = _st["connecting"]
            _st["connecting"] = None
            if pend is not None and not pend.cancelled:
                if pend.entry is None:  # a new device that went away
                    _pairing_state(4, pend.addr)
                    _stop_pairing()
                elif not pend.sweep:  # it was heard a moment ago
                    _failed(pend.entry)
            _update()
            return
        _log("blehid: disconnected", dev.addr_str(), dev.name)
        if dev.ready:
            if on_device:
                on_device(dev.kind, False, dev.addr, dev.name)
        elif dev.entry is None:
            if _st["pairing"]:
                _pairing_state(4, dev.addr)
                _stop_pairing()
        else:
            _failed(dev.entry)
        _update()
        return

    conn = data[0]
    dev = _conns.get(conn)
    if dev is None:
        return

    if event == _IRQ_ENCRYPTION_UPDATE:
        conn, encrypted, authenticated, bonded, key_size = data
        if not encrypted:
            _fail(dev, "not encrypted (a bonded device that lost the bond: forget() it, pair() again)")
            return
        if dev._step != "secure":
            return  # encrypted again on a link already set up
        dev._step = "gatt"
        if not _cached(dev):
            dev._hid = None
            _ble.gattc_discover_services(conn)
    elif event == _IRQ_SERVICE_RESULT:
        conn, start, end, uuid = data
        if bluetooth.UUID(bytes(uuid)) == _UUID_HID and dev._hid is None:
            dev._hid = (start, end)
    elif event == _IRQ_SERVICE_DONE:
        if dev._hid is None:
            _fail(dev, "no HID service")
            return
        dev._chars = []
        _ble.gattc_discover_characteristics(conn, dev._hid[0], dev._hid[1])
    elif event == _IRQ_CHARACTERISTIC_RESULT:
        conn, def_handle, value_handle, properties, uuid = data
        dev._chars.append((value_handle, properties, bluetooth.UUID(bytes(uuid))))
    elif event == _IRQ_CHARACTERISTIC_DONE:
        dev._dscs = []
        _ble.gattc_discover_descriptors(conn, dev._hid[0], dev._hid[1])
    elif event == _IRQ_DESCRIPTOR_RESULT:
        conn, handle, uuid = data
        dev._dscs.append((handle, bluetooth.UUID(bytes(uuid))))
    elif event == _IRQ_DESCRIPTOR_DONE:
        _plan_reads(dev)
    elif event == _IRQ_READ_RESULT:
        conn, vh, chunk = data
        dev._buf.append(bytes(chunk))
    elif event == _IRQ_READ_DONE:
        conn, vh, status = data
        op = dev._todo.pop(0) if dev._todo else None
        if op is None:
            return
        if status:
            if op[2] == "map":
                _fail(dev, "read %d: status %d" % (vh, status))
                return
            _log("blehid: report reference %d: status %d" % (vh, status))  # the others may do
        else:
            v = b"".join(dev._buf)
            if op[2] == "map":
                dev._map = v
            elif len(v) >= 2 and v[1] == 1:  # report reference: id, type 1 input
                dev._refs[op[3]] = v[0]
        _next_op(dev)
    elif event == _IRQ_WRITE_DONE:
        conn, vh, status = data
        if dev._todo:
            dev._todo.pop(0)
        if status:
            _log("blehid: notifications on %d: status %d" % (vh, status))
            dev._refused += 1
            if dev.entry is not None and "map" in dev.entry and not dev._chars:
                del dev.entry["map"]  # the stored handles may be stale: discover next time
                _st["dirty"] = True
                _fail(dev, "stored handles refused")
                return
        _next_op(dev)


# --- API ---

def _on():
    global _ble
    if _ble is None:
        _load()
        _ble = bluetooth.BLE()
        _ble.active(True)
        _ble.config(bond=True, le_secure=True, mitm=False, io=3)  # io 3: no input, no output
        _ble.irq(_irq)
        _st["scan"] = 0
        _st["connecting"] = None
        _st["sweep_at"] = _st["scan_at"] = _now()
        _timer_on()


def start():
    """BLE on, the stored bonds loaded; connects to the bonded devices now and whenever they come
    back. Safe to call again (it tries at once the devices left alone after a failure)."""
    _on()
    _hold.clear()
    _st["sweep_at"] = _now()
    _tick()


def stop():
    """Disconnect everything, BLE off (the bonds stay in the file)."""
    global _ble, _watch
    if _ble is None:
        return
    _stop_pairing()
    if _st["timer"] is not None:
        _st["timer"].deinit()
    _scan_stop()
    if _st["connecting"] is not None:
        _st["connecting"].cancelled = True
        try:
            _ble.gap_connect(None)
        except OSError:
            pass
    gone = list(_conns.items())
    _conns.clear()  # their ends are told here: BLE off does not wait for the events
    for conn, dev in gone:
        try:
            _ble.gap_disconnect(conn)
        except OSError:
            pass
    _flush()
    _ble.active(False)
    _ble = None
    _watch = []
    _st["connecting"] = None
    _st["scan"] = 0
    for conn, dev in gone:
        if dev.ready and on_device:
            on_device(dev.kind, False, dev.addr, dev.name)


def pair(seconds=60):
    """Accept a new device in pairing mode for this long: the first HID device advertising, at
    least PAIR_MIN_RSSI strong, is connected, paired and stored. on_pairing tells how it went.
    The same device paired again under a new address replaces its old entry (a second device of
    the same model: pair it while the first is connected)."""
    _on()
    _hold.clear()
    c = _st["connecting"]
    if c is not None:  # a reconnection attempt in progress gives way; its end clears it
        c.cancelled = True
        try:
            _ble.gap_connect(None)
        except OSError:
            pass
    _scan_stop()
    _st["cand"] = {}
    _st["pairing"] = 1
    try:
        _ble.gap_scan(seconds * 1000, 30000, 30000, True)
    except OSError:
        _st["pairing"] = 0  # not left "pairing" with no scan running
        _update()
        raise
    _st["scan"] = 2
    _pairing_state(1)


def stop_pairing():
    _stop_pairing()
    _update()


def devices():
    """[(kind, addr, connected, name)] of the stored devices (addr 6 bytes). Reads the bond file
    without turning BLE on."""
    _load()
    up = [d.addr for d in _conns.values() if d.ready]
    out = []
    for e in _store["devices"]:
        a = bytes.fromhex(e["addr"])
        out.append((e.get("kind", 0), a, a in up, e.get("name", "")))
    return out


def forget(addr=None):
    """Forget one device (6 bytes, or "aa:bb:cc:dd:ee:ff") or all of them (None or b""):
    disconnect, drop the bond and its keys."""
    _load()
    if isinstance(addr, str):
        addr = bytes.fromhex(addr.replace(":", ""))
    for e in list(_store["devices"]):
        a = bytes.fromhex(e["addr"])
        if not addr or a == bytes(addr):
            for conn, d in list(_conns.items()):
                if d.addr == a:
                    try:
                        _ble.gap_disconnect(conn)
                    except (OSError, AttributeError):
                        pass
            _drop(e)
    if not _store["devices"]:
        if _store["keys"]:
            _st["dirty"] = True
        _store["keys"] = []
    _flush()
    _update()


def connected():
    """The devices ready now."""
    return [d for d in _conns.values() if d.ready]
