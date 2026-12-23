// SPDX-License-Identifier: MIT
// WiFi credentials in one flash sector (stored on the companion, written once).
// The sector sits below the two that BTstack uses at the end of the flash. Writes happen in
// the main loop through flash_safe_execute, never in the async context.
#include <string.h>

#include "hardware/flash.h"
#include "hardware/sync.h"
#include "pico/flash.h"

#include "companion.h"

#define STORE_OFFSET (PICO_FLASH_SIZE_BYTES - 4 * FLASH_SECTOR_SIZE)
#define MAGIC 0x314C4343u  // "CCL1"

typedef struct {
    uint32_t magic;
    uint8_t ssid_len, pass_len, pad[2];
    char ssid[32];
    char pass[64];
    uint32_t check;
} rec_t;

static rec_t pending;
static volatile int pending_op;  // 0 none, 1 save, 2 forget

static uint32_t check_of(const rec_t *r) {
    const uint8_t *b = (const uint8_t *)r;
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < offsetof(rec_t, check); i++) {
        h = (h ^ b[i]) * 16777619u;
    }
    return h;
}

bool store_load(char *ssid, size_t ns, char *pass, size_t np) {
    const rec_t *r = (const rec_t *)(XIP_BASE + STORE_OFFSET);
    if (r->magic != MAGIC || r->check != check_of(r) || r->ssid_len == 0 ||
        r->ssid_len >= ns || r->pass_len >= np || r->ssid_len > 32 || r->pass_len > 64) {
        return false;
    }
    memcpy(ssid, r->ssid, r->ssid_len);
    ssid[r->ssid_len] = 0;
    memcpy(pass, r->pass, r->pass_len);
    pass[r->pass_len] = 0;
    return true;
}

void store_save_later(const char *ssid, const char *pass) {
    memset(&pending, 0xFF, sizeof(pending));
    pending.magic = MAGIC;
    pending.ssid_len = (uint8_t)strlen(ssid);
    pending.pass_len = (uint8_t)strlen(pass);
    memcpy(pending.ssid, ssid, pending.ssid_len);
    memcpy(pending.pass, pass, pending.pass_len);
    pending.check = check_of(&pending);
    pending_op = 1;
}

void store_forget_later(void) {
    pending_op = 2;
}

static void do_flash(void *arg) {
    int op = (int)(intptr_t)arg;
    flash_range_erase(STORE_OFFSET, FLASH_SECTOR_SIZE);
    if (op == 1) {
        static uint8_t page[FLASH_PAGE_SIZE];
        memset(page, 0xFF, sizeof(page));
        memcpy(page, &pending, sizeof(pending));
        flash_range_program(STORE_OFFSET, page, FLASH_PAGE_SIZE);
    }
}

void store_service(void) {
    int op = pending_op;
    if (!op) {
        return;
    }
    pending_op = 0;
    int e = flash_safe_execute(do_flash, (void *)(intptr_t)op, 500);
    LOG("store: %s -> %d\n", op == 1 ? "saved" : "forgotten", e);
    memset(&pending, 0, sizeof(pending));  // no copy of the password left in RAM here
}
