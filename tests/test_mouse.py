# SPDX-License-Identifier: MIT
# The Bluetooth mouse (link.md 0.8 MOUSE) on the unix port + simulator: cclink.input's position,
# buttons, wheel and lease; with LVGL (the Studio's unix build), cclink.pointer: the cursor, a
# click on a button, a drag of a slider, the wheel scrolling a list.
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
check("caps: mouse", info["caps"] & L.CAP_MOUSE, hex(info["caps"]))


def inject(op, payload=b""):
    lk.request(L.CH_SYS, 0x7F, b"bt %02x %s" % (op, payload.hex().encode()))
    lk.poll(50)


def mev(dx=0, dy=0, wheel=0, buttons=0):
    inject(L.BT_MOUSE, struct.pack("<hhbB", dx, dy, wheel, buttons))


def mode():
    return lk.request(L.CH_SYS, 0x7F, b"bt mode")


I.mouse_area(320, 240)
mev(5, 5)
check("nothing before the mode asks MOUSE", I.mouse() == (160, 120, 0), repr(I.mouse()))
I.start(text=False, mouse=True)
check("mode: MOUSE bit 5", mode()[0] == I.F_MOUSE, repr(mode()))
seen = []
I.on_mouse = lambda *a: seen.append(a)
mev(6, -4)
check("motion moves the pointer", I.mouse() == (166, 116, 0), repr(I.mouse()))
check("on_mouse gets the event", seen == [(6, -4, 0, 0)], repr(seen))
I.on_mouse = None
mev(20, 0)
check("faster motion is doubled", I.mouse()[0] == 206, repr(I.mouse()))
mev(-30000, 30000)
check("clamped to the area", I.mouse()[:2] == (0, 239), repr(I.mouse()))
mev(buttons=1)
check("left button", I.mouse()[2] == 1)
time.sleep_ms(600)
check("button released after the lease", I.mouse()[2] == 0)
mev(wheel=2)
mev(wheel=-1)
check("wheel steps added up, taken once", I.wheel() == 1 and I.wheel() == 0)
addr = b"\x11\x22\x33\x44\x55\x66"
mev(buttons=2)
inject(L.BT_DEVICE, b"\x03\x00" + addr + L.pack_str("BT Mouse"))
check("mouse gone: buttons up", I.mouse()[2] == 0)
I.enable(keys=True)
check("enable(keys) keeps MOUSE", mode()[0] == I.F_MOUSE | I.F_KEYS, repr(mode()))
I.stop()

try:
    import lvgl as lv
except ImportError:
    lv = None
    print("SKIP pointer: no LVGL in this MicroPython")

if lv:
    from cclink import pointer

    lv.init()
    disp = lv.display_create(320, 240)
    buf = bytearray(320 * 240 * 4)
    disp.set_buffers(buf, None, len(buf), lv.DISPLAY_RENDER_MODE.FULL)
    disp.set_flush_cb(lambda d, a, p: d.flush_ready())
    scr = lv.screen_active()
    clicks = []
    btn = lv.button(scr)
    btn.set_size(80, 40)
    btn.set_pos(200, 20)
    btn.add_event_cb(lambda e: clicks.append(1), lv.EVENT.CLICKED, None)
    lst = lv.obj(scr)
    lst.set_size(120, 100)
    lst.set_pos(10, 120)
    for i in range(20):
        lv.label(lst).set_text("row %d" % i)
    lst.set_flex_flow(lv.FLEX_FLOW.COLUMN)

    def run(ms=120):
        t = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t) < ms:
            lv.tick_inc(5)
            lv.timer_handler()
            time.sleep_ms(5)

    indev = pointer.register(320, 240)
    check("pointer: MOUSE asked", mode()[0] & I.F_MOUSE, repr(mode()))
    run()
    cur = pointer._st["cursor"]
    check("cursor hidden before the first move", cur.has_flag(lv.obj.FLAG.HIDDEN))
    # to the button's centre (240, 40) from (160, 120): -80 in y, +80 in x, in small steps
    for _ in range(10):
        mev(8, -8)
    run()
    check("cursor shown after a move", not cur.has_flag(lv.obj.FLAG.HIDDEN))
    check("cursor at the pointer", (cur.get_x(), cur.get_y()) == (240, 40), "%d,%d" % (cur.get_x(), cur.get_y()))
    mev(buttons=1)
    run()
    mev(buttons=0)
    run()
    check("left click on a button: CLICKED", clicks == [1], repr(clicks))
    # to the list (70, 170)
    for _ in range(17):
        mev(-8 if _ < 10 else -10, 8 if _ < 10 else 5)
    run()
    x, y, _b = I.mouse()
    check("pointer over the list", 10 <= x < 130 and 120 <= y < 220, "%d,%d" % (x, y))
    before = lst.get_scroll_y()
    mev(wheel=-3)  # down: content up
    run(500)
    check("wheel scrolls the list under the cursor", lst.get_scroll_y() > before,
          "%d -> %d" % (before, lst.get_scroll_y()))
    inject(L.BT_DEVICE, b"\x03\x00" + addr + L.pack_str("BT Mouse"))
    run()
    check("cursor hidden when the mouse goes", cur.has_flag(lv.obj.FLAG.HIDDEN))
    I.stop()

print("test_mouse:", "PASS" if not fails else "FAIL %s" % fails)
sys.exit(1 if fails else 0)
