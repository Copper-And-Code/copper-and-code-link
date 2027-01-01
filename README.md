# Copper and Code Link

WiFi and Bluetooth for a microcontroller board that has neither, through a second small board
on one of its UARTs. The companion is a **Raspberry Pi Pico W**; the board is the
**STM32H7_CORE V1.3** (STM32H743), with MicroPython and LVGL.

> **Experimental.** Tried on one V1.3 with one Pico W, wired by hand. The V1.0 of the
> STM32H7_CORE has the signals on other pins and **has never been tried**. Release 0.7.0 passed
> its tests on those two boards on 2026-12-23, four hours without anybody among them.

```
 board (MicroPython + LVGL)                      companion (Pico W)
 import socket, network  ─┐                      lwIP, CYW43 WiFi, mDNS
 cclink module       <─── UART 3 Mbaud, RTS/CTS, frames ───>  link firmware
 REPL, shell, apps  <──── keys, gamepad, mouse ────  Bluetooth (Bluepad32, BTstack)
                    <──── attention wire (Ctrl-C) ──
```

**Start here: [docs/getting-started.md](docs/getting-started.md)**, from the parts to the first
WiFi and the first keyboard.

## What it does

- **The same programs.** `import socket` and `import network` give the companion's network, as
  they give the board's own WiFi on an ESP32. `ssl` works too: TLS runs on the companion, with
  12 root certificates built in.
- **The screen does not pay.** LVGL's refreshes and the panel's 58 fps did not change during a
  download at 265 KB/s.
- **A lost companion is an error, not a hang.** Pull a wire during a transfer and the program
  gets an `OSError`; put it back and the link comes back by itself.
- **Bluetooth keyboard, gamepad and mouse.** The keyboard is the board's console from power-on,
  US or Italian, and its Ctrl-C stops a busy program. The mouse is a pointer in every LVGL
  application.
- **Without a companion, on an ESP32-S3** (`host/blehid`): Bluetooth LE mice, keyboards and
  gamepads on the board's own radio, with the same calls. Tried on the ESP32-4848S040 with one
  mouse; the keyboard's text only with simulated reports.

What it does not do: access point, more than 4 sockets or one TLS connection at a time, IPv6,
Bluetooth audio. The whole list: [docs/companion.md](docs/companion.md#8-limits).

## Contents

| Path | What |
|---|---|
| [docs/getting-started.md](docs/getting-started.md) | From the parts to the first WiFi and the first keyboard. |
| [docs/companion.md](docs/companion.md) | The reference: wiring, network, input, releases, limits. |
| [docs/link.md](docs/link.md) | The link protocol: frames, channels, messages. It names no chip. |
| [docs/gates.md](docs/gates.md), [docs/case-study.md](docs/case-study.md) | What was measured, and how it was built. |
| `docs/log/` | Six bench sessions, with the numbers. |
| `companion/` | The Pico W's firmware (Pico SDK, C). |
| `host/cclink/`, `host/app/`, `host/boot/` | The board's side: the link, `socket`, `network`, `ssl`, input, the console from power-on. |
| `host/blehid/` | Bluetooth LE input on an ESP32, with no companion. |
| `sim/companion_sim.py` | The companion as a PC program, for tests without hardware. |
| `tests/` | `run.sh` (on a PC) and the bench tests (`*_v13.py`, `*_esp32.py`). |
| `tools/` | `pico_flash.sh`, `wirescan.py` (are the wires right?), `roots_bundle.py`, `licenses.py`. |
| `licenses/` | The licenses of what the Pico W's firmware holds. |

The firmware of the boards is in
[copper-and-code-mcu-boards](https://github.com/Copper-And-Code/copper-and-code-mcu-boards):
its variant `V13LINK` freezes `host/` of this repository into the V1.3's image. Built on
[omnipython-lvgl](https://github.com/PyDevices/omnipython-lvgl).

## Build and test

```bash
scripts/setup-deps.sh        # third_party/: the Pico SDK 2.3.0 and Bluepad32, at pinned commits
cmake -S companion -B companion/build -G Ninja && ninja -C companion/build
tests/run.sh                 # about 40 s, no hardware
```

- The companion needs CMake, Ninja and `arm-none-eabi-gcc` (built here with 13.2). The same
  sources and compiler give the same `cclink.uf2`, byte for byte.
- `tests/run.sh` needs Python 3 and a MicroPython 1.29 for the PC: set `MPY` to its binary and
  `MPYLIB` to the `extmod/` directory of its sources.

## License

**Our code is MIT** ([LICENSE](LICENSE)), with `SPDX-License-Identifier: MIT` in every file we
wrote. **The Pico W's firmware as a whole is not**, and it is not entirely open source: the
radio stack is under its owners' terms.

| In the companion's `.uf2` | License |
|---|---|
| Our code (`companion/src`) | MIT |
| Pico SDK, lwIP | BSD-3-Clause |
| TinyUSB | MIT |
| Mbed TLS | Apache-2.0 |
| Bluepad32 | Apache-2.0; three of its files, made from BTstack's examples, are under BlueKitchen's terms (not for commercial use) |
| BTstack (BlueKitchen) | the SDK's `LICENSE.RP`: only with Raspberry Pi's Pico W, Pico WH, Pico 2 W, Pico 2 WH, RM2 and products made with them; elsewhere not for commercial use |
| CYW43 driver (George Robotics) | `LICENSE.RP`: only with Raspberry Pi's chips; elsewhere not for commercial use |
| The radio chip's own firmware | a binary, with no license text of its own |

So the companion's firmware runs on a Raspberry Pi Pico W, and not on another maker's board
with the same chips. The whole list, the texts and **what we could not settle by reading them**
are in [licenses/README.md](licenses/README.md). This is what we read, not legal advice.

- `companion/src/repl_input.c` (the keyboard translation) comes from `bt-usb-gamepad-bridge`,
  an earlier project of the same author, MIT, not published.
- The two headers in `companion/bt/` come from Bluepad32's Pico W example, the first one from
  the Pico SDK's examples before that.
- The patch in `patches/bluepad32/` is under the license of the file it changes, Apache-2.0.
- The host's modules (`host/`) are MIT and hold nothing of others.

"Raspberry Pi" and "Pico" are not part of this project's name.

> A personal, experimental project for makers. Its author works at STMicroelectronics,
> which makes one of the chips used here, the STM32H743; the project is not part of that
> work and uses public documentation only. It is not sponsored or endorsed by ST or by any
> other manufacturer of the boards and chips named here; their names only identify the hardware.
>
> It is not affiliated with or endorsed by MicroPython, LVGL, PyDevices, Raspberry Pi,
> BlueKitchen or Bluepad32, whose names belong to their owners.
