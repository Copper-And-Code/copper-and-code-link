// SPDX-License-Identifier: MIT
// Copper and Code Link companion firmware: shared declarations (docs/link.md, version 1).
#ifndef COMPANION_H
#define COMPANION_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

// The release: the host's is VERSION in host/cclink/link.py (tests/run.sh checks that they agree)
#define FW_VERSION "cclink 0.7.0"
// 1: log every key typed and its text, in clear (bench only: passwords too)
#ifndef CCLINK_KEY_DIAG
#define CCLINK_KEY_DIAG 0
#endif
// 1: log a TLS stream that gives the host nothing for 3 s, with the TLS and TCP state (the
// bench tool of 2026-12-04; it reads lwIP's private altcp TLS state)
#ifndef CCLINK_TLS_DIAG
#define CCLINK_TLS_DIAG 0
#endif
#define PROTOCOL 1
#define MAX_PAYLOAD 1024
#define MAX_SOCKETS 4

// frame kinds
#define K_REQ 0
#define K_REP 1
#define K_EVT 2

// channels
#define CH_SYS 0
#define CH_WIFI 1
#define CH_NAMES 2
#define CH_BT 3
#define CH_TLS 4
#define CH_SOCK 16

// ops
#define OP_HELLO 0x01
#define OP_PING 0x02
#define OP_STATS 0x03
#define OP_LOG_LEVEL 0x04
#define OP_LOG_READ 0x05
#define OP_ATTN_TEST 0x06
#define OP_WIFI_SET 0x10
#define OP_WIFI_JOIN 0x11
#define OP_WIFI_LEAVE 0x12
#define OP_WIFI_STATUS 0x13
#define OP_WIFI_SCAN 0x14
#define OP_WIFI_FORGET 0x15
#define OP_WIFI_STATE 0x18
#define OP_RESOLVE 0x20
#define OP_HOSTNAME 0x21
#define OP_MDNS_ADD 0x22
#define OP_MDNS_DEL 0x23
#define OP_OPEN 0x30
#define OP_CONNECT 0x31
#define OP_SEND 0x32
#define OP_CREDIT 0x33
#define OP_CLOSE 0x34
#define OP_SETOPT 0x35
#define OP_BIND 0x36
#define OP_LISTEN 0x37
#define OP_DATA 0x38
#define OP_CLOSED 0x39
#define OP_PENDING 0x3A
#define OP_WINDOW 0x3B
#define OP_ACCEPT 0x3C
#define OP_SENDTO 0x3D
#define OP_DATAGRAM 0x3E
#define OP_TLS_START 0x3F
#define OP_BT_INPUT_MODE 0x40
#define OP_BT_DEVICES 0x41
#define OP_BT_PAIR 0x42
#define OP_BT_FORGET 0x43
#define OP_BT_TEXT 0x48
#define OP_BT_KEYS 0x49
#define OP_BT_PAD 0x4A
#define OP_BT_DEVICE 0x4B
#define OP_BT_PAIRING 0x4C
#define OP_BT_MOUSE 0x4D
#define OP_TLS_INFO 0x50
#define OP_TLS_ROOTS_PUT 0x51
#define OP_TLS_ROOTS_COMMIT 0x52
#define OP_TLS_ROOTS_RESET 0x53
#define OP_TLS_TIME_SET 0x54

// capability bits
#define CAP_STA (1u << 0)
#define CAP_TCP (1u << 2)
#define CAP_TCP_SERVER (1u << 3)
#define CAP_UDP (1u << 4)
#define CAP_DNS (1u << 5)
#define CAP_MDNS (1u << 6)
#define CAP_TLS (1u << 7)
#define CAP_BT_KEYBOARD (1u << 8)
#define CAP_BT_GAMEPAD (1u << 9)
#define CAP_STORED_WIFI (1u << 10)
#define CAP_ATTN (1u << 11)
#define CAP_MOUSE (1u << 12)

// errno values (docs/link.md section 6)
#define E_IO 5
#define E_BADF 9
#define E_AGAIN 11
#define E_NOMEM 12
#define E_INVAL 22
#define E_MFILE 24
#define E_MSGSIZE 90
#define E_OPNOTSUPP 95
#define E_ADDRINUSE 98
#define E_CONNABORTED 103
#define E_CONNRESET 104
#define E_NOTCONN 107
#define E_TIMEDOUT 110
#define E_CONNREFUSED 111
#define E_HOSTUNREACH 113
#define E_ALREADY 114

// ---- link.c: UART, frames ----
void link_init(void);
void link_poll(void);              // decode received frames, dispatch (async context)
size_t link_tx_space(void);        // bytes free in the TX ring
void link_want_tx(void);           // run the worker again when the TX ring is half empty
#define LINK_RESERVE (2 * (MAX_PAYLOAD + 32))  // TX room kept for replies
// Send a frame whose payload is a then b (either may be empty). False: no room, nothing sent.
bool link_send(uint8_t kind, uint8_t chan, uint8_t seq, uint8_t op,
               const void *a, size_t na, const void *b, size_t nb);
bool link_reply(uint8_t chan, uint8_t seq, uint8_t op, int16_t err, const void *p, size_t n);
bool link_event(uint8_t chan, uint8_t op, const void *p, size_t n);
void link_reset_events(int chan);  // -1: all channels
extern uint32_t st_rx, st_tx, st_crc, st_cobs, st_dropped;

// ---- proto.c: request dispatch ----
void proto_request(uint8_t chan, uint8_t seq, uint8_t op, const uint8_t *p, size_t n);
void proto_host_event(uint8_t chan, uint8_t seq, uint8_t op, const uint8_t *p, size_t n);
void proto_hello_event(void);
size_t log_read(uint8_t *b, size_t max);
uint8_t bt_attn_test(bool pulse);

// ---- net.c: WiFi, DNS, sockets ----
void net_init(void);
void net_reset(void);              // HELLO: close every socket
void net_tick(void);               // periodic: WiFi state, timeouts
void net_pump(void);               // move data while the TX ring has room
void wifi_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n);
void names_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n);
void mdns_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n);
void sock_request(int slot, uint8_t seq, uint8_t op, const uint8_t *p, size_t n);
void sock_host_event(int slot, uint8_t seq, uint8_t op, const uint8_t *p, size_t n);

// ---- bt.c: Bluetooth input, channel 3 ----
void bt_init(void);
void bt_reset(void);               // HELLO: input events off
void bt_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n);

// ---- tls.c: roots, clock, client configuration (channel 4, phase N4) ----
#define TLS_MAX 1                  // TLS connections at once (about 40 KB of heap each)
struct altcp_tls_config;
struct mbedtls_x509_crt;
extern int tls_in_use;
struct altcp_tls_config *tls_config(void);
int tls_roots_chain(struct mbedtls_x509_crt *chain);  // the roots in use; count or -1
bool tls_clock_ok(void);
void tls_wifi_up(void);            // starts SNTP
void tls_set_time_sntp(uint32_t sec, uint32_t us);
void tls_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n);
void tls_service(void);            // main loop: pending flash write of the roots

// ---- store.c: credentials in flash ----
bool store_load(char *ssid, size_t ns, char *pass, size_t np);
void store_save_later(const char *ssid, const char *pass);  // written from the main loop
void store_forget_later(void);
void store_service(void);          // main loop: does the pending flash write

// little-endian helpers
static inline void put16(uint8_t *b, uint16_t v) { b[0] = v; b[1] = v >> 8; }
static inline void put32(uint8_t *b, uint32_t v) { b[0] = v; b[1] = v >> 8; b[2] = v >> 16; b[3] = v >> 24; }
static inline uint16_t get16(const uint8_t *b) { return b[0] | (b[1] << 8); }
static inline uint32_t get32(const uint8_t *b) { return b[0] | (b[1] << 8) | (b[2] << 16) | ((uint32_t)b[3] << 24); }

// debug log on UART0 GP0 (output only); never prints a password
#define LOG(...) printf(__VA_ARGS__)

#endif
