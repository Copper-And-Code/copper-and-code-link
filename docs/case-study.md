# Case study: WiFi and Bluetooth for a board that has neither

*Copper and Code Link, November-December 2026.*

## The problem

The STM32H7_CORE is a capable board for MicroPython and LVGL: an STM32H743, 32 MB of SDRAM, a
7" RGB panel at 58 fps. It has no radio. Our weather example, our photo frame and our Home
Assistant panel run on an ESP32 board because they need WiFi; the keyboard for the REPL came
through a separate USB bridge. The goal: give the Core WiFi and a Bluetooth keyboard and
gamepad **without changing the applications**, with parts already in the drawer.

## The approach

A Raspberry Pi Pico W runs the whole network stack (lwIP, the CYW43 radio, mDNS) and the
Bluetooth host (BTstack, Bluepad32). The Core talks to it over USART2 with hardware flow
control. On the Core, a pure-MicroPython module gives the usual `socket` and `network` modules,
frozen into the firmware: `import socket` on the Core means "the Pico W's sockets".

The method is that of [Copper and Code](https://copper-and-code.github.io/copper-and-code/#evaluate):
one embedded engineer plans, reviews and tests on real hardware, and AI agents write most of the
code.

Before any code: a written plan in phases, each closed by a **gate** of measurable checks, and
a few design rules (R1 to R5, in [gates.md](gates.md)). The protocol was specified in
[link.md](link.md) before it was implemented, and names no chip (R5): what a companion cannot do is a missing capability, not another protocol.

## The gates, in numbers

| Gate | What had to be true | Measured |
|---|---|---|
| N0, can it work | A UART rate the real wires carry; the screen not slowed | 3 Mbaud, 10 MB each way with 0 errors; LVGL 50.0 vs 50.1 refreshes/s while receiving |
| N1, TCP client | `weather.py` unchanged; 100 HTTP requests; a pulled wire is an error, not a hang | Forecast shown; 0/100 errors; 265 KB/s download with the panel at 58.9 fps; `OSError(5)` 3.7 s after the wire was pulled, link back by itself |
| N2, servers | The photo frame's upload; Home Assistant finds the panel | 3 photos from a phone through the QR code, CRCs equal; HA found it via mDNS and stayed linked over an hour |
| N3, Bluetooth | Ctrl-C from the keyboard in the shell and the editor | 30/30, WiFi up throughout; F-keys and Alt sequences in one event each |

Then the "must keep working" list: without the Pico W the Core boots as before, the network
calls fail in 2 s with a clear error, the Ctrl-C suites pass 65/65, the panel keeps its
reference speed.

## What the bench taught

Most of the work was not in the code but in what the measurements showed:

- **The wiring.** The first wires were all one pin off; a scan that drove each STM32 pin in
  turn and read every Pico pin found it in a minute, and showed that one output had been
  shorted to ground. Since then every new wire is scanned, and 5 V and GND are
  metered before power.
- **A hang that looked like success.** With the data wire pulled, the application simply
  read nothing, forever. Rule R4 ("a lost companion is an `OSError`") made it a
  failing test; the keepalive was rewritten to never block.
- **The garbage collector on a 28 MB heap.** A 157 ms pause in the screen turned out to be a
  collection; another to be the test's own `gc.mem_alloc()`, which scans the allocation table
  (102 ms). The receive path was rewritten to allocate about twenty times less.
- **Bluetooth inquiry starves WiFi.** Measured in N0, and again in N3 when the gamepad dropped
  after every pairing request: inquiry now runs only when the user asks to pair.
- **A keyboard that wants its PIN late.** The log with timestamps showed the keyboard asking
  for its PIN 10-20 s after it was found; the user had typed it too early. The companion now
  signals the exact moment, and lights the Pico W's LED.
- **A wire nobody drives.** With the Pico W unplugged, the attention wire for Ctrl-C floated
  and the Core crashed at boot with false interrupts. Found by the "must keep working" check,
  fixed by arming the wire only while the companion answers and counting only real pulses.
- **A message sent once.** One evening the companion restarted, and the keyboard stayed off for
  82 minutes: the board was waiting for an announcement that is sent once, on a wire that can
  lose it. Since 0.7.0 the board asks again by itself, and the companion logs why it started.

## The result for the user

- Six jumper wires, and the Core has WiFi, a Bluetooth keyboard and a gamepad.
- The weather app, the photo frame and the Home Assistant panel run with their network code
  unchanged.
- The keyboard is the board's console from power-on: REPL, shell, vi, US and Italian layouts,
  and Ctrl-C that stops even a program stuck in a loop.
- In Copper and Code Studio, a Gamepad block gives the buttons to the visual editor's apps.
- `bt pair`, `bt forget`: devices are managed from the board itself.

## Honest limits

One TLS connection at a time, TLS 1.2, 12 built-in roots. Four sockets. One keyboard, one
gamepad and one mouse. Tried on one V1.3 with one Pico W, on jumper wires. There is no board of
its own yet, and one must carry a Pico W or an RM2 module: the Bluetooth stack's license from
Raspberry Pi covers only their hardware. Our code is MIT; the radio stack is under its owners'
licenses.

## Where to read more

[getting-started.md](getting-started.md) (do it), [companion.md](companion.md) (the reference),
[link.md](link.md) (the protocol), [gates.md](gates.md) (each gate with its open points),
`docs/log/` (six bench sessions, with what went wrong).
