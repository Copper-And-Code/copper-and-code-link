# SPDX-License-Identifier: MIT
# Path B, phase B1 on the ESP32-4848S040: host/blehid with a real BLE mouse.
#   python3 tests/board_run.py tests/blehid_esp32.py --board esp32 [--set MODE=reconnect]
# MODE pair (default): forget every device, pair the first HID device in pairing mode, take its
#   reports, then BLE off and on again (the bonds from the file, the stored map: no discovery).
# MODE reconnect: after a board reset, the stored device comes back by itself.
# MODE cycle: the stored device comes back, then three times the owner switches it off and on
#   again: how long from the first advertisement heard, and from the moment it is switched on.
# What the owner has to do is written on the board's screen as well (green: move the mouse;
# red: switch it off; yellow: put it in pairing mode; grey: wait).
import sys
import time

sys.path.insert(0, "host")
import blehid  # noqa: E402

try:
    MODE  # noqa: B018 (set by board_run --set)
except NameError:
    MODE = "pair"

fails = []


def check(name, ok, detail=""):
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        fails.append(name)


t0 = time.ticks_ms()


def ms():
    return time.ticks_diff(time.ticks_ms(), t0)


try:  # the board's screen, for the owner at the bench
    import lvgl as lv

    import display_driver as dd

    if not dd.running():
        dd.start()
    _scr = lv.obj()
    _lbl = lv.label(_scr)
    for _n in (40, 36, 32, 28, 24, 20):
        _f = getattr(lv, "font_montserrat_%d" % _n, None)
        if _f is not None:
            _lbl.set_style_text_font(_f, 0)
            break
    _lbl.set_style_text_align(lv.TEXT_ALIGN.CENTER, 0)
    _lbl.center()
    lv.screen_load(_scr)
except ImportError:
    _lbl = None
GREEN, RED, YELLOW, GREY = 0x1B8A3A, 0xC0392B, 0xB7950B, 0x404040


def say(text, colour=GREY):
    """What the owner has to do now: on the console and on the screen (the program's thread)."""
    print("%6d %s" % (ms(), text.replace("\n", " ")))
    if _lbl is not None:
        _scr.set_style_bg_color(lv.color_hex(colour), 0)
        _lbl.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        _lbl.set_text(text)
        _lbl.center()


heard = []


def log(t):
    if " heard " in t:
        heard.append(ms())
    print("%6d %s" % (ms(), t))


blehid.log = log
pairing = []
devs = []
stats = {"n": 0, "dx": 0, "dy": 0, "b": 0, "w": 0, "first": None}


def on_pairing(s, addr):
    pairing.append(s)
    print("%6d pairing %d %s" % (ms(), s, addr))


def on_device(kind, up, addr, name):
    devs.append((kind, up))
    print("%6d device kind %d %s %s %r" % (ms(), kind, "up" if up else "down", addr, name))


def on_event(dev, ev):
    if ev[0] != "mouse":
        print("event", ev)
        return
    if stats["first"] is None:
        stats["first"] = ms()
    stats["n"] += 1
    stats["b"] |= ev[1]
    stats["dx"] += abs(ev[2])
    stats["dy"] += abs(ev[3])
    if ev[4]:
        stats["w"] += 1


blehid.on_pairing = on_pairing
blehid.on_device = on_device
blehid.on_event = on_event


def wait(cond, s):
    end = time.ticks_add(time.ticks_ms(), s * 1000)
    while not cond() and time.ticks_diff(end, time.ticks_ms()) > 0:
        time.sleep_ms(50)
    return cond()


def take(s, what):
    for k in stats:
        stats[k] = 0 if k != "first" else None
    say("MOVE the mouse,\nclick, turn the wheel\n%d s\n(%s)" % (s, what), GREEN)
    time.sleep(s)
    print("%6d reports %d, |dx| %d, |dy| %d, buttons 0x%x, wheel steps %d" % (
        ms(), stats["n"], stats["dx"], stats["dy"], stats["b"], stats["w"]))
    check("%s: mouse reports and movement" % what, stats["n"] > 20 and stats["dx"] + stats["dy"] > 100,
          str(stats["n"]))


if MODE == "pair":
    blehid.forget()
    blehid.start()
    check("no device stored", blehid.devices() == [], str(blehid.devices()))
    blehid.pair(150)
    say("PAIRING\nput the mouse\nin pairing mode\n(150 s)", YELLOW)
    ok = wait(lambda: 3 in pairing and (3, True) in devs, 160)
    check("paired and ready", ok, str(pairing))
    if ok:
        d = blehid.devices()
        check("stored: one mouse, connected", len(d) == 1 and d[0][0] == 3 and d[0][2], str(d))
        take(20, "after pairing")
        blehid.stop()
        check("BLE off: not connected", blehid.devices()[0][2] is False)
        say("BLE off and on:\nkeep moving\nthe mouse", GREEN)
        t1 = ms()
        blehid.start()
        ok = wait(lambda: devs.count((3, True)) >= 2, 60)
        check("BLE on again: the mouse is back (stored map, no discovery)", ok,
              "%d ms" % (ms() - t1))
        if ok:
            take(10, "after BLE off and on")
elif MODE == "cycle":
    blehid.start()
    d = blehid.devices()
    check("a stored mouse in the file", len(d) == 1 and d[0][0] == 3, str(d))
    say("MOVE the mouse\n(it is switched on)", GREEN)
    check("the mouse is here", wait(lambda: (3, True) in devs, 90), "%d ms" % ms())
    times = []
    for i in range(3):
        n = devs.count((3, False))
        say("SWITCH the mouse OFF\n(%d of 3)" % (i + 1), RED)
        if not wait(lambda: devs.count((3, False)) > n, 60):
            check("the mouse went away (%d)" % (i + 1), False)
            break
        n, t_off = devs.count((3, True)), ms()
        say("it is off: wait")
        time.sleep(4)
        del heard[:]
        t_on = ms()
        say("SWITCH it ON\nand move it\n(%d of 3)" % (i + 1), GREEN)
        ok = wait(lambda: devs.count((3, True)) > n, 60)
        t_up = ms()
        check("back after being off (%d)" % (i + 1), ok, "off at %d, asked at %d, heard at %s, ready at %d" % (
            t_off, t_on, heard[:3], t_up))
        if ok and heard:
            times.append((heard[0] - t_on, t_up - heard[0]))
    check("three times back", len(times) == 3,
          "ms (from the request to the first advertisement heard, from that to ready): %s" % times)
    if times:
        take(8, "after the third time")
else:
    blehid.start()
    d = blehid.devices()
    check("a stored mouse in the file", len(d) == 1 and d[0][0] == 3, str(d))
    say("MOVE the mouse:\nit should come back\nby itself", GREEN)
    ok = wait(lambda: (3, True) in devs, 90)
    check("the mouse is back after a reset", ok, "%d ms" % ms())
    if ok:
        take(15, "after a reset")

blehid.stop()
say("done: %s" % ("FAIL" if fails else "PASS"))
print("test_blehid_esp32:", "FAIL %s" % fails if fails else "PASS")
