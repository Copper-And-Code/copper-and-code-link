# SPDX-License-Identifier: MIT
# Path B, phase B4 on the ESP32-4848S040 without a BLE keyboard: blehid.input.terminal() on the
# real os.dupterm, fed with keyboard reports from a timer as a keyboard would send them. In the
# REPL that follows (board_run --watch) the board must run "print(6*7)" and then stop
# "while 1: pass" with Ctrl-C.
#   python3 tests/board_run.py tests/terminal_esp32.py --board esp32 --watch 12
import sys

for _k in [k for k in sys.modules if k == "blehid" or k.startswith("blehid.")]:
    del sys.modules[_k]  # the frozen copy (display_driver imported it): test the one in /ram
sys.path.insert(0, "host")
from machine import Timer  # noqa: E402

from blehid import input as I  # noqa: E402

# US layout usages: (modifiers, usage)
_U = {" ": (0, 44), "(": (2, 38), ")": (2, 39), "*": (2, 37), ":": (2, 51), "\r": (0, 40)}
for _i, _c in enumerate("abcdefghijklmnopqrstuvwxyz"):
    _U[_c] = (0, 4 + _i)
for _i, _c in enumerate("1234567890"):
    _U[_c] = (0, 30 + _i)
reports = [(0, ())] * 40  # 1.2 s: board_run leaves the raw REPL first (it would eat the keys)
for c in "print(6*7)\rwhile 1: pass\r\r":
    m, u = _U[c]
    reports += [(m, (u,)), (0, ())]
reports += [(0, ())] * 30 + [(1, (6,)), (0, ())]  # a pause, then Ctrl-C
I.terminal(layout=I.US)
I._device(1, True, b"\x00" * 6, "simulated keyboard")
_t = Timer(2)
_i = [0]


def _next(t):
    if _i[0] < len(reports):
        m, k = reports[_i[0]]
        _i[0] += 1
        I._event(None, ("keys", m, k))
    else:
        t.deinit()


_t.init(period=30, mode=Timer.PERIODIC, callback=_next)
print("test_terminal_esp32: PASS (typing starts in the REPL below)")
