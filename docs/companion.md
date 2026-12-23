# The companion: reference

For the STM32H7_CORE V1.3 and a Raspberry Pi Pico W. The first time, follow
[getting-started.md](getting-started.md); this page has the details. The numbers were measured
in December 2026 on one V1.3 with one Pico W, with releases up to 0.7.0. **The V1.0 has never been
tried with a companion**: the table has its pins, read from its schematic only.

## 1. Wiring

Four signal wires and ground; one more for Ctrl-C. Short jumpers (10-20 cm) carry 3 Mbaud with no
errors (gate N0: 10 MB each way, 0 CRC errors).

| Signal | Core pin | V1.3 header | V1.0 header (never tried) | Pico W GPIO | Pico W pin |
|---|---|---|---|---|---|
| Core TX -> Pico RX | PD5 (USART2_TX) | P2-36 | J2-47 | GP5 (UART1 RX) | 7 |
| Pico TX -> Core RX | PA3 (USART2_RX) | P1-16 | J2-52 | GP4 (UART1 TX) | 6 |
| Core RTS -> Pico CTS | PD4 (USART2_RTS) | P2-37 | J2-13 | GP6 (UART1 CTS) | 9 |
| Pico RTS -> Core CTS | PD3 (USART2_CTS) | P2-38 | J2-46 | GP7 (UART1 RTS) | 10 |
| Ground | GND | P2-1 or P2-3 | J2-1 | GND | 8 |
| Attention (Ctrl-C), optional | PG9 | P2-33 | J2-12 | GP8 | 11 |
| Keyboard layout switch, optional | - | - | - | GP21 to GND = IT | 27 |

- The V1.3 pins were checked with a meter. The V1.0 pins were not.
- Our first wiring had every wire one pin too close to the Pico W's USB end, and PD4 sat on a
  ground pin (pin 8). Pin 1 of the Pico W is GP0, at the USB end; check it before counting.
- **Are the wires right?** `tools/wirescan.py` drives each pin in turn and reads the other board.
  For the scan the Pico W runs `tools/wirescan-pico` in place of the companion, and the V1.3 is
  on its USB-serial adapter:

  ```bash
  cmake -S tools/wirescan-pico -B tools/wirescan-pico/build -G Ninja && ninja -C tools/wirescan-pico/build
  tools/pico_flash.sh tools/wirescan-pico/build/wirescan.uf2
  python3 tools/wirescan.py --pico /dev/ttyACM0 --stm /dev/ttyUSB0
  tools/pico_flash.sh companion/build/cclink.uf2      # the companion again
  ```
- V1.3: PD3 is also on the camera connector (`DCMI_D5`): free while no camera is fitted.
- The attention wire: the companion pulls it low for 2 ms when Ctrl-C is typed; the host
  raises `KeyboardInterrupt` even in a program that never reads input. The host arms it only
  while the companion answers, so a missing or unpowered Pico W cannot send false Ctrl-C.

## 2. Power

- **Tried:** each board on its own USB cable, no 5 V wire between them.
- **Tried since 2026-12-23:** a 5 V wire from the V1.3 to the Pico W's `VBUS` (pin 40), and **one**
  USB cable, the V1.3's or the Pico W's, **never both**. The two boards start together; WiFi is up in
  about 6 s. Pin 40 is the 5 V of the Pico W's own USB connector: with both cables in, the two USB
  ports of the computer are joined through that wire.
- **Not tried:** both boards from one external 5 V source (Core `VCC5` P2-2/P2-4, Pico W `VSYS`
  pin 39).
- With that wire, taking out the Pico W's USB cable does not switch it off, nor restart it.
- To keep both USB cables in, the wire goes to `VSYS` (pin 39) with a Schottky diode in series, as
  the Pico W's datasheet shows; never to `VSYS` without it. Not tried here.
- **Before power is applied to a new wiring, check 5 V and GND with a meter.**

## 3. Flashing

**The companion (Pico W).**

```bash
scripts/setup-deps.sh
cmake -S companion -B companion/build -G Ninja && ninja -C companion/build
tools/pico_flash.sh companion/build/cclink.uf2
```

`pico_flash.sh` sends the 1200-baud reset on the Pico W's USB serial port, so a Pico W already
running the companion goes to BOOTSEL by itself. The first time, hold BOOTSEL while plugging
the USB in. The companion logs to its USB serial port (`/dev/ttyACM0`), and keeps the last 8 KB for
the host to read (section 7). For the bench, `cmake -DCCLINK_TLS_DIAG=ON` adds a log line for a TLS stream that stops giving
the host its bytes (off by default: it also reports a connection that is simply idle), and
`-DCCLINK_KEY_DIAG=ON` logs every key typed **in clear**: do not type a password with it.

**The host (STM32H7_CORE).** In
[copper-and-code-mcu-boards](https://github.com/Copper-And-Code/copper-and-code-mcu-boards), with
this repository next to it as `copper-and-code-link`, or at `CCLINK_DIR`:

```bash
scripts/build.sh stm32 STM32H7_CORE V13LINK
scripts/stm32_uart_flash.py flash dist/STM32H7_CORE-V13LINK-<version>.hex --port /dev/ttyUSB0 --verify
```

`V13LINK` adds USART2 with RTS/CTS, leaves out the port's own `network` module, and freezes
`cclink`, `socket.py`, `network.py`, `ntptime` and the keyboard console. The flash tool writes
the internal flash only: `/flash` (QSPI) and `/sd` are untouched.

## 4. WiFi

Join once; the companion keeps the credentials in its own flash, not encrypted, and joins by
itself at every power-on: applications never need to hold the password.

```python
import network
w = network.WLAN(network.STA_IF)
w.active(True)
w.connect("my-network", "my-password")   # stored on the companion
while not w.isconnected():
    pass
print(w.ifconfig())
```

From then on `w.isconnected()` is already true at boot. If the network is not there at
power-on, or goes away later (a router restarting), the companion tries again by itself, every
5 s at first and then every minute; `w.disconnect()` stops it. `network.WLAN` gives `active`,
`connect`, `disconnect`, `isconnected`, `status`, `scan`, `ifconfig`, `config`;
`network.hostname()` sets the DHCP and mDNS name. To erase the stored network:

```python
from cclink import link
link.default().request(link.CH_WIFI, link.WIFI_FORGET)
```

## 5. Sockets

The usual MicroPython `socket` module, from the companion:

- `getaddrinfo`, `socket()` TCP and UDP, `connect`, `send`, `sendall`, `write`, `recv`,
  `recvfrom`, `sendto`, `read`, `readinto`, `readline`, `makefile`, `settimeout`,
  `setblocking`, `close`;
- servers: `bind`, `listen`, `accept`;
- `select.poll` and `asyncio` (`open_connection`, `start_server`) work on them;
- mDNS: `cclink.mdns.add_service(instance, "_http", "_tcp", port, txt)` announces a service
  (Home Assistant found an ESPHome-style panel this way).

Measured on the V1.3: download 265 KB/s, upload 182 KB/s, 100 HTTP requests in a row with no
error (39 ms each), the panel at 58 fps throughout.

**HTTPS.** TLS runs on the companion; the board sees plain bytes.
MicroPython's own calls work:

```python
import socket, ssl
s = socket.socket()
s.connect(socket.getaddrinfo("api.open-meteo.com", 443)[0][-1])
s = ssl.wrap_socket(s, server_hostname="api.open-meteo.com", cert_reqs=ssl.CERT_REQUIRED)
# or: ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); s = ctx.wrap_socket(s, server_hostname=...)
s.write(b"GET /v1/forecast?... HTTP/1.1\r\nHost: api.open-meteo.com\r\n\r\n")
```

- `ssl.SSLContext(PROTOCOL_TLS_CLIENT)` checks the certificate (as in MicroPython);
  `ssl.wrap_socket()` checks it only with `cert_reqs=ssl.CERT_REQUIRED` (MicroPython's legacy
  default is no check). A refused certificate raises `OSError(-9984)`, as MicroPython does.
- The companion trusts 12 root certificates built into its firmware: ISRG X1
  and X2 (Let's Encrypt), DigiCert Global G2 and G3, GlobalSign R3, GTS R1 and R4 (Google),
  Amazon Root CA 1, USERTrust RSA and ECC (Sectigo), SSL.com TLS RSA and ECC Root CA 2022
  (Cloudflare's certificates). They cover most public sites.
- Other roots: build a bundle with `tools/roots_bundle.py --out roots.bin a.pem b.pem ...`,
  copy it to the board and `cclink.tls.roots_put(open("roots.bin", "rb").read())`; it is kept
  in the companion's flash. `cclink.tls.roots_reset()` goes back to the built-in ones;
  `cclink.tls.info()` tells which are in use.
- The certificate dates need the clock: the companion takes it from `pool.ntp.org` once WiFi
  is up. Where NTP is blocked: `cclink.tls.time_set(seconds)`.
- `tls` is there too (`tls.SSLContext`), for code written for MicroPython 1.23 and later.

## 6. Keyboard and gamepad

With `V13LINK` the Bluetooth keyboard is the board's console from power-on: the REPL, the
shell, vi and edit read it, with F1-F12, Alt, Shift+Tab and Ctrl+arrows. If the companion is
not there at boot, the board prints

```
cclink: no companion on UART2 (yet): the Bluetooth keyboard starts when it answers
```

and goes on; the keyboard starts by itself when the companion comes up.

**Pairing, changing, forgetting** (the `bt` command; copy `host/bin/bt.py` to `/sd/bin` once):

```
bt                      list the connected keyboard and gamepad
bt pair 60              accept a new device for 60 s; put it in pairing mode
bt forget aa:bb:cc:dd:ee:ff
bt forget all
bt layout               US or IT
```

Without the shell, at the REPL: `import cclink.bt; cclink.bt.main(["pair", "60"])`.

Some keyboards ask a legacy PIN (ours does): after its CONNECT button, type `0000` and Enter on
it; the Pico W's LED is on while the PIN is wanted. Repeat every few seconds until `bt` says
"paired". To change keyboard: `bt forget` the old one, then `bt pair` the new one. Stored
devices reconnect by themselves when they wake (a gamepad: its Start button).

**In an application:**

```python
from cclink import input
input.enable(keys=True, pad=True)      # next to the boot console
def loop():
    input.poll()                        # once a frame, if the app uses no sockets
    k = input.keys()                    # (modifiers, usages held)
    p = input.pad()                     # (dpad, buttons, misc, x, y, rx, ry, brake, throttle) or None
```

`input.on_keys`, `on_pad`, `on_device` and `on_pairing` take callbacks. The Studio's Gamepad
block uses this path.

**Mouse.** Pair it with `bt pair 60` like a keyboard. With `display_driver`
it is a second pointer next to the touch panel in every application: an arrow appears at the
first move, the left button presses (click, drag, long press), the wheel scrolls the list or
panel under the cursor. An application can also read it:

```python
from cclink import input
x, y, buttons = input.mouse()   # buttons: bit 0 left, 1 right, 2 middle, 3 back, 4 forward
steps = input.wheel()           # wheel steps since the last call
input.on_mouse = lambda dx, dy, wheel, buttons: ...
```

Tried with a ProtoArc EM01 NL (Bluetooth LE). Mice with only a USB receiver (2.4 GHz) are
not Bluetooth and cannot be used.

## 7. No companion, a lost one, another release

**No companion.** The host starts as before: the warning above, the REPL, the shell, every
example. `socket.getaddrinfo`, `socket.connect` and `network.WLAN().isconnected()` raise
`OSError(110)` after 2 s; nothing hangs.

**A lost one.** If the link is lost during a transfer the application gets `OSError(5)` (EIO)
within about 5 s. The host then looks for the companion after 1, 2 and 4 seconds and every 5
seconds after that, without waiting for it: the program and the screen go on. When the companion
is back, so are the keyboard, the gamepad and the mouse, the host name and the mDNS services. The
sockets are not: the program opens them again. It is the console (V13LINK's, from power-on), the
mouse pointer or a socket that is being read that keeps this going; a program with none of them
calls `input.poll()` or `link.default().keepalive()` now and then.

(New in 0.7.0. Before, the host waited for the companion to announce itself, once: on 2026-12-04
that message was not received and the keyboard stayed off for 82 minutes. The lost message is
tested with the simulator. On the boards the companion was restarted 23 times with the V1.3 on, and
the link came back every time. A power cut of the Pico W alone was not tried with this release.)

**Why did it restart?** The companion says so in the first line of its log:

```python
from cclink import link
print(link.default().log().decode())   # what was not read yet; each line starts with the uptime in ms
```

`power on, or a dip of the power`, `restarted by the RUN pin`, `restarted by the debug port` or
`restarted by software (picotool or a new firmware)`. The registers follow, for who wants them.

**Another release.** The companion's firmware and V13LINK are written separately, so they can
differ. At boot, and with `bt`, the board says so in one line:

| Companion and board | What happens |
|---|---|
| 0.7.0 and 0.7.1 | nothing to say |
| 0.6.2 and 0.7.0 | they work together; `cclink: the companion has cclink 0.6.2, this board cclink 0.7.0: ...` |
| another link protocol | the board starts and works, with no network, keyboard or mouse; the line says why; `socket` and `network` raise `OSError(93)` |

`link.default().note()` gives the line to a program, or `None`. The rules are in
[link.md](link.md), section 4, "Releases".

## 8. Limits

- **One TLS connection at a time** (each takes about 40 KB of the Pico W's memory); a second
  gives `ENOMEM`. TLS 1.2, client only: no TLS server, no client certificates, and `cadata`
  of `wrap_socket` is refused (the roots are the companion's).
- **During a TLS handshake the companion sends nothing to the host**, not even the answer to
  a `PING`. Measured with api.open-meteo.com: no frame for 4.8 to 4.9 s of a handshake of
  4.9 s (handshakes take from 2.6 s, www.google.com, to 4.9 s). The program that asked waits
  in `wrap_socket`; the host module knows and does not take the silence for a lost companion.
- **4 sockets** at once (TCP and UDP together); a fifth gives `EMFILE`.
- Station mode only: no access point (`AP_IF` gives `EOPNOTSUPP`), no static addresses.
- IPv4 only.
- **Pairing slows WiFi**: the Bluetooth inquiry runs only during `bt pair`, and a stored device
  does not reconnect while it runs. Pair, then stop.
- **One keyboard, one gamepad and one mouse** at a time. No Bluetooth audio, no other BLE
  peripherals. The mouse's speed is fixed (`input.MOUSE_SPEED`, a simple doubling for fast
  moves).
- `bt` lists the connected devices only; the stored but sleeping ones are not listed.
- The host's send path allocates memory (about 50 B per byte sent): a long upload triggers a
  garbage collection on the 26 MB heap (65-150 ms) every 30 s or so.
- The firmware of the companion is updated from its own USB, not from the host.
- Tried on one V1.3 with one Pico W only. The license of the radio stack ties the firmware to
  Raspberry Pi's hardware ([README](../README.md#license)).
