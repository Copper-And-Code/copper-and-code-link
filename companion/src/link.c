// SPDX-License-Identifier: MIT
// The link: UART1 (GP4 TX, GP5 RX, GP6 CTS, GP7 RTS) with RTS/CTS, interrupt-driven rings,
// COBS frames with CRC-32 (docs/link.md section 2).
//
// The UART IRQ only moves bytes between the FIFOs and two rings. Everything else runs in the
// CYW43 async context (the "worker"), the same context as lwIP, so no locks are needed there.
// When the RX ring is full the IRQ stops reading: the RX FIFO fills, RTS goes high and the host
// stops sending. Nothing is dropped.
#include <string.h>

#include "pico/cyw43_arch.h"
#include "pico/stdlib.h"
#include "hardware/irq.h"
#include "hardware/sync.h"
#include "hardware/uart.h"

#include "companion.h"

#define LINK_UART uart1
#define LINK_IRQ UART1_IRQ
#define BAUD 3000000

#define RXR 16384u
#define TXR 16384u
static uint8_t rxr[RXR], txr[TXR];
static volatile uint32_t rx_head, rx_tail, tx_head, tx_tail;  // free running
static volatile bool rx_paused;
static volatile bool tx_want;  // the worker stopped for lack of TX room: wake it at half empty

uint32_t st_rx, st_tx, st_crc, st_cobs, st_dropped;

static async_when_pending_worker_t rx_worker;

static void rx_work(async_context_t *ctx, async_when_pending_worker_t *w);

static void uart_irq(void) {
    uart_hw_t *hw = uart_get_hw(LINK_UART);
    bool got = false;
    while (!(hw->fr & UART_UARTFR_RXFE_BITS)) {
        if (rx_head - rx_tail >= RXR) {
            // ring full: stop taking bytes, the FIFO fills and RTS holds the host
            rx_paused = true;
            hw_clear_bits(&hw->imsc, UART_UARTIMSC_RXIM_BITS | UART_UARTIMSC_RTIM_BITS);
            break;
        }
        rxr[rx_head % RXR] = (uint8_t)hw->dr;
        rx_head++;
        got = true;
    }
    while (tx_tail != tx_head && !(hw->fr & UART_UARTFR_TXFF_BITS)) {
        hw->dr = txr[tx_tail % TXR];
        tx_tail++;
    }
    if (tx_tail == tx_head) {
        hw_clear_bits(&hw->imsc, UART_UARTIMSC_TXIM_BITS);
    }
    if (tx_want && tx_head - tx_tail <= TXR / 2) {
        tx_want = false;
        got = true;
    }
    if (got) {
        async_context_set_work_pending(cyw43_arch_async_context(), &rx_worker);
    }
}

size_t link_tx_space(void) {
    return TXR - (tx_head - tx_tail);
}

void link_want_tx(void) {
    tx_want = true;
}

static void tx_kick(void) {
    uint32_t s = save_and_disable_interrupts();
    uart_hw_t *hw = uart_get_hw(LINK_UART);
    while (tx_tail != tx_head && !(hw->fr & UART_UARTFR_TXFF_BITS)) {
        hw->dr = txr[tx_tail % TXR];
        tx_tail++;
    }
    if (tx_tail != tx_head) {
        hw_set_bits(&hw->imsc, UART_UARTIMSC_TXIM_BITS);
    }
    restore_interrupts(s);
}

// ---- CRC-32 (IEEE, as zlib and binascii.crc32) ----

static uint32_t crc_table[256];

static void crc_init(void) {
    for (uint32_t i = 0; i < 256; i++) {
        uint32_t c = i;
        for (int k = 0; k < 8; k++) {
            c = (c & 1) ? 0xEDB88320u ^ (c >> 1) : c >> 1;
        }
        crc_table[i] = c;
    }
}

static uint32_t crc_update(uint32_t c, const uint8_t *b, size_t n) {
    for (size_t i = 0; i < n; i++) {
        c = crc_table[(c ^ b[i]) & 0xFF] ^ (c >> 8);
    }
    return c;
}

// ---- sending ----

static uint8_t ev_seq[256];
static bool ev_seq_valid[256];

void link_reset_events(int chan) {
    if (chan < 0) {
        memset(ev_seq_valid, 0, sizeof(ev_seq_valid));
    } else {
        ev_seq_valid[chan] = false;
    }
}

// COBS-encode the body (header, a, b, crc) straight into the TX ring.
bool link_send(uint8_t kind, uint8_t chan, uint8_t seq, uint8_t op,
               const void *a, size_t na, const void *b, size_t nb) {
    size_t n = na + nb;
    if (n > MAX_PAYLOAD) {
        return false;
    }
    size_t body_len = 6 + n + 4;
    size_t worst = body_len + body_len / 254 + 2;
    if (link_tx_space() < worst) {
        return false;
    }
    uint8_t hdr[6] = {kind, chan, seq, op, (uint8_t)n, (uint8_t)(n >> 8)};
    uint32_t c = 0xFFFFFFFFu;
    c = crc_update(c, hdr, 6);
    c = crc_update(c, a, na);
    c = crc_update(c, b, nb);
    c ^= 0xFFFFFFFFu;
    uint8_t tail[4] = {(uint8_t)c, (uint8_t)(c >> 8), (uint8_t)(c >> 16), (uint8_t)(c >> 24)};
    const uint8_t *parts[4] = {hdr, a, b, tail};
    size_t lens[4] = {6, na, nb, 4};

    // COBS: code byte position is reserved, filled when the block ends
    uint32_t code_pos = tx_head;
    uint8_t code = 1;
    uint32_t w = tx_head + 1;
    for (int k = 0; k < 4; k++) {
        for (size_t i = 0; i < lens[k]; i++) {
            uint8_t v = parts[k][i];
            if (v == 0) {
                txr[code_pos % TXR] = code;
                code_pos = w++;
                code = 1;
            } else {
                txr[w++ % TXR] = v;
                if (++code == 0xFF) {
                    txr[code_pos % TXR] = code;
                    code_pos = w++;
                    code = 1;
                }
            }
        }
    }
    txr[code_pos % TXR] = code;
    txr[w++ % TXR] = 0;  // delimiter
    tx_head = w;
    st_tx++;
    tx_kick();
    return true;
}

bool link_reply(uint8_t chan, uint8_t seq, uint8_t op, int16_t err, const void *p, size_t n) {
    uint8_t e[2];
    put16(e, (uint16_t)err);
    return link_send(K_REP, chan, seq, op, e, 2, p, n);
}

bool link_event(uint8_t chan, uint8_t op, const void *p, size_t n) {
    uint8_t seq = ev_seq_valid[chan] ? (uint8_t)(ev_seq[chan] + 1) : 0;
    if (!link_send(K_EVT, chan, seq, op, p, n, NULL, 0)) {
        return false;
    }
    ev_seq[chan] = seq;
    ev_seq_valid[chan] = true;
    return true;
}

// ---- receiving ----

#define ENC_MAX (6 + MAX_PAYLOAD + 4 + (6 + MAX_PAYLOAD + 4) / 254 + 2)
static uint8_t enc[ENC_MAX];
static size_t enc_len;
static bool enc_overflow;
static uint8_t body[6 + MAX_PAYLOAD + 4];

static void frame_done(void) {
    if (enc_overflow || enc_len == 0) {
        if (enc_overflow) {
            st_dropped++;
        }
        enc_len = 0;
        enc_overflow = false;
        return;
    }
    // COBS decode
    size_t i = 0, o = 0;
    while (i < enc_len) {
        uint8_t c = enc[i];
        if (c == 0 || i + c > enc_len) {
            st_cobs++;
            enc_len = 0;
            return;
        }
        size_t k = c - 1;
        if (o + k > sizeof(body)) {
            st_dropped++;
            enc_len = 0;
            return;
        }
        memcpy(body + o, enc + i + 1, k);
        o += k;
        i += c;
        if (c < 0xFF && i < enc_len) {
            if (o >= sizeof(body)) {
                st_dropped++;
                enc_len = 0;
                return;
            }
            body[o++] = 0;
        }
    }
    enc_len = 0;
    if (o < 10) {
        st_dropped++;
        return;
    }
    uint32_t c = crc_update(0xFFFFFFFFu, body, o - 4) ^ 0xFFFFFFFFu;
    if (c != get32(body + o - 4)) {
        st_crc++;
        return;
    }
    uint16_t n = get16(body + 4);
    if (body[0] > K_EVT || n != o - 10) {
        st_dropped++;
        return;
    }
    st_rx++;
    if (body[0] == K_REQ) {
        proto_request(body[1], body[2], body[3], body + 6, n);
    } else if (body[0] == K_EVT) {
        proto_host_event(body[1], body[2], body[3], body + 6, n);
    }
}

void link_poll(void) {
    // Keep room for the replies: a request is read only when a full frame can be answered.
    if (rx_tail != rx_head && link_tx_space() < ENC_MAX + 16) {
        link_want_tx();
    }
    while (rx_tail != rx_head && link_tx_space() >= ENC_MAX + 16) {
        uint8_t v = rxr[rx_tail % RXR];
        rx_tail++;
        if (v == 0) {
            frame_done();
        } else if (enc_len < sizeof(enc)) {
            enc[enc_len++] = v;
        } else {
            enc_overflow = true;
        }
    }
    if (rx_paused && rx_head - rx_tail < RXR / 2) {
        rx_paused = false;
        hw_set_bits(&uart_get_hw(LINK_UART)->imsc, UART_UARTIMSC_RXIM_BITS | UART_UARTIMSC_RTIM_BITS);
    }
}

static void rx_work(async_context_t *ctx, async_when_pending_worker_t *w) {
    (void)ctx;
    (void)w;
    link_poll();
    net_pump();
}

void link_init(void) {
    crc_init();
    uart_init(LINK_UART, BAUD);
    gpio_set_function(4, GPIO_FUNC_UART);
    gpio_set_function(5, GPIO_FUNC_UART);
    gpio_set_function(6, GPIO_FUNC_UART);
    gpio_set_function(7, GPIO_FUNC_UART);
    uart_set_hw_flow(LINK_UART, true, true);
    uart_set_fifo_enabled(LINK_UART, true);
    rx_worker.do_work = rx_work;
    async_context_add_when_pending_worker(cyw43_arch_async_context(), &rx_worker);
    irq_set_exclusive_handler(LINK_IRQ, uart_irq);
    irq_set_enabled(LINK_IRQ, true);
    uart_set_irqs_enabled(LINK_UART, true, false);
}
