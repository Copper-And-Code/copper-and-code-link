// SPDX-License-Identifier: MIT
// Requests and host events, by channel (docs/link.md sections 3-5).
#include <string.h>

#include <malloc.h>

#include "pico/stdlib.h"

#include "lwip/memp.h"
#include "lwip/stats.h"

#include "companion.h"

static uint32_t hello_fields(uint8_t *b) {
    put16(b, PROTOCOL);
    put16(b + 2, MAX_PAYLOAD);
    b[4] = MAX_SOCKETS;
    put32(b + 5, CAP_STA | CAP_TCP | CAP_TCP_SERVER | CAP_UDP | CAP_DNS | CAP_MDNS | CAP_TLS | CAP_STORED_WIFI |
                    CAP_BT_KEYBOARD | CAP_BT_GAMEPAD | CAP_ATTN | CAP_MOUSE);
    size_t i = 9;
    const char *fw = FW_VERSION;
    const char *board = "Pico W (RP2040, CYW43439)";
    b[i++] = (uint8_t)strlen(fw);
    memcpy(b + i, fw, strlen(fw));
    i += strlen(fw);
    b[i++] = (uint8_t)strlen(board);
    memcpy(b + i, board, strlen(board));
    i += strlen(board);
    return i;
}

void proto_hello_event(void) {
    uint8_t b[96];
    uint32_t n = hello_fields(b);
    link_reset_events(-1);
    link_event(CH_SYS, OP_HELLO, b, n);
}

static void sys_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    uint8_t b[96];
    switch (op) {
        case OP_HELLO:
            net_reset();
            bt_reset();
            link_reset_events(-1);
            link_reply(CH_SYS, seq, op, 0, b, hello_fields(b));
            // u16 protocol, u16 max_payload and, since 0.7.0, str release. Always answered: the
            // host, told our protocol, decides whether it can go on (docs/link.md, "Releases").
            if (n >= 5 && n >= 5u + p[4]) {
                LOG("link: HELLO from the host, %.*s\n", p[4], (const char *)p + 5);
            } else {
                LOG("link: HELLO from the host, a release before 0.7.0\n");
            }
            if (n >= 2 && get16(p) != PROTOCOL) {
                LOG("link: the host speaks protocol %u, this firmware %u: write the same release on both\n",
                    get16(p), PROTOCOL);
            }
            break;
        case OP_PING:
            link_reply(CH_SYS, seq, op, 0, p, n);
            break;
        case OP_STATS:
            put32(b, st_rx);
            put32(b + 4, st_tx);
            put32(b + 8, st_crc);
            put32(b + 12, st_cobs);
            put32(b + 16, st_dropped);
            put32(b + 20, to_ms_since_boot(get_absolute_time()));
            {
                // appended in draft 0.4: memory, so a long run can show a leak
                extern char __StackLimit, __bss_end__;
                struct mallinfo m = mallinfo();
                uint32_t total = (uint32_t)(&__StackLimit - &__bss_end__);
                put32(b + 24, total - (uint32_t)m.arena + (uint32_t)m.fordblks);
                put32(b + 28, lwip_stats.mem.used);
                put32(b + 32, lwip_stats.mem.max);
                put32(b + 36, lwip_stats.memp[MEMP_TCP_PCB]->used);
                put32(b + 40, lwip_stats.memp[MEMP_PBUF_POOL]->used);
            }
            link_reply(CH_SYS, seq, op, 0, b, 44);
            break;
        case OP_LOG_LEVEL:
            link_reply(CH_SYS, seq, op, 0, NULL, 0);
            break;
        case OP_ATTN_TEST: {
            uint8_t level = bt_attn_test(n && p[0]);
            link_reply(CH_SYS, seq, op, 0, &level, 1);
            break;
        }
        case OP_LOG_READ: {
            static uint8_t lb[512];
            link_reply(CH_SYS, seq, op, 0, lb, log_read(lb, sizeof(lb)));
            break;
        }
        default:
            link_reply(CH_SYS, seq, op, E_OPNOTSUPP, NULL, 0);
    }
}

void proto_request(uint8_t chan, uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    if (chan == CH_SYS) {
        sys_request(seq, op, p, n);
    } else if (chan == CH_WIFI) {
        wifi_request(seq, op, p, n);
    } else if (chan == CH_NAMES) {
        names_request(seq, op, p, n);
    } else if (chan == CH_BT) {
        bt_request(seq, op, p, n);
    } else if (chan == CH_TLS) {
        tls_request(seq, op, p, n);
    } else if (chan >= CH_SOCK && chan < CH_SOCK + MAX_SOCKETS) {
        sock_request(chan - CH_SOCK, seq, op, p, n);
    } else {
        link_reply(chan, seq, op, E_OPNOTSUPP, NULL, 0);
    }
}

void proto_host_event(uint8_t chan, uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    if (chan >= CH_SOCK && chan < CH_SOCK + MAX_SOCKETS) {
        sock_host_event(chan - CH_SOCK, seq, op, p, n);
    }
    // events on other channels are not defined for the host: ignored
}
