# Licenses of the companion firmware

The texts of the licenses of what the firmware image `cclink.uf2` holds. Keep them with the
image when you pass it on: `tools/licenses.py zip` puts them in one file.

**Our code is MIT. The radio stack is not open source:** BTstack and the CYW43 driver come
under their owners' terms, which allow this use on Raspberry Pi's hardware only, and the radio
chip's own firmware is a binary with no license text. The image as a whole is not under MIT.

Read from the linker's map of a build (last checked: `cclink 0.7.0`) and from the files of
`third_party/` at the revisions that `scripts/setup-deps.sh` pins, on 2026-12-23:

| Part | License | Text |
|---|---|---|
| Copper and Code Link: `companion/src` | MIT | `../LICENSE` (`copper-and-code-link.txt` in the zip) |
| Raspberry Pi Pico SDK 2.3.0 (`98a542c1a6`) | BSD-3-Clause | `pico-sdk.txt` |
| In the Pico SDK: `pico_printf` (Marco Paland), the USB descriptors (Damien P. George), the random generator's algorithms | MIT, MIT, CC0 | `pico-sdk-files.txt` |
| TinyUSB, the SDK's pin (`86ad6e56c1`) | MIT | `TinyUSB.txt` |
| lwIP 2.2.1, with its mDNS and SNTP applications and the SDK's copy of `altcp_tls_mbedtls.c` | BSD-3-Clause | `lwIP.txt` |
| cyw43-driver, the SDK's pin (`055d64274b`), by George Robotics | **`LICENSE.RP`**: "solely with" Raspberry Pi's chips. Elsewhere `LICENSE`: not for commercial use | `cyw43-driver.txt` |
| The WiFi and Bluetooth firmware of the CYW43439, in the driver's `firmware/` directory (`wb43439A0_7_95_49_00_combined.h`, `cyw43_btfw_43439.h`, `wifi_nvram_43439.h`) | **no license text of its own** (question 3) | the end of `cyw43-driver.txt` |
| BTstack 1.6.2, the SDK's pin (`075a0780f0`), by BlueKitchen | **the SDK's `pico_btstack/LICENSE.RP`**: only with Pico W, Pico WH, Pico 2 W, Pico 2 WH, RM2 and products made with them. Elsewhere `LICENSE`: not for commercial use | `BTstack.txt` |
| In BTstack: micro-ecc (Kenneth MacKay); `rijndael.c` | BSD-2-Clause; public domain | `micro-ecc.txt` |
| Bluepad32 (`80d6314e46`), one file changed by `patches/bluepad32/` | Apache-2.0, but for the next row | `Bluepad32.txt` |
| In Bluepad32: `uni_bt.c`, `uni_bt_le.c`, `uni_bt_sdp.c`, made from BTstack's examples; `uni_controller_type.c`, from SDL (Valve) | **BlueKitchen's terms: not for commercial use** (question 2); Zlib | `Bluepad32-files.txt` |
| Mbed TLS 3.6.6 (`0bebf8b8c7`) | Apache-2.0 (or GPL-2.0-or-later: we take the first) | `mbedTLS.txt` |
| newlib, the compiler's C library | BSD and similar, by file | `newlib.txt` |
| 12 root certificates in `companion/src/roots_builtin.c`, from Mozilla's list through Ubuntu's `ca-certificates` 20261130 | question 4 | - |

The GCC runtime library (libgcc) is under the GCC Runtime Library Exception, which asks for no
notice.

`tools/licenses.py check companion/build` compares the texts with the pinned sources, and stops
if the image links something this list does not cover.

## Open questions

What we read in the texts and could not settle by ourselves. This is not legal advice.

1. **The image as a download.** `LICENSE.RP` of BTstack gives its rights to whoever bought one
   of the named boards, says they cannot be passed on ("non-transferable, non-sublicensable"),
   and allows distributing BTstack "as part of these Products or Customer Products or their
   related documentation or SDKs". Whether a `.uf2` offered for download, without the board,
   is one of these cases is not written there.
2. **Three files of Bluepad32** are made from BTstack's test and example code and carry
   BlueKitchen's non-commercial terms. `LICENSE.RP` speaks of "BTstack"; whether it reaches
   code of BTstack copied into another project is not written. Bluepad32's README tells who
   makes a commercial product for the Pico W "You are already covered by Raspberry Pi License",
   and does not name these files.
3. **The radio firmware** has no license file. The driver's two licenses are one directory
   up and speak of "this software"; one of the three files says "Copyright Broadcom
   Corporation". We read it as covered by the driver's terms; nobody has written so.
4. **The root certificates** come from Mozilla's `certdata.txt`, which is under MPL-2.0.
   Whether single certificates taken out of it still are is not settled; the file they are in
   says which they are and how they were made (`tools/roots_bundle.py`).
5. **`companion/bt/btstack_config.h` and `sdkconfig.h`** come from Bluepad32's Pico W example
   (the second with one number changed), and the first from pico-examples before that. The
   files say no license. pico-examples is BSD-3-Clause, with the same text as `pico-sdk.txt`;
   Bluepad32 calls its example code public domain.
6. **`uni_hid_parser_ds3.c`** of Bluepad32 has no license line, and names the Linux kernel and
   RetroArch (both GPL) as the source of "technical info". We take it as the rest of
   Bluepad32.
