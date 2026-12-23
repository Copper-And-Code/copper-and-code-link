#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a root certificate bundle for the companion (docs/link.md, channel 4): each
certificate as a u16 length (big endian) and its DER bytes.

    tools/roots_bundle.py --out roots.bin [--c companion/src/roots_builtin.c] [PEM ...]

With no PEM files: the default set, read from /etc/ssl/certs. The C file
is the companion's built-in bundle; the .bin file is what `cclink.tls.roots_put()` uploads."""
import argparse
import base64
import binascii
import hashlib
import os
import re
import subprocess

DEFAULT = [
    "ISRG_Root_X1", "ISRG_Root_X2",                         # Let's Encrypt
    "DigiCert_Global_Root_G2", "DigiCert_Global_Root_G3",   # DigiCert
    "GlobalSign_Root_CA_-_R3",                              # GlobalSign
    "GTS_Root_R1", "GTS_Root_R4",                           # Google Trust Services
    "Amazon_Root_CA_1",                                     # Amazon
    "USERTrust_RSA_Certification_Authority",                # Sectigo
    "USERTrust_ECC_Certification_Authority",
    "SSL.com_TLS_RSA_Root_CA_2022", "SSL.com_TLS_ECC_Root_CA_2022",  # SSL.com (Cloudflare's certificates)
]


def der_of(path):
    text = open(path).read()
    m = re.search(r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", text, re.S)
    if not m:
        raise SystemExit("%s: no certificate" % path)
    return base64.b64decode("".join(m.group(1).split()))


def subject(path):
    r = subprocess.run(["openssl", "x509", "-noout", "-subject", "-enddate", "-in", path],
                       capture_output=True, text=True, check=True)
    return " ".join(r.stdout.split())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--c", help="also write the C source of the built-in bundle")
    ap.add_argument("pem", nargs="*")
    a = ap.parse_args()
    paths = a.pem or ["/etc/ssl/certs/%s.pem" % n for n in DEFAULT]
    bundle = b""
    notes = []
    for p in paths:
        d = der_of(p)
        bundle += len(d).to_bytes(2, "big") + d
        notes.append("%s: %d B, sha256 %s, %s" % (os.path.basename(p), len(d),
                                                  hashlib.sha256(d).hexdigest()[:16], subject(p)))
    if len(bundle) > 32768:
        raise SystemExit("bundle %d B: more than 32 KB" % len(bundle))
    open(a.out, "wb").write(bundle)
    crc = binascii.crc32(bundle)
    print("%d certificates, %d B, CRC-32 %08x" % (len(paths), len(bundle), crc))
    for n in notes:
        print("  " + n)
    if a.c:
        with open(a.c, "w") as f:
            f.write("// SPDX-License-Identifier: MIT\n")
            f.write("// Built-in root certificates, made by tools/roots_bundle.py: do not edit.\n")
            for n in notes:
                f.write("//   %s\n" % n)
            f.write("#include <stddef.h>\n#include <stdint.h>\n\n")
            f.write("const uint8_t roots_builtin[] = {\n")
            for i in range(0, len(bundle), 16):
                f.write("    " + ", ".join("0x%02x" % b for b in bundle[i:i + 16]) + ",\n")
            f.write("};\nconst size_t roots_builtin_len = sizeof(roots_builtin);\n")
            f.write("const uint32_t roots_builtin_crc = 0x%08xu;\n" % crc)


if __name__ == "__main__":
    main()
