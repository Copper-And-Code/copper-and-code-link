# SPDX-License-Identifier: MIT
# bt: the companion's Bluetooth devices, from the shell or the REPL (MicroPython keeps no
# docstrings: the help is USAGE)
USAGE = """usage:

    bt                  list the connected keyboard, gamepad and mouse
    bt pair [SECONDS]   accept a new device for SECONDS (default 60): put it in pairing
                        mode; a keyboard asking for a PIN: type 0000 and Enter on it
    bt stop             stop accepting
    bt forget ADDR      forget one device (aa:bb:cc:dd:ee:ff); it must pair again
    bt forget all       forget every stored device
    bt layout           the keyboard layout in use (US or IT)

From the REPL: import cclink.bt; cclink.bt.main(["pair", "30"]).
To change keyboard: bt forget <the old one>, then bt pair and pair the new one."""

import sys
import time

from cclink import input as I
from cclink.link import EPROTONOSUPPORT

KIND = {1: "keyboard", 2: "gamepad", 3: "mouse"}
STATE = {0: "stopped", 1: "accepting new devices", 2: "keyboard asks a PIN: type 0000 and Enter on it",
         3: "paired", 4: "failed"}


def fmt(a):
    return ":".join("%02x" % b for b in a)


def parse(s):
    p = s.replace("-", ":").split(":")
    if len(p) != 6:
        raise ValueError("address: aa:bb:cc:dd:ee:ff")
    return bytes(int(x, 16) for x in p)


def show():
    d = I.devices()
    note = I._link().note()
    if note:
        print("note:", note)
    if not d:
        print("no device connected (stored ones reconnect when they wake; bt pair for a new one)")
    for kind, addr, conn, name in d:
        print("%-8s %s %s %s" % (KIND.get(kind, "?"), fmt(addr), "connected" if conn else "stored", name))


def pair(seconds):
    """Accept for seconds, print the PAIRING events; Ctrl-C stops."""
    seen = []
    old = I.on_pairing
    I.on_pairing = lambda st, a: seen.append((st, a))
    lk = I._link()
    try:
        I.pair(seconds)
        print("pairing for %d s: put the device in pairing mode (Ctrl-C stops)" % seconds)
        end = time.ticks_add(time.ticks_ms(), seconds * 1000 + 2000)
        while time.ticks_diff(end, time.ticks_ms()) > 0:
            lk.poll(100)
            while seen:
                st, a = seen.pop(0)
                print("bt:", STATE.get(st, st), fmt(a) if a else "")
                if st in (0, 3):
                    if st == 3:
                        I.pair(0)
                        show()
                    return st
        return 0
    except KeyboardInterrupt:
        print("stopped")
        return 0
    finally:
        I.on_pairing = old
        try:
            I.pair(0)
        except OSError:
            pass


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    try:
        if not a:
            show()
        elif a[0] == "pair":
            pair(int(a[1]) if len(a) > 1 else 60)
        elif a[0] == "stop":
            I.pair(0)
        elif a[0] == "forget" and len(a) == 2:
            if a[1] == "all":
                I.forget()
                print("every stored device forgotten")
            else:
                I.forget(parse(a[1]))
                print("forgotten", a[1])
        elif a[0] == "layout":
            print(I.layout())
        else:
            print(USAGE)
    except OSError as e:
        if e.args[0] == EPROTONOSUPPORT:
            print("bt:", e.args[1])
        else:
            print("bt: the companion does not answer (%r)" % e)
    except ValueError as e:
        print("bt:", e)


if __name__ == "__main__":
    main()
