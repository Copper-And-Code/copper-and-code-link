#!/bin/bash
# SPDX-License-Identifier: MIT
# Load a uf2 on the Pico W: 1200-baud reset into BOOTSEL (when a firmware with USB is running),
# or a Pico already in BOOTSEL; then copy the uf2 to RPI-RP2.
#   tools/pico_flash.sh file.uf2 [port]
# Without a port: the only Pico with a pico-sdk firmware on the USB (a board with MicroPython is
# not one). None or more than one: it stops, and says what it sees.
set -e
[ -f "$1" ] || { echo "usage: $0 file.uf2 [port]" >&2; exit 2; }
loaders=$(lsusb | grep -c "2e8a:0003" || true)
if [ "$loaders" -gt 1 ]; then
  echo "$loaders boards in BOOTSEL: leave only the one to write" >&2; exit 1
elif [ "$loaders" = 1 ] && [ -n "$2" ]; then
  echo "a board is in BOOTSEL already: it would be written in place of $2" >&2; exit 1
elif [ "$loaders" = 0 ]; then
  port=$2
  if [ -z "$port" ]; then
    shopt -s nullglob
    ports=(/dev/serial/by-id/usb-Raspberry_Pi_Pico*)
    if [ ${#ports[@]} != 1 ]; then
      echo "${#ports[@]} Picos on the USB, give the port: ${ports[*]}" >&2; exit 1
    fi
    port=${ports[0]}
  fi
  echo "writing the board on $port ($(readlink -f "$port"))"
  timeout 10 python3 -c "
import serial,sys,time
s=serial.Serial(sys.argv[1],1200); time.sleep(0.2); s.close()" "$port"
fi
timeout 20 bash -c 'until [ -e /media/$USER/RPI-RP2/INFO_UF2.TXT ]; do sleep 0.2; done'
cp "$1" /media/$USER/RPI-RP2/ && sync
echo "loaded $(sha256sum "$1" | cut -c1-16)"
