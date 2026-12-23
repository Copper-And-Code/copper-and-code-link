# Getting started

From the parts on the table to WiFi and a Bluetooth keyboard on an STM32H7_CORE V1.3. Allow an
afternoon the first time, most of it for the wires.

**Experimental: tried on one V1.3 with one Pico W.** The STM32H7_CORE V1.0 has the signals on
other pins and **has never been tried** with a companion: this guide is not for it.

| Step | On our bench |
|---|---|
| Wires, power, the four link tests, WiFi, keyboard, mouse | done, last with release 0.7.0 (2026-12-23) |
| Writing the V1.3 over its serial port | done |
| Writing the V1.3 over USB (DFU) | not done; done on the V1.0 |
| Hours without touching anything | 4, with release 0.7.0: no error, no restart |

## 1. What you need

- An **STM32H7_CORE V1.3**. A display is not needed for this guide.
- A **Raspberry Pi Pico W**. Boards of other makers with an RP2040 and another radio (an ESP8266,
  for example) do not work, and the license of the radio's software is for Raspberry Pi's
  hardware only ([README](../README.md#license)).
- **6 jumper wires of 10 to 20 cm**, one more for Ctrl-C. Longer ones have not been tried.
- **A multimeter.**
- Two USB cables that carry data, one for each board.
- A computer. The commands here are for Linux.
- A Bluetooth keyboard, for section 8. One with its own USB receiver is not a Bluetooth keyboard.

## 2. The wires

With **both boards unplugged**:

| From the V1.3 | Pin on its header | To the Pico W | Pin |
|---|---|---|---|
| PD5 | P2-36 | GP5 | 7 |
| PA3 | P1-16 | GP4 | 6 |
| PD4 | P2-37 | GP6 | 9 |
| PD3 | P2-38 | GP7 | 10 |
| GND | P2-1 or P2-3 | GND | 8 |
| PG9 (for Ctrl-C, optional) | P2-33 | GP8 | 11 |

- **Pin 1 of the Pico W is at the end with the USB connector.** Count from there. Our first
  wiring was one pin off on every wire, and it had an output on a ground pin.
- PD3 is also on the camera connector: no camera while the Link is connected.
- **No 5 V or 3.3 V wire between the boards.**

With the meter, still unplugged: GND to GND reads zero ohms, and no signal wire reads zero ohms
to GND. If something does not work later, `tools/wirescan.py` finds the wire that is open or
swapped ([companion.md](companion.md#1-wiring)).

## 3. Power

Each board on its own USB cable. Only GND is shared.

Do not feed the Pico W from the V1.3 while its own USB cable is plugged in: the two supplies would
push against each other. One supply for both boards is in [companion.md](companion.md#2-power).

## 4. Write the Pico W

You need `cclink.uf2`, built from the sources. Our releases do not carry it: the terms of its radio
stack do not say whether the built file may be offered for download
([licenses/README.md](../licenses/README.md), question 1). With CMake, Ninja, git and
`arm-none-eabi-gcc` installed, in this repository:

```bash
scripts/setup-deps.sh
cmake -S companion -B companion/build -G Ninja && ninja -C companion/build
ls companion/build/cclink.uf2
```

1. Hold the **BOOTSEL** button of the Pico W, plug in its USB cable, release the button.
2. A drive named `RPI-RP2` appears. Copy `cclink.uf2` onto it. The drive goes away: done.

The Pico W now has a serial port, `/dev/ttyACM0` if nothing else uses the name. It carries only
the companion's log.

## 5. Write the V1.3

The V1.3 needs the firmware `V13LINK`. The normal `V13` one knows nothing of the companion.
Take the image of the **same release** as the companion's, or build it with the two
repositories next to each other:

```bash
git clone https://github.com/Copper-And-Code/copper-and-code-mcu-boards.git
cd copper-and-code-mcu-boards
CCLINK_DIR=/path/to/copper-and-code-link scripts/build.sh stm32 STM32H7_CORE V13LINK
ls dist/STM32H7_CORE-V13LINK-*          # .dfu and .hex
```

- **Over a USB-serial adapter** on UART1 (PA9 is the board's TX, PA10 its RX), with the
  adapter's DTR on BOOT0 and RTS on NRST. This is how our V1.3 is written, in about 3 minutes:

  ```bash
  scripts/stm32_uart_flash.py flash dist/STM32H7_CORE-V13LINK-<version>.hex --port /dev/ttyUSB0 --verify
  ```

- **Over the board's own USB**, with `dfu-util`: the steps are in the boards repository,
  [docs/flash-dfu.md](https://github.com/Copper-And-Code/copper-and-code-mcu-boards/blob/main/docs/flash-dfu.md).
  We have not written a V1.3 this way.

Both write the internal flash only. Your files in `/flash` and on the SD card stay, if `/flash`
was made by MicroPython: when the chip holds the data of another firmware, MicroPython makes
a new, empty file system at its first start.

## 6. First check

Open the V1.3's REPL at 115200 baud, on the same serial port or on the board's own USB, and
reset the board:

- **no line about `cclink`** before the prompt: the companion has answered;
- `cclink: no companion on UART2 (yet): ...`: it has not. The board works all the same. If the
  Pico W was only slower to start, the link comes up by itself within seconds.

Then ask the companion who it is:

```python
>>> from cclink import link
>>> link.default().hello()["firmware"]
'cclink 0.7.0'
>>> link.default().ping()          # milliseconds
2
```

## 7. First WiFi

2.4 GHz networks only. The network name and the password are typed once:

```python
>>> import network
>>> w = network.WLAN(network.STA_IF)
>>> w.active(True)
>>> w.connect("my-network", "my-password")
>>> w.isconnected()                # again after some seconds, until it says True
True
>>> w.ifconfig()[0]
'192.168.1.50'
```

**The companion keeps the password in its flash, not encrypted**, and joins by itself at every
start: programs do not need to hold it, but whoever has the Pico W in hand can read it.

A first page, over HTTPS with the certificate checked:

```python
import socket, ssl
s = socket.socket()
s.connect(socket.getaddrinfo("example.com", 443)[0][-1])
s = ssl.wrap_socket(s, server_hostname="example.com", cert_reqs=ssl.CERT_REQUIRED)
s.write(b"GET / HTTP/1.0\r\nHost: example.com\r\n\r\n")
print(s.readline())                # b'HTTP/1.1 200 OK\r\n'
s.close()
```

The TLS handshake takes 2 to 5 seconds. The companion takes the time from the Internet just
after the WiFi is up; with no clock yet, a certificate is refused.

To make the companion forget the network, before you give the Pico W away for example:

```python
>>> link.default().request(link.CH_WIFI, link.WIFI_FORGET)
```

## 8. First keyboard

At the REPL of the V1.3:

```python
>>> import cclink.bt
>>> cclink.bt.main(["pair", "60"])
```

1. Put the keyboard in pairing mode within the 60 seconds.
2. Some keyboards want a PIN. When the screen says `keyboard asks a PIN`, and the Pico W's LED
   is on, type `0000` and Enter **on the Bluetooth keyboard**.
3. `bt: paired`, and the keyboard is in the list. What you type on it now goes to the REPL.

From now on it connects by itself when you press a key, also after a power-off. A gamepad and
a mouse are paired the same way. `cclink.bt.main([])` lists what is connected, and
`cclink.bt.main(["forget", "all"])` forgets every device.

The layout is US. For the Italian one, connect GP21 of the Pico W (pin 27) to GND before it is
powered. WiFi is slow while pairing is on, and only then.

## 9. When something goes wrong

| What you see | What to look at |
|---|---|
| `no companion on UART2 (yet)`, and it stays so | Is the Pico W powered? Is its serial port there? Then the wires: `tools/wirescan.py`. |
| `OSError: [Errno 110] ETIMEDOUT` from `socket` or `network` | The same: the companion does not answer. |
| `OSError: [Errno 5] EIO` in a program that was working | The link was lost: a wire, or the Pico W restarted. It comes back by itself; the program opens its sockets again. |
| `the companion has cclink 0.6.2, this board cclink 0.7.0: they work together, but ...` | Two releases. It goes on; write the same one on both when you can. |
| `the companion (...) speaks link protocol ...: no network, keyboard or mouse until both have the same release` | Two releases that do not understand each other. The board works, without the companion. Write the same release on both. |
| `isconnected()` stays `False` | Network name and password; 2.4 GHz. `w.scan()` says what the companion sees. |
| `OSError(-9984)` from `ssl` | The certificate is refused: its root is not among the 12 built in, or there is no clock yet ([companion.md](companion.md#5-sockets)). |
| The keyboard does not pair | One that is paired with a phone or a PC nearby may answer to that. Make the companion forget it and pair again. |

What the companion has to say, through the link. The first line after a start gives the
release and why it started; the number is its uptime in milliseconds:

```python
>>> print(link.default().log().decode())
12 cclink 0.7.0: starting: power on, or a dip of the power (chip_reset ..., watchdog ...)
...
```

## 10. Limits

One keyboard, one gamepad and one mouse; 4 sockets; one TLS connection at a time; no access
point; IPv4 only. All of them are in [companion.md](companion.md#8-limits).
