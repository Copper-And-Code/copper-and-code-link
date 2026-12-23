# SPDX-License-Identifier: MIT
# Path B, phase B2 on the ESP32-4848S040: a bonded BLE mouse as an LVGL pointer through
# blehid.input and the unchanged cclink.pointer. The owner clicks the button, drags the slider
# and turns the wheel over the list for 60 s.
#   python3 tests/board_run.py tests/pointer_esp32.py --board esp32
import sys
import time

sys.path.insert(0, "host")
import lvgl as lv  # noqa: E402

import display_driver as dd  # noqa: E402
from blehid import input as I  # noqa: E402
from cclink import pointer  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        fails.append(name)


if not dd.running():
    dd.start()
st = {"clicks": 0, "slider": 0, "dev": []}
I.on_device = lambda k, up, a, n: st["dev"].append((k, up))
indev = pointer.register(dd.WIDTH, dd.HEIGHT, source=I)
I.start()
check("pointer registered, cursor hidden until the mouse moves", indev is not None)

scr = lv.obj()
btn = lv.button(scr)
btn.set_size(200, 90)
btn.align(lv.ALIGN.TOP_LEFT, 20, 20)
lbl = lv.label(btn)
lbl.set_text("Click me")
lbl.center()


def on_click(e):
    st["clicks"] += 1
    lbl.set_text("Clicks: %d" % st["clicks"])


btn.add_event_cb(on_click, lv.EVENT.CLICKED, None)
sl = lv.slider(scr)
sl.set_width(400)
sl.align(lv.ALIGN.TOP_MID, 0, 150)
lst = lv.obj(scr)
lst.set_size(440, 250)
lst.align(lv.ALIGN.BOTTOM_MID, 0, -10)
lst.set_flex_flow(lv.FLEX_FLOW.COLUMN)
for i in range(40):
    lv.label(lst).set_text("Line %d: the wheel scrolls this list" % i)
lv.screen_load(scr)

print("WAIT for the mouse (move it)")
t0 = time.ticks_ms()
while not any(up for k, up in st["dev"]) and time.ticks_diff(time.ticks_ms(), t0) < 60000:
    time.sleep_ms(50)
check("the mouse connected", any(up for k, up in st["dev"]), "%d ms" % time.ticks_diff(time.ticks_ms(), t0))
print("GO: 60 s - click the button, drag the slider, wheel over the list")
m0 = I.mouse_moves()
t0 = time.ticks_ms()
last = 0
while time.ticks_diff(time.ticks_ms(), t0) < 60000:
    time.sleep_ms(100)
    if time.ticks_diff(time.ticks_ms(), last) > 5000:
        last = time.ticks_ms()
        x, y, b = I.mouse()
        print("  pointer %d,%d buttons %d clicks %d slider %d list scroll %d" % (
            x, y, b, st["clicks"], sl.get_value(), lst.get_scroll_y()))
moves = I.mouse_moves() - m0
check("the pointer moved", moves > 50, "%d moves" % moves)
check("the button was clicked", st["clicks"] > 0, "%d clicks" % st["clicks"])
check("the slider was dragged", sl.get_value() != 0, str(sl.get_value()))
check("the wheel scrolled the list", lst.get_scroll_y() != 0, str(lst.get_scroll_y()))
I.stop()
print("test_pointer_esp32:", "FAIL %s" % fails if fails else "PASS")
