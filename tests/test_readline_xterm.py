# SPDX-License-Identifier: MIT
# MicroPython's REPL readline against the xterm key sequences the companion sends with
# INPUT_MODE XTERM: none of a sequence may be typed into the line. Runs MicroPython unix builds
# in a pty: `x=12<sequence>` then `print(x)` must give 12. Without the boards repo's patch
# patches/micropython/0003-readline-drop-unknown-csi-sequences.patch, F5, F12, Shift+F5,
# Ctrl+Del, Shift+Up and Ctrl+Left (the last without the emacs word moves, as on stm32) fail.
#   python3 tests/test_readline_xterm.py path/to/micropython [...]
import os
import pty
import select
import sys
import time

SEQS = {"F1": b"\x1bOP", "F5": b"\x1b[15~", "F12": b"\x1b[24~", "Shift+F5": b"\x1b[15;2~",
        "Ctrl+Del": b"\x1b[3;5~", "Shift+Tab": b"\x1b[Z", "Shift+Up": b"\x1b[1;2A",
        "Ctrl+Left": b"\x1b[1;5D", "Ins": b"\x1b[2~", "Alt+x": b"\x1bx"}
fails = 0
for prog in sys.argv[1:]:
    for name, seq in SEQS.items():
        pid, fd = pty.fork()
        if pid == 0:
            os.execv(prog, [prog])
        def rd(t=0.5):
            out = b""; end = time.time() + t
            while time.time() < end:
                r, _, _ = select.select([fd], [], [], 0.05)
                if r:
                    try: out += os.read(fd, 4096)
                    except OSError: break
            return out
        rd(1)
        # the sequence at the end of the line: with word moves Ctrl+Left would move the cursor
        os.write(fd, b"x=12" + seq + b"\r"); rd()
        os.write(fd, b"print('val', repr(x))\r")
        out = rd()
        ok = b"val 12" in out
        fails += not ok
        print("%-4s %-10s %-24r %s" % ("PASS" if ok else "FAIL", name, seq, os.path.basename(prog)))
        os.write(fd, b"\x04"); rd(0.3); os.close(fd); os.waitpid(pid, 0)
print("readline:", "PASS" if not fails else "FAIL %d" % fails)
