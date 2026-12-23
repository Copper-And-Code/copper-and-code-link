// SPDX-License-Identifier: MIT
// scan.h on the PC: a scan and a join that meet. tests/run.sh compiles and runs it.
#include <stdio.h>

#include "scan.h"

static int fails;

static void check(const char *name, bool ok) {
    if (!ok) {
        printf("FAIL %s\n", name);
        fails++;
    }
}

// From t0, a scan asked at once, the join over at join_end, the driver's scan taking scan_ms
// (0: its end is never seen). Returns what came out, and when.
static int play(uint32_t t0, uint32_t join_end, uint32_t scan_ms, uint32_t *start, uint32_t *end) {
    scan_t s = {0};
    bool active = false;
    uint32_t active_end = 0;
    scan_ask(&s, t0);
    for (uint32_t ms = 0; ms < 60000; ms++) {
        uint32_t t = t0 + ms;
        if (active && scan_ms && t == active_end) {
            active = false;
        }
        int r = scan_step(&s, t, ms < join_end, active);
        if (r == SCAN_START) {
            *start = ms;
            active = true;
            active_end = t + scan_ms;
        } else if (r != SCAN_NOTHING) {
            *end = ms;
            check("idle at the end", s.state == SCAN_IDLE);
            check("nothing more", scan_step(&s, t + 1, false, active) == SCAN_NOTHING);
            return r;
        }
    }
    return -1;
}

int main(void) {
    uint32_t a = 0, b = 0;
    check("no join: done", play(1000, 0, 2500, &a, &b) == SCAN_DONE && a == 0 && b == 2500);
    check("waits for the join", play(1000, 4900, 2500, &a, &b) == SCAN_DONE && a == 4900 && b == 7400);
    check("a long join: starts all the same", play(1000, 20000, 2500, &a, &b) == SCAN_DONE && a == SCAN_WAIT_MS);
    check("no end seen: given up", play(1000, 0, 0, &a, &b) == SCAN_LOST && b == SCAN_RUN_MS);
    check("the worst case is under 15 s", play(1000, 20000, 0, &a, &b) == SCAN_LOST && b < 14000);
    check("the clock wraps", play(0xFFFFF000u, 4900, 2500, &a, &b) == SCAN_DONE && a == 4900 && b == 7400);

    // after a lost scan the driver still says active (it never saw the end): the next one works
    scan_t s = {0};
    scan_ask(&s, 0);
    check("start", scan_step(&s, 0, false, true) == SCAN_START);
    check("lost", scan_step(&s, SCAN_RUN_MS, false, true) == SCAN_LOST);
    scan_ask(&s, 9000);
    check("start again", scan_step(&s, 9000, false, true) == SCAN_START);
    check("still on", scan_step(&s, 9001, false, true) == SCAN_NOTHING);
    check("done again", scan_step(&s, 11000, false, false) == SCAN_DONE);

    // a second request while one is on: the same scan, its deadline not moved
    scan_ask(&s, 20000);
    scan_step(&s, 20000, false, true);
    scan_ask(&s, 25000);
    check("one scan for two requests", scan_step(&s, 25000, false, true) == SCAN_NOTHING);
    check("the first deadline holds", scan_step(&s, 20000 + SCAN_RUN_MS, false, true) == SCAN_LOST);

    // a join that looks failed: for 1.7 s (the chip tries again by itself), then for good
    join_fail_t f = {0};
    check("not failed", !join_failed(&f, 0xFFFFFF00u, false));
    check("failed, too early", !join_failed(&f, 0xFFFFFF00u, true));
    check("1.7 s: not yet", !join_failed(&f, 0xFFFFFF00u + 1700, true));
    check("up again", !join_failed(&f, 0xFFFFFF00u + 1701, false));
    check("failed again: counted from here", !join_failed(&f, 0xFFFFFF00u + 3100, true));
    check("not yet", !join_failed(&f, 0xFFFFFF00u + 3100 + JOIN_FAILED_MS - 1, true));
    check("for good", join_failed(&f, 0xFFFFFF00u + 3100 + JOIN_FAILED_MS, true));
    check("the next join starts clean", !join_failed(&f, 0xFFFFFF00u + 9000, false) && !f.on);

    printf("%s\n", fails ? "FAILED" : "PASS");
    return fails != 0;
}
