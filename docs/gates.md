# Gate reports

The work went on in phases, N0 to N4, each closed by a gate: checks agreed before the code was
written. One section per gate: what was verified, what was not and why. The numbers are from the
bench, one STM32H7_CORE V1.3 with one Pico W, up to release 0.7.0; the logs published in
[docs/log/](log/) are six of the twenty-one, those that the code and these pages lean on.

The rules that the code's comments name:

| Rule | |
|---|---|
| R1 | The same application source: `import socket` and `import network` mean the board's own WiFi where there is one and the companion elsewhere. |
| R2 | The screen does not pay: while receiving, LVGL's refreshes at most 5 % below idle and no gap over 30 ms; while sending, at most 20 % below idle. |
| R3 | Nothing is assumed about speed: the baud rate comes from a sweep on the real wires, with the CRC errors counted. |
| R4 | A lost companion is an `OSError`, not a hang. |
| R5 | The protocol outlives the chip: `docs/link.md` names none, and what a chip cannot do is a missing capability. |

## Gate N0: can it work? (2026-11-30 to 2026-12-01) — passed

| Verified | Result |
|---|---|
| Baud sweep with RTS/CTS, real wires | 10 MB each way at 2 Mbaud, then at 3 Mbaud: 0 bad blocks, 0 gaps, 288 KB/s Pico -> V1.3 (96 % of the wire). **3 Mbaud chosen.** |
| What UART reception costs the screen | rx at 3 Mbaud: LVGL 50.0 refreshes/s (idle 50.1), longest gap 22 ms; tx 56.2/s; panel 58.3 fps, 0 underruns. |
| `socket` and `network` replaceable | A frozen `socket.py`; `network` through a build with `MICROPY_PY_NETWORK=0` (done in N1). |
| WiFi + lwIP + Bluepad32 fit on the Pico W | Yes, > 100 KB heap free; BT scanning starves WiFi (inquiry only on request); CYW43 power saving off. |
| WiFi and Bluetooth at once | Keyboard free; gamepad costs WiFi 7-25 %. |

The pins of the V1.3 were checked with a meter (PD5 P2-36, PA3 P1-16, PD4 P2-37, PD3 P2-38). Those
of the V1.0 were **not checked**: the two V1.0 of the bench had faults of their own and were set
aside.

Dropped: a clone of the Pico W with an ESP8266-class radio and AT firmware instead of the CYW43.

## Gate N1: link and TCP client (2026-12-01 to 2026-12-02) — passed

Log: [2026-12-02-n1-gate.md](log/2026-12-02-n1-gate.md).

| Verified | Result |
|---|---|
| Host tests against the simulator | `tests/run.sh`: PASS (unix port). |
| `weather.py` on the V1.3, network code unchanged | Forecast for Roma shown; the WiFi page joined through `WLAN.connect()`. Only its storage paths differ (V1.3 card not used). |
| 100 HTTP requests in a row | 0 errors, 39 ms each; host memory -320 B, companion +0 B from request 25 to 99. |
| R2 during transfers | Download 265 KB/s: LVGL 50.3/s, longest gap 22 ms, panel 58.9 fps; upload 182 KB/s: 53.6/s, 24 ms. 0 CRC/COBS errors in 36 000 frames. |
| R4, wire pulled during a download | First run FAIL (no error, 0 B/s): keepalive fixed. Second run: `OSError(5)` after 3.7 s, screen alive, link back by itself at reconnection. |
| R1 on a real build | `V13LINK`: `import socket, network` are ours, frozen. |

Found on the way: a `gc.mem_alloc()` in the test took 102 ms on the 28 MB heap (the 157 ms gap
of the first run); the receive path was rewritten to allocate ~20x less.

Not done: the send path still allocates (~50 B per byte sent); decided later.

## Gate N2: servers, UDP, mDNS (2026-12-02 to 2026-12-03) — passed

| Verified | Result |
|---|---|
| Photo frame (Studio example), whole app | The phone opened the upload site from the QR code and sent 3 photos; 3 PC photos (1.38 MB) arrived with CRC-32 equal to the PC's. Clock set by NTP over UDP. |
| ESPHome-style panel and Home Assistant | Found by Home Assistant through mDNS by itself; linked more than one hour without a drop (seen after a run of 58.5 min); 0 link errors. |
| Servers, UDP, asyncio | `test_n2` on the V1.3: 1 MB into an accepted socket at 251 KB/s, 50 UDP datagrams all back, `asyncio.open_connection` / `start_server`. |

Found: a `PENDING` event arriving in the same read as its `ACCEPT` reply
(board only, not the simulator); idle allocations of non-blocking `accept`/`recv` cut.

## Gate N3: Bluetooth input (2026-12-03) — passed

Log: [2026-12-03-n3.md](log/2026-12-03-n3.md).

| Verified | Result |
|---|---|
| Ctrl-C from the Bluetooth keyboard, shell and editor cases | **30/30** (busy `sleep`, long output, line editing, vi), no traceback, WiFi up before and after. |
| Keyboard survey | F1-F12, Ctrl+arrows, Shift+Tab, Alt+key, Home/End/PgUp/PgDn: each sequence in one event, 0 ms between its bytes. |
| Gamepad | All buttons and both sticks to the V1.3; 193 events through the Gamepad block of Copper and Code Studio. |
| REPL from the keyboard | `print`, history, editing, Ctrl-C of a busy loop through the attention wire. |

How the keys reach the REPL: an `os.dupterm` slot (slot 2 in `V13LINK`; slot 1 is the USB serial
port). Ctrl-C while a program is busy: the attention wire (PG9 <- GP8) raises
`KeyboardInterrupt`; inside a reader the 0x03 byte goes to the reader instead.

Added after the gate: the keyboard as the console from power-on (frozen boot file), the xterm
keys for the shell and vi (with a patch of MicroPython's readline, in the boards repository), the
`bt` command.

Open: text lost after typing pauses, seen three times before tracing existed; the companion
now logs every keyboard report. The LED as the PIN cue: lit, timing not measured.

## What must keep working without a companion (2026-12-03)

| Check | Result |
|---|---|
| The Core without a companion | First run **FAIL**: the undriven attention wire sent false Ctrl-C at boot -> FATAL. Fixed (armed only with a live companion, real pulses only). Then: warning at 0.45 s, shell at 1.35 s; `getaddrinfo`, `connect`, `isconnected` -> `OSError(110)` in 2 s. Companion arriving late: the keyboard starts by itself. |
| Ctrl-C suites of the boards repository | Shell 40/40, editors 25/25. |
| Panel fps | LVGL 34.6 refreshes/s (reference 34.5), 58.4 fps, 0 underruns (soak, 120 s). |
| microSD, QSPI, USB | Read only: both filesystems read to the end, USB VCP answers. |

Not done: a real power cycle of both boards together (a companion that starts late was tested by
writing the Pico W while the V1.3 ran).

## Gate N4: TLS (2026-12-03) — passed

Log: [2026-12-03-n4.md](log/2026-12-03-n4.md). `TLS_START` and channel 4 of the protocol; on the
companion lwIP's TLS with Mbed TLS 3.6.6, SNTP, 10 roots built in and others in flash; on the board
`ssl`, `tls` and `cclink.tls`; `tests/test_n4.py` 25/25 on the simulator.

| Verified | Result |
|---|---|
| HTTPS with the certificate checked | www.google.com, github.com, example.com: `200 OK`; api.open-meteo.com: handshake ok. Handshake 2.6-5.1 s. |
| Wrong certificates refused | expired, wrong host, self-signed, untrusted root (badssl.com): `OSError(-9984)` each. |
| No check (`CERT_NONE`) | self-signed accepted. |
| Speed | 500 KB HTTPS download at 81-180 KB/s (plain TCP 265 KB/s). |
| Companion memory | 52 088 B free before, 51 864 B after every connection. |

example.com was refused, rightly: its chain ends at SSL.com TLS ECC Root CA 2022, not among
the 10 roots. SSL.com's two 2022 roots (RSA, ECC) were added: 12 built in, 11 211 B. Then example.com passed.

The download that hung once (12-03) was found on 12-04: 6 downloads in 20 stopped mid-stream
because the TCP window (12 MSS) could not hold a whole TLS record plus an MSS. `TCP_WND` 14
MSS: 30 of 30 ([log](log/2026-12-04-open-points.md)).

The `OSError(5)` seen once in a handshake with api.open-meteo.com was found the same day: the
companion sends nothing for the 4.8 s of that handshake, and the host's keepalive, run by the
keyboard console, took it for a lost link after 4.5 s. With the console running it failed 6
times in 6; the host now waits for the reply (`Link.busy()`): 6 of 6, and the gate test passes
with the frozen modules ([log](log/2026-12-04-review.md)).

## Bluetooth mouse (2026-12-03) — passed

The `MOUSE` event and `cclink.pointer`, registered by `display_driver`. ProtoArc EM01 NL (BLE) on the V1.3: cursor, click on a button,
slider drag, wheel scrolling a list. `tests/test_mouse.py` PASS (unix, and LVGL 9.5 on the PC).

## After the gates: checked again, and one open question (2026-12-04)

Logs: [2026-12-04-review.md](log/2026-12-04-review.md) (the review, sections 2 to 4 and 8, and the
ESP32-4848S040, section 6), [2026-12-04-esp32-ble-b0.md](log/2026-12-04-esp32-ble-b0.md) (the first
Bluetooth LE mouse on that board).

With release 0.6.2 the V1.3 passed `test_companion.py` (18 checks), `test_n2.py` (34), `tls_v13.py`
(14) and `boot_console_v13.py` (8), on 2026-12-04 and again on 2026-12-11.

**Open.** On 2026-12-04 the companion restarted by itself, once, and the keyboard console of the
V1.3 stayed off for the 82 minutes that followed. Why it restarted is not known. Why the console did
not come back was reproduced with the simulator, in four ways, and corrected in 0.7.0
(`tests/test_relink.py`, `tests/test_absent.py`); which of the four it was is not known either.

## Release 0.7.0 on the boards (2026-12-23) — passed

V13LINK 0.7.0 on the V1.3, the companion 0.7.0 on the Pico W.

| What | Result |
|---|---|
| `boot_console_v13.py`, `test_companion.py`, `test_n2.py`, `tls_v13.py` | 8, 18, 34 and 14 checks, all PASS |
| 15 minutes without a pause | 175 echoes of 100 KB compared and 175 HTTPS downloads, 0 errors |
| 4 hours without anybody, looked at once a minute | 48 HTTPS downloads of 48; WiFi and link never down, no restart, no CRC error, free memory of the companion unchanged |
| The companion restarted with `picotool`, the V1.3 on | 23 times, the link back every time (the build before the last) |
| Both boards switched on together | twice: WiFi up after 5.8 s |
| Keyboard (Bluetooth classic), mouse (ProtoArc EM01 NL, paired again) | a typed line whole, its first letter too; pointer, click, wheel |

**Found and corrected before the release:** a WiFi scan asked while the companion was joining never
ended, and the WiFi could stay down until a restart (0.6.2 too). A scan now waits for the join:
13 of 13, on the build before the last, which differs from it in the keyboard's code only
([link.md](link.md), "Scanning").

**Not tried:** a power cut of the Pico W alone, and the lost announcement of 2026-12-04, which only
the simulator reproduces.

**Not started:** a board of its own in place of the jumper wires.
