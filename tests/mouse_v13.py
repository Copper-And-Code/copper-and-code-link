# SPDX-License-Identifier: MIT
# The Bluetooth mouse on the V1.3 (link.md 0.8): display_driver registers it as an LVGL
# pointer; a screen with a button, a slider and a list to try it with. Events printed.
# Nothing is written to the board's filesystems.
#   python3 tests/board_run.py tests/mouse_v13.py --set DURATION=600 --set PAIR=1 --timeout 700
import sys
import time

sys.path.insert(0, "host")  # board_run: the module under test in /ram/host
from cclink import input as I  # noqa: E402
from cclink import link as L  # noqa: E402

DURATION = int(globals().get("DURATION", 300))
PAIR_NEW = int(globals().get("PAIR", 0))  # 1: accept new devices for the whole run

lk = L.default()
info = lk.hello()
print("companion:", info["firmware"], "caps", hex(info["caps"]), "mouse" if info["caps"] & L.CAP_MOUSE else "NO MOUSE CAP")

import display_driver as dd  # noqa: E402
import lvgl as lv  # noqa: E402

print("display %dx%d, mouse indev: %s" % (dd.WIDTH, dd.HEIGHT, dd.mouse is not None))
KIND = {1: "keyboard", 2: "gamepad", 3: "mouse"}
PAIR = {0: "stopped", 1: "accepting new devices", 2: "keyboard asks the PIN", 3: "paired", 4: "failed"}
stats = {"events": 0, "clicks": 0, "wheel": 0, "buttons": 0, "slider": 0, "first": None}


def mac(a):
    return ":".join("%02x" % b for b in a) if a else "-"


from cclink import pointer  # noqa: E402


def on_device(k, c, a, n):
    print("DEVICE", KIND.get(k, k), "connected" if c else "gone", mac(a), repr(n))
    pointer._device(k, c, a, n)


I.on_device = on_device
I.on_pairing = lambda s, a: print("PAIRING", PAIR.get(s, s), mac(a))
last = [0, 0]


def on_mouse(dx, dy, w, b):
    stats["events"] += 1
    if stats["first"] is None:
        stats["first"] = time.ticks_ms()
    if w:
        stats["wheel"] += abs(w)
    if b != last[0]:
        stats["buttons"] += 1
        print("MOUSE buttons %02x at %s" % (b, I.mouse()[:2]))
        last[0] = b
    now = time.ticks_ms()
    if w or time.ticks_diff(now, last[1]) > 1000:
        print("MOUSE dx=%d dy=%d wheel=%d -> %s" % (dx, dy, w, I.mouse()))
        last[1] = now


I.on_mouse = on_mouse

scr = lv.obj()
title = lv.label(scr)
title.set_text("Bluetooth mouse test: click the button, drag the slider, scroll the list")
title.set_pos(20, 10)
pos = lv.label(scr)
pos.set_pos(20, 40)
btn = lv.button(scr)
btn.set_size(220, 70)
btn.set_pos(40, 90)
bl = lv.label(btn)
bl.set_text("Click me: 0")
bl.center()


def clicked(e):
    stats["clicks"] += 1
    bl.set_text("Click me: %d" % stats["clicks"])
    print("CLICKED", stats["clicks"])


btn.add_event_cb(clicked, lv.EVENT.CLICKED, None)
sl = lv.slider(scr)
sl.set_size(300, 24)
sl.set_pos(40, 210)
sv = lv.label(scr)
sv.set_pos(360, 210)


def slid(e):
    stats["slider"] += 1
    sv.set_text("%d" % sl.get_value())


sl.add_event_cb(slid, lv.EVENT.VALUE_CHANGED, None)
lst = lv.list(scr)
lst.set_size(300, dd.HEIGHT - 300)
lst.set_pos(dd.WIDTH - 340, 90)
for i in range(40):
    lst.add_button(None, "Row %d" % i)
lv.screen_load(scr)

if PAIR_NEW:
    I.pair(255)
    print("pairing: put the mouse in pairing mode now")
print("connected now:", I.devices())
print("RUNNING %d s" % DURATION)
t0 = time.ticks_ms()
while time.ticks_diff(time.ticks_ms(), t0) < DURATION * 1000:
    x, y, b = I.mouse()
    pos.set_text("x %d  y %d  buttons %02x  events %d  wheel %d" % (x, y, b, stats["events"], stats["wheel"]))
    lk.poll(50)
    lk.keepalive()
if PAIR_NEW:
    I.pair(0)
print("summary: events %d, button changes %d, clicks %d, slider changes %d, wheel steps %d, list scroll %d"
      % (stats["events"], stats["buttons"], stats["clicks"], stats["slider"], stats["wheel"], lst.get_scroll_y()))
print("stats:", lk.stats())
