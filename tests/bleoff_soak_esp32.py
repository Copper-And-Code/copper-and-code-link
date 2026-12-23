# SPDX-License-Identifier: MIT
# Path B: does turning BLE off restart the ESP32-4848S040? The sequence after which it did
# once on 2026-12-04, many times: BLE on, a passive scan all the time with a WiFi download
# running, the scan stopped and BLE turned off at once. The `bluetooth` module alone, no
# blehid. A restart shows as the ROM's boot text, and no PASS.
#   python3 tests/board_run.py tests/bleoff_soak_esp32.py --board esp32 --timeout 480 \
#       --pre <wifi_cfg.py> --set PC_IP=<the PC, running SERVERS_BIND=0.0.0.0 tests/servers.py>
#       [--set CYCLES=150]
# The fault and its patch: docs/log/2026-12-04-review.md, 6.5 and 6.8. 150 cycles passed with
# and without the patch: this is a check that BLE still goes on and off, not a proof of it.
import time
import bluetooth
import network
import socket

try:
    CYCLES = int(CYCLES)
except NameError:
    CYCLES = 150
sta = network.WLAN(network.STA_IF)
sta.active(True)
if not sta.isconnected():
    sta.connect(WIFI_SSID, WIFI_PASS)
t0 = time.ticks_ms()
while not sta.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 20000:
    time.sleep_ms(100)
print("WiFi:", sta.isconnected())
ble = bluetooth.BLE()
adv = [0]


def irq(ev, data):
    if ev == 5:
        adv[0] += 1


buf = bytearray(4096)
got = 0
t0 = time.ticks_ms()
for n in range(1, CYCLES + 1):
    ble.active(True)
    ble.irq(irq)
    ble.gap_scan(0, 30000, 30000, False)
    try:
        s = socket.socket()
        s.connect((PC_IP, 7702))
        s.send(b"%d\n" % (8 << 20))
        s.settimeout(0)
        end = time.ticks_add(time.ticks_ms(), 1200)
        while time.ticks_diff(end, time.ticks_ms()) > 0:
            try:
                k = s.readinto(buf)
                if k:
                    got += k
            except OSError:
                pass
        s.close()
    except OSError as e:
        print("download:", repr(e))
        time.sleep_ms(1200)
    ble.gap_scan(None)
    ble.active(False)
    if n % 10 == 0:
        print("cycle %d of %d, %d s, %d advertisements, %d KB" % (
            n, CYCLES, time.ticks_diff(time.ticks_ms(), t0) // 1000, adv[0], got >> 10))
print("%d times BLE off, no restart" % CYCLES)
print("test_bleoff_soak_esp32: PASS")
