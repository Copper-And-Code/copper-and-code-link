# SPDX-License-Identifier: MIT
# Path B: what BLE costs next to LVGL, and next to WiFi, on the ESP32-4848S040.
#   python3 tests/board_run.py tests/blecost_esp32.py --board esp32 --timeout 700 \
#       [--pre <wifi_cfg.py> --set PC_IP=<the PC, running SERVERS_BIND=0.0.0.0 tests/servers.py>]
# An animated screen runs all the time. For each state of the radio, 16 s:
#   fps    frames LVGL rendered per second
#   turns  turns of a Python loop per second (what is left to the program)
#   adv    BLE advertisements handed to blehid per second
#   looks  scans that ended (the looks for a device that is away)
# Then, with PC_IP, a TCP download from the PC in each state, twice, with BLE off before, between
# and after: the speed of WiFi drifts by itself (2026-12-04: 98 to 234 KB/s with BLE off in one
# run), so a state is compared with the measurements beside it.
# The states: BLE on with nothing to do; reaching for a bonded device that is away as blehid did
# at first (a direct attempt, 5 s in every 8), with a passive scan all the time, and as it does
# now (SCAN_MS of scan every SCAN_EVERY_MS); pairing (an active scan all the time).
# No device is needed. The bond file used is in /ram: the board's own is not touched.
# About 10 minutes with the downloads. It turns BLE off 15 times: with ESP-IDF 5.5.2 that can
# restart the board, rarely (docs/log/2026-12-04-review.md, 6.5); run it again.
import json
import sys
import time

sys.path.insert(0, "host")
import lvgl as lv  # noqa: E402

import blehid  # noqa: E402
import display_driver as dd  # noqa: E402

try:
    PC_IP  # noqa: B018 (board_run --set)
except NameError:
    PC_IP = None
SECONDS = 16
fails = []


def check(name, ok, detail=""):
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        fails.append(name)


if not dd.running():
    dd.start()
scr = lv.obj()
bar = lv.bar(scr)
bar.set_size(dd.WIDTH - 80, 60)
bar.center()
lbl = lv.label(scr)
lbl.align(lv.ALIGN.TOP_MID, 0, 40)
arc = lv.spinner(scr)
arc.set_size(160, 160)
arc.align(lv.ALIGN.BOTTOM_MID, 0, -30)
lv.screen_load(scr)
frames = [0]


def _frame(e):
    frames[0] += 1


dd.disp.add_event_cb(_frame, lv.EVENT.REFR_READY, None)

blehid.BONDS = "/ram/blecost_bonds.json"
blehid.PAIR_MIN_RSSI = 0  # pairing looks and takes nobody
AWAY = {"keys": [], "devices": [{"addr_type": 0, "addr": "c0ffee000001", "name": "away", "kind": 3}]}
adv = [0]
looks = [0]
_irq = blehid._irq


def counting(event, data):
    if event == 5:
        adv[0] += 1
    elif event == 6:
        looks[0] += 1
    return _irq(event, data)


def bonds(d):
    blehid.stop()
    with open(blehid.BONDS, "w") as f:
        json.dump(d, f)
    blehid._st["loaded"] = False


sta = None
if PC_IP:
    import network
    import socket

    sta = network.WLAN(network.STA_IF)
    sta.active(True)
    if not sta.isconnected():
        sta.connect(WIFI_SSID, WIFI_PASS)  # noqa: F821 (from the --pre file, never shown)
    t0 = time.ticks_ms()
    while not sta.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 20000:
        time.sleep_ms(100)
    check("WiFi joined", sta.isconnected())
    if not sta.isconnected():
        sta = None

buf = bytearray(4096)


def measure(name, download=False):
    """(name, fps, turns/s, adv/s, looks, KB/s or None) over SECONDS in the state the radio is in."""
    if blehid._ble is not None:
        blehid._ble.irq(counting)
    sock = None
    if download:
        try:
            sock = socket.socket()
            sock.connect((PC_IP, 7702))
            sock.send(b"%d\n" % (64 << 20))
            sock.settimeout(0)
        except OSError as e:
            print("download:", repr(e))
            sock = None
    frames[0] = adv[0] = looks[0] = 0
    turns = got = 0
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < SECONDS * 1000:
        turns += 1
        bar.set_value(turns % 100, False)
        if sock is not None:
            try:
                n = sock.readinto(buf)
                if n:
                    got += n
            except OSError:
                pass
        if not turns & 63:
            lbl.set_text("%s  %d s" % (name, time.ticks_diff(time.ticks_ms(), t0) // 1000))
    dt = time.ticks_diff(time.ticks_ms(), t0) / 1000
    if sock is not None:
        sock.close()
    row = (name, frames[0] / dt, turns / dt, adv[0] / dt, looks[0], got / dt / 1024 if download else None)
    print("%-34s fps %5.1f  turns/s %6.0f  adv/s %5.1f  looks %2d  %s" % (
        row[0], row[1], row[2], row[3], row[4], "KB/s %6.1f" % row[5] if download else ""))
    return row


def off():
    blehid.stop()


def idle():
    bonds({"keys": [], "devices": []})
    blehid.start()


def away(scan_ms, scan_every_ms, sweep_ms):
    def setup():
        bonds(AWAY)
        blehid.SCAN_MS, blehid.SCAN_EVERY_MS, blehid.SWEEP_MS = scan_ms, scan_every_ms, sweep_ms
        blehid.start()
        if scan_ms:
            time.sleep(7)  # the direct attempt of start() ends, the looks begin
    return setup


def pairing():
    bonds({"keys": [], "devices": []})
    blehid.start()
    blehid.pair(SECONDS + 10)


NOW = "away: %d ms of scan every %d s" % (blehid.SCAN_MS, blehid.SCAN_EVERY_MS // 1000)
STATES = (("BLE on, nothing bonded", idle),
          ("away: direct attempts, 5 s in 8", away(0, 0, 8000)),
          ("away: a scan all the time", away(600000, 1000, 600000)),
          (NOW, away(blehid.SCAN_MS, blehid.SCAN_EVERY_MS, blehid.SWEEP_MS)),
          ("pairing: active scan all the time", pairing))

print("-- the screen and the program, no download")
base = measure("BLE off")
rows = [base]
for name, setup in STATES:
    setup()
    rows.append(measure(name))
    off()
for r in rows[1:]:
    print("%-34s fps %+5.1f %%  turns %+5.1f %%" % (r[0], (r[1] / base[1] - 1) * 100, (r[2] / base[2] - 1) * 100))
check("frames and loop turns measured in every state", all(r[1] > 1 and r[2] > 1 for r in rows))
n = [r[4] for r in rows if r[0] == NOW][0]
want = SECONDS * 1000 // blehid.SCAN_EVERY_MS
check("a device away is looked for every SCAN_EVERY_MS", want - 1 <= n <= want + 1, "%d looks in %d s" % (n, SECONDS))

if sta is not None:
    print("-- a download in each state, BLE off before and after it")
    drows = []
    for name, setup in STATES:
        offs = [measure("BLE off", True)[5]]
        ons = []
        for k in range(2):
            setup()
            ons.append(measure(name, True)[5])
            off()
            offs.append(measure("BLE off", True)[5])
        on, ref = sum(ons) / 2, sum(offs) / 3
        drows.append((name, on, ref, (on / ref - 1) * 100 if ref else 0))
    for d in drows:
        print("%-34s %6.1f KB/s  (BLE off beside it %6.1f)  %+5.1f %%" % d)
    check("a download measured in every state", all(d[1] > 1 and d[2] > 1 for d in drows))
print("test_blecost_esp32:", "FAIL %s" % fails if fails else "PASS")
