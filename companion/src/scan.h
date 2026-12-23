// SPDX-License-Identifier: MIT
// When a WiFi join has failed, when a scan begins and when it is over. Apart from net.c and without the SDK, so that
// companion/tests/test_scan.c runs it on the PC.
//
// Three facts of the CYW43 (seen on 2026-12-23; docs/link.md, "Scanning"): a scan asked for while
// the chip joins a network is broken off, or breaks the join; the driver sees the end of a scan
// only when it ends well; a join can look failed and be up 1.7 s later, because the chip tries
// again by itself. So a failure counts when it lasts, a scan waits for the join, and one that does
// not end is given up.
#pragma once
#include <stdbool.h>
#include <stdint.h>

// Together under the 15 s that the host waits for the reply (host/cclink/wlan.py).
#define SCAN_WAIT_MS 7000  // for the join: about 5 s when the network is there
#define SCAN_RUN_MS 6000

#define JOIN_FAILED_MS 3000

typedef struct {
    bool on;
    uint32_t since;
} join_fail_t;

// failed: the driver says that the join on now has failed. True when it has said so for long.
static inline bool join_failed(join_fail_t *f, uint32_t now, bool failed) {
    if (!failed || !f->on) {
        f->on = failed;
        f->since = now;
    }
    return f->on && now - f->since >= JOIN_FAILED_MS;
}

enum { SCAN_IDLE, SCAN_WAITING, SCAN_RUNNING };              // scan_t.state
enum { SCAN_NOTHING, SCAN_START, SCAN_DONE, SCAN_LOST };     // what net.c has to do now

typedef struct {
    int state;
    uint32_t deadline;
} scan_t;

// The host asks for a scan. One already on answers this request in place of the old one: the host
// has one request at a time on a channel, so it has forgotten the old one (it was restarted).
static inline void scan_ask(scan_t *s, uint32_t now) {
    if (s->state == SCAN_IDLE) {
        s->state = SCAN_WAITING;
        s->deadline = now + SCAN_WAIT_MS;
    }
}

// joining: a join is on; active: the driver has a scan that it has not seen the end of.
static inline int scan_step(scan_t *s, uint32_t now, bool joining, bool active) {
    bool late = (int32_t)(now - s->deadline) >= 0;
    if (s->state == SCAN_WAITING && (!joining || late)) {
        s->state = SCAN_RUNNING;
        s->deadline = now + SCAN_RUN_MS;
        return SCAN_START;
    }
    if (s->state == SCAN_RUNNING && (!active || late)) {
        s->state = SCAN_IDLE;
        return active ? SCAN_LOST : SCAN_DONE;
    }
    return SCAN_NOTHING;
}
