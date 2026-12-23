// SPDX-License-Identifier: MIT
// Copper and Code Link companion: the link on UART1 (GP4-7, 3 Mbaud, RTS/CTS), WiFi, sockets,
// TLS and Bluetooth input (docs/link.md). Debug output on UART0 GP0, output only.
#include <stdio.h>

#include "pico/cyw43_arch.h"
#include "pico/stdio/driver.h"
#include "pico/stdio_usb.h"
#include "pico/stdlib.h"
#include "hardware/structs/vreg_and_chip_reset.h"
#include "hardware/structs/watchdog.h"
#include "hardware/uart.h"

#include "companion.h"

// the last LOG_RING bytes of the log, read by the host with LOG_READ (bench diagnosis)
#define LOG_RING 8192
static char log_ring[LOG_RING];
static uint32_t log_head, log_tail;

static void log_put(char c) {
    log_ring[log_head++ % LOG_RING] = c;
    if (log_head - log_tail > LOG_RING) log_tail = log_head - LOG_RING;
}

static void dbg_out(const char *buf, int len) {
    uart_write_blocking(uart0, (const uint8_t *)buf, (size_t)len);
    static bool line_start = true;
    for (int i = 0; i < len; i++) {
        if (line_start) {  // each line in the ring starts with the uptime in ms
            char t[12];
            int n = snprintf(t, sizeof(t), "%lu ", (unsigned long)to_ms_since_boot(get_absolute_time()));
            for (int j = 0; j < n; j++) log_put(t[j]);
            line_start = false;
        }
        log_put(buf[i]);
        if (buf[i] == '\n') line_start = true;
    }
}

size_t log_read(uint8_t *b, size_t max) {
    size_t n = 0;
    while (log_tail != log_head && n < max) b[n++] = (uint8_t)log_ring[log_tail++ % LOG_RING];
    return n;
}

static stdio_driver_t dbg = {
    .out_chars = dbg_out,
#if PICO_STDIO_ENABLE_CRLF_SUPPORT
    .crlf_enabled = true,
#endif
};

static async_at_time_worker_t tick_worker;

static void tick(async_context_t *ctx, async_at_time_worker_t *w) {
    net_tick();
    async_context_add_at_time_worker_in_ms(ctx, w, 20);
}

// Why the board has started, from the RP2040's own registers. The watchdog's reason first: a
// restart through the watchdog leaves the chip's reset flags as the last power-on or RUN set
// them. This firmware arms no watchdog of its own: that restart was asked for, by picotool, by a
// new firmware or by the 1200-baud reset.
static const char *start_cause(void) {
    if (watchdog_hw->reason & (WATCHDOG_REASON_TIMER_BITS | WATCHDOG_REASON_FORCE_BITS)) {
        return "restarted by software (picotool or a new firmware)";
    }
    uint32_t r = vreg_and_chip_reset_hw->chip_reset;
    if (r & VREG_AND_CHIP_RESET_CHIP_RESET_HAD_PSM_RESTART_BITS) return "restarted by the debug port";
    if (r & VREG_AND_CHIP_RESET_CHIP_RESET_HAD_RUN_BITS) return "restarted by the RUN pin";
    if (r & VREG_AND_CHIP_RESET_CHIP_RESET_HAD_POR_BITS) return "power on, or a dip of the power";
    return "cause not known";
}

int main(void) {
    uart_init(uart0, 115200);
    gpio_set_function(0, GPIO_FUNC_UART);
    stdio_set_driver_enabled(&dbg, true);
    stdio_usb_init();  // USB CDC: log copy and the 1200-baud reset into BOOTSEL
    LOG("%s: starting: %s (chip_reset %08lx, watchdog %lx)\n", FW_VERSION, start_cause(),
        (unsigned long)vreg_and_chip_reset_hw->chip_reset, (unsigned long)watchdog_hw->reason);
    if (cyw43_arch_init()) {
        for (;;) {
            LOG("%s: CYW43 init failed\n", FW_VERSION);
            sleep_ms(3000);
        }
    }
    cyw43_arch_lwip_begin();
    link_init();
    net_init();
    bt_init();
    proto_hello_event();
    tick_worker.do_work = tick;
    async_context_add_at_time_worker_in_ms(cyw43_arch_async_context(), &tick_worker, 20);
    cyw43_arch_lwip_end();
    LOG("%s: ready\n", FW_VERSION);
    for (;;) {
        store_service();
        tls_service();
        sleep_ms(10);
    }
}
