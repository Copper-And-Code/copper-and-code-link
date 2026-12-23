# SPDX-License-Identifier: MIT
# Frozen boot file of the V13LINK firmware (MICROPY_BOARD_FROZEN_BOOT_FILE): run at every
# start and soft reset, before /flash/boot.py and main.py. The Bluetooth keyboard becomes a
# console from power-on: its text goes to os.dupterm slot 2 (the REPL, the shell, input()),
# Ctrl-C also through the attention wire (PG9) when a program is busy. Slot 0 stays free for a
# display terminal (examples/shell/ansiterm.py), slot 1 for the USB VCP (the board's boot.py
# puts it there for mpy-exec). The full xterm key sequences, as from a PC's terminal: the
# firmware's readline drops those it does not know (boards repo, patches/micropython/0003).
# The companion may still be starting: no error then, the keyboard follows its HELLO.
# Nothing here may stop the board from booting.


BOOT_HELLO_MS = 300  # a companion that is up answers in a few ms; one still starting sends HELLO


def _cc_console():
    try:
        from cclink import input
        from cclink import link

        lk = link.default()
        lk.timeout_ms, normal = BOOT_HELLO_MS, lk.timeout_ms
        try:
            input.terminal(slot=2, attn_pin="G9", xterm=True, defer=True)
        finally:
            lk.timeout_ms = normal
        note = lk.note()
        if note:
            print("cclink:", note)
        elif not lk.up:
            print("cclink: no companion on UART2 (yet): the Bluetooth keyboard starts when it answers")
    except Exception as e:
        print("cclink: no keyboard console:", repr(e))


_cc_console()
del _cc_console, BOOT_HELLO_MS
