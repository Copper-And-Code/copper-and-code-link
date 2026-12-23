// SPDX-License-Identifier: MIT
// The keyboard translation of bt-usb-gamepad-bridge (src/repl_input.h), an earlier project of the
// same author (MIT, not published), copied on 2026-12-03. Added here: the xterm key
// sequences (repl_key_x, repl_input_t.xterm) and the layout type of its boot_config.h.
#ifndef CCLINK_REPL_INPUT_H
#define CCLINK_REPL_INPUT_H
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#define REPL_KEYS_MAX 10
#define REPL_QUEUE_BYTES 128
#define REPL_KEY_BYTES 8
typedef enum { REPL_LAYOUT_US, REPL_LAYOUT_IT } repl_layout_t;
// Physical HID report snapshot; no C64/SNES meaning is attached to it.
typedef struct {
    uint8_t modifiers, keys[REPL_KEYS_MAX];
    uint32_t epoch, time_ms;
} repl_report_t;
typedef struct {
    repl_layout_t layout;
    bool armed, caps, num_lock;
    bool xterm;  // full xterm sequences (F keys, Alt, modifiers); off: what readline knows
    uint8_t previous[REPL_KEYS_MAX], modifiers, repeat_key;
    uint32_t repeat_at, queued_at;
    uint8_t bytes[REPL_QUEUE_BYTES];
    size_t count;
} repl_input_t;
// Translate a single HID usage into UTF-8 or terminal controls (including NUL).
size_t repl_key(repl_layout_t layout, uint8_t usage, uint8_t modifiers,
                bool caps, bool num_lock, uint8_t bytes[REPL_KEY_BYTES]);
// The same, and with xterm the forms of an xterm: F1-F4 ESC O P..S, F5-F12 ESC [ 15~..24~,
// Ins ESC [ 2~, Shift+Tab ESC [ Z, Alt+key ESC and the key, modifiers on the navigation and
// function keys as the parameter 1 + Shift 1 + Alt 2 + Ctrl 4 (ESC [ 1;5D is Ctrl+Left).
size_t repl_key_x(repl_layout_t layout, uint8_t usage, uint8_t modifiers,
                  bool caps, bool num_lock, bool xterm, uint8_t bytes[REPL_KEY_BYTES]);
void repl_input_init(repl_input_t* input, repl_layout_t layout);
void repl_input_fault(repl_input_t* input);
void repl_input_feed(repl_input_t* input, const repl_report_t* report, uint32_t now);
void repl_input_tick(repl_input_t* input, uint32_t now);
size_t repl_input_peek(const repl_input_t* input, uint8_t* bytes, size_t capacity);
void repl_input_consume(repl_input_t* input, size_t count);
#endif
