# SPDX-License-Identifier: MIT
# host/blehid/hidmap.py on the PC, CPython and the MicroPython unix port:
#   python3 -I tests/test_hidmap.py ; micropython tests/test_hidmap.py
import sys

sys.path.insert(0, "host/blehid")  # hidmap alone: the package needs the bluetooth module
import hidmap as H  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        fails.append(name)


def h(s):
    return bytes.fromhex(s.replace(" ", ""))


# ProtoArc EM01 NL, read whole on the 4848S040 (docs/log/2026-12-04-esp32-ble-b0.md)
MOUSE = h("05010902a10185010901a1000509190129051500250195057501810295017503810105010930093116018026"
          "ff7f75109502810609381581257f750895018106c0c0")
r = H.parse(MOUSE)
check("mouse: one input report, id 1", list(r) == [1], str(list(r)))
check("mouse: application mouse, kind 3", r[1].app == H.APP_MOUSE and H.kind(r) == 3)
check("mouse: 48 bits (the 6-byte reports seen)", r[1].bits == 48, str(r[1].bits))
ev = H.decode(r[1], h("000300ffff00"))
check("mouse: dx 3 dy -1", ev == ("mouse", 0, 3, -1, 0, 0), str(ev))
ev = H.decode(r[1], h("00e8ffffff00"))
check("mouse: dx -24 dy -1", ev == ("mouse", 0, -24, -1, 0, 0), str(ev))
check("mouse: wheel +1 / -1", H.decode(r[1], h("000000000001"))[4] == 1 and
      H.decode(r[1], h("0000000000ff"))[4] == -1)
check("mouse: left, right, middle", [H.decode(r[1], bytes([b, 0, 0, 0, 0, 0]))[1] for b in (1, 2, 4)] == [1, 2, 4])
check("mouse: a short report decodes what it has", H.decode(r[1], h("01"))[:2] == ("mouse", 1))

# a BLE keyboard: the boot keyboard layout (HID 1.11, appendix B.1) as report 1, media keys as
# report 2 (volume up, volume down, mute, play/pause, 4 bits of padding)
KBD = h("05010906a1018501050719e029e715002501750195088102950175088101950575010508190129059102"
        "950175039101950675081500256505071900296581 00c0"
        "050c0901a101850215002501750195040 9e909ea09e209cd8102950481 01c0")
r = H.parse(KBD)
check("keyboard: reports 1 and 2", sorted(r) == [1, 2], str(sorted(r)))
check("keyboard: kind 1", H.kind(r) == 1)
check("keyboard: 64-bit input report", r[1].bits == 64, str(r[1].bits))
ev = H.decode(r[1], h("0200040000000000"))  # left shift + a
check("keyboard: shift + a", ev == ("keys", 2, [4]), str(ev))
ev = H.decode(r[1], h("0000040516000000"))  # a, b, s
check("keyboard: three keys", ev == ("keys", 0, [4, 5, 0x16]), str(ev))
ev = H.decode(r[1], h("0000010101010101"))  # roll over error
check("keyboard: roll-over error gives no keys", ev == ("keys", 0, []), str(ev))
ev = H.decode(r[2], h("01"))
check("consumer: volume up", ev == ("consumer", [0xE9]), str(ev))
ev = H.decode(r[2], h("0a"))
check("consumer: volume down + play/pause", ev == ("consumer", [0xEA, 0xCD]), str(ev))

# a gamepad: 16 buttons, X Y Z Rz 0..255, a hat 0..7 with a null state
PAD = h("05010905a101850305091901291015002501750195108102050109300931093209351500 26ff00750895048102"
        "0939150025073500463b016514750495018142750495018101c0")
r = H.parse(PAD)
check("pad: kind 2, report 3, 56 bits", H.kind(r) == 2 and list(r) == [3] and r[3].bits == 56,
      str((H.kind(r), list(r), r[3].bits)))
ev = H.decode(r[3], h("0580 80ff0040 08"))
d = dict(ev[1])
check("pad: buttons 1 and 3, button 16", d[0x90001] == 1 and d[0x90002] == 0 and d[0x90003] == 1 and
      d[0x90010] == 1, str([u for u, v in ev[1] if v and u >> 16 == 9]))
check("pad: axes 128 255 0 64, unsigned", (d[0x10030], d[0x10031], d[0x10032], d[0x10035]) == (128, 255, 0, 64))
check("pad: hat 8 is the null state", d[0x10039] == 8)
check("pad: ranges of the axes", ev[2][0x10030] == (0, 255), str(ev[2].get(0x10030)))
st = H.pad_state(ev[1], ev[2])
check("pad state: no dpad, buttons 1 3 16, x 1 (128 of 0..255) y 511 rx -512 ry -256",
      st[:7] == (0, 1 | 4 | 0x8000, 0, 1, 511, -512, -256), str(st))
ev = H.decode(r[3], h("0000 80800000 02"))  # hat 2: east
check("pad state: hat east -> dpad right", H.pad_state(ev[1], ev[2])[0] == H.DPAD_RIGHT)
ev = H.decode(r[3], h("0000 80800000 07"))
check("pad state: hat north-west -> up + left", H.pad_state(ev[1], ev[2])[0] == H.DPAD_UP | H.DPAD_LEFT)

# a logical maximum written as one unsigned byte (25 FF) with minimum 0: 255, not -1
r = H.parse(h("05010905a101 05091901 2908 1500 25ff 7508 9501 8102 c0"))
f = r[0].fields[0]
check("25 FF with minimum 0 is 255", f.lmax == 255 and f.lmin == 0, str((f.lmin, f.lmax)))
check("no report id: id 0", list(r) == [0])

# items this parser skips: push/pop, a long item
r = H.parse(h("05010902a101 a4 0509 b4 fe0100aa 0509190129031500250175019503 8102 c0"))
check("push, pop and a long item", r[0].bits == 3 and len(r[0].values(h("05"))) == 3)

# --- report descriptors of real devices (read on the PC from /sys/bus/hid/devices/*/report_descriptor) ---

# Logitech M350 mouse (046D:4080, through a Unifying receiver): report 2 with 16 buttons, X Y
# as 16 bits, wheel, AC Pan; report 3 two consumer keys as 16-bit array entries; vendor reports
M350 = h("05010902a10185020901a10005091901291015002501951075018102050116018026ff7f751095020930093181061581257f"
         "7508950109388106050c0a380295018106c0c0050c0901a101850375109502150126ff0219012aff028100c00600ff0901a1"
         "01851075089506150026ff000901810009019100c00600ff0902a101851175089513150026ff000902810009029100c00600"
         "ff0904a10185207508950e150026ff0009418100094191008521951f150026ff000942810009429100c0")
r = H.parse(M350)
check("M350: input reports 2, 3 and the vendor ones", sorted(r) == [2, 3, 0x10, 0x11, 0x20, 0x21], str(sorted(r)))
check("M350: kind 3, mouse report of 8 bytes", H.kind(r) == 3 and r[2].bits == 64, str(r[2].bits))
ev = H.decode(r[2], h("0100 0500 feff 01 ff"))
check("M350: left, dx 5, dy -2, wheel 1, pan -1", ev == ("mouse", 1, 5, -2, 1, -1), str(ev))
ev = H.decode(r[2], h("1400 0080 ff7f 81 00"))
check("M350: middle + forward, dx -32768 as sent, dy 32767, wheel -127", ev == ("mouse", 0x14, -32768, 32767, -127, 0),
      str(ev))
check("M350: consumer array of 16-bit entries", H.decode(r[3], h("e900 0000")) == ("consumer", [0xE9]) and
      H.decode(r[3], h("0000 0000")) == ("consumer", []) and
      H.decode(r[3], h("cd00 ea00")) == ("consumer", [0xCD, 0xEA]), str(H.decode(r[3], h("cd00 ea00"))))
check("M350: a vendor report is 'other'", H.decode(r[0x10], h("000000000000"))[0] == "other")

# the same mouse on the receiver's boot interface: no report ids
r = H.parse(h("05010902a1010901a10005091901291015002501951075018102050116018026ff7f751095020930093181061581257f"
              "7508950109388106050c0a380295018106c0c0"))
check("receiver mouse: report 0, right button, dy 3", list(r) == [0] and
      H.decode(r[0], h("0200 0000 0300 00 00")) == ("mouse", 2, 0, 3, 0, 0))

# SINO WEALTH gaming keyboard (258A:002A), interface 0: the boot keyboard, keys as an array
# with the maximum written as two bytes (26 FF 00)
SW0 = h("05010906a101050719e029e71500250195087501810295017508810395067508150026ff00050719002aff008100"
        "2501950575010508190129059102950175039103c0")
r = H.parse(SW0)
check("gaming keyboard, boot: kind 1, 8 bytes", H.kind(r) == 1 and r[0].bits == 64, str(r[0].bits))
ev = H.decode(r[0], h("05 00 06 00 00 00 00 00"))
check("gaming keyboard, boot: Ctrl + Alt + c", ev == ("keys", 5, [6]), str(ev))
ev = H.decode(r[0], h("00 00 64 e8 00 00 00 00"))
check("gaming keyboard, boot: the ISO key and a usage over 0x65", ev == ("keys", 0, [0x64, 0xE8]), str(ev))

# interface 1: system keys (report 1), consumer keys as one 16-bit array entry (report 2) and,
# report 6, every key as one bit: two usage ranges in one Input item, E0-E7 then 00-67
SW1 = h("05010980a1018501198129831500250175019503810295058101c0050c0901a101850219002a3c021500263c0295017510"
        "8100c00600ff0901a1018505150026ff001901290275089505b102c005010906a10185061500250175019570050719e029e7"
        "19002967810295088101c00600ff0901a1018509150026ff000900750896f801b102c00600ff0901a101850a150026ff0009"
        "0075089529b102c00600ff0901a101850b150026ff0009007508957eb102c00600ff0901a101850c150026ff000900750896"
        "8007b102c0")
r = H.parse(SW1)
check("gaming keyboard: input reports 1, 2, 6 (the feature reports are not input)", sorted(r) == [1, 2, 6],
      str(sorted(r)))
check("gaming keyboard: kind 1, the bit-per-key report is 15 bytes", H.kind(r) == 1 and r[6].bits == 120,
      str(r[6].bits))
f = r[6].fields[0]
check("bit per key: 112 usages, the modifiers first, then 00-67",
      len(f.usages) == 112 and f.usages[0] == 0x700E0 and f.usages[7] == 0x700E7 and f.usages[8] == 0x70000 and
      f.usages[111] == 0x70067, "%d %x %x" % (len(f.usages), f.usages[0], f.usages[8]))
ev = H.decode(r[6], h("02 10 00 00 00 00 00 00 00 00 00 00 00 00 00"))
check("bit per key: Shift + a", ev == ("keys", 2, [4]), str(ev))
ev = H.decode(r[6], h("00 f0 03 00 00 00 00 00 00 00 00 00 00 00 00"))
check("bit per key: six keys at once, a to f", ev == ("keys", 0, [4, 5, 6, 7, 8, 9]), str(ev))
ev = H.decode(r[6], h("80 00 00 00 00 00 00 00 00 00 00 00 00 80 00"))
check("bit per key: right GUI and the last key (0x67)", ev == ("keys", 0x80, [0x67]), str(ev))
check("gaming keyboard: volume down as a 16-bit consumer entry", H.decode(r[2], h("ea00")) == ("consumer", [0xEA]))
check("gaming keyboard: system sleep is 'other'", H.decode(r[1], h("02")) ==
      ("other", [(0x10081, 0), (0x10082, 1), (0x10083, 0)]), str(H.decode(r[1], h("02"))))

# the usage page written after the usages: it is the page at the Input item that counts
r = H.parse(h("0501 0902 a101 0930 0931 0501 1581 257f 7508 9502 8106 c0"))
check("usages before their page", [u for u, v in r[0].values(h("0102"))] == [0x10030, 0x10031])
r = H.parse(h("0509 0902 a101 0930 0931 0501 1581 257f 7508 9502 8106 c0"))
check("the page in force at the main item, not at the usage", r[0].app == 0x90002 and
      [u for u, v in r[0].values(h("0102"))] == [0x10030, 0x10031], hex(r[0].app))
# a 32-bit usage carries its own page
r = H.parse(h("0509 0b30000100 0931 1581 257f 7508 9502 8106"))
check("a usage with its own page", [u for u, v in r[0].values(h("0102"))] == [0x10030, 0x90031])
# single usages and a range in one item, in the order written
r = H.parse(h("0509 0905 1901 2903 0909 1500 2501 7501 9505 8102"))
check("usages and a range, in order", r[0].fields[0].usages == [0x90005, 0x90001, 0x90002, 0x90003, 0x90009])
# more values than usages: the last usage repeats (HID 1.11, 6.2.2.8)
r = H.parse(h("0509 1901 2902 1500 2501 7501 9504 8102"))
check("more values than usages", [u for u, v in r[0].values(h("0f"))] == [0x90001, 0x90002, 0x90002, 0x90002])

print("test_hidmap:", "FAIL %s" % fails if fails else "PASS")
sys.exit(1 if fails else 0)
