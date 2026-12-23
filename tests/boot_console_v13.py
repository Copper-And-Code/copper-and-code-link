# SPDX-License-Identifier: MIT
# V13LINK boot console: the firmware's frozen boot file (host/boot/cclink_boot.py) installed
# the keyboard terminal before this test ran. Checks its state without replacing it, then
# reads what the owner types for a while (the text reaches the raw REPL's reader too, so this
# test reads the module's counters, not the text).
#   python3 tests/board_run.py tests/boot_console_v13.py --keep-boot --timeout 120
import sys
import time

fails = []


def check(name, cond, extra=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        fails.append(name)


I = sys.modules.get("cclink.input")
check("boot file imported cclink.input", I is not None)
if I:
    check("frozen module (not /ram)", not hasattr(I, "__file__") or not I.__file__.startswith("/ram"),
          getattr(I, "__file__", "frozen"))
    check("terminal installed", I._term[1])
    check("frozen module has enable()", hasattr(I, "enable"))
    import os
    t = os.dupterm(None, 2)
    check("on dupterm slot 2", isinstance(t, I.Terminal), repr(t))
    os.dupterm(t, 2)
    check("mode text + attention + xterm", I._mode[0] & (I.F_TEXT | I.F_ATTN | I.F_XTERM) == I.F_TEXT | I.F_ATTN | I.F_XTERM, hex(I._mode[0]))
    check("attention pin armed", I._pin[0] is not None, repr(I._pin[0]))
    lk = I._link()
    check("link up", lk.up, repr(getattr(lk, "info", None)))
    if lk.up:
        print("companion:", lk.info["firmware"], "layout:", I._layout[0])
        print("devices:", [d[3] for d in I.devices()])
    print("text in, gaps:", I.text_in)
print("boot_console_v13:", "PASS" if not fails else "FAIL %s" % fails)
