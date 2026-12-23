#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The license texts of what the companion's firmware (cclink.uf2) holds.

    tools/licenses.py update                      writes licenses/*.txt from third_party/
    tools/licenses.py check [companion/build]     compares them again; with a build directory,
                                                  also what the image links with the list below
    tools/licenses.py zip companion/build OUT     check, then one zip to go with the .uf2

The texts come from third_party/ at the revisions scripts/setup-deps.sh pins; the first line of
each names its source and revision, so a new pin makes `check` fail until somebody has read the
texts again and run `update`. newlib.txt is the exception: the C library comes with the compiler,
which this repository does not pin; its text is the one of Debian's and Ubuntu's package.
licenses/README.md is the list for people: what each part is, and the open questions."""
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "licenses"
TP = ROOT / "third_party"
SDK = TP / "pico-sdk"
NEWLIB = Path("/usr/share/doc/libnewlib-arm-none-eabi/copyright")


def rev(path):
    return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()[:10]


def read(path):
    return path.read_text(encoding="utf-8", errors="replace").strip("\n") + "\n"


def notice(path):
    """The comment blocks at the top of a source file that carry its copyright notice."""
    out = []
    text = path.read_text(encoding="utf-8", errors="replace")
    while True:
        text = text.lstrip()
        if text.startswith("/*"):
            end = text.index("*/") + 2
            block, text = text[:end], text[end:]
        elif text.startswith("//"):
            block = re.match(r"(?://[^\n]*\n)+", text).group(0)
            text = text[len(block):]
        else:
            break
        if re.search(r"(?i)copyright|license|public domain", block):
            out.append(block.rstrip() + "\n")
    return "\n".join(out)


def notices(base, files):
    """Each notice once, with the files that carry it."""
    seen = {}
    for f in files:
        seen.setdefault(notice(base / f), []).append(f)
    return "\n".join("%s:\n\n%s" % (", ".join(fs), n) for n, fs in seen.items())


def texts():
    bt, cyw, lwip = SDK / "lib/btstack", SDK / "lib/cyw43-driver", SDK / "lib/lwip"
    tusb, mbed, bp = SDK / "lib/tinyusb", SDK / "lib/mbedtls", TP / "bluepad32"
    sdk = "pico-sdk " + rev(SDK) + " (2.3.0)"
    rp2 = "src/rp2_common/"
    comp = "src/components/bluepad32/"
    rule = "\n" + "=" * 72 + "\n\n"
    yield "pico-sdk.txt", sdk + ", LICENSE.TXT (BSD-3-Clause)", read(SDK / "LICENSE.TXT")
    yield ("pico-sdk-files.txt", sdk + ": files of it with notices of their own (MIT, CC0)",
           "src/rp2_common/pico_printf (LICENSE):\n\n" + read(SDK / rp2 / "pico_printf/LICENSE") + rule
           + notices(SDK, [rp2 + "pico_stdio_usb/stdio_usb_descriptors.c", rp2 + "pico_rand/rand.c"]))
    yield ("TinyUSB.txt", "TinyUSB " + rev(tusb) + ", LICENSE, and the notices of the linked files with "
           "other authors (MIT)", read(tusb / "LICENSE") + rule
           + notices(tusb, ["src/portable/raspberrypi/rp2040/rp2040_usb.c", "src/common/tusb_fifo.c"]))
    yield ("lwIP.txt", "lwIP " + rev(lwip) + " (2.2.1), COPYING, and the notices of the linked "
           "files with other authors (BSD-3-Clause)", read(lwip / "COPYING") + rule
           + notices(lwip, ["src/core/tcp.c", "src/core/altcp.c", "src/core/ipv4/dhcp.c", "src/core/ipv4/etharp.c",
                            "src/core/ipv4/igmp.c", "src/core/dns.c",
                            "src/apps/mdns/mdns.c", "src/apps/sntp/sntp.c"])
           + "\n" + notices(SDK, [rp2 + "pico_lwip/altcp_tls_mbedtls.c"]))
    yield ("cyw43-driver.txt", "cyw43-driver " + rev(cyw) + ": LICENSE.RP, the terms for Raspberry Pi "
           "chips, then LICENSE, the terms elsewhere (not for commercial use)",
           read(cyw / "LICENSE.RP") + rule + read(cyw / "LICENSE") + rule
           + "The WiFi and Bluetooth firmware of the CYW43439, in the driver's firmware/ directory, has no\n"
           "license text of its own there; wifi_nvram_43439.h says:\n\n"
           + notice(cyw / "firmware/wifi_nvram_43439.h"))
    yield ("BTstack.txt", "BTstack " + rev(bt) + " (1.6.2): pico-sdk's src/rp2_common/pico_btstack/LICENSE.RP, "
           "the terms for Raspberry Pi's Pico W boards and RM2, then BTstack's LICENSE, the terms elsewhere "
           "(not for commercial use)",
           read(SDK / rp2 / "pico_btstack/LICENSE.RP") + rule + read(bt / "LICENSE"))
    yield ("micro-ecc.txt", "BTstack " + rev(bt) + ", 3rd-party/micro-ecc/LICENSE.txt (BSD-2-Clause)",
           read(bt / "3rd-party/micro-ecc/LICENSE.txt"))
    yield ("Bluepad32.txt", "Bluepad32 " + rev(bp) + ", LICENSE (Apache-2.0). Changed here: "
           "src/components/bluepad32/bt/uni_bt_bredr.c, by patches/bluepad32/0001-keyboard-pin-timeout.patch",
           read(bp / "LICENSE"))
    yield ("Bluepad32-files.txt", "Bluepad32 " + rev(bp) + ": files of it with notices of their own "
           "(BlueKitchen's terms, not for commercial use; Zlib)",
           notices(bp / comp, ["bt/uni_bt.c", "bt/uni_bt_le.c", "bt/uni_bt_sdp.c",
                               "controller/uni_controller_type.c"]))
    yield ("mbedTLS.txt", "Mbed TLS " + rev(mbed) + " (3.6.6), LICENSE (Apache-2.0 or GPL-2.0-or-later; "
           "used here under Apache-2.0)", read(mbed / "LICENSE"))
    if NEWLIB.exists():
        yield ("newlib.txt", "newlib 4.4.0, the C library of the arm-none-eabi compiler: "
               "/usr/share/doc/libnewlib-arm-none-eabi/copyright of Debian's and Ubuntu's package", read(NEWLIB))


# What the linker's map may show, and the text that covers it. Anything else stops `check`.
LINKED = [
    (r"third_party/pico-sdk/lib/btstack/3rd-party/micro-ecc/", "micro-ecc.txt"),
    (r"third_party/pico-sdk/lib/btstack/3rd-party/rijndael/", None),  # public domain
    (r"third_party/pico-sdk/lib/btstack/(src|platform)/", "BTstack.txt"),
    (r"third_party/pico-sdk/lib/cyw43-driver/", "cyw43-driver.txt"),
    (r"third_party/pico-sdk/lib/lwip/", "lwIP.txt"),
    (r"third_party/pico-sdk/lib/tinyusb/", "TinyUSB.txt"),
    (r"third_party/pico-sdk/lib/mbedtls/library/", "mbedTLS.txt"),
    (r"third_party/pico-sdk/src/|bs2_default_padded_checksummed|/boot_stage2/", "pico-sdk.txt"),
    (r"libbluepad32_cclink\.a\(", "Bluepad32.txt"),
    (r"/lib(c|g|m|nosys)(_nano)?\.a\(", "newlib.txt"),
    (r"/libgcc\.a\(|/crt[in]\.o|/crt(begin|end)\.o", None),  # GCC Runtime Library Exception: no notice
    (r"CMakeFiles/cclink\.dir/src/", "LICENSE"),
]


def check(build=None):
    bad = []
    done = set()
    for name, source, body in texts():
        done.add(name)
        want = "Source: " + source + "\n\n" + body
        p = OUT / name
        if not p.exists() or p.read_text(encoding="utf-8") != want:
            bad.append("licenses/%s is not the text of the pinned source" % name)
    if not NEWLIB.exists():
        done.add("newlib.txt")
        print("newlib.txt not compared: no", NEWLIB)
    listed = (OUT / "README.md").read_text(encoding="utf-8")
    for p in sorted(OUT.glob("*.txt")):
        if p.name not in done:
            bad.append("licenses/%s: nothing makes it" % p.name)
        if "`%s`" % p.name not in listed:
            bad.append("licenses/README.md does not name %s" % p.name)
    if build:
        text = (Path(build) / "cclink.elf.map").read_text(errors="replace")
        text = text[text.index("Linker script and memory map"):]
        used = set()
        for o in set(re.findall(r"0x[0-9a-f]+ +0x(?!0\s)[0-9a-f]+ (\S+\.o(?:bj)?\)?)", text)):
            for pattern, name in LINKED:
                if re.search(pattern, o):
                    used.add(name)
                    break
            else:
                bad.append("linked, and in no list of tools/licenses.py: " + o)
        print("linked parts:", ", ".join(sorted(u for u in used if u)))
    for b in bad:
        print("licenses: " + b, file=sys.stderr)
    if bad:
        sys.exit(1)
    print("licenses: PASS (%d texts)" % len(done))


def main(argv):
    if argv[:1] == ["update"] and len(argv) == 1:
        for name, source, body in texts():
            (OUT / name).write_text("Source: " + source + "\n\n" + body, encoding="utf-8")
            print("licenses/" + name)
    elif argv[:1] == ["check"] and len(argv) <= 2:
        check(*argv[1:])
    elif argv[:1] == ["zip"] and len(argv) == 3:
        check(argv[1])
        with zipfile.ZipFile(argv[2], "w", zipfile.ZIP_DEFLATED) as z:
            z.write(ROOT / "LICENSE", "copper-and-code-link.txt")
            z.write(OUT / "README.md", "LICENSES.md")
            for p in sorted(OUT.glob("*.txt")):
                z.write(p, p.name)
        print(argv[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
