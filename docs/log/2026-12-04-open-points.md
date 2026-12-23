# 2026-12-04: open points — the hung HTTPS download, WiFi after a power cut

*(Extract of the bench log, published on its own: device addresses, serial numbers, network
addresses and paths of the bench were taken out, with the parts about things that are not in this
repository. "The owner" is the author of the project, at the bench. Files under `tests/_gen/` were
throw-away probes.)*

Owner's choice for the day: the open problems. Mouse speed: fine as it is (owner).

## WiFi not joined after the companion restarted

- At the start every DNS request gave `OSError(-2)`: the companion had restarted (uptime 36
  min), its join at power-on with the stored network had failed, and nothing tried again
  (`WLAN.status()` 203, `active False`).
- Companion 0.6.1: while there is a network to be on (stored, or the last `WIFI_JOIN`) a failed
  join or a lost network is tried again after 5 s, then doubling up to 60 s; `WIFI_LEAVE` /
  `WIFI_FORGET` stop it (`docs/link.md` "Staying joined").
- First boot with it: joins failed at 20 s twice, the third worked after 11 s (yesterday one
  second was enough). A scan saw the network from three access points at -37, -59 and -70 dBm.

## The hung HTTPS download (gate N4, one run of 12-03)

- `tests/tls_soak_v13.py`: 500 KB downloads from speed.cloudflare.com, read to EOF, 15 s socket
  timeout. Companion 0.6 / `TCP_WND` 12 MSS: **6 of 20 stalled**, mid-stream, five of them at
  exactly 262 144 B (16 TLS records of 16 KB), the rest at repeated offsets (219 881 twice).
- Host side first (evidence before a fix): `UART.write()` with `timeout=0` and CTS held writes
  part of a frame or nothing (`uart_tx_wait` -> EAGAIN, None), and `UARTTransport.write`
  ignored it: a lost `CREDIT` would stop a socket for ever. Fixed (a frame is written whole;
  CTS held for 5 s -> EIO), and a socket waiting 1 s repeats its `CREDIT`. **Stalls unchanged
  (6 of 30)**: not the cause. Measured afterwards: 0 frames had to wait for CTS in 8
  handshakes. Kept: the write was wrong anyway.
- The companion logs a TLS stream with no progress for 3 s (bench, once). Every stall:
  `tls: rx 0 rx_app 0 bio_read 16296 bio_appl 0`, `tcp: rcv_wnd 1224 rcv_ann_wnd 0`, pbuf pool
  used 0 of 24. mbedTLS holds 16 296 B of a record (about 16.4 KB on the wire) that are not
  acknowledged to TCP until the record is complete; that leaves 1 224 B of a 17 520 B window,
  less than an MSS, so lwIP announces 0 (silly window avoidance): the peer stops, the record
  never completes.
- Fix: `TCP_WND` 14 MSS (20 440 B). **30 of 30** downloads, about 5 s each (100 KB/s).
- Rule: the window must hold a whole TLS record on the wire plus an MSS (comment in
  `companion/lwipopts.h`).

## Regression

- `tests/test_n2.py` on the V1.3 (servers, accept, UDP, mDNS): one run hung at the 100 KB echo
  of an accepted socket; a `tests/servers.py` left from an earlier session held the ports (the
  new one failed with "Address already in use"). With a fresh server: **PASS** (echo 1.3 s).
- `tests/tls_v13.py` (gate N4): PASS twice (an earlier run had `OSError(5)` on
  api.open-meteo.com; eight handshakes there afterwards, 4.8 s each, all fine; not explained).
- `tests/run.sh`: PASS. With the final firmware: 10 more downloads, 10 of 10.
- Firmware: companion 0.6.1 uf2 sha256 169f34087c75f54d; V13LINK SHA-256 aa162b4b51c0e77e.
