// SPDX-License-Identifier: MIT
// Bluetooth input, channel 3 (docs/link.md, draft 0.8: keyboard, gamepad, mouse): Bluepad32 on the CYW43 next to WiFi.
// The keyboard translation into terminal bytes is in repl_input.c.
// Everything here runs in the async context, as the link and the network code do.
#include <string.h>

#include "pico/cyw43_arch.h"
#include "pico/stdlib.h"

#include <uni.h>

#include "companion.h"
#include "repl_input.h"

#define ATTN_GPIO 8      // attention wire, active low, driven only low (open drain)
#define LAYOUT_GPIO 21   // grounded at power-on: IT layout (as in the bridge)
#define REFRESH_MS 100   // KEYS / PAD sent again while something is held
#define AXIS_MS 16       // axis-only changes, at most this often
#define TICK_MS 10
#define MOUSE_MS 10      // MOUSE events at most this often (motion added up in between)

#define F_TEXT 1
#define F_KEYS 2
#define F_PAD 4
#define F_ATTN 8
#define F_XTERM 16  // TEXT with the full xterm key sequences (F keys, Alt, modifiers)
#define F_MOUSE 32

static uint8_t mode;
static repl_layout_t switch_layout, layout;
static repl_input_t text;
static uint32_t epoch;

static uni_hid_device_t *kbd, *pad;
static bool kbd_armed, pad_armed;
static uint8_t kmods, kkeys[UNI_KEYBOARD_PRESSED_KEYS_MAX];
static uint32_t kbd_sent_ms;
static bool kbd_dirty;
// The key that wakes the keyboard is not typed: it comes at once when the keyboard is ready. A
// first report later than this is a key like the others (12-23: "opper and code").
#define WAKE_KEY_MS 1000
static bool kbd_first;  // no report yet since the keyboard is ready
static uint32_t kbd_ready_ms;
static void text_restart(repl_layout_t l);

static uni_gamepad_t gp, gp_sent;
static uint32_t pad_sent_ms;
static bool pad_dirty, pad_have;

static uni_hid_device_t *ms;
static bool ms_armed;
static int32_t ms_dx, ms_dy, ms_wheel;  // added up since the last MOUSE
static uint8_t ms_buttons, ms_sent_buttons;
static uint32_t ms_sent_ms;
static bool ms_dirty;

static bool accepting;
static uint32_t accept_until;  // 0: no limit

static async_at_time_worker_t tick_worker;
static async_at_time_worker_t attn_worker;
static void attn_pulse(void);

static uint32_t now_ms(void) { return to_ms_since_boot(get_absolute_time()); }

// ---- attention wire ----

static void attn_release(async_context_t *ctx, async_at_time_worker_t *w) {
    gpio_set_dir(ATTN_GPIO, GPIO_IN);
}

// bench: the level the companion reads on the attention wire, then a pulse if asked
uint8_t bt_attn_test(bool pulse) {
    uint8_t level = gpio_get(ATTN_GPIO);
    if (pulse) attn_pulse();
    return level;
}

static void attn_pulse(void) {
    LOG("bt: attention pulse\n");
    gpio_put(ATTN_GPIO, 0);
    gpio_set_dir(ATTN_GPIO, GPIO_OUT);
    async_context_add_at_time_worker_in_ms(cyw43_arch_async_context(), &attn_worker, 2);
}

// ---- events ----

static size_t put_addr_name(uint8_t *b, const uni_hid_device_t *d) {
    memcpy(b, d->conn.btaddr, 6);
    size_t n = strnlen(d->name, sizeof(d->name));
    if (n > 64) n = 64;
    b[6] = (uint8_t)n;
    memcpy(b + 7, d->name, n);
    return 7 + n;
}

static void device_event(uint8_t kind, bool connected, const uni_hid_device_t *d) {
    uint8_t b[2 + 7 + 64];
    b[0] = kind;
    b[1] = connected;
    size_t n = 2 + put_addr_name(b + 2, d);
    link_event(CH_BT, OP_BT_DEVICE, b, n);
}

static void pairing_event(uint8_t state, const uint8_t *addr) {
    uint8_t b[7];
    b[0] = state;
    if (addr) memcpy(b + 1, addr, 6);
    link_event(CH_BT, OP_BT_PAIRING, b, addr ? 7 : 1);
}

static bool kbd_held(void) {
    if (kmods) return true;
    for (unsigned i = 0; i < sizeof(kkeys); i++)
        if (kkeys[i]) return true;
    return false;
}

static bool send_keys(void) {
    uint8_t b[1 + UNI_KEYBOARD_PRESSED_KEYS_MAX];
    size_t n = 1;
    b[0] = kmods;
    for (unsigned i = 0; i < sizeof(kkeys); i++)
        if (kkeys[i]) b[n++] = kkeys[i];
    if (!link_event(CH_BT, OP_BT_KEYS, b, n)) return false;
    kbd_sent_ms = now_ms();
    kbd_dirty = false;
    return true;
}

static bool pad_held(const uni_gamepad_t *g) {
    return g->dpad || g->buttons || g->misc_buttons;  // axes: the host sees their values
}

static int16_t clamp16(int32_t v) { return v > 32767 ? 32767 : v < -32768 ? -32768 : (int16_t)v; }

static bool send_pad(void) {
    uint8_t b[16];
    b[0] = gp.dpad;
    put16(b + 1, gp.buttons);
    b[3] = gp.misc_buttons;
    put16(b + 4, (uint16_t)clamp16(gp.axis_x));
    put16(b + 6, (uint16_t)clamp16(gp.axis_y));
    put16(b + 8, (uint16_t)clamp16(gp.axis_rx));
    put16(b + 10, (uint16_t)clamp16(gp.axis_ry));
    put16(b + 12, (uint16_t)gp.brake);
    put16(b + 14, (uint16_t)gp.throttle);
    if (!link_event(CH_BT, OP_BT_PAD, b, sizeof(b))) return false;
    gp_sent = gp;
    pad_sent_ms = now_ms();
    pad_dirty = false;
    return true;
}

static int8_t clamp8(int32_t v) { return v > 127 ? 127 : v < -128 ? -128 : (int8_t)v; }

static bool send_mouse(void) {
    uint8_t b[6];
    int16_t dx = clamp16(ms_dx), dy = clamp16(ms_dy);
    int8_t w = clamp8(ms_wheel);
    put16(b, (uint16_t)dx);
    put16(b + 2, (uint16_t)dy);
    b[4] = (uint8_t)w;
    b[5] = ms_buttons;
    if (!link_event(CH_BT, OP_BT_MOUSE, b, sizeof(b))) return false;  // kept, added up
    ms_dx -= dx;
    ms_dy -= dy;
    ms_wheel -= w;
    ms_sent_buttons = ms_buttons;
    ms_sent_ms = now_ms();
    ms_dirty = ms_dx || ms_dy || ms_wheel;
    return true;
}

static void flush_text(void) {
    uint8_t b[REPL_QUEUE_BYTES];
    size_t n = repl_input_peek(&text, b, sizeof(b));
    if (!n) return;
    if (!(mode & (F_TEXT | F_ATTN))) {
        repl_input_consume(&text, n);
        return;
    }
    if ((mode & F_ATTN) && memchr(b, 0x03, n)) attn_pulse();
    bool sent = !(mode & F_TEXT) || link_event(CH_BT, OP_BT_TEXT, b, n);
#if CCLINK_KEY_DIAG
    // bench trace of every chunk (lost text in the REPL, 12-03): printable as is, the rest as \xNN
    static char t[4 * REPL_QUEUE_BYTES + 1];  // static: the BTstack callback stack is small
    size_t j = 0;
    for (size_t i = 0; i < n; i++) {
        if (b[i] >= 0x20 && b[i] < 0x7f && b[i] != '\\') t[j++] = (char)b[i];
        else j += (size_t)snprintf(t + j, sizeof(t) - j, "\\x%02x", b[i]);
    }
    t[j] = 0;
    LOG("bt: text %s \"%s\"\n", sent ? "sent" : "kept", t);
#endif
    if (sent) repl_input_consume(&text, n);
    // else: kept; the bridge's 250 ms rule drops it if the link stays full
}

// ---- Bluepad32 platform ----

static void p_init(int argc, const char **argv) {}

static void set_accepting(bool on, uint32_t seconds) {
    bool was = accepting;
    accepting = on;
    accept_until = on && seconds ? now_ms() + seconds * 1000 : 0;
    // restarting the inquiry while it runs broke a connection in progress (12-03): only on a change
    if (on && !was) uni_bt_start_scanning_and_autoconnect_unsafe();
    else if (!on && was) uni_bt_stop_scanning_unsafe();
    uni_bt_allow_incoming_connections(true);  // stored devices reconnect by themselves
    pairing_event(on ? 1 : 0, NULL);
}

static void p_init_complete(void) {
    // no inquiry at boot: it starves WiFi (N0.6) and the pages of stored devices (12-03). Stored
    // devices reconnect by themselves; new ones only after a PAIR request.
    LOG("bt: Bluepad32 ready\n");
    accepting = true;
    set_accepting(false, 0);
}

static uni_error_t p_discovered(bd_addr_t addr, const char *name, uint16_t cod, uint8_t rssi) {
    if (!accepting) return UNI_ERROR_IGNORE_DEVICE;
    return UNI_ERROR_SUCCESS;
}

// The keyboard's legacy PIN: PAIRING 2 and the Pico's LED on when the keyboard really asks for it
// (12-03: "found" came 10-20 s before the request, and a PIN typed then is ignored), off when
// the authentication ends (PAIRING 4 if it failed; PAIRING 3 follows from p_ready).
static btstack_packet_callback_registration_t hci_reg;
static bd_addr_t pin_addr;
static bool pin_wait;

static void hci_handler(uint8_t type, uint16_t channel, uint8_t *packet, uint16_t size) {
    if (type != HCI_EVENT_PACKET) return;
    switch (hci_event_packet_get_type(packet)) {
        case HCI_EVENT_PIN_CODE_REQUEST:
            hci_event_pin_code_request_get_bd_addr(packet, pin_addr);
            pin_wait = true;
            cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, 1);
            pairing_event(2, pin_addr);
            LOG("bt: PIN asked, LED on\n");
            break;
        case HCI_EVENT_AUTHENTICATION_COMPLETE_EVENT:
            if (!pin_wait) break;
            pin_wait = false;
            cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, 0);
            if (hci_event_authentication_complete_get_status(packet)) pairing_event(4, pin_addr);
            LOG("bt: PIN done, status %u\n", hci_event_authentication_complete_get_status(packet));
            break;
        default:
            break;
    }
}

static void p_connected(uni_hid_device_t *d) { LOG("bt: connected\n"); }

static bool is_mouse(uni_hid_device_t *d) {
    return uni_hid_device_is_mouse(d) || d->controller_type == CONTROLLER_TYPE_GenericMouse;
}

static uni_error_t p_ready(uni_hid_device_t *d) {
    if (is_mouse(d)) {
        if (ms) return UNI_ERROR_IGNORE_DEVICE;
        ms = d;
        ms_armed = false;
        ms_dx = ms_dy = ms_wheel = 0;
        ms_buttons = ms_sent_buttons = 0;
        ms_dirty = false;
        device_event(3, true, d);
        LOG("bt: mouse ready\n");
    } else if (uni_hid_device_is_gamepad(d) && !pad) {
        pad = d;
        pad_armed = false;
        pad_have = false;
        device_event(2, true, d);
        LOG("bt: gamepad ready\n");
    } else if ((uni_hid_device_is_keyboard(d) || d->controller_type == CONTROLLER_TYPE_GenericKeyboard)
               && !kbd) {
        kbd = d;
        kbd_armed = false;
        kbd_first = true;
        kbd_ready_ms = now_ms();
        repl_input_fault(&text);
        device_event(1, true, d);
        LOG("bt: keyboard ready\n");
    } else {
        return UNI_ERROR_IGNORE_DEVICE;
    }
    pairing_event(3, d->conn.btaddr);
    return UNI_ERROR_SUCCESS;
}

static void p_disconnected(uni_hid_device_t *d) {
    if (d == kbd) {
        kmods = 0;
        memset(kkeys, 0, sizeof(kkeys));
        if (kbd_armed && (mode & F_KEYS)) send_keys();
        kbd_armed = false;
        repl_input_fault(&text);
        device_event(1, false, d);
        kbd = NULL;
        epoch++;
        LOG("bt: keyboard gone\n");
    }
    if (d == ms) {
        ms_dx = ms_dy = ms_wheel = 0;
        ms_buttons = 0;
        if (ms_armed && (mode & F_MOUSE) && ms_sent_buttons) send_mouse();
        ms_armed = false;
        device_event(3, false, d);
        ms = NULL;
        LOG("bt: mouse gone\n");
    }
    if (d == pad) {
        memset(&gp, 0, sizeof(gp));
        if (pad_armed && (mode & F_PAD)) send_pad();
        pad_armed = false;
        device_event(2, false, d);
        pad = NULL;
        LOG("bt: gamepad gone\n");
    }
}

static void keyboard_data(const uni_keyboard_t *k) {
    uint32_t now = now_ms();
    if (kbd_first) {
        kbd_first = false;
        if (now - kbd_ready_ms >= WAKE_KEY_MS) {
            kbd_armed = true;
            text_restart(layout);
        }
    }
    repl_report_t r;
    r.modifiers = k->modifiers;
    memcpy(r.keys, k->pressed_keys, sizeof(r.keys));
    r.epoch = epoch;
    r.time_ms = now;
#if CCLINK_KEY_DIAG
    // every change of the report, to tell a key that never came from one dropped here (lost
    // keys after a pause, 2026-12-03); read with LOG_READ
    if (k->modifiers != kmods || memcmp(k->pressed_keys, kkeys, sizeof(kkeys)))
        LOG("bt: kbd %02x %02x %02x %02x %02x armed %d/%d\n", k->modifiers, k->pressed_keys[0],
            k->pressed_keys[1], k->pressed_keys[2], k->pressed_keys[3], text.armed, kbd_armed);
#endif
    bool was_armed = text.armed;
    repl_input_feed(&text, &r, now);  // its own neutral re-arming and rollover handling
    if (was_armed && !text.armed) LOG("bt: text fault (queue %u)\n", (unsigned)text.count);
    flush_text();

    bool changed = k->modifiers != kmods || memcmp(k->pressed_keys, kkeys, sizeof(kkeys));
    kmods = k->modifiers;
    memcpy(kkeys, k->pressed_keys, sizeof(kkeys));
    if (!kbd_armed) {
        if (!kbd_held()) kbd_armed = true;
        return;
    }
    if (changed && (mode & F_KEYS)) kbd_dirty = !send_keys();
}

static void gamepad_data(const uni_gamepad_t *g) {
    if (g->dpad != gp.dpad || g->buttons != gp.buttons || g->misc_buttons != gp.misc_buttons)
        LOG("bt: pad dpad=%x buttons=%04x misc=%x armed=%d mode=%x\n", g->dpad, (unsigned)g->buttons,
            g->misc_buttons, pad_armed, mode);
    gp = *g;
    if (!pad_armed) {
        if (!pad_held(g)) pad_armed = true;
        return;
    }
    if (!(mode & F_PAD)) return;
    bool digital = !pad_have || g->dpad != gp_sent.dpad || g->buttons != gp_sent.buttons ||
                   g->misc_buttons != gp_sent.misc_buttons;
    bool axes = g->axis_x != gp_sent.axis_x || g->axis_y != gp_sent.axis_y ||
                g->axis_rx != gp_sent.axis_rx || g->axis_ry != gp_sent.axis_ry ||
                g->brake != gp_sent.brake || g->throttle != gp_sent.throttle;
    if (digital || (axes && now_ms() - pad_sent_ms >= AXIS_MS)) {
        pad_have = true;
        pad_dirty = !send_pad();
    } else if (axes) {
        pad_dirty = true;  // sent by the tick
    }
}

static void mouse_data(const uni_mouse_t *m) {
    uint8_t buttons = (uint8_t)(m->buttons & 0x1F);
    if (buttons != ms_buttons) LOG("bt: mouse buttons %02x armed %d\n", buttons, ms_armed);
    if (!ms_armed) {
        if (!buttons) ms_armed = true;  // as the others: ignored until neutral
        return;
    }
    if (!(mode & F_MOUSE)) return;
    ms_dx += m->delta_x;
    ms_dy += m->delta_y;
    ms_wheel += m->scroll_wheel;
    ms_buttons = buttons;
    if (buttons != ms_sent_buttons || now_ms() - ms_sent_ms >= MOUSE_MS) {
        if (!send_mouse()) ms_dirty = true;
    } else {
        ms_dirty = true;  // sent by the tick
    }
}

static void p_data(uni_hid_device_t *d, uni_controller_t *ctl) {
    if (d == ms && ctl->klass == UNI_CONTROLLER_CLASS_MOUSE) mouse_data(&ctl->mouse);
    else if (d == kbd && ctl->klass == UNI_CONTROLLER_CLASS_KEYBOARD) keyboard_data(&ctl->keyboard);
    else if (d == pad && ctl->klass == UNI_CONTROLLER_CLASS_GAMEPAD) gamepad_data(&ctl->gamepad);
}

static void p_oob(uni_platform_oob_event_t event, void *data) {
    // HOME is reported only as a press: one PAD with the system bit, then the normal state
    if (event == UNI_PLATFORM_OOB_GAMEPAD_SYSTEM_BUTTON && data == pad && pad_armed && (mode & F_PAD)) {
        uni_gamepad_t keep = gp;
        gp.misc_buttons |= MISC_BUTTON_SYSTEM;
        send_pad();
        gp = keep;
        pad_dirty = true;
    }
}

static const uni_property_t *p_property(uni_property_idx_t idx) { return NULL; }

static struct uni_platform platform = {
    .name = "Copper and Code Link companion",
    .init = p_init,
    .on_init_complete = p_init_complete,
    .on_device_discovered = p_discovered,
    .on_device_connected = p_connected,
    .on_device_disconnected = p_disconnected,
    .on_device_ready = p_ready,
    .on_controller_data = p_data,
    .get_property = p_property,
    .on_oob_event = p_oob,
};

// The translator arms on a neutral report. After a HELLO or a layout change nothing is held:
// arm it now, or the first key typed only arms it and is lost ("rint(1+2)", 12-03).
static void text_restart(repl_layout_t l) {
    repl_input_init(&text, l);
    text.xterm = mode & F_XTERM;
    if (kbd && !kbd_held()) {
        repl_report_t r;
        memset(&r, 0, sizeof(r));
        r.epoch = epoch;
        r.time_ms = now_ms();
        repl_input_feed(&text, &r, r.time_ms);
    }
}

// ---- tick: repeat, refresh, pairing time ----

static void tick(async_context_t *ctx, async_at_time_worker_t *w) {
    uint32_t now = now_ms();
    bool was_armed = text.armed;
    repl_input_tick(&text, now);
    if (was_armed && !text.armed) LOG("bt: text dropped after 250 ms (link full)\n");
    flush_text();
    if (kbd && kbd_armed && (mode & F_KEYS) &&
        (kbd_dirty || (kbd_held() && now - kbd_sent_ms >= REFRESH_MS)))
        send_keys();
    if (pad && pad_armed && pad_have && (mode & F_PAD) &&
        (pad_dirty || (pad_held(&gp) && now - pad_sent_ms >= REFRESH_MS)))
        send_pad();
    if (ms && ms_armed && (mode & F_MOUSE) &&
        ((ms_dirty && now - ms_sent_ms >= MOUSE_MS) || ms_buttons != ms_sent_buttons ||
         (ms_buttons && now - ms_sent_ms >= REFRESH_MS)))
        send_mouse();
    if (accepting && accept_until && (int32_t)(now - accept_until) >= 0) set_accepting(false, 0);
    async_context_add_at_time_worker_in_ms(ctx, w, TICK_MS);
}

// ---- requests ----

void bt_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    uint8_t b[2 + 3 * (2 + 7 + 64)];
    switch (op) {
        case OP_BT_INPUT_MODE:
            if (n < 2) {
                link_reply(CH_BT, seq, op, E_INVAL, NULL, 0);
                return;
            }
            mode = p[0] & 0x3F;
            layout = p[1] == 255 ? switch_layout : p[1] == 1 ? REPL_LAYOUT_IT : REPL_LAYOUT_US;
            text_restart(layout);  // keys held now are not typed
            b[0] = layout == REPL_LAYOUT_IT;
            link_reply(CH_BT, seq, op, 0, b, 1);
            kbd_dirty = kbd && kbd_armed && (mode & F_KEYS);
            pad_dirty = pad && pad_armed && pad_have && (mode & F_PAD);
            ms_dx = ms_dy = ms_wheel = 0;  // motion from before the request is stale
            LOG("bt: input mode %02x, layout %s\n", mode, b[0] ? "IT" : "US");
            break;
        case OP_BT_DEVICES: {
            size_t i = 1;
            b[0] = 0;
            if (kbd) {
                b[i++] = 1;
                memcpy(b + i, kbd->conn.btaddr, 6);
                b[i + 6] = 1;
                size_t k = strnlen(kbd->name, 64);
                b[i + 7] = (uint8_t)k;
                memcpy(b + i + 8, kbd->name, k);
                i += 8 + k;
                b[0]++;
            }
            const uni_hid_device_t *dev[2] = {pad, ms};
            for (int j = 0; j < 2; j++) {
                if (!dev[j]) continue;
                b[i++] = (uint8_t)(2 + j);
                memcpy(b + i, dev[j]->conn.btaddr, 6);
                b[i + 6] = 1;
                size_t k = strnlen(dev[j]->name, 64);
                b[i + 7] = (uint8_t)k;
                memcpy(b + i + 8, dev[j]->name, k);
                i += 8 + k;
                b[0]++;
            }
            link_reply(CH_BT, seq, op, 0, b, i);
            break;
        }
        case OP_BT_PAIR:
            if (n < 1) {
                link_reply(CH_BT, seq, op, E_INVAL, NULL, 0);
                return;
            }
            link_reply(CH_BT, seq, op, 0, NULL, 0);
            set_accepting(p[0] != 0, p[0] == 255 ? 0 : p[0]);
            break;
        case OP_BT_FORGET:
            if (n == 6) {
                bd_addr_t a;
                memcpy(a, p, 6);
                gap_drop_link_key_for_bd_addr(a);
            } else {
                uni_bt_del_keys_unsafe();
            }
            link_reply(CH_BT, seq, op, 0, NULL, 0);
            break;
        default:
            link_reply(CH_BT, seq, op, E_OPNOTSUPP, NULL, 0);
    }
}

void bt_reset(void) {
    // HELLO: nothing more is sent until the host asks again
    mode = 0;
    text_restart(layout);
    kbd_dirty = pad_dirty = ms_dirty = false;
    ms_dx = ms_dy = ms_wheel = 0;
}

void bt_init(void) {
    gpio_init(ATTN_GPIO);  // input: the line floats high on the host's pull-up
    gpio_disable_pulls(ATTN_GPIO);  // the RP2040 resets with the pull-down on: it fights the host's pull-up
    gpio_init(LAYOUT_GPIO);
    gpio_pull_up(LAYOUT_GPIO);
    sleep_us(5000);
    switch_layout = gpio_get(LAYOUT_GPIO) ? REPL_LAYOUT_US : REPL_LAYOUT_IT;
    layout = switch_layout;
    repl_input_init(&text, layout);
    attn_worker.do_work = attn_release;
    tick_worker.do_work = tick;
    uni_platform_set_custom(&platform);
    uni_init(0, NULL);
    hci_reg.callback = hci_handler;
    hci_add_event_handler(&hci_reg);
    async_context_add_at_time_worker_in_ms(cyw43_arch_async_context(), &tick_worker, TICK_MS);
}
