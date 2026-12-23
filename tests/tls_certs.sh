#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# A test CA and a server certificate for localhost / 127.0.0.1 (and $1, an IP of the PC, for the
# board tests), for the TLS echo server of tests/servers.py.   tests/tls_certs.sh DIR [IP]
set -euo pipefail
d="$1"; ip="${2:-127.0.0.1}"
mkdir -p "$d"; cd "$d"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 -subj "/CN=cclink test CA" \
    -keyout ca.key -out ca.pem 2>/dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=localhost" \
    -keyout server.key -out server.csr 2>/dev/null
printf "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:%s\nbasicConstraints=CA:FALSE\n" "$ip" > ext.cnf
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 30 \
    -extfile ext.cnf -out server.pem 2>/dev/null
echo "test certificates in $d"
