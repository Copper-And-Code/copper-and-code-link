# SPDX-License-Identifier: MIT
# Bench helper: the STM32H7_CORE V1.3 raw REPL through its CH340 (DTR on BOOT0, RTS on NRST:
# open with DTR=1 RTS=0, every open resets the board).
import sys
import time

import serial


class V13:
    def __init__(self, port="/dev/ttyUSB0"):
        s = serial.Serial()
        s.port, s.baudrate, s.timeout = port, 115200, 0.2
        s.dtr, s.rts = True, False
        s.open()
        time.sleep(3.5)
        s.reset_input_buffer()
        s.write(b"\r\x03\x03")
        time.sleep(0.3)
        s.write(b"\x01")
        time.sleep(0.3)
        if b"raw REPL" not in s.read(4096):
            sys.exit("V1.3: no raw REPL")
        s.read_until(b">")
        self.s = s

    def run(self, code, wait=10):
        """Run code; return its output. Raises RuntimeError with the board's error text."""
        self.s.write(code.encode() + b"\x04")
        out = b""
        t = time.time() + wait
        while time.time() < t and out.count(b"\x04") < 2:
            out += self.s.read(4096)
        o = out.split(b"\x04")
        self.s.read_until(b">")
        if len(o) < 2:
            raise RuntimeError("no answer")
        if o[1].strip():
            raise RuntimeError(o[1].decode(errors="replace").strip())
        return o[0].lstrip(b"OK").decode(errors="replace").strip()

    def close(self):
        self.s.write(b"\x02")
        self.s.close()
