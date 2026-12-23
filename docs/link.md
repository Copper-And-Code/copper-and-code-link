# Link protocol, version 1

Status: **protocol 1, as release 0.7.0 implements it** on both sides (2026-12-23). A number in
brackets, (0.4) or (draft 0.4), is the draft of this document that brought a message or a rule,
not a release of the firmware. Draft 0.9 is the last one: a link that comes back by itself and
two releases that meet (section 4, "A lost link" and "Releases").
Nothing here names a chip: what a companion cannot do is a missing capability (R5).

The link joins a **host** (a board running MicroPython, for example the STM32H7_CORE) to a
**companion** (a board with a radio, for example a Pico W). The host asks, the companion
answers and reports what happens on its side.

## 1. Physical layer

- UART, 8 data bits, no parity, 1 stop bit, **hardware flow control RTS/CTS on both sides**.
- Default rate **3 000 000 baud** (gate N0: 10 MB each way without errors on 10-20 cm jumper
  wires). Both sides are configured with the same rate; there is no auto-baud in version 1.
  A wrong rate shows as `HELLO` timing out.
- Optional wires, not needed by version 1: attention (companion to host, active low, for
  Ctrl-C from the keyboard while the host is busy) and reset (host to companion RUN pin).
- The companion's debug output never travels on the link.

## 2. Frames

On the wire every frame is COBS-encoded and followed by one `0x00` byte. `0x00` never appears
inside an encoded frame, so a receiver that loses sync drops bytes up to the next `0x00`.

Decoded frame, all integers little endian:

| Offset | Size | Field | |
|---|---|---|---|
| 0 | 1 | `kind` | 0 request, 1 reply, 2 event; other values: drop the frame |
| 1 | 1 | `chan` | channel, section 3 |
| 2 | 1 | `seq` | request: sender's counter; reply: the request's `seq`; event: sender's counter |
| 3 | 1 | `op` | message code, section 5 |
| 4 | 2 | `len` | payload length, at most `max_payload` from `HELLO` |
| 6 | `len` | payload | |
| 6+`len` | 4 | `crc` | CRC-32 (IEEE 802.3, as `binascii.crc32` and zlib) over bytes 0 .. 5+`len` |

A frame whose CRC, length or kind is wrong is dropped and counted (`STATS`). Nothing is sent
back for it: the request times out on the host, or the data gap is seen by its sequence
number (section 4).

Before `HELLO` has been answered, `max_payload` is 256.

## 3. Channels

| `chan` | Use |
|---|---|
| 0 | system: `HELLO`, `PING`, `STATS`, `LOG_LEVEL` |
| 1 | WiFi: credentials, join, scan, status |
| 2 | names: DNS, mDNS responder (0.5) |
| 3 | Bluetooth input (phase N3) |
| 4 | TLS: root certificates and the clock (0.7, phase N4) |
| 16 + n | socket n, n = 0 .. `max_sockets` - 1 |

## 4. Rules

- **Requests and replies.** Every request gets exactly one reply on the same channel with the
  same `seq` and `op`, unless one of the two is lost on the wire. The reply payload starts with a signed 16-bit `err`: 0 for success,
  otherwise a positive errno value (section 6), followed by the result fields on success.
- **Timeouts (R4).** The host gives every request a timeout (default 2 s; `CONNECT` and
  `JOIN` take theirs from the call). On timeout the call raises `OSError(ETIMEDOUT)`. After
  three timeouts in a row the host marks the link down: every open socket raises
  `OSError(EIO)` and the next call starts with `HELLO`.
- **Outstanding requests.** The host may have several requests in flight, at most one per
  channel; on channel 0 a second one, its keepalive's, may be there next to the program's. The companion answers channels independently, so a slow `CONNECT` does not stall
  the keyboard.
- **Events** need no answer. The companion sends events on any channel; the host sends
  events only on socket channels (`SEND`, `CREDIT`). Each side's events carry their own `seq`
  counter per channel; a gap is
  logged by the host, and on a socket channel it closes the socket (below).
- **Socket data and credit.** Data never relies on RTS/CTS alone, so one busy socket cannot
  stall the others, and no data frame waits for an answer (draft 0.3: in 0.2 `SEND` and
  `CREDIT` were requests, which held the link idle for a round trip per block: 100 KB/s on
  the simulator). Both directions use **events and cumulative counters**:
  - host to companion: `SEND` **events** from the host, each at most `max_payload` bytes. The
    companion's `OPEN` reply gives the send window W. The host keeps `sent`, the bytes sent
    since `OPEN`; the companion reports `taken`, the bytes it has passed to its TCP stack, in
    `WINDOW` events. The host may send while `sent - taken < W`.
  - companion to host: `DATA` events. The host gives a receive window R in its `OPEN` request
    and reports `read`, the bytes the application has consumed since `OPEN`, in `CREDIT`
    **events**. The companion may send while `sent - read < R`; it keeps the rest in its
    stack, so TCP's own window slows the peer.
  - counters are cumulative (u32, wrapping), so a lost `CREDIT` or `WINDOW` is repaired by
    the next one. Each side sends one when the other side's room has grown by a quarter of
    the window, and when its own reading or sending has gone idle.
  - the host says its `CREDIT` again once a second while a connected TCP socket has nothing
    to read, whether the application waits in a read or only polls the socket (`select`,
    asyncio). A `CREDIT` lost when the companion already waits for it would otherwise stop
    the stream for ever: nothing else would send it again.
  - a gap in the `seq` of the events on a socket channel means lost data: the side that sees
    it closes the socket. The host's application gets `OSError(ECONNRESET)`; the companion
    sends `CLOSED` with `ECONNRESET`. Data is never silently lost.
- **Servers (0.5).** A TCP socket that is bound and listening collects incoming connections
  on the companion, at most `backlog` of them. The companion reports how many are waiting in
  a `PENDING` event on the listening channel each time the number changes. Channels are
  always chosen by the host: it takes a waiting connection with an `ACCEPT` request on the
  listening channel that names a free channel n and its receive window, as `OPEN` does. Until
  then the companion keeps what the peer sends (TCP's window slows the peer). A connection
  that the peer closes while it waits is still handed over, and its `CLOSED` follows.
- **Datagrams (0.5).** A UDP socket carries one datagram per frame: `SENDTO` events from the
  host, `DATAGRAM` events from the companion, each with the peer's `addr` before the bytes.
  The windows of section 4 count a datagram as its length **plus 9** (the `addr` and a u16
  length), so that the host can keep received datagrams in a fixed ring of exactly R bytes:
  u16 length, `addr`, bytes. A datagram longer than `max_payload` - 7 is refused when sent
  (`EMSGSIZE`) and dropped when received; a datagram the host has no room for is dropped
  (UDP may lose datagrams; TCP data is never dropped).
- **`HELLO` resets.** A `HELLO` request (host) or a `HELLO` event (companion after it starts)
  closes every socket on both sides, clears every window and removes the mDNS services the
  host registered (the host registers them again). WiFi and the host name stay as they are.
- **A lost link (0.9).** The companion's `HELLO` event is one frame, sent once, and can be lost;
  so can a request or its reply. The host finds the companion again without it:
  - after 1.5 s with no frame from the companion the host asks for its `STATS`; if no frame at
    all comes in the next 3 s, the link is down;
  - while the link is down the host sends `HELLO` again after 1, 2 and 4 s, then every 5 s, for
    as long as it takes. It waits for nothing, and sends nothing while the companion holds CTS
    (or is not there: the pin has a pull-up);
  - an uptime in `STATS` that has grown less than the time gone by means that the companion has
    restarted without the host seeing it: the link is down, and `HELLO` goes out at once;
  - a `HELLO` reply that nobody waits for, or that comes late, counts as the event: whoever
    asked, the companion has just been reset;
  - what the host asks again after a `HELLO` (`INPUT_MODE`, the host name, the mDNS services)
    and gets no answer to is a link that has not come back: from `HELLO` again.
- **Releases (0.9).** `HELLO` carries the protocol number and the firmware's name and release.
  - The same protocol number: the two work together, whatever their releases. What one of them
    lacks is a missing capability bit or `EOPNOTSUPP`. When the first two numbers of the
    releases differ (0.6.2 and 0.7.0) the host has a line to show, and goes on.
  - Another protocol number: the companion answers `HELLO` all the same. The host sends nothing
    else, raises `OSError(EPROTONOSUPPORT)` (93) with both releases in the text, and keeps
    asking as for a lost link, so the right firmware is taken when it comes.
  - In every version of the protocol the first field of `HELLO`, both ways, is the u16 protocol
    number; a reader looks at it before the rest.
- **Why CRC-32:** both sides compute it in C (`binascii.crc32` on the host, a table on the
  companion); a CRC-16 in Python costs a loop per byte, too slow for 3 Mbaud.
- **Secrets.** Credentials travel host to companion only, in `WIFI_SET`. No reply, event, log
  line or `STATS` field contains a password; the companion may report its length. What is typed on
  the keyboard goes to the host in `TEXT` and `KEYS` and is not logged (a bench build with
  `-DCCLINK_KEY_DIAG=ON` does log it).

## 5. Messages of version 1 (phase N1)

`str` is a length byte followed by UTF-8 bytes (at most 255). `addr` is 1 byte family (4 or
6), then 4 or 16 bytes of address, then a 16-bit port.

### System, channel 0

| op | Name | Request payload | Reply payload after `err` |
|---|---|---|---|
| 0x01 | `HELLO` | u16 protocol version (1), u16 host `max_payload`, `str` the host's release (0.9; a host before it sends none) | u16 protocol version, u16 `max_payload`, u8 `max_sockets`, u32 capabilities (below), `str` firmware, `str` board |
| 0x02 | `PING` | any bytes | the same bytes |
| 0x03 | `STATS` | - | u32 frames rx, frames tx, CRC errors, COBS errors, dropped, uptime ms; then (0.4) u32 free heap, lwIP heap used, lwIP heap max, TCP PCBs used, pbufs used. A reader takes the fields it knows and ignores the rest. |
| 0x04 | `LOG_LEVEL` | u8 level | - |
| 0x05 | `LOG_READ` (0.6, bench) | - | up to 512 bytes of the companion's debug log not yet read (an 8 KB ring; empty: none). Its first line after a start says the release and why the board started: power, RUN pin, debug port or software (0.9). The log never holds secrets (lengths only). |
| 0x06 | `ATTN_TEST` (0.6, bench) | u8 1: then a 2 ms pulse on the attention wire | u8 the level the companion reads on the wire before the pulse |

The companion also sends `HELLO` (op 0x01) as an **event** when it starts, with the reply's
fields and no `err`.

Capability bits in `HELLO`: 0 WiFi station, 1 WiFi access point, 2 TCP client, 3 TCP server,
4 UDP, 5 DNS, 6 mDNS, 7 TLS client, 8 Bluetooth keyboard, 9 Bluetooth gamepad, 10 stored
WiFi credentials, 11 attention wire, 12 Bluetooth mouse. A request for something not in the list gets
`EOPNOTSUPP`.

### WiFi, channel 1

| op | Name | Request | Reply after `err` |
|---|---|---|---|
| 0x10 | `WIFI_SET` | `str` ssid, `str` password, u8 store (1: keep across restarts) | - |
| 0x11 | `WIFI_JOIN` | u16 timeout s (0: the default) | - (answers at once; the result comes as `WIFI_STATE` events) |
| 0x12 | `WIFI_LEAVE` | - | - |
| 0x13 | `WIFI_STATUS` | - | u8 state (0 down, 1 joining, 2 no IP, 3 up, 4 failed, 5 no network, 6 bad auth), i8 RSSI, `addr` IP (port 0), `addr` netmask, `addr` gateway, `addr` DNS, `str` SSID |
| 0x14 | `WIFI_SCAN` | - | u8 count, then per network: `str` SSID, 6 bytes BSSID, u8 channel, i8 RSSI, u8 security, u8 hidden (the fields of MicroPython's `WLAN.scan()`) |
| 0x15 | `WIFI_FORGET` | - | - (erases stored credentials) |
| 0x18 | event `WIFI_STATE` | | u8 state, as in `WIFI_STATUS` |

**Staying joined** (0.8). While the companion has a network to be on (the stored one at power-on,
or the last `WIFI_JOIN`), a failed join or a lost network is tried again by itself: after 5 s,
then the wait doubles up to 60 s. A join has failed when it says so for 3 s (the chip tries again
by itself in the first seconds), or after its timeout. Each try is seen as `WIFI_STATE` events. `WIFI_LEAVE` and
`WIFI_FORGET` stop it until the next `WIFI_JOIN`.

**Scanning** (0.9). A scan asked for while the companion is joining a network waits for the join,
7 s at most, then goes on for 6 s at most (0.7 s as a rule): the reply comes within about 13 s, and the host waits
15 s. A scan that does not end gets `ETIMEDOUT`, and the next one can start at once. A second
`WIFI_SCAN` while one is on (the host was restarted) takes the reply of that one. (Before, the scan
broke off in the chip and was "on" for ever: later scans got `EALREADY` and the companion did not
join again until it was restarted. It happened when both boards were switched on together and the
application started with a scan.)

### Names, channel 2

| op | Name | Request | Reply after `err` |
|---|---|---|---|
| 0x20 | `RESOLVE` | `str` host name, u16 timeout ms | `addr` (port 0) |
| 0x21 | `HOSTNAME` | `str` name (empty: only read it) | `str` the name in use |
| 0x22 | `MDNS_ADD` | `str` instance, `str` service (`_http`), u8 protocol (0 UDP, 1 TCP), u16 port, u8 count, then count × `str` TXT item (`key=value`) | u8 id |
| 0x23 | `MDNS_DEL` | u8 id | - |

`HOSTNAME` (0.5) sets the name used by DHCP (from the next join) and by the mDNS responder,
which answers `name.local` and the services of `MDNS_ADD` while WiFi is up. The companion
starts with a name of its own, `cclink-` and the last three bytes of its MAC address in hex.
At most 4 services; the TXT items of one service together at most 255 bytes.

### Sockets, channel 16 + n

The host picks a free n. A request on the channel of a socket that is not open gets `EBADF`.

| op | Name | Request | Reply after `err` |
|---|---|---|---|
| 0x30 | `OPEN` | u8 type (1 TCP, 2 UDP), u32 receive window | u32 send window |
| 0x31 | `CONNECT` | `addr`, u16 timeout ms | - (answers when connected or failed) |
| 0x32 | event `SEND` (host) | bytes | - |
| 0x33 | event `CREDIT` (host) | u32 `read`: bytes consumed by the application since `OPEN` | - |
| 0x34 | `CLOSE` | - | - |
| 0x35 | `SETOPT` | u8 option (1 keepalive, 2 no delay, 3 broadcast), u32 value | - |
| 0x36 | `BIND` | `addr` (0.0.0.0: any; port 0: any free port) | `addr` bound (the port given by the stack) |
| 0x37 | `LISTEN` | u8 backlog (1 .. `max_sockets`) | - |
| 0x3C | `ACCEPT` | u8 n (a free socket channel, 16 + n), u32 receive window of the new socket | u32 send window, `addr` of the peer |
| 0x3D | event `SENDTO` (host) | `addr`, bytes | - |
| 0x38 | event `DATA` | | bytes |
| 0x39 | event `CLOSED` | | i16 errno (0: closed by the peer, orderly) |
| 0x3A | event `PENDING` | | u8 connections waiting on this listening socket |
| 0x3B | event `WINDOW` | | u32 `taken`: bytes passed to the TCP stack since `OPEN` |
| 0x3E | event `DATAGRAM` | | `addr` of the sender, bytes |
| 0x3F | `TLS_START` (0.7) | `str` server name, u8 flags (bit 0: verify the certificate), u16 timeout ms | - (answers when the handshake is done or failed; on failure, after `err`: i32 TLS library error, u32 certificate verification flags) |

`ACCEPT` with no connection waiting gets `EAGAIN`; it resets the event counters of channel
16 + n as `OPEN` does. `CONNECT` on a UDP socket is not sent: the host keeps the default peer.

**TLS (0.7).** `TLS_START` turns a connected TCP socket into a TLS client connection, as
MicroPython's `ssl.wrap_socket(sock)` does after `connect`. From its reply on, `SEND` and
`DATA` carry the plain bytes; windows and counters go on as before. Rules:

- Only on a TCP socket in the connected state, with nothing received and not yet sent to the
  host and nothing waiting to go out (`EINVAL` otherwise). The host sends it before any data.
- The server name goes in the handshake (SNI). With bit 0 of flags the companion checks the
  server's certificate chain against its root certificates (channel 4), its dates against
  the clock, and the server name against the certificate; any failure ends the handshake.
  Without bit 0 nothing is checked (MicroPython's `CERT_NONE`).
- A companion with no clock yet waits for it (SNTP, or `TLS_TIME_SET`) within the timeout
  before a checked handshake starts.
- Failure: `err` is `ECONNABORTED` (handshake or certificate), `ETIMEDOUT`, `ENOMEM` (no
  room for one more TLS connection: `TLS_INFO` tells how many there can be) or `EINVAL`;
  after `err` come the TLS library's error (negative; 0 if none) and the verification flags
  (0 if none). The host raises `OSError` with the library's error when there is one, as
  MicroPython's own `ssl` does (`-9984`: certificate verification failed), else with `err`.
  The connection is gone: the socket gets `CLOSED`.
- The companion's TLS stack needs the whole of a TLS record (up to 16 KB) before it can pass
  on its bytes; the host's receive window does not change that.
- **The handshake's arithmetic keeps the companion from sending anything**, the answer to a
  `PING` included, until it has ended (Pico W, measured 2026-12-04: no frame for 4.8 to 4.9 s
  with api.open-meteo.com). While its `TLS_START` is outstanding the host does not take the
  companion's silence, or CTS held, for a lost link: the request's own timeout decides. A
  host that did (keepalive: `PING` after 1.5 s of silence, lost 3 s later) gave `EIO` to the
  application in the middle of a good handshake.

### TLS, channel 4 (0.7, phase N4)

| op | Name | Request | Reply after `err` |
|---|---|---|---|
| 0x50 | `TLS_INFO` | - | u8 TLS connections possible at once, u8 in use, u8 clock (0 none, 1 SNTP, 2 set by the host), u32 clock (Unix seconds, 0: none), u8 roots in use (0 built in, 1 stored), u8 root count, u32 bundle bytes, u32 bundle CRC-32 |
| 0x51 | `TLS_ROOTS_PUT` | u32 offset, bytes | - (`EAGAIN`: the previous part is still being written to flash, send it again) |
| 0x52 | `TLS_ROOTS_COMMIT` | u32 bundle bytes, u32 CRC-32 | u8 root count (`EINVAL`: wrong CRC, or a certificate that does not parse) |
| 0x53 | `TLS_ROOTS_RESET` | - | - (back to the built-in roots) |
| 0x54 | `TLS_TIME_SET` | u32 Unix seconds | - (ignored once SNTP has set the clock) |

**Roots.** A bundle is a sequence of certificates, each a u16 length (big endian) and its DER
bytes, at most 32 KB. The firmware carries a built-in bundle; `TLS_ROOTS_PUT` parts (each at
an offset, in order, from 0) then `TLS_ROOTS_COMMIT` store another in the companion's flash,
used from the next `TLS_START`; `TLS_ROOTS_RESET` goes back. A `PUT` at offset 0 makes the
stored bundle invalid until the next good `COMMIT`. A companion restarted during an upload
uses the built-in bundle.

**Clock.** The companion asks `pool.ntp.org` (SNTP) once WiFi is up, and again every hour.
`TLS_TIME_SET` lets the host give the clock where SNTP is blocked.

### Bluetooth input, channel 3 (phase N3)

Bluepad32 runs on the companion, with a patch for keyboards that ask for a PIN; the US/IT
translation into terminal bytes is `companion/src/repl_input.c` (its key table, and its repeat
at 500 ms then every 50 ms), from an earlier project, `bt-usb-gamepad-bridge`. The
companion sends nothing on this channel until the host asks for it with `INPUT_MODE`; a
`HELLO` turns it all off again. One keyboard, one gamepad and one mouse at a time.

| op | Name | Request payload | Reply payload after `err` |
|---|---|---|---|
| 0x40 | `INPUT_MODE` | u8 flags: bit 0 `TEXT` events, bit 1 `KEYS` events, bit 2 `PAD` events, bit 3 attention wire on Ctrl-C, bit 4 `XTERM` (the text has the full xterm key sequences: F1-F4 `ESC O P`..`S`, F5-F12 `ESC [ 15~`..`24~`, Ins `ESC [ 2~`, Shift+Tab `ESC [ Z`, Alt+key `ESC` then the key, modifiers on navigation and function keys as `ESC [ 1;5D`; off: only the keys MicroPython's readline knows); u8 layout: 0 US, 1 IT, 255 the companion's own switch (GP21 grounded is IT); 0.8: flag bit 5 `MOUSE` events | u8 layout in use |
| 0x41 | `BT_DEVICES` | - | u8 count, then per device: u8 kind (1 keyboard, 2 gamepad, 3 mouse), 6 bytes address, u8 connected, `str` name |
| 0x42 | `PAIR` | u8 seconds to accept new devices (0 stops, 255 until stopped). Off at boot: stored devices reconnect by themselves, the inquiry runs only after this request | - |
| 0x43 | `FORGET` | 6 bytes address, or nothing for all the stored devices | - |
| 0x48 | event `TEXT` | | bytes typed: UTF-8 and terminal sequences, what a REPL's readline knows (more with `XTERM`) |
| 0x49 | event `KEYS` | | u8 HID modifiers, then the HID usages pressed (0 to 10 bytes) |
| 0x4A | event `PAD` | | u8 dpad, u16 buttons, u8 misc (system buttons), i16 x, y, rx, ry (about -512..511), u16 brake, throttle (0..1023): Bluepad32's normalised gamepad |
| 0x4B | event `DEVICE` | | u8 kind, u8 connected, 6 bytes address, `str` name |
| 0x4D | event `MOUSE` (0.8) | | i16 dx, i16 dy (the motion since the previous `MOUSE`, in the mouse's own counts, right and down positive), i8 wheel (steps since the previous one, up positive), u8 buttons (bit 0 left, 1 right, 2 middle, 3 back, 4 forward) |
| 0x4C | event `PAIRING` | | u8 state: 0 stopped, 1 accepting, 2 keyboard PIN (sent when the keyboard asks for it; the Pico W LED stays on until the authentication ends: type 0000 and Enter on the keyboard then), 3 paired, 4 failed; then for 2, 3 and 4 the device's 6 bytes address |

Rules:

- `KEYS` and `PAD` are sent on every change, then again every 100 ms while anything is held.
  A host that sees nothing for 500 ms while something was held treats it as released (a
  lease). A device that disconnects sends one neutral event first.
- After a connection, a reconnection or an error, a device is ignored until it reports
  neutral (all keys and buttons up).
- `TEXT` older than 250 ms on the companion is dropped, not sent late.
- **Mouse.** The companion adds up the motion and the wheel of the mouse's reports and sends
  them in one `MOUSE` at most every 10 ms; a change of the buttons is sent at once (with the
  motion so far). Motion is never dropped while the link is slow: it waits, added up (clamped
  to i16). While a button is held a `MOUSE` with no motion is sent every 100 ms, so the
  host's 500 ms lease applies to the buttons. Where the pointer is, on which screen and how
  fast, is the host's business.
- **Ctrl-C.** It is the byte 0x03 in `TEXT`, delivered like any other byte; a host that reads
  its terminal input raises `KeyboardInterrupt` from it. A busy program does not read the
  link, so with flag bit 3 the companion also pulls the attention wire low for 2 ms when it
  queues that byte. The host takes it on a pin interrupt and schedules the
  `KeyboardInterrupt` (`micropython.schedule(micropython.kbd_intr, None)`, as the display
  driver's contract 1 does), and drops the 0x03 that follows in `TEXT`: one interrupt per key
  press. Capability bit 11 says the wire is fitted on the companion's side; whether it reaches
  the host is the host's configuration.
- A host that is not MicroPython, an emulator for example, asks for `KEYS` and `PAD` and maps
  them itself.

## 6. Error numbers

Positive values of MicroPython's `errno` module, raised as `OSError(err)` by the host module:
`EIO` 5, `EBADF` 9, `EAGAIN` 11, `ENOMEM` 12, `EINVAL` 22, `ENOSPC` 28, `EMSGSIZE` 90, `EOPNOTSUPP` 95,
`EMFILE` 24 (no free socket), `EADDRINUSE` 98, `ECONNABORTED` 103, `ECONNRESET` 104, `ENOTCONN` 107, `ETIMEDOUT` 110,
`ECONNREFUSED` 111, `EHOSTUNREACH` 113, `EALREADY` 114, `EINPROGRESS` 115, `EPROTONOSUPPORT` 93 (the companion speaks
another protocol).
DNS failures map to `OSError(-2)`, as `socket.getaddrinfo` does on the ESP32 port (**verify**).

## 7. Open points

- Whether `WIFI_SCAN` should be split into events when the list is longer than
  `max_payload`.
