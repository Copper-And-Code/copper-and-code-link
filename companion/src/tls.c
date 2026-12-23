// SPDX-License-Identifier: MIT
// TLS for the link (docs/link.md channel 4 and TLS_START, phase N4): the root certificates
// (built in, or a bundle stored in flash), the clock (SNTP or the host), and the client
// configuration shared by the TLS sockets of net.c.
#include <string.h>
#include <sys/time.h>
#include <time.h>

#include "hardware/flash.h"
#include "pico/flash.h"
#include "pico/stdlib.h"

#include "lwip/altcp_tls.h"
#include "lwip/apps/sntp.h"
#include "mbedtls/platform_time.h"
#include "mbedtls/ssl.h"
#include "mbedtls/x509_crt.h"

#include "companion.h"

extern const uint8_t roots_builtin[];
extern const size_t roots_builtin_len;
extern const uint32_t roots_builtin_crc;

// Flash: one header sector, then the bundle (32 KB), below the WiFi credentials sector
// (store.c) and BTstack's two sectors at the end of the flash.
#define ROOTS_MAX (32 * 1024)
#define ROOTS_HDR (PICO_FLASH_SIZE_BYTES - 4 * FLASH_SECTOR_SIZE - FLASH_SECTOR_SIZE - ROOTS_MAX)
#define ROOTS_DATA (ROOTS_HDR + FLASH_SECTOR_SIZE)
#define ROOTS_MAGIC 0x52544343u  // "CCTR"

typedef struct {
    uint32_t magic, len, crc, count, check;
} roots_hdr_t;

static const roots_hdr_t *stored(void) {
    const roots_hdr_t *h = (const roots_hdr_t *)(XIP_BASE + ROOTS_HDR);
    if (h->magic != ROOTS_MAGIC || h->len == 0 || h->len > ROOTS_MAX ||
        h->check != (h->magic ^ h->len ^ h->crc ^ h->count)) {
        return NULL;
    }
    return h;
}

static const uint8_t *roots(size_t *len, uint32_t *crc, bool *from_flash) {
    const roots_hdr_t *h = stored();
    if (h) {
        *len = h->len;
        *crc = h->crc;
        *from_flash = true;
        return (const uint8_t *)(XIP_BASE + ROOTS_DATA);
    }
    *len = roots_builtin_len;
    *crc = roots_builtin_crc;
    *from_flash = false;
    return roots_builtin;
}

// Parse a bundle (u16 big-endian length + DER, repeated) into chain without copying the DER
// (it stays in flash). Returns the number of certificates, or -1.
static int parse_bundle(mbedtls_x509_crt *chain, const uint8_t *b, size_t len) {
    size_t i = 0;
    int n = 0;
    while (i < len) {
        if (i + 2 > len) {
            return -1;
        }
        size_t k = ((size_t)b[i] << 8) | b[i + 1];
        i += 2;
        if (k == 0 || i + k > len || mbedtls_x509_crt_parse_der_nocopy(chain, b + i, k) != 0) {
            return -1;
        }
        i += k;
        n++;
    }
    return n;
}

int tls_roots_chain(mbedtls_x509_crt *chain) {
    size_t len;
    uint32_t crc;
    bool fl;
    const uint8_t *b = roots(&len, &crc, &fl);
    mbedtls_x509_crt_init(chain);
    int n = parse_bundle(chain, b, len);
    if (n < 0) {
        mbedtls_x509_crt_free(chain);
    }
    return n;
}

// ---------------------------------------------------------------------------------- clock

static uint8_t clock_src;  // 0 none, 1 SNTP, 2 host
static bool sntp_started;

void tls_set_time_sntp(uint32_t sec, uint32_t us) {
    struct timeval tv = {.tv_sec = (time_t)sec, .tv_usec = (suseconds_t)us};
    settimeofday(&tv, NULL);
    if (clock_src != 1) {
        LOG("tls: clock set by SNTP, %lu\n", (unsigned long)sec);
    }
    clock_src = 1;
}

bool tls_clock_ok(void) {
    return clock_src != 0;
}

void tls_wifi_up(void) {
    if (!sntp_started) {
        sntp_setoperatingmode(SNTP_OPMODE_POLL);
        sntp_setservername(0, "pool.ntp.org");
        sntp_init();
        sntp_started = true;
        LOG("tls: SNTP started\n");
    }
}

mbedtls_ms_time_t mbedtls_ms_time(void) {
    return (mbedtls_ms_time_t)to_ms_since_boot(get_absolute_time());
}

// ---------------------------------------------------------------------------------- config

static struct altcp_tls_config *conf;
int tls_in_use;

struct altcp_tls_config *tls_config(void) {
    if (!conf) {
        conf = altcp_tls_create_config_client(NULL, 0);  // roots per connection (TLS_START)
        if (!conf) {
            LOG("tls: no memory for the configuration\n");
        }
    }
    return conf;
}

// ---------------------------------------------------------------------------------- upload

// A flash operation for the main loop (store.c's way): never in the async context.
enum { F_NONE, F_ERASE_HDR, F_PROGRAM, F_HEADER };
static volatile int f_op;
static uint8_t sec_buf[FLASH_SECTOR_SIZE];
static uint32_t sec_index, sec_fill;   // data sector being filled, bytes in sec_buf
static uint32_t up_len, up_crc;        // bytes received since offset 0, their CRC-32
static bool up_active, hdr_dirty;
static roots_hdr_t new_hdr;

static uint32_t crc32_update(uint32_t crc, const uint8_t *p, size_t n) {
    crc = ~crc;
    while (n--) {
        crc ^= *p++;
        for (int k = 0; k < 8; k++) {
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1)));
        }
    }
    return ~crc;
}

static void do_flash(void *arg) {
    int op = (int)(intptr_t)arg;
    if (op == F_ERASE_HDR || hdr_dirty) {
        flash_range_erase(ROOTS_HDR, FLASH_SECTOR_SIZE);
        hdr_dirty = false;
    }
    if (op == F_PROGRAM) {
        uint32_t at = ROOTS_DATA + sec_index * FLASH_SECTOR_SIZE;
        flash_range_erase(at, FLASH_SECTOR_SIZE);
        flash_range_program(at, sec_buf, FLASH_SECTOR_SIZE);
    } else if (op == F_HEADER) {
        static uint8_t page[FLASH_PAGE_SIZE];
        memset(page, 0xFF, sizeof(page));
        memcpy(page, &new_hdr, sizeof(new_hdr));
        flash_range_program(ROOTS_HDR, page, FLASH_PAGE_SIZE);
    }
}

void tls_service(void) {
    int op = f_op;
    if (op == F_NONE) {
        return;
    }
    int e = flash_safe_execute(do_flash, (void *)(intptr_t)op, 1000);
    if (op == F_PROGRAM) {
        sec_index++;
        sec_fill = 0;
        memset(sec_buf, 0xFF, sizeof(sec_buf));
    }
    LOG("tls: roots flash op %d -> %d\n", op, e);
    f_op = F_NONE;
}

static void roots_put(uint8_t seq, const uint8_t *p, size_t n) {
    if (f_op != F_NONE) {
        link_reply(CH_TLS, seq, OP_TLS_ROOTS_PUT, E_AGAIN, NULL, 0);
        return;
    }
    uint32_t off = n >= 4 ? get32(p) : 0xFFFFFFFFu;
    size_t k = n >= 4 ? n - 4 : 0;
    if (off == 0) {
        up_active = true;
        up_len = up_crc = 0;
        sec_index = sec_fill = 0;
        memset(sec_buf, 0xFF, sizeof(sec_buf));
        hdr_dirty = stored() != NULL;  // the stored bundle is invalid from now on
    }
    // parts in order, none crossing a sector (the host sends 512 bytes)
    if (!up_active || off != up_len || k == 0 || up_len + k > ROOTS_MAX || sec_fill + k > FLASH_SECTOR_SIZE) {
        link_reply(CH_TLS, seq, OP_TLS_ROOTS_PUT, E_INVAL, NULL, 0);
        return;
    }
    memcpy(sec_buf + sec_fill, p + 4, k);
    sec_fill += k;
    up_len += k;
    up_crc = crc32_update(up_crc, p + 4, k);
    if (sec_fill == FLASH_SECTOR_SIZE) {
        f_op = F_PROGRAM;
    } else if (hdr_dirty) {
        f_op = F_ERASE_HDR;
    }
    link_reply(CH_TLS, seq, OP_TLS_ROOTS_PUT, 0, NULL, 0);
}

static void roots_commit(uint8_t seq, const uint8_t *p, size_t n) {
    if (f_op != F_NONE) {
        link_reply(CH_TLS, seq, OP_TLS_ROOTS_COMMIT, E_AGAIN, NULL, 0);
        return;
    }
    if (n < 8 || !up_active || get32(p) != up_len || get32(p + 4) != up_crc) {
        up_active = false;
        link_reply(CH_TLS, seq, OP_TLS_ROOTS_COMMIT, E_INVAL, NULL, 0);
        return;
    }
    if (sec_fill) {
        f_op = F_PROGRAM;  // the last part first; the host asks again
        link_reply(CH_TLS, seq, OP_TLS_ROOTS_COMMIT, E_AGAIN, NULL, 0);
        return;
    }
    mbedtls_x509_crt chain;
    mbedtls_x509_crt_init(&chain);
    int count = parse_bundle(&chain, (const uint8_t *)(XIP_BASE + ROOTS_DATA), up_len);
    mbedtls_x509_crt_free(&chain);
    if (count <= 0) {
        up_active = false;
        LOG("tls: roots bundle does not parse\n");
        link_reply(CH_TLS, seq, OP_TLS_ROOTS_COMMIT, E_INVAL, NULL, 0);
        return;
    }
    new_hdr.magic = ROOTS_MAGIC;
    new_hdr.len = up_len;
    new_hdr.crc = up_crc;
    new_hdr.count = (uint32_t)count;
    new_hdr.check = new_hdr.magic ^ new_hdr.len ^ new_hdr.crc ^ new_hdr.count;
    hdr_dirty = true;  // erased before the header is written
    f_op = F_HEADER;
    up_active = false;
    LOG("tls: roots bundle stored, %d certificates, %lu B\n", count, (unsigned long)up_len);
    uint8_t b = (uint8_t)count;
    link_reply(CH_TLS, seq, OP_TLS_ROOTS_COMMIT, 0, &b, 1);
}

static int count_roots(void) {
    const roots_hdr_t *h = stored();
    if (h) {
        return (int)h->count;
    }
    static int builtin = -1;  // parsed once: about 10 KB of heap while it runs
    if (builtin < 0) {
        mbedtls_x509_crt chain;
        mbedtls_x509_crt_init(&chain);
        builtin = parse_bundle(&chain, roots_builtin, roots_builtin_len);
        mbedtls_x509_crt_free(&chain);
    }
    return builtin;
}

void tls_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    switch (op) {
        case OP_TLS_INFO: {
            uint8_t b[20];
            size_t len;
            uint32_t crc;
            bool fl;
            roots(&len, &crc, &fl);
            struct timeval tv;
            gettimeofday(&tv, NULL);
            b[0] = TLS_MAX;
            b[1] = (uint8_t)tls_in_use;
            b[2] = clock_src;
            put32(b + 3, clock_src ? (uint32_t)tv.tv_sec : 0);
            b[7] = fl;
            b[8] = (uint8_t)count_roots();
            put32(b + 9, (uint32_t)len);
            put32(b + 13, crc);
            link_reply(CH_TLS, seq, op, 0, b, 17);
            break;
        }
        case OP_TLS_ROOTS_PUT:
            roots_put(seq, p, n);
            break;
        case OP_TLS_ROOTS_COMMIT:
            roots_commit(seq, p, n);
            break;
        case OP_TLS_ROOTS_RESET:
            if (f_op != F_NONE) {
                link_reply(CH_TLS, seq, op, E_AGAIN, NULL, 0);
                break;
            }
            up_active = false;
            if (stored()) {
                f_op = F_ERASE_HDR;
            }
            link_reply(CH_TLS, seq, op, 0, NULL, 0);
            break;
        case OP_TLS_TIME_SET:
            if (n < 4) {
                link_reply(CH_TLS, seq, op, E_INVAL, NULL, 0);
                break;
            }
            if (clock_src != 1) {
                struct timeval tv = {.tv_sec = (time_t)get32(p), .tv_usec = 0};
                settimeofday(&tv, NULL);
                clock_src = 2;
                LOG("tls: clock set by the host, %lu\n", (unsigned long)get32(p));
            }
            link_reply(CH_TLS, seq, op, 0, NULL, 0);
            break;
        default:
            link_reply(CH_TLS, seq, op, E_OPNOTSUPP, NULL, 0);
    }
}
