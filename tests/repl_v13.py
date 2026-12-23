# SPDX-License-Identifier: MIT
# Phase N3 on the V1.3: the Bluetooth keyboard as a second terminal of the normal REPL
# (os.dupterm slot 1), with the attention wire for Ctrl-C. The REPL's output is shown on the
# display too (a minimal console), and stays on the serial port, where board_run prints it.
# Nothing is written to the board's filesystems.
#   python3 tests/board_run.py tests/repl_v13.py --watch 300
import sys

sys.path.insert(0, "host")
import lvgl as lv  # noqa: E402

import display_driver  # noqa: E402
from cclink import input as I  # noqa: E402
from cclink import link as L  # noqa: E402

ROWS = 40  # kept lines; the label shows the last ones, the oldest leave the top


class Console:
    """The few terminal codes MicroPython's readline sends: \\r \\n \\b ESC[nD ESC[K."""

    def __init__(self):
        scr = lv.obj()
        scr.set_style_bg_color(lv.color_hex(0x000000), 0)
        scr.set_style_pad_all(4, 0)
        self.label = lv.label(scr)
        self.label.set_width(display_driver.WIDTH - 8)
        self.label.set_style_text_font(lv.font_montserrat_16, 0)
        self.label.set_style_text_color(lv.color_hex(0xC0FFC0), 0)
        self.label.align(lv.ALIGN.BOTTOM_LEFT, 0, 0)
        # link counters, to find lost text: bytes received, events after a gap, bad frames
        self.status = lv.label(scr)
        self.status.set_style_bg_color(lv.color_hex(0x203040), 0)
        self.status.set_style_bg_opa(255, 0)
        self.status.set_style_text_color(lv.color_hex(0xFFFF80), 0)
        self.status.set_width(display_driver.WIDTH - 8)
        self.status.align(lv.ALIGN.TOP_LEFT, 0, 0)
        lv.timer_create(self._counters, 1000, None)
        lv.screen_load(scr)
        self.lines = [bytearray()]
        self.col = 0
        self.esc = None  # None, or the bytes after ESC so far
        self.dirty = True
        lv.timer_create(self._show, 50, None)

    def write(self, buf):
        for c in bytes(buf):
            if self.esc is not None:
                self.esc.append(c)
                if len(self.esc) == 1 and c != 0x5B:  # not ESC [: dropped
                    self.esc = None
                elif len(self.esc) > 1 and 0x40 <= c <= 0x7E:
                    self._csi(bytes(self.esc[1:-1]), c)
                    self.esc = None
                continue
            line = self.lines[-1]
            if c == 0x1B:
                self.esc = bytearray()
            elif c == 0x0D:
                self.col = 0
            elif c == 0x0A:
                self.lines.append(bytearray())
                self.col = 0
                if len(self.lines) > ROWS:
                    self.lines.pop(0)
            elif c == 0x08:
                self.col = max(0, self.col - 1)
            elif c >= 0x20 or c == 0x09:
                if self.col < len(line):
                    line[self.col] = c
                else:
                    line.append(c)
                self.col += 1
        self.dirty = True

    def _csi(self, arg, final):
        line = self.lines[-1]
        if final == 0x44:  # D: cursor back
            self.col = max(0, self.col - (int(arg.decode()) if arg else 1))
        elif final == 0x43:  # C: cursor forward
            self.col = min(len(line), self.col + (int(arg.decode()) if arg else 1))
        elif final == 0x4B:  # K: erase to the end of the line
            del line[self.col:]

    def _counters(self, _):
        d = L.default().dec
        self.status.set_text("text in %d   gaps %d   crc %d   cobs %d" % (
            I.text_in[0], I.text_in[1], d.crc_errors, d.cobs_errors))

    def _show(self, _):
        if not self.dirty:
            return
        self.dirty = False
        last = bytearray(self.lines[-1])
        if self.col >= len(last):
            last += b"_"  # the cursor, shown only at the end of the line
        text = b"\n".join(self.lines[-ROWS:-1] + [last])
        try:
            s = text.decode()
        except UnicodeError:
            s = "".join(chr(b) if b < 0x80 else "?" for b in text)
        self.label.set_text(s)


con = Console()
lk = L.default()
print("companion:", lk.hello()["firmware"])
I.terminal(slot=1, attn_pin="G9", out=con.write)
con.write(b"keyboard REPL: type here, Ctrl-C stops a program\r\n")
print("keyboard terminal on dupterm slot 1, layout", I.layout(), "- devices", [d[3] for d in I.devices()])
print("repl_v13: PASS")
