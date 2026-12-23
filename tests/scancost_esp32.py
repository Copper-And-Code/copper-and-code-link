# SPDX-License-Identifier: MIT
# Path B: what a BLE scan costs a WiFi download on the ESP32-4848S040, by its window, its
# interval and the time it is on. The `bluetooth` module alone, no blehid.
#   python3 tests/board_run.py tests/scancost_esp32.py --board esp32 --timeout 700 \
#       --pre <wifi_cfg.py> --set PC_IP=<the PC, running SERVERS_BIND=0.0.0.0 tests/servers.py>
#       [--set CONFIGS="[(20, 160, 0, 0, 0), (11, 1280, 0, 0, 0)]"] [--set SECONDS=14]
# A configuration is (window ms, interval ms, active, on for ms, every ms): the last two 0 for
# a scan that is on all the time, the first two 0 for BLE on with no scan. Each one is measured
# ROUNDS times, with BLE off before, between and after: the speed of WiFi drifts by itself.
# Results of 2026-12-04: docs/log/2026-12-04-review.md, 6.3. It turns BLE off after every
# download.
import time
import bluetooth
import network
import socket
import lvgl as lv
import display_driver as dd

try:
    SECONDS = int(SECONDS)
except NameError:
    SECONDS = 14
ROUNDS = 2
try:
    CONFIGS = eval(CONFIGS)
except NameError:
    CONFIGS = [(30, 30, 0, 300, 2000), (30, 30, 0, 300, 3000), (30, 30, 0, 1000, 5000),
               (30, 30, 0, 500, 2000), (30, 30, 0, 0, 0), (0, 0, 0, 0, 0)]
if not dd.running():
    dd.start()
scr = lv.obj()
lbl = lv.label(scr)
lbl.center()
arc = lv.spinner(scr)
arc.set_size(120, 120)
arc.align(lv.ALIGN.BOTTOM_MID, 0, -30)
lv.screen_load(scr)
sta = network.WLAN(network.STA_IF)
sta.active(True)
if not sta.isconnected():
    sta.connect(WIFI_SSID, WIFI_PASS)
t0 = time.ticks_ms()
while not sta.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 20000:
    time.sleep_ms(100)
print("WiFi:", sta.isconnected(), "rssi", sta.status("rssi"), "pm", sta.config("pm"))
ble = bluetooth.BLE()
adv = [0]


def irq(ev, data):
    if ev == 5:
        adv[0] += 1


buf = bytearray(4096)


def download(name, burst=None):
    s = socket.socket()
    s.connect((PC_IP, 7702))
    s.send(b"%d\n" % (64 << 20))
    s.settimeout(0)
    adv[0] = 0
    got = turns = 0
    t0 = time.ticks_ms()
    nxt = t0
    while time.ticks_diff(time.ticks_ms(), t0) < SECONDS * 1000:
        turns += 1
        if burst and time.ticks_diff(time.ticks_ms(), nxt) >= 0:
            nxt = time.ticks_add(nxt, burst[1])
            try:
                ble.gap_scan(burst[0], burst[2] * 1000, burst[3] * 1000, False)
            except OSError as e:
                print("scan:", repr(e))
        try:
            n = s.readinto(buf)
            if n:
                got += n
        except OSError:
            pass
        if not turns & 255:
            lbl.set_text(name)
    dt = time.ticks_diff(time.ticks_ms(), t0) / 1000
    s.close()
    return got / dt / 1024, adv[0] / dt


def off():
    if ble.active():
        try:
            ble.gap_scan(None)
        except OSError:
            pass
        ble.active(False)
    return download("BLE off")[0]


print("BLE off %6.1f KB/s" % off())
for win, itvl, active, on_ms, every_ms in CONFIGS:
    name = "%s scan %d ms in %d" % ("active" if active else "passive", win, itvl)
    burst = None
    if on_ms:
        name = "scan for %d ms every %d" % (on_ms, every_ms)
        burst = (on_ms, every_ms, itvl, win)
    elif not win:
        name = "BLE on, no scan"
    offs = [off()]
    ons = []
    for k in range(ROUNDS):
        ble.active(True)
        ble.irq(irq)
        if win and not burst:
            ble.gap_scan(0, itvl * 1000, win * 1000, bool(active))
        kb, a = download(name, burst)
        ons.append(kb)
        offs.append(off())
    ref = sum(offs) / len(offs)
    on = sum(ons) / len(ons)
    print("%-28s %6.1f KB/s  off %6.1f  %+6.1f %%   on %s  off %s  rssi %d" % (
        name, on, ref, (on / ref - 1) * 100, [int(x) for x in ons], [int(x) for x in offs], sta.status("rssi")))
print("test_scancost_esp32: PASS")
