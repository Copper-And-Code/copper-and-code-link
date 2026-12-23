// SPDX-License-Identifier: MIT
// The Pico side of tools/wirescan.py: a USB CDC <-> UART bridge that also reads and drives GPIOs.
// Bytes from USB go to the UART unchanged, except a line starting with '~', which is a
// command for the bridge itself:
//   ~ver | ~baud N | ~pins TX RX (uart0: 0 1, 12 13, 16 17; uart1: 4 5, 8 9) | ~gpio N 0|1|z
// Everything received on the UART goes to USB unchanged.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pico/stdlib.h"
#include "hardware/uart.h"

#define VERSION "wirescan 1"

static uart_inst_t *u = uart0;
static int tx_pin = 0, rx_pin = 1;
static uint32_t baud = 115200;

static void setup(void) {
    uart_deinit(uart0);
    uart_deinit(uart1);
    u = (tx_pin == 4 || tx_pin == 8) ? uart1 : uart0;
    uart_init(u, baud);
    gpio_set_function(tx_pin, GPIO_FUNC_UART);
    gpio_set_function(rx_pin, GPIO_FUNC_UART);
    gpio_pull_up(rx_pin);
}

static void bridge_cmd(char *l) {
    char *c = strtok(l, " ");
    char *a = strtok(NULL, " ");
    char *b = strtok(NULL, " ");
    if (!strcmp(c, "~ver")) {
        printf("%s uart%d tx=%d rx=%d baud=%lu\n", VERSION, u == uart1, tx_pin, rx_pin, (unsigned long)baud);
    } else if (!strcmp(c, "~baud") && a) {
        baud = strtoul(a, NULL, 10);
        setup();
        printf("~baud %lu\n", (unsigned long)baud);
    } else if (!strcmp(c, "~pins") && a && b) {
        gpio_set_function(tx_pin, GPIO_FUNC_SIO);
        gpio_set_function(rx_pin, GPIO_FUNC_SIO);
        gpio_set_dir(tx_pin, GPIO_IN);
        gpio_set_dir(rx_pin, GPIO_IN);
        tx_pin = atoi(a);
        rx_pin = atoi(b);
        setup();
        printf("~pins tx=%d rx=%d uart%d\n", tx_pin, rx_pin, u == uart1);
    } else if (!strcmp(c, "~gpio") && a && b) {
        int n = atoi(a);
        gpio_init(n);
        if (b[0] == 'z') {
            gpio_set_dir(n, GPIO_IN);
        } else {
            gpio_set_dir(n, GPIO_OUT);
            gpio_put(n, b[0] == '1');
        }
        printf("~gpio %d %s in=%d\n", n, b, gpio_get(n));
    } else {
        printf("~? %s\n", c);
    }
}

int main(void) {
    stdio_init_all();
    setup();
    char line[64];
    int len = 0;
    bool cmd = false, sol = true;
    for (;;) {
        while (uart_is_readable(u)) {
            putchar_raw(uart_getc(u));
        }
        int c = getchar_timeout_us(0);
        if (c == PICO_ERROR_TIMEOUT) {
            continue;
        }
        if (sol && c == '~') {
            cmd = true;
            len = 0;
        }
        if (cmd) {
            if (c == '\r' || c == '\n') {
                line[len] = 0;
                bridge_cmd(line);
                cmd = false;
                sol = true;
            } else if (len < (int)sizeof(line) - 1) {
                line[len++] = (char)c;
            }
            continue;
        }
        uart_putc_raw(u, (char)c);
        sol = (c == '\n' || c == '\r');
    }
}
