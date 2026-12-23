#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Host tests without hardware: frame layer on CPython and MicroPython, then the host module on
# the MicroPython unix port against the PC simulator and two local TCP servers.
#   MPY=/path/to/micropython MPYLIB=/path/to/micropython/extmod tests/run.sh
# MPY: a MicroPython unix binary (v1.29); MPYLIB: the extmod/ directory of its sources (asyncio).
# Without them: micropython from PATH, or the checkouts of Copper and Code's other repositories
# next to this one.
set -euo pipefail
cd "$(dirname "$0")/.."
first() { local f; for f in "$@"; do if [ -e "$f" ]; then echo "$f"; return; fi; done; }
MPY=${MPY:-$(first ../mpy-exec/build/unix-v129/micropython "$(command -v micropython || true)")}
MPYLIB=${MPYLIB:-$(first ../copper-and-code-mcu-boards/{main/,}.work/micropython/extmod)}
[ -x "$MPY" ] || { echo "no MicroPython unix binary: set MPY (see the top of tests/run.sh)" >&2; exit 2; }
[ -d "$MPYLIB/asyncio" ] || { echo "no MicroPython extmod/: set MPYLIB (see the top of tests/run.sh)" >&2; exit 2; }
echo "== one release: the host's VERSION and the companion's FW_VERSION"
H=$(sed -n 's/^VERSION = "\(.*\)".*/\1/p' host/cclink/link.py)
C=$(sed -n 's/^#define FW_VERSION "cclink \(.*\)"/\1/p' companion/src/companion.h)
[ -n "$H" ] && [ "$H" = "$C" ] && echo "PASS $H" || { echo "FAIL host '$H', companion '$C'" >&2; exit 1; }
echo "== companion keyboard translation, C"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cc -Wall -Wextra -Werror -Icompanion/src -o "$T/test_repl_input" companion/tests/test_repl_input.c companion/src/repl_input.c
"$T/test_repl_input"
echo "== a WiFi scan and a join that meet, C"
cc -Wall -Wextra -Werror -Icompanion/src -o "$T/test_scan" companion/tests/test_scan.c
"$T/test_scan"
echo "== frames, CPython"; python3 -I tests/test_frame.py
echo "== HID report maps (blehid), CPython"; python3 -I tests/test_hidmap.py > /dev/null && echo PASS
echo "== HID report maps (blehid), MicroPython"; "$MPY" tests/test_hidmap.py > /dev/null && echo PASS
echo "== key translation (blehid.keytext) = the companion's C, CPython"
cc -Wall -Wextra -Werror -Icompanion/src -o "$T/keytext_dump" tests/keytext_dump.c companion/src/repl_input.c
"$T/keytext_dump" > "$T/keytext_c.txt"
KEYTEXT_C="$T/keytext_c.txt" python3 -I tests/test_keytext.py
echo "== key translation (blehid.keytext), MicroPython"; "$MPY" tests/test_keytext.py
echo "== blehid (pairing, bonds, coming back) with a stand-in bluetooth, MicroPython"
"$MPY" tests/test_blehid_core.py | tail -1
echo "== blehid.input (typed text, terminal, pad, mouse), MicroPython"; "$MPY" tests/test_blehid_input.py | tail -1
echo "== frames, MicroPython"; "$MPY" tests/test_frame.py
tests/tls_certs.sh "$T/tls" > /dev/null
TLS_CERT_DIR="$T/tls" python3 -I tests/servers.py > "$T/servers.log" & PIDS=$!
trap 'kill $PIDS 2>/dev/null; rm -rf "$T"' EXIT
wait_port() {
    python3 -c "
import socket, sys, time
for i in range(200):
    try: socket.create_connection(('127.0.0.1', int(sys.argv[1])), 0.2).close(); break
    except OSError: time.sleep(0.05)
else: sys.exit('nothing answers on port ' + sys.argv[1])
" "$1"
}
for p in 7701 7702 7706 7708; do wait_port $p; done

# The tests against the simulator run at the same time, each with a simulator of its own
PORT=7720
NAMES=()
sim_test() {  # title, MicroPython binary, test file
    PORT=$((PORT + 1))
    local log="$T/$PORT" port=$PORT
    SIM_TLS_CA="$T/tls/ca.pem" python3 -I sim/companion_sim.py --port $port > "$log.sim" & PIDS="$PIDS $!"
    (
        wait_port $port
        rc=0
        CCLINK_SIM=127.0.0.1:$port MICROPYPATH=".frozen:$MPYLIB" "$2" "tests/$3" > "$log.out" 2>&1 || rc=$?
        echo $rc > "$log.rc"
    ) & TESTS="${TESTS:-} $!"
    NAMES+=("$PORT|$1")
}
sim_test "host module, MicroPython unix + simulator" "$MPY" test_host.py
sim_test "N2: servers, UDP, mDNS, MicroPython unix + simulator" "$MPY" test_n2.py
sim_test "N3: Bluetooth input events, MicroPython unix + simulator" "$MPY" test_n3.py
sim_test "N4: TLS, MicroPython unix + simulator" "$MPY" test_n4.py
sim_test "mouse, MicroPython unix + simulator" "$MPY" test_mouse.py
sim_test "the link comes back by itself, MicroPython unix + simulator" "$MPY" test_relink.py
sim_test "no companion, another release, MicroPython unix + simulator" "$MPY" test_absent.py
LVMPY=${LVMPY:-../copper-and-code-studio/runtime/out/build/micropython}
if [ -x "$LVMPY" ]; then
    sim_test "mouse as an LVGL pointer, the Studio's unix MicroPython with LVGL + simulator" "$LVMPY" test_mouse.py
fi
wait $TESTS || true
BAD=0
for n in "${NAMES[@]}"; do
    echo "== ${n#*|}"; cat "$T/${n%%|*}.out"
    [ "$(cat "$T/${n%%|*}.rc" 2>/dev/null)" = 0 ] || { BAD=$((BAD + 1)); echo "FAILED: ${n#*|}"; }
done
[ $BAD = 0 ] || { echo "run.sh: $BAD of the simulator tests failed" >&2; exit 1; }
echo "run.sh: all passed"
