# SPDX-License-Identifier: MIT
# R4 by hand: a download runs; the owner pulls a link wire; the application must get an
# OSError within seconds and the screen must keep moving; when the wire is back the link
# comes back and a new download works. One status line per second.
import sys
import time

sys.path.insert(0, "host")
import lvgl as lv  # noqa: E402

import display_driver  # noqa: E402
from cclink import link as L  # noqa: E402
from cclink import sock as S  # noqa: E402

W_, H = display_driver.WIDTH, display_driver.HEIGHT
scr = lv.obj()
bar = lv.obj(scr)
bar.set_size(16, H)
a = lv.anim_t()
a.init()
a.set_var(bar)
a.set_values(0, W_ - 16)
a.set_duration(3000)
a.set_repeat_count(lv.ANIM_REPEAT_INFINITE)
a.set_custom_exec_cb(lambda anim, v: bar.set_x(v))
a.start()
label = lv.label(scr)
label.align(lv.ALIGN.CENTER, 0, 0)
refr = [0, 0, 0]  # count, last tick, longest gap


def on_refr(e):
    t = time.ticks_ms()
    if refr[1]:
        refr[2] = max(refr[2], time.ticks_diff(t, refr[1]))
    refr[1] = t
    refr[0] += 1


display_driver.disp.add_event_cb(on_refr, lv.EVENT.REFR_READY, None)
lv.screen_load(scr)
lk = L.default()
lk.hello()
T0 = time.ticks_ms()


def now():
    return time.ticks_diff(time.ticks_ms(), T0) / 1000


def status(text, n, last):
    print("%6.1f s  %-34s %7d B/s  LVGL %d/s  longest gap %d ms" % (
        now(), text, n, refr[0] - last[0], refr[2]))
    label.set_text(text)
    refr[2] = 0
    last[0] = refr[0]


def download(seconds, text):
    s = S.socket()
    s.connect((PC_IP, 7702))  # noqa: F821
    s.write(b"%d\n" % 1000000000)
    s.settimeout(0)
    buf = bytearray(4096)
    n = 0
    last = [refr[0]]
    t_sec = time.ticks_ms()
    t_end = time.ticks_add(time.ticks_ms(), seconds * 1000)
    try:
        while time.ticks_diff(t_end, time.ticks_ms()) > 0:
            r = s.readinto(buf)
            if r:
                n += r
            else:
                time.sleep_ms(1)
            if time.ticks_diff(time.ticks_ms(), t_sec) >= 1000:
                status(text, n, last)
                n = 0
                t_sec = time.ticks_ms()
    finally:
        s.close()


print("download running: PULL THE WIRE ON P1-16 NOW (60 s window)")
t_err = None
try:
    download(60, "pull the wire on P1-16")
    print("no error in 60 s: FAIL (the wire was not pulled?)")
except OSError as e:
    t_err = now()
    print("%6.1f s  OSError(%s) raised to the application" % (t_err, e.args[0]))
# the screen during the outage, and waiting for the wire to come back
last = [refr[0]]
back = None
for i in range(90):
    t = time.ticks_ms()
    try:
        lk.hello()
        back = now()
        break
    except OSError as e:
        pass
    while time.ticks_diff(time.ticks_ms(), t) < 1000:
        time.sleep_ms(20)
    if i % 2 == 0:
        status("link down: PUT THE WIRE BACK", 0, last)
if back is None:
    print("link not back in 90 s")
else:
    print("%6.1f s  link back (HELLO answered)" % back)
    try:
        download(8, "link back: download again")
        print("download after reconnect: OK")
    except OSError as e:
        print("download after reconnect failed: OSError(%s)" % e.args[0])
print("test_host: done")
