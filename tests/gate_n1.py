# SPDX-License-Identifier: MIT
# Gate N1 on the V1.3 with the real companion: R2 (screen cost while the link carries data over
# WiFi) and 100 HTTP requests in a row the way weather.py makes them, with the free memory of
# both sides. tests/board_run.py tests/gate_n1.py --pre <wifi_cfg.py> --set PC_IP=<the PC>
import gc
import sys
import time

sys.path.insert(0, "host")
import lvgl as lv  # noqa: E402
import st_ltdc  # noqa: E402

import display_driver  # noqa: E402
from cclink import link as L  # noqa: E402
from cclink import sock as S  # noqa: E402
from cclink import wlan as W  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        fails.append(name)


SECONDS = 10
W_, H = display_driver.WIDTH, display_driver.HEIGHT
scr = lv.obj()
scr.set_style_bg_color(lv.color_hex(0x101820), 0)
bar = lv.obj(scr)
bar.set_size(16, H)
bar.set_style_bg_color(lv.color_hex(0xFFFFFF), 0)
bar.set_style_border_width(0, 0)
bar.set_style_radius(0, 0)
a = lv.anim_t()
a.init()
a.set_var(bar)
a.set_values(0, W_ - 16)
a.set_duration(3000)
a.set_repeat_count(lv.ANIM_REPEAT_INFINITE)
a.set_custom_exec_cb(lambda anim, v: bar.set_x(v))
a.start()
label = lv.label(scr)
label.align(lv.ALIGN.BOTTOM_MID, 0, -20)
label.set_style_text_color(lv.color_hex(0xFFFF00), 0)
stats = [0, 0, 0]
long_gaps = []  # (tick, gap) of every refresh gap above 40 ms


def on_refr(e):
    t = time.ticks_ms()
    if stats[1]:
        g = time.ticks_diff(t, stats[1])
        stats[2] = max(stats[2], g)
        if g > 40 and len(long_gaps) < 20:
            long_gaps.append((t, g))
    stats[1] = t
    stats[0] += 1


display_driver.disp.add_event_cb(on_refr, lv.EVENT.REFR_READY, None)
lv.screen_load(scr)
time.sleep_ms(500)

lk = L.default()
lk.hello()
sta = W.WLAN()
sta.active(True)
if not sta.isconnected():
    sta.connect(WIFI_SSID, WIFI_PASS)  # noqa: F821 (from the --pre file)
t0 = time.ticks_ms()
while not sta.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 20000:
    time.sleep_ms(50)
check("wifi", sta.isconnected())

res = {}


def phase(name, work=None):
    label.set_text("N1 gate  " + name)
    gc.collect()
    a0 = gc.mem_alloc()  # ~100 ms on the V1.3 (it scans the 28 MB heap): outside the timing
    time.sleep_ms(200)
    stats[2] = 0
    r0, f0, u0, t0 = stats[0], st_ltdc.frame_count(), st_ltdc.info()["underruns"], time.ticks_ms()
    extra = work() if work else time.sleep_ms(SECONDS * 1000)
    dt = time.ticks_diff(time.ticks_ms(), t0)
    refr = (stats[0] - r0) * 1000 / dt
    res[name] = (refr, stats[2])
    grown = gc.mem_alloc() - a0  # negative: a collection ran during the phase
    extra = (extra or "") + ", heap grew %d B" % grown
    print("%-10s LVGL %.1f/s, panel %.2f fps, gap %d ms, underruns %d%s" % (
        name, refr, (st_ltdc.frame_count() - f0) * 1000 / dt, stats[2],
        st_ltdc.info()["underruns"] - u0, extra or ""))


def download():
    del long_gaps[:]
    s = S.socket()
    s.connect((PC_IP, 7702))  # noqa: F821
    s.write(b"%d\n" % 100000000)
    s.settimeout(0)
    buf = bytearray(4096)
    n = 0
    t = time.ticks_ms()
    worst = (0, 0)
    while time.ticks_diff(time.ticks_ms(), t) < SECONDS * 1000:
        t1 = time.ticks_ms()
        r = s.readinto(buf)
        d = time.ticks_diff(time.ticks_ms(), t1)
        if d > worst[0]:
            worst = (d, time.ticks_diff(t1, t))
        if r:
            n += r
        else:
            time.sleep_ms(1)
    dt = time.ticks_diff(time.ticks_ms(), t)
    print("  longest readinto %d ms at +%d ms; long refresh gaps (ms after start, gap): %s" % (
        worst[0], worst[1], [(time.ticks_diff(x, t), g) for x, g in long_gaps]))
    s.close()
    return ", %d B/s" % (n * 1000 // dt)


def upload():
    s = S.socket()
    s.connect((PC_IP, 7704))  # noqa: F821
    block = bytes(range(256)) * 16
    n = 0
    t = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t) < SECONDS * 1000:
        s.write(block)
        n += len(block)
    dt = time.ticks_diff(time.ticks_ms(), t)
    s.close()
    return ", %d B/s" % (n * 1000 // dt)


phase("idle")
phase("download", download)
phase("upload", upload)
phase("idle2")
idle = res["idle"][0]
check("R2 download", res["download"][0] >= idle * 0.95 and res["download"][1] <= 30,
      "%.1f/s vs %.1f, gap %d ms" % (res["download"][0], idle, res["download"][1]))
check("R2 upload", res["upload"][0] >= idle * 0.80, "%.1f/s vs %.1f" % (res["upload"][0], idle))


def http_get(host, port, path, seconds=15):
    """weather.py's http_get, with the server's port."""
    addr = S.getaddrinfo(host, port)[0][-1]
    s = S.socket()
    s.settimeout(8)
    try:
        s.connect(addr)
        s.write(("GET %s HTTP/1.0\r\nHost: %s\r\n\r\n" % (path, host)).encode())
        s.settimeout(0)
        data = bytearray()
        buf = bytearray(1024)
        t0 = time.ticks_ms()
        while True:
            n = s.readinto(buf)
            if n == 0:
                break
            if n is None:
                if time.ticks_diff(time.ticks_ms(), t0) > seconds * 1000:
                    raise OSError("timeout")
                time.sleep_ms(2)
            else:
                data += buf[:n]
    finally:
        s.close()
    end = data.find(b"\r\n\r\n")
    if end < 0 or b" 200 " not in data[:20]:
        raise OSError("HTTP " + bytes(data[:20]).decode())
    return bytes(data[end + 4:])


label.set_text("N1 gate  100 HTTP requests")
errors = 0
mem = []
t0 = time.ticks_ms()
for i in range(100):
    try:
        body = http_get(PC_IP, 7705, "/%d" % i)  # noqa: F821
        if len(body) != 2000:
            errors += 1
    except OSError as e:
        errors += 1
        print("request", i, "failed:", repr(e))
    if i % 25 == 0 or i == 99:
        gc.collect()
        st = lk.stats()
        mem.append((i, gc.mem_free(), st.get("heap_free"), st.get("tcp_pcbs"), st.get("pbufs")))
dt = time.ticks_diff(time.ticks_ms(), t0)
for m in mem:
    print("  after %3d: host free %d, companion heap free %s, tcp pcbs %s, pbufs %s" % m)
check("100 HTTP requests", errors == 0, "%d errors, %d ms each" % (errors, dt // 100))
host_drift = mem[-1][1] - mem[1][1]
comp_drift = (mem[-1][2] - mem[1][2]) if mem[1][2] is not None else 0
check("host memory stable", abs(host_drift) < 16384, "%+d B from request 25 to 99" % host_drift)
check("companion memory stable", abs(comp_drift) < 1024, "%+d B from request 25 to 99" % comp_drift)
st = lk.stats()
check("no frame errors", st["crc"] == 0 and st["cobs"] == 0 and st["dropped"] == 0, repr(st))
print("test_host:", "PASS" if not fails else "FAIL %s" % fails)
