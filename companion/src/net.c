// SPDX-License-Identifier: MIT
// WiFi, DNS, mDNS, TCP and UDP sockets for the link (docs/link.md channels 1, 2, 16+n), and
// TLS on a connected TCP socket (TLS_START, phase N4). Everything here runs in the CYW43 async
// context, with lwIP's raw API through altcp (plain TCP, or TLS layered on it).
#include <string.h>

#include "pico/cyw43_arch.h"
#include "pico/stdlib.h"

#include "lwip/dns.h"
#include "lwip/ip_addr.h"
#include "lwip/netif.h"
#include "lwip/altcp.h"
#include "lwip/altcp_tcp.h"
#include "lwip/altcp_tls.h"
#include "lwip/tcp.h"
#include "mbedtls/error.h"
#include "mbedtls/ssl.h"
#include "mbedtls/x509_crt.h"
#include "lwip/udp.h"
#include "lwip/apps/mdns.h"

#include "companion.h"
#include "scan.h"

#if CCLINK_TLS_DIAG
#include "lwip/priv/tcp_priv.h"
#include "lwip/stats.h"
#include "../../third_party/lwip/src/apps/altcp_tls/altcp_tls_mbedtls_structs.h"
#endif

static uint32_t now_ms(void) {
    return to_ms_since_boot(get_absolute_time());
}

static size_t put_addr(uint8_t *b, const ip4_addr_t *a, uint16_t port) {
    uint32_t v = a ? ip4_addr_get_u32(a) : 0;  // network order in memory
    b[0] = 4;
    memcpy(b + 1, &v, 4);
    put16(b + 5, port);
    return 7;
}

static bool get_addr(const uint8_t *b, size_t n, ip_addr_t *ip, uint16_t *port) {
    if (n < 7 || b[0] != 4) {
        return false;
    }
    uint32_t v;
    memcpy(&v, b + 1, 4);
    ip_addr_set_ip4_u32(ip, v);
    *port = get16(b + 5);
    return true;
}

// ---------------------------------------------------------------------------------- WiFi

enum { W_DOWN, W_JOINING, W_NOIP, W_UP, W_FAILED, W_NONET, W_BADAUTH };

static char w_ssid[33], w_pass[65];
static bool sta_on, joining, pm_off;
static uint32_t join_deadline;
static int w_reported = -1;
static int w_forced = -1;  // a state set here (join timeout) until the next join
// Stay joined (12-04: after a power cut the join at boot failed once and nothing tried again):
// while there is a network to be on (the stored one, or the last JOIN) a failed join or a lost
// network is tried again, after 5 s, then doubling up to 60 s. LEAVE and FORGET stop it.
#define REJOIN_FIRST_MS 5000
#define REJOIN_MAX_MS 60000
static bool w_want;
static uint32_t rejoin_at, rejoin_ms = REJOIN_FIRST_MS;

#define SCAN_MAX 24
static struct {
    uint8_t ssid[32];
    uint8_t ssid_len, bssid[6], ch, sec;
    int8_t rssi;
} scan_res[SCAN_MAX];
static int scan_n;
static scan_t scan;
static join_fail_t join_fail;
static uint8_t scan_seq;

static void mdns_netif(void);

static void sta_enable(void) {
    if (!sta_on) {
        cyw43_arch_enable_sta_mode();
        sta_on = true;
        mdns_netif();
    }
}

static int wifi_state(void) {
    if (w_forced >= 0) {
        return w_forced;
    }
    if (!sta_on) {
        return W_DOWN;
    }
    switch (cyw43_tcpip_link_status(&cyw43_state, CYW43_ITF_STA)) {
        case CYW43_LINK_JOIN:
            return W_JOINING;
        case CYW43_LINK_NOIP:
            return W_NOIP;
        case CYW43_LINK_UP:
            return W_UP;
        case CYW43_LINK_FAIL:
            return W_FAILED;
        case CYW43_LINK_NONET:
            return W_NONET;
        case CYW43_LINK_BADAUTH:
            return W_BADAUTH;
        default:
            return joining ? W_JOINING : W_DOWN;
    }
}

static bool wifi_up(void) {
    return wifi_state() == W_UP;
}

static void join_now(uint32_t timeout_s) {
    sta_enable();
    w_forced = -1;
    pm_off = false;
    int e = cyw43_arch_wifi_connect_async(w_ssid, w_pass[0] ? w_pass : NULL,
                                          w_pass[0] ? CYW43_AUTH_WPA2_MIXED_PSK : CYW43_AUTH_OPEN);
    joining = (e == 0);
    join_deadline = now_ms() + (timeout_s ? timeout_s : 20) * 1000;
    LOG("wifi: join ssid_len=%u pass_len=%u -> %d\n", (unsigned)strlen(w_ssid),
        (unsigned)strlen(w_pass), e);
}

static int scan_cb(void *env, const cyw43_ev_scan_result_t *r) {
    (void)env;
    if (!r) {
        return 0;
    }
    for (int i = 0; i < scan_n; i++) {
        if (!memcmp(scan_res[i].bssid, r->bssid, 6)) {
            if (r->rssi > scan_res[i].rssi) {
                scan_res[i].rssi = r->rssi;
            }
            return 0;
        }
    }
    if (scan_n < SCAN_MAX) {
        uint8_t l = r->ssid_len > 32 ? 32 : r->ssid_len;
        memcpy(scan_res[scan_n].ssid, r->ssid, l);
        scan_res[scan_n].ssid_len = l;
        memcpy(scan_res[scan_n].bssid, r->bssid, 6);
        scan_res[scan_n].ch = r->channel;
        scan_res[scan_n].rssi = r->rssi;
        scan_res[scan_n].sec = r->auth_mode;
        scan_n++;
    }
    return 0;
}

static void scan_reply(void) {
    uint8_t b[MAX_PAYLOAD - 2];
    size_t i = 1;
    int k = 0;
    for (int j = 0; j < scan_n; j++) {
        size_t need = 1 + scan_res[j].ssid_len + 10;
        if (i + need > sizeof(b)) {
            break;
        }
        b[i++] = scan_res[j].ssid_len;
        memcpy(b + i, scan_res[j].ssid, scan_res[j].ssid_len);
        i += scan_res[j].ssid_len;
        memcpy(b + i, scan_res[j].bssid, 6);
        i += 6;
        b[i++] = scan_res[j].ch;
        b[i++] = (uint8_t)scan_res[j].rssi;
        b[i++] = scan_res[j].sec;
        b[i++] = scan_res[j].ssid_len == 0;
        k++;
    }
    b[0] = (uint8_t)k;
    link_reply(CH_WIFI, scan_seq, OP_WIFI_SCAN, 0, b, i);
}

void wifi_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    uint8_t b[64];
    switch (op) {
        case OP_WIFI_SET: {
            // str ssid, str password, u8 store. Never logged except the lengths.
            if (n < 3 || p[0] > 32 || (size_t)(1 + p[0] + 1) > n || p[1 + p[0]] > 64 ||
                (size_t)(2 + p[0] + p[1 + p[0]] + 1) > n) {
                link_reply(CH_WIFI, seq, op, E_INVAL, NULL, 0);
                return;
            }
            size_t ls = p[0], lp = p[1 + ls];
            memcpy(w_ssid, p + 1, ls);
            w_ssid[ls] = 0;
            memcpy(w_pass, p + 2 + ls, lp);
            w_pass[lp] = 0;
            if (p[2 + ls + lp]) {
                store_save_later(w_ssid, w_pass);
            }
            LOG("wifi: credentials set ssid_len=%u pass_len=%u store=%u\n", (unsigned)ls,
                (unsigned)lp, p[2 + ls + lp]);
            link_reply(CH_WIFI, seq, op, 0, NULL, 0);
            return;
        }
        case OP_WIFI_JOIN:
            if (!w_ssid[0]) {
                link_reply(CH_WIFI, seq, op, E_INVAL, NULL, 0);
                return;
            }
            join_now(n >= 2 ? get16(p) : 0);
            w_want = true;
            rejoin_ms = REJOIN_FIRST_MS;
            link_reply(CH_WIFI, seq, op, 0, NULL, 0);
            return;
        case OP_WIFI_LEAVE:
            if (sta_on) {
                cyw43_wifi_leave(&cyw43_state, CYW43_ITF_STA);
            }
            joining = false;
            w_want = false;
            w_forced = W_DOWN;
            link_reply(CH_WIFI, seq, op, 0, NULL, 0);
            return;
        case OP_WIFI_STATUS: {
            int st = wifi_state();
            int32_t rssi = 0;
            if (st == W_UP) {
                cyw43_wifi_get_rssi(&cyw43_state, &rssi);
            }
            struct netif *nf = &cyw43_state.netif[CYW43_ITF_STA];
            bool up = st == W_UP;
            size_t i = 0;
            b[i++] = (uint8_t)st;
            b[i++] = (uint8_t)(int8_t)rssi;
            i += put_addr(b + i, up ? netif_ip4_addr(nf) : NULL, 0);
            i += put_addr(b + i, up ? netif_ip4_netmask(nf) : NULL, 0);
            i += put_addr(b + i, up ? netif_ip4_gw(nf) : NULL, 0);
            const ip_addr_t *d = dns_getserver(0);
            i += put_addr(b + i, up && d ? ip_2_ip4(d) : NULL, 0);
            size_t ls = up ? strlen(w_ssid) : 0;
            b[i++] = (uint8_t)ls;
            memcpy(b + i, w_ssid, ls);
            i += ls;
            link_reply(CH_WIFI, seq, op, 0, b, i);
            return;
        }
        case OP_WIFI_SCAN:
            scan_ask(&scan, now_ms());
            scan_seq = seq;
            return;  // answered from scan_tick when the scan ends
        case OP_WIFI_FORGET:
            store_forget_later();
            w_want = false;
            link_reply(CH_WIFI, seq, op, 0, NULL, 0);
            return;
        default:
            link_reply(CH_WIFI, seq, op, E_OPNOTSUPP, NULL, 0);
    }
}

static void scan_tick(void) {
    bool busy = joining && !wifi_up();
    switch (scan_step(&scan, now_ms(), busy, cyw43_wifi_scan_active(&cyw43_state))) {
        case SCAN_START: {
            sta_enable();
            cyw43_wifi_scan_options_t o = {0};
            scan_n = 0;
            if (cyw43_wifi_scan(&cyw43_state, &o, NULL, scan_cb)) {
                scan.state = SCAN_IDLE;
                link_reply(CH_WIFI, scan_seq, OP_WIFI_SCAN, E_IO, NULL, 0);
            }
            break;
        }
        case SCAN_DONE:
            scan_reply();
            break;
        case SCAN_LOST:
            LOG("wifi: a scan did not end, given up\n");
            link_reply(CH_WIFI, scan_seq, OP_WIFI_SCAN, E_TIMEDOUT, NULL, 0);
            break;
    }
}

static void wifi_tick(void) {
    if (joining && !wifi_up() && (int32_t)(now_ms() - join_deadline) > 0) {
        joining = false;
        cyw43_wifi_leave(&cyw43_state, CYW43_ITF_STA);
        if (wifi_state() == W_JOINING || wifi_state() == W_NOIP || wifi_state() == W_DOWN) {
            w_forced = W_FAILED;
        }
    }
    int st = wifi_state();
    if (join_failed(&join_fail, now_ms(),
                    joining && (st == W_FAILED || st == W_NONET || st == W_BADAUTH))) {
        joining = false;  // over: a scan can go, and the next join does not wait for the deadline
    }
    if (st == W_UP) {
        rejoin_at = 0;
        rejoin_ms = REJOIN_FIRST_MS;
    } else if (w_want && !joining && scan.state != SCAN_RUNNING && st != W_NOIP) {
        uint32_t now = now_ms();
        if (!rejoin_at) {
            rejoin_at = now + rejoin_ms;
            LOG("wifi: state %d, joining again in %lu s\n", st, (unsigned long)(rejoin_ms / 1000));
        } else if ((int32_t)(now - rejoin_at) >= 0) {
            rejoin_at = 0;
            rejoin_ms = rejoin_ms * 2 > REJOIN_MAX_MS ? REJOIN_MAX_MS : rejoin_ms * 2;
            if (sta_on) {
                cyw43_wifi_leave(&cyw43_state, CYW43_ITF_STA);
            }
            pm_off = false;
            join_now(0);
        }
    }
    if (st == W_UP && !pm_off) {
        // gate N0: power management off while the link is in use (ARP and latency)
        cyw43_wifi_pm(&cyw43_state, CYW43_NONE_PM);
        pm_off = true;
        joining = false;
        LOG("wifi: up %s\n", ip4addr_ntoa(netif_ip4_addr(&cyw43_state.netif[CYW43_ITF_STA])));
    }
    if (st != w_reported) {
        uint8_t b = (uint8_t)st;
        if (link_event(CH_WIFI, OP_WIFI_STATE, &b, 1)) {
            w_reported = st;
        }
    }
    scan_tick();
}

// ---------------------------------------------------------------------------------- DNS

static bool dns_busy;
static uint8_t dns_seq;
static uint32_t dns_deadline;

static void dns_done(const char *name, const ip_addr_t *ip, void *arg) {
    (void)name;
    (void)arg;
    if (!dns_busy) {
        return;  // timed out already
    }
    dns_busy = false;
    if (!ip) {
        link_reply(CH_NAMES, dns_seq, OP_RESOLVE, E_HOSTUNREACH, NULL, 0);
        return;
    }
    uint8_t b[7];
    put_addr(b, ip_2_ip4(ip), 0);
    link_reply(CH_NAMES, dns_seq, OP_RESOLVE, 0, b, 7);
}

void names_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    if (op == OP_HOSTNAME || op == OP_MDNS_ADD || op == OP_MDNS_DEL) {
        mdns_request(seq, op, p, n);
        return;
    }
    if (op != OP_RESOLVE) {
        link_reply(CH_NAMES, seq, op, E_OPNOTSUPP, NULL, 0);
        return;
    }
    if (n < 1 || p[0] == 0 || (size_t)(1 + p[0] + 2) > n) {
        link_reply(CH_NAMES, seq, op, E_INVAL, NULL, 0);
        return;
    }
    if (!wifi_up()) {
        link_reply(CH_NAMES, seq, op, E_HOSTUNREACH, NULL, 0);
        return;
    }
    char name[256];
    memcpy(name, p + 1, p[0]);
    name[p[0]] = 0;
    uint16_t tmo = get16(p + 1 + p[0]);
    dns_seq = seq;
    dns_busy = true;
    dns_deadline = now_ms() + (tmo ? tmo : 10000);
    ip_addr_t ip;
    err_t e = dns_gethostbyname(name, &ip, dns_done, NULL);
    if (e == ERR_OK) {
        dns_done(name, &ip, NULL);
    } else if (e != ERR_INPROGRESS) {
        dns_busy = false;
        link_reply(CH_NAMES, seq, op, E_HOSTUNREACH, NULL, 0);
    }
}

// ---------------------------------------------------------------------------------- mDNS

// The name for DHCP and mDNS (docs/link.md HOSTNAME); lwIP keeps the pointer.
static char host_name[64];
static bool mdns_on;

#define MDNS_SVC 4
static struct {
    bool used;
    s8_t slot;           // lwIP's service slot
    uint8_t ntxt;
    uint8_t txt[256];    // TXT items: length byte, bytes, ...
    uint16_t txt_len;
} svc[MDNS_SVC];

static struct netif *sta_netif(void) {
    return &cyw43_state.netif[CYW43_ITF_STA];
}

static void mdns_netif(void) {
    if (mdns_on) {
        return;
    }
    if (!host_name[0]) {
        // the companion's own name: the MAC is known once the STA interface is up
        uint8_t mac[6];
        cyw43_wifi_get_mac(&cyw43_state, CYW43_ITF_STA, mac);
        snprintf(host_name, sizeof(host_name), "cclink-%02x%02x%02x", mac[3], mac[4], mac[5]);
    }
    netif_set_hostname(sta_netif(), host_name);
    if (mdns_resp_add_netif(sta_netif(), host_name) == ERR_OK) {
        mdns_on = true;
    }
}

static void svc_txt(struct mdns_service *service, void *userdata) {
    int i = (int)(intptr_t)userdata;
    const uint8_t *t = svc[i].txt;
    for (int k = 0, at = 0; k < svc[i].ntxt; k++) {
        mdns_resp_add_service_txtitem(service, (const char *)t + at + 1, t[at]);
        at += 1 + t[at];
    }
}

static void mdns_clear(void) {
    for (int i = 0; i < MDNS_SVC; i++) {
        if (svc[i].used && mdns_on) {
            mdns_resp_del_service(sta_netif(), (u8_t)svc[i].slot);
        }
        svc[i].used = false;
    }
}

void mdns_request(uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    uint8_t b[72];
    sta_enable();  // the name and the responder live on the STA interface
    if (op == OP_HOSTNAME) {
        if (n < 1 || (size_t)(1 + p[0]) > n || p[0] > 63) {
            link_reply(CH_NAMES, seq, op, E_INVAL, NULL, 0);
            return;
        }
        if (p[0]) {
            memcpy(host_name, p + 1, p[0]);
            host_name[p[0]] = 0;
            if (mdns_on) {
                mdns_resp_rename_netif(sta_netif(), host_name);
            }
            LOG("mdns: host name set (%u chars)\n", p[0]);
        }
        size_t l = strlen(host_name);
        b[0] = (uint8_t)l;
        memcpy(b + 1, host_name, l);
        link_reply(CH_NAMES, seq, op, 0, b, 1 + l);
        return;
    }
    if (op == OP_MDNS_DEL) {
        if (n < 1 || p[0] >= MDNS_SVC || !svc[p[0]].used) {
            link_reply(CH_NAMES, seq, op, E_INVAL, NULL, 0);
            return;
        }
        mdns_resp_del_service(sta_netif(), (u8_t)svc[p[0]].slot);
        svc[p[0]].used = false;
        link_reply(CH_NAMES, seq, op, 0, NULL, 0);
        return;
    }
    // MDNS_ADD: str instance, str service, u8 proto, u16 port, u8 count, count x str
    char inst[64], service[64];
    size_t i = 0;
    if (n < 1 || p[0] == 0 || p[0] > 63 || (size_t)(1 + p[0] + 1) > n) {
        goto bad;
    }
    memcpy(inst, p + 1, p[0]);
    inst[p[0]] = 0;
    i = 1 + p[0];
    if (p[i] == 0 || p[i] > 63 || i + 1 + p[i] + 4 > n || p[i + 1] != '_') {
        goto bad;
    }
    memcpy(service, p + i + 1, p[i]);
    service[p[i]] = 0;
    i += 1 + p[i];
    uint8_t proto = p[i];
    uint16_t port = get16(p + i + 1);
    uint8_t cnt = p[i + 3];
    i += 4;
    int k;
    for (k = 0; k < MDNS_SVC && svc[k].used; k++) {
    }
    if (k == MDNS_SVC) {
        link_reply(CH_NAMES, seq, op, E_NOMEM, NULL, 0);
        return;
    }
    if (proto > 1) {
        goto bad;
    }
    size_t tl = 0;
    for (int j = 0; j < cnt; j++) {
        if (i >= n || i + 1 + p[i] > n || tl + 1 + p[i] > sizeof(svc[k].txt)) {
            goto bad;
        }
        memcpy(svc[k].txt + tl, p + i, 1 + p[i]);
        tl += 1 + p[i];
        i += 1 + p[i];
    }
    svc[k].ntxt = cnt;
    svc[k].txt_len = (uint16_t)tl;
    s8_t sl = mdns_resp_add_service(sta_netif(), inst, service,
                                    proto ? DNSSD_PROTO_TCP : DNSSD_PROTO_UDP, port, svc_txt,
                                    (void *)(intptr_t)k);
    if (sl < 0) {
        link_reply(CH_NAMES, seq, op, E_NOMEM, NULL, 0);
        return;
    }
    svc[k].used = true;
    svc[k].slot = sl;
    mdns_resp_announce(sta_netif());
    LOG("mdns: service %d %s.%s port %u, %u TXT\n", k, service, proto ? "_tcp" : "_udp", port, cnt);
    b[0] = (uint8_t)k;
    link_reply(CH_NAMES, seq, op, 0, b, 1);
    return;
bad:
    link_reply(CH_NAMES, seq, op, E_INVAL, NULL, 0);
}

// ---------------------------------------------------------------------------------- sockets

#define SNDWIN 8192u
#define DGRAM_HDR 9u        // docs/link.md 4: a datagram counts its length plus 9
enum { S_FREE, S_OPEN, S_CONNECTING, S_CONNECTED, S_LISTEN, S_CLOSED };
enum { T_TCP = 1, T_UDP = 2 };

enum { TLS_NONE, TLS_WAIT_CLOCK, TLS_HANDSHAKE, TLS_UP, TLS_FAILED };  // TLS_FAILED: still counted in tls_in_use

typedef struct {
    uint8_t state, type;
    struct altcp_pcb *pcb;         // TCP: connection (TLS on top of it), or the listening pcb
    struct udp_pcb *upcb;          // UDP
    uint32_t R, data_sent, read;   // host receive window and counters (DATA / CREDIT)
    // TCP: bytes from SEND events not yet taken by lwIP. UDP: received datagrams not yet
    // sent to the host, each as u16 length, addr (7), bytes.
    uint8_t stage[SNDWIN];
    uint32_t st_len;
    uint32_t taken, reported;      // bytes given to lwIP; last value sent in WINDOW
    struct pbuf *rxq;              // data from the peer not yet sent to the host
    bool peer_closed, closed_sent, closing;
    int16_t err;                   // errno for CLOSED when the connection failed
    uint8_t connect_seq;
    uint32_t connect_deadline;
    bool hev_valid;
    uint8_t hev;                   // last host event seq on this channel
    uint8_t backlog, pend_reported;
    uint32_t udp_drops;
    // TLS (TLS_START): state, its request, deadline, server name, roots while handshaking
    uint8_t tls, tls_seq;
    bool tls_verify, chain_used;
    uint32_t tls_deadline;
#if CCLINK_TLS_DIAG
    uint32_t diag_sent, diag_ms;  // bench: a TLS stream that gives nothing is logged once
    bool diag_logged;
#endif
    char tls_name[256];
    mbedtls_x509_crt chain;
} sock_t;

static sock_t socks[MAX_SOCKETS];

// Connections accepted by lwIP that the host has not taken yet (ACCEPT).
#define MAX_PENDING 4
typedef struct {
    struct altcp_pcb *pcb;         // NULL once lwIP has dropped it (reset by the peer)
    struct pbuf *rxq;
    bool used, peer_closed;
    int16_t err;
    int8_t owner;                  // the listening slot
    uint32_t order;
    ip4_addr_t ip;
    uint16_t port;
} pend_t;

static pend_t pend[MAX_PENDING];
static uint32_t pend_order;

static int16_t map_err(err_t e, bool connecting) {
    switch (e) {
        case ERR_RST:
            return connecting ? E_CONNREFUSED : E_CONNRESET;
        case ERR_ABRT:
            return E_CONNABORTED;
        case ERR_TIMEOUT:
            return E_TIMEDOUT;
        case ERR_MEM:
        case ERR_BUF:
            return E_NOMEM;
        case ERR_CLSD:
        case ERR_CONN:
            return E_NOTCONN;
        case ERR_USE:
            return E_ADDRINUSE;
        default:
            return E_HOSTUNREACH;
    }
}

// the lwIP TCP pcb under an altcp pcb (TLS or plain): for the options altcp does not have
static struct tcp_pcb *tcp_of(struct altcp_pcb *c) {
    while (c->inner_conn) {
        c = c->inner_conn;
    }
    return (struct tcp_pcb *)c->state;
}

static void detach(struct altcp_pcb *pcb, bool listening) {
    altcp_arg(pcb, NULL);
    if (listening) {
        altcp_accept(pcb, NULL);  // lwIP asserts on recv/sent/err callbacks of a listening pcb
        return;
    }
    altcp_recv(pcb, NULL);
    altcp_sent(pcb, NULL);
    altcp_err(pcb, NULL);
    pcb->connected = NULL;  // TLS: the end of the handshake
}

static void close_pcb(struct altcp_pcb *pcb, bool abort, bool listening) {
    detach(pcb, listening);
    if (listening) {
        altcp_close(pcb);  // always succeeds for a listening pcb; abort is not allowed
    } else if (abort || altcp_close(pcb) != ERR_OK) {
        altcp_abort(pcb);
    }
}

static void drop_pcb(sock_t *s, bool abort) {
    if (s->pcb) {
        close_pcb(s->pcb, abort, s->state == S_LISTEN);
        s->pcb = NULL;
    }
}

static void pend_free(pend_t *e) {
    LOG("listen %d: waiting connection dropped\n", e->owner);
    if (e->pcb) {
        close_pcb(e->pcb, true, false);
    }
    if (e->rxq) {
        pbuf_free(e->rxq);
    }
    memset(e, 0, sizeof(*e));
}

static int slot_of(sock_t *s) {
    return (int)(s - socks);
}

static void free_sock(sock_t *s) {
    int slot = slot_of(s);
    drop_pcb(s, true);
    if (s->upcb) {
        udp_remove(s->upcb);
    }
    for (int i = 0; i < MAX_PENDING; i++) {
        if (pend[i].used && pend[i].owner == slot) {
            pend_free(&pend[i]);
        }
    }
    if (s->rxq) {
        pbuf_free(s->rxq);
    }
    if (s->chain_used) {
        mbedtls_x509_crt_free(&s->chain);
    }
    if (s->tls) {
        tls_in_use--;
    }
    s->tls = TLS_NONE;
    s->chain_used = false;
    memset(s, 0, offsetof(sock_t, stage));
    s->st_len = 0;
    s->taken = s->reported = 0;
    s->rxq = NULL;
    s->peer_closed = s->closed_sent = s->closing = false;
    s->err = 0;
    s->hev_valid = false;
    s->backlog = s->pend_reported = 0;
    s->udp_drops = 0;
    s->state = S_FREE;
}

static void fail(sock_t *s, int16_t err) {
    // the connection is gone: send what is queued, then CLOSED(err)
    drop_pcb(s, true);
    s->err = err;
    s->peer_closed = true;
}

static err_t on_recv(void *arg, struct altcp_pcb *pcb, struct pbuf *p, err_t err) {
    (void)pcb;
    (void)err;
    sock_t *s = arg;
    if (!s) {
        if (p) {
            pbuf_free(p);
        }
        return ERR_OK;
    }
    if (!p) {
        s->peer_closed = true;
    } else if (s->rxq) {
        pbuf_cat(s->rxq, p);
    } else {
        s->rxq = p;
    }
    net_pump();
    return ERR_OK;
}

static err_t on_sent(void *arg, struct altcp_pcb *pcb, u16_t len) {
    (void)pcb;
    (void)len;
    if (arg) {
        net_pump();
    }
    return ERR_OK;
}

static void tls_fail(sock_t *s, int16_t err, int32_t code, uint32_t flags);

static void on_err(void *arg, err_t err) {
    sock_t *s = arg;
    if (!s) {
        return;
    }
    if (s->tls == TLS_HANDSHAKE) {
        // the handshake failed (ERR_CLSD from the TLS layer, which closes the pcb itself) or
        // the connection went during it
        uint32_t flags = 0;
        if (err == ERR_CLSD && s->pcb) {
            flags = mbedtls_ssl_get_verify_result((mbedtls_ssl_context *)altcp_tls_context(s->pcb));
            detach(s->pcb, false);
        }
        s->pcb = NULL;
        LOG("sock %d: TLS handshake failed (%d), verify flags %08lx\n", slot_of(s), err, (unsigned long)flags);
        tls_fail(s, err == ERR_CLSD ? E_CONNABORTED : map_err(err, false), 0, flags == 0xFFFFFFFFu ? 0 : flags);
        net_pump();
        return;
    }
    s->pcb = NULL;  // lwIP has freed it
    if (s->state == S_CONNECTING) {
        s->state = S_OPEN;
        link_reply(CH_SOCK + slot_of(s), s->connect_seq, OP_CONNECT, map_err(err, true), NULL, 0);
    } else {
        s->err = map_err(err, false);
        s->peer_closed = true;
    }
    net_pump();
}

static err_t on_connected(void *arg, struct altcp_pcb *pcb, err_t err) {
    (void)pcb;
    sock_t *s = arg;
    if (!s) {
        return ERR_ABRT;
    }
    if (err != ERR_OK) {
        s->state = S_OPEN;
        link_reply(CH_SOCK + slot_of(s), s->connect_seq, OP_CONNECT, map_err(err, true), NULL, 0);
        return ERR_OK;
    }
    s->state = S_CONNECTED;
    link_reply(CH_SOCK + slot_of(s), s->connect_seq, OP_CONNECT, 0, NULL, 0);
    return ERR_OK;
}

static void attach(sock_t *s, struct altcp_pcb *pcb) {
    altcp_arg(pcb, s);
    altcp_recv(pcb, on_recv);
    altcp_sent(pcb, on_sent);
    altcp_err(pcb, on_err);
}

// -- connections waiting for ACCEPT: lwIP's window holds the peer until the host takes them

static err_t pend_recv(void *arg, struct altcp_pcb *pcb, struct pbuf *p, err_t err) {
    (void)pcb;
    (void)err;
    pend_t *e = arg;
    if (!e) {
        if (p) {
            pbuf_free(p);
        }
        return ERR_OK;
    }
    if (!p) {
        e->peer_closed = true;
    } else if (e->rxq) {
        pbuf_cat(e->rxq, p);
    } else {
        e->rxq = p;
    }
    return ERR_OK;  // no tcp_recved: the data is acknowledged when the host reads it
}

static void pend_err(void *arg, err_t err) {
    pend_t *e = arg;
    if (e) {
        LOG("listen %d: a waiting connection failed (%d)\n", e->owner, err);
        e->pcb = NULL;
        e->err = map_err(err, false);
        e->peer_closed = true;  // still handed over: its data, then CLOSED (docs/link.md 4)
    }
}

static int pend_count(int owner) {
    int k = 0;
    for (int i = 0; i < MAX_PENDING; i++) {
        k += pend[i].used && pend[i].owner == owner;
    }
    return k;
}

static err_t on_accept(void *arg, struct altcp_pcb *newpcb, err_t err) {
    sock_t *ls = arg;
    if (err != ERR_OK || !newpcb) {
        return ERR_VAL;
    }
    int slot = ls ? slot_of(ls) : -1;
    pend_t *e = NULL;
    if (ls && ls->state == S_LISTEN && pend_count(slot) < ls->backlog) {
        for (int i = 0; i < MAX_PENDING; i++) {
            if (!pend[i].used) {
                e = &pend[i];
                break;
            }
        }
    }
    if (!e) {
        LOG("listen %d: refused, backlog %d full\n", slot, ls ? ls->backlog : -1);
        altcp_abort(newpcb);  // backlog full: refused
        return ERR_ABRT;
    }
    e->used = true;
    e->pcb = newpcb;
    e->owner = (int8_t)slot;
    e->order = pend_order++;
    e->ip = *ip_2_ip4(altcp_get_ip(newpcb, 0));
    e->port = altcp_get_port(newpcb, 0);
    LOG("listen %d: connection waiting (%d)\n", slot, pend_count(slot));
    altcp_arg(newpcb, e);
    altcp_recv(newpcb, pend_recv);
    altcp_err(newpcb, pend_err);
    net_pump();  // PENDING to the host
    return ERR_OK;
}

static void sock_accept(sock_t *ls, uint8_t seq, const uint8_t *p, size_t n) {
    int slot = slot_of(ls);
    uint8_t ch = CH_SOCK + slot;
    if (ls->state != S_LISTEN || n < 5 || p[0] >= MAX_SOCKETS || p[0] == slot) {
        link_reply(ch, seq, OP_ACCEPT, E_INVAL, NULL, 0);
        return;
    }
    pend_t *e = NULL;
    for (int i = 0; i < MAX_PENDING; i++) {
        if (pend[i].used && pend[i].owner == slot && (!e || pend[i].order < e->order)) {
            e = &pend[i];
        }
    }
    if (!e) {
        LOG("listen %d: ACCEPT, none waiting\n", slot);
        link_reply(ch, seq, OP_ACCEPT, E_AGAIN, NULL, 0);
        return;
    }
    LOG("listen %d: ACCEPT into socket %d\n", slot, p[0]);
    sock_t *s = &socks[p[0]];
    if (s->state != S_FREE) {
        free_sock(s);  // the host thinks it is free: it is, as with OPEN
    }
    s->type = T_TCP;
    s->R = get32(p + 1);
    s->state = S_CONNECTED;
    s->pcb = e->pcb;
    s->rxq = e->rxq;
    s->peer_closed = e->peer_closed;
    s->err = e->err;
    if (s->pcb) {
        attach(s, s->pcb);
    }
    uint8_t b[11];
    put32(b, SNDWIN);
    put_addr(b + 4, &e->ip, e->port);
    memset(e, 0, sizeof(*e));  // the pcb and the data now belong to the socket
    link_reset_events(CH_SOCK + p[0]);
    link_reply(ch, seq, OP_ACCEPT, 0, b, sizeof(b));
    net_pump();
}

// -- UDP

static void on_udp(void *arg, struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *addr, u16_t port) {
    (void)pcb;
    sock_t *s = arg;
    uint32_t n = p->tot_len;
    if (!s || n > MAX_PAYLOAD - 7 || s->st_len + n + DGRAM_HDR > SNDWIN) {
        if (s) {
            s->udp_drops++;  // UDP may lose datagrams (docs/link.md 4)
        }
        pbuf_free(p);
        return;
    }
    uint8_t *r = s->stage + s->st_len;
    put16(r, (uint16_t)n);
    put_addr(r + 2, ip_2_ip4(addr), port);
    pbuf_copy_partial(p, r + DGRAM_HDR, (u16_t)n, 0);
    s->st_len += n + DGRAM_HDR;
    pbuf_free(p);
    net_pump();
}

static void udp_send_to(sock_t *s, const uint8_t *p, size_t n) {
    ip_addr_t ip;
    uint16_t port;
    if (!get_addr(p, n, &ip, &port)) {
        return;
    }
    size_t k = n - 7;
    struct pbuf *b = pbuf_alloc(PBUF_TRANSPORT, (u16_t)k, PBUF_RAM);
    if (b) {
        memcpy(b->payload, p + 7, k);
        if (udp_sendto(s->upcb, b, &ip, port) != ERR_OK) {
            s->udp_drops++;
        }
        pbuf_free(b);
    } else {
        s->udp_drops++;
    }
    s->taken += k + DGRAM_HDR;  // passed on (or lost, as UDP may): the window moves on
}

// -- requests and host events

static void sock_bind(sock_t *s, uint8_t seq, const uint8_t *p, size_t n) {
    uint8_t ch = CH_SOCK + slot_of(s);
    ip_addr_t ip;
    uint16_t port;
    if (!get_addr(p, n, &ip, &port) || (s->type == T_TCP && s->state != S_OPEN)) {
        link_reply(ch, seq, OP_BIND, E_INVAL, NULL, 0);
        return;
    }
    err_t e;
    uint8_t b[7];
    if (s->type == T_UDP) {
        e = udp_bind(s->upcb, &ip, port);
        if (e == ERR_OK) {
            put_addr(b, ip_2_ip4(&s->upcb->local_ip), s->upcb->local_port);
        }
    } else {
        if (!s->pcb) {
            s->pcb = altcp_tcp_new_ip_type(IPADDR_TYPE_V4);
            if (!s->pcb) {
                link_reply(ch, seq, OP_BIND, E_NOMEM, NULL, 0);
                return;
            }
            ip_set_option(tcp_of(s->pcb), SOF_REUSEADDR);  // a server restarted at once binds again
            altcp_arg(s->pcb, s);
        }
        e = altcp_bind(s->pcb, &ip, port);
        if (e == ERR_OK) {
            put_addr(b, ip_2_ip4(altcp_get_ip(s->pcb, 1)), altcp_get_port(s->pcb, 1));
        }
    }
    if (e != ERR_OK) {
        link_reply(ch, seq, OP_BIND, map_err(e, false), NULL, 0);
        return;
    }
    link_reply(ch, seq, OP_BIND, 0, b, 7);
}

static void sock_listen(sock_t *s, uint8_t seq, const uint8_t *p, size_t n) {
    uint8_t ch = CH_SOCK + slot_of(s);
    if (s->type != T_TCP || s->state != S_OPEN || !s->pcb || n < 1) {
        link_reply(ch, seq, OP_LISTEN, E_INVAL, NULL, 0);
        return;
    }
    uint8_t bl = p[0] < 1 ? 1 : (p[0] > MAX_PENDING ? MAX_PENDING : p[0]);
    err_t e;
    struct altcp_pcb *lp = altcp_listen_with_backlog_and_err(s->pcb, bl, &e);
    if (!lp) {
        link_reply(ch, seq, OP_LISTEN, map_err(e, false), NULL, 0);
        return;
    }
    s->pcb = lp;  // lwIP freed the bound pcb
    s->backlog = bl;
    s->state = S_LISTEN;
    altcp_arg(lp, s);
    altcp_accept(lp, on_accept);
    link_reply(ch, seq, OP_LISTEN, 0, NULL, 0);
}

// -- TLS on a connected TCP socket (TLS_START, docs/link.md; phase N4)

static void tls_reply(sock_t *s, int16_t err, int32_t code, uint32_t flags) {
    uint8_t b[8];
    put32(b, (uint32_t)code);
    put32(b + 4, flags);
    link_reply(CH_SOCK + slot_of(s), s->tls_seq, OP_TLS_START, err, err ? b : NULL, err ? 8 : 0);
}

// The handshake did not end well: answer, and the connection is gone (CLOSED follows).
static void tls_fail(sock_t *s, int16_t err, int32_t code, uint32_t flags) {
    tls_reply(s, err, code, flags);
    s->tls = TLS_FAILED;  // tls_in_use goes down in free_sock, when the host closes it
    fail(s, err);
}

static err_t tls_poll(void *arg, struct altcp_pcb *pcb) {
    (void)arg;
    (void)pcb;
    return ERR_OK;
}

// Decryption stops when the pbuf pool is empty and goes on only from the TLS layer's poll
// callback (every second): call it as soon as the host has taken data.
static void tls_resume(sock_t *s) {
    static bool busy;
    struct altcp_pcb *in = s->pcb->inner_conn;
    if (busy || !in || !in->poll) {
        return;
    }
    busy = true;
    in->poll(in->arg, in);
    busy = false;
}

#if CCLINK_TLS_DIAG
// Bench only (12-04, TLS downloads stopping mid-stream; cmake -DCCLINK_TLS_DIAG=ON): a
// TLS stream that has given the host nothing for 3 s while the host has room is logged once,
// with the TLS layer's and TCP's state. A connection that is simply idle is logged too.
static void tls_diag(sock_t *s, int i, uint32_t now) {
    if (s->data_sent != s->diag_sent) {
        s->diag_sent = s->data_sent;
        s->diag_ms = now;
        s->diag_logged = false;
        return;
    }
    uint32_t credit = s->R - (s->data_sent - s->read);
    if (s->diag_logged || credit == 0 || now - s->diag_ms < 3000 || !s->pcb) {
        return;
    }
    s->diag_logged = true;
    altcp_mbedtls_state_t *st = (altcp_mbedtls_state_t *)s->pcb->state;
    struct altcp_pcb *in = s->pcb->inner_conn;
    struct tcp_pcb *tp = in ? (struct tcp_pcb *)in->state : NULL;
    LOG("sock %d: TLS stalled: sent %lu credit %lu rxq %u peer_closed %d\n", i,
        (unsigned long)s->data_sent, (unsigned long)credit, s->rxq ? s->rxq->tot_len : 0, s->peer_closed);
    if (st) {
        LOG("  tls: rx %u rx_app %u flags %02x unrecved %d bio_read %d bio_appl %d avail %u ssl_state %d\n",
            st->rx ? st->rx->tot_len : 0, st->rx_app ? st->rx_app->tot_len : 0, st->flags,
            st->rx_passed_unrecved, st->bio_bytes_read, st->bio_bytes_appl,
            (unsigned)mbedtls_ssl_get_bytes_avail(&st->ssl_context), st->ssl_context.MBEDTLS_PRIVATE(state));
    }
    if (tp) {
        LOG("  tcp: state %d rcv_wnd %u rcv_ann_wnd %u rcv_nxt %lu refused %p ooseq %p\n", tp->state,
            tp->rcv_wnd, tp->rcv_ann_wnd, (unsigned long)tp->rcv_nxt, (void *)tp->refused_data,
#if TCP_QUEUE_OOSEQ
            (void *)tp->ooseq
#else
            NULL
#endif
        );
    }
    LOG("  pbuf pool used %u of %u\n", (unsigned)lwip_stats.memp[MEMP_PBUF_POOL]->used, (unsigned)PBUF_POOL_SIZE);
}
#endif

static err_t on_tls_ready(void *arg, struct altcp_pcb *pcb, err_t err) {
    sock_t *s = arg;
    if (!s || s->tls != TLS_HANDSHAKE) {
        return ERR_OK;
    }
    mbedtls_ssl_context *ssl = (mbedtls_ssl_context *)altcp_tls_context(pcb);
    uint32_t flags = mbedtls_ssl_get_verify_result(ssl);
    if (s->chain_used) {
        mbedtls_x509_crt_free(&s->chain);  // not needed after the handshake (memory)
        s->chain_used = false;
    }
    if (err == ERR_OK && s->tls_verify && flags) {
        LOG("sock %d: TLS certificate refused, verify flags %08lx\n", slot_of(s), (unsigned long)flags);
        detach(pcb, false);
        altcp_abort(pcb);
        s->pcb = NULL;
        tls_fail(s, E_CONNABORTED, MBEDTLS_ERR_X509_CERT_VERIFY_FAILED, flags);
        net_pump();
        return ERR_ABRT;
    }
    s->tls = TLS_UP;
#if CCLINK_TLS_DIAG
    s->diag_sent = s->data_sent;  // (the slot may have been another connection's)
    s->diag_ms = now_ms();
    s->diag_logged = false;
#endif
    LOG("sock %d: TLS up (%s), %s\n", slot_of(s), mbedtls_ssl_get_ciphersuite(ssl),
        s->tls_verify ? "certificate checked" : "certificate not checked");
    tls_reply(s, 0, 0, 0);
    net_pump();
    return ERR_OK;
}

static void tls_begin(sock_t *s) {
    struct altcp_tls_config *conf = tls_config();
    if (!conf || !s->pcb) {
        tls_fail(s, conf ? E_NOTCONN : E_NOMEM, 0, 0);
        return;
    }
    if (s->tls_verify) {
        if (tls_roots_chain(&s->chain) <= 0) {
            LOG("sock %d: TLS roots do not parse (memory?)\n", slot_of(s));
            tls_fail(s, E_NOMEM, 0, 0);
            return;
        }
        s->chain_used = true;
    }
    struct altcp_pcb *t = altcp_tls_wrap(conf, s->pcb);
    if (!t) {
        tls_fail(s, E_NOMEM, 0, 0);
        return;
    }
    s->pcb = t;  // the TCP pcb is now inside t
    attach(s, t);
    t->connected = on_tls_ready;
    altcp_poll(t, tls_poll, 2);
    mbedtls_ssl_context *ssl = (mbedtls_ssl_context *)altcp_tls_context(t);
    mbedtls_ssl_set_hostname(ssl, s->tls_name[0] ? s->tls_name : NULL);
    if (s->chain_used) {
        mbedtls_ssl_set_hs_ca_chain(ssl, &s->chain, NULL);
    }
    s->tls = TLS_HANDSHAKE;
    LOG("sock %d: TLS handshake with %s\n", slot_of(s), s->tls_name);
    // the TCP connection is up already: start the handshake here (the TLS layer goes on from
    // the server's answers)
    int r = mbedtls_ssl_handshake(ssl);
    altcp_output(t->inner_conn);
    if (r != 0 && r != MBEDTLS_ERR_SSL_WANT_READ && r != MBEDTLS_ERR_SSL_WANT_WRITE) {
        LOG("sock %d: TLS handshake start failed %d\n", slot_of(s), r);
        detach(t, false);
        altcp_abort(t);
        s->pcb = NULL;
        tls_fail(s, E_CONNABORTED, r, 0);
    }
}

static void tls_start(sock_t *s, uint8_t seq, const uint8_t *p, size_t n) {
    uint8_t ch = CH_SOCK + slot_of(s);
    if (n < 1 || n < (size_t)p[0] + 4) {
        link_reply(ch, seq, OP_TLS_START, E_INVAL, NULL, 0);
        return;
    }
    size_t k = p[0];
    uint8_t flags = p[1 + k];
    uint16_t tmo = get16(p + 2 + k);
    if (s->type != T_TCP || s->state != S_CONNECTED || !s->pcb || s->tls || s->st_len || s->rxq ||
        s->peer_closed || ((flags & 1) && k == 0)) {
        link_reply(ch, seq, OP_TLS_START, E_INVAL, NULL, 0);
        return;
    }
    if (tls_in_use >= TLS_MAX) {
        link_reply(ch, seq, OP_TLS_START, E_NOMEM, NULL, 0);
        return;
    }
    tls_in_use++;
    memcpy(s->tls_name, p + 1, k);
    s->tls_name[k] = 0;
    s->tls_verify = flags & 1;
    s->tls_seq = seq;
    s->tls_deadline = now_ms() + (tmo ? tmo : 15000);
    if (s->tls_verify && !tls_clock_ok()) {
        s->tls = TLS_WAIT_CLOCK;  // net_tick starts it when SNTP has set the clock
        LOG("sock %d: TLS waits for the clock\n", slot_of(s));
        return;
    }
    tls_begin(s);
}

void sock_request(int slot, uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    sock_t *s = &socks[slot];
    uint8_t ch = CH_SOCK + slot;
    uint8_t b[4];
    if (op == OP_OPEN) {
        if (s->state != S_FREE) {
            free_sock(s);  // the host thinks it is free: it is (a lost CLOSE, a closing socket)
        }
        if (n < 5 || (p[0] != T_TCP && p[0] != T_UDP)) {
            link_reply(ch, seq, op, E_INVAL, NULL, 0);
            return;
        }
        if (p[0] == T_UDP) {
            s->upcb = udp_new_ip_type(IPADDR_TYPE_V4);
            if (!s->upcb) {
                link_reply(ch, seq, op, E_NOMEM, NULL, 0);
                return;
            }
            udp_recv(s->upcb, on_udp, s);
        }
        s->type = p[0];
        s->R = get32(p + 1);
        s->state = p[0] == T_UDP ? S_CONNECTED : S_OPEN;
        link_reset_events(ch);
        put32(b, SNDWIN);
        link_reply(ch, seq, op, 0, b, 4);
        return;
    }
    if (s->state == S_FREE) {
        link_reply(ch, seq, op, E_BADF, NULL, 0);
        return;
    }
    switch (op) {
        case OP_BIND:
            sock_bind(s, seq, p, n);
            return;
        case OP_LISTEN:
            sock_listen(s, seq, p, n);
            return;
        case OP_ACCEPT:
            sock_accept(s, seq, p, n);
            return;
        case OP_TLS_START:
            tls_start(s, seq, p, n);
            return;
        case OP_CONNECT: {
            ip_addr_t ip;
            uint16_t port;
            if (s->type != T_TCP) {
                link_reply(ch, seq, op, E_OPNOTSUPP, NULL, 0);  // the host keeps a UDP peer
                return;
            }
            if (s->state != S_OPEN || !get_addr(p, n, &ip, &port) || n < 9) {
                link_reply(ch, seq, op, s->state != S_OPEN ? E_ALREADY : E_INVAL, NULL, 0);
                return;
            }
            if (!wifi_up()) {
                link_reply(ch, seq, op, E_HOSTUNREACH, NULL, 0);
                return;
            }
            uint16_t tmo = get16(p + 7);
            if (!s->pcb) {
                s->pcb = altcp_tcp_new_ip_type(IPADDR_TYPE_V4);
                if (!s->pcb) {
                    link_reply(ch, seq, op, E_NOMEM, NULL, 0);
                    return;
                }
            }
            struct altcp_pcb *pcb = s->pcb;  // new, or bound by BIND
            attach(s, pcb);
            s->state = S_CONNECTING;
            s->connect_seq = seq;
            s->connect_deadline = now_ms() + (tmo ? tmo : 30000);
            err_t e = altcp_connect(pcb, &ip, port, on_connected);
            if (e != ERR_OK) {
                drop_pcb(s, true);
                s->state = S_OPEN;
                link_reply(ch, seq, op, map_err(e, true), NULL, 0);
            }
            return;  // answered by on_connected / on_err / the timeout
        }
        case OP_CLOSE:
            if (s->type == T_UDP || s->state == S_LISTEN) {
                free_sock(s);
                link_reply(ch, seq, op, 0, NULL, 0);
                return;
            }
            s->closing = true;
            if (s->pcb && s->st_len) {
                net_pump();  // try to hand the last bytes to lwIP first
            }
            if (s->st_len == 0 || !s->pcb) {
                drop_pcb(s, false);  // FIN after what lwIP still has to send, not RST
                free_sock(s);
            }
            // else: kept until the staging area is empty (net_pump), then closed
            link_reply(ch, seq, op, 0, NULL, 0);
            return;
        case OP_SETOPT:
            if (n >= 5 && p[0] == 3 && s->upcb) {
                if (get32(p + 1)) {
                    ip_set_option(s->upcb, SOF_BROADCAST);
                } else {
                    ip_reset_option(s->upcb, SOF_BROADCAST);
                }
            } else if (s->pcb && s->state != S_LISTEN && n >= 5) {
                if (p[0] == 1) {
                    if (get32(p + 1)) {
                        ip_set_option(tcp_of(s->pcb), SOF_KEEPALIVE);
                    } else {
                        ip_reset_option(tcp_of(s->pcb), SOF_KEEPALIVE);
                    }
                } else if (p[0] == 2) {
                    if (get32(p + 1)) {
                        altcp_nagle_disable(s->pcb);
                    } else {
                        altcp_nagle_enable(s->pcb);
                    }
                }
            }
            link_reply(ch, seq, op, 0, NULL, 0);
            return;
        default:
            link_reply(ch, seq, op, E_OPNOTSUPP, NULL, 0);
    }
}

void sock_host_event(int slot, uint8_t seq, uint8_t op, const uint8_t *p, size_t n) {
    sock_t *s = &socks[slot];
    if (s->state == S_FREE || s->closed_sent) {
        return;
    }
    bool gap = s->hev_valid && (uint8_t)(s->hev + 1) != seq;
    s->hev = seq;
    s->hev_valid = true;
    if (s->type == T_UDP) {
        // a lost SENDTO is a lost datagram (UDP); a lost CREDIT is repaired by the next one
        if (op == OP_SENDTO && n >= 7) {
            udp_send_to(s, p, n);
        } else if (op == OP_CREDIT && n >= 4) {
            s->read = get32(p);
        }
        net_pump();
        return;
    }
    if (gap) {
        LOG("sock %d: host event gap\n", slot);
        fail(s, E_CONNRESET);
        net_pump();
        return;
    }
    if (op == OP_SEND) {
        if (s->state != S_CONNECTED || !s->pcb) {
            fail(s, E_NOTCONN);
        } else if (s->st_len + n > SNDWIN) {
            fail(s, E_CONNRESET);  // the host broke the window
        } else {
            memcpy(s->stage + s->st_len, p, n);
            s->st_len += n;
        }
    } else if (op == OP_CREDIT && n >= 4) {
        s->read = get32(p);
    }
    net_pump();
}

static bool tx_room(void) {
    if (link_tx_space() < LINK_RESERVE + MAX_PAYLOAD + 32) {
        link_want_tx();
        return false;
    }
    return true;
}

static void pump_udp(sock_t *s) {
    uint8_t ch = CH_SOCK + slot_of(s);
    if (s->taken != s->reported) {
        uint8_t b[4];
        put32(b, s->taken);
        if (link_event(ch, OP_WINDOW, b, 4)) {
            s->reported = s->taken;
        }
    }
    uint32_t at = 0;
    while (at + DGRAM_HDR <= s->st_len) {
        uint32_t len = get16(s->stage + at);
        uint32_t credit = s->R - (s->data_sent - s->read);
        if ((int32_t)credit < (int32_t)(len + DGRAM_HDR) || !tx_room()) {
            break;
        }
        if (!link_event(ch, OP_DATAGRAM, s->stage + at + 2, 7 + len)) {
            link_want_tx();
            break;
        }
        s->data_sent += len + DGRAM_HDR;
        at += len + DGRAM_HDR;
    }
    if (at) {
        memmove(s->stage, s->stage + at, s->st_len - at);
        s->st_len -= at;
    }
}

static void pump_listen(sock_t *s) {
    int slot = slot_of(s);
    int k = pend_count(slot);
    if (k != s->pend_reported) {
        uint8_t b = (uint8_t)k;
        if (link_event(CH_SOCK + slot, OP_PENDING, &b, 1)) {
            s->pend_reported = (uint8_t)k;
        }
    }
}

static void pump_sock(sock_t *s) {
    uint8_t ch = CH_SOCK + slot_of(s);
    if (s->type == T_UDP) {
        pump_udp(s);
        return;
    }
    if (s->state == S_LISTEN) {
        pump_listen(s);
        return;
    }
    // host -> peer: staging area into lwIP
    if (s->pcb && s->st_len && s->state == S_CONNECTED && (s->tls == TLS_NONE || s->tls == TLS_UP)) {
        uint32_t room = altcp_sndbuf(s->pcb);
        uint32_t k = s->st_len < room ? s->st_len : room;
        uint32_t most = s->tls ? MBEDTLS_SSL_OUT_CONTENT_LEN : 0xFFFF;  // TLS: one record per write
        if (k > most) {
            k = most;
        }
        if (k && tcp_sndqueuelen(tcp_of(s->pcb)) < TCP_SND_QUEUELEN - 2 &&
            altcp_write(s->pcb, s->stage, (u16_t)k, TCP_WRITE_FLAG_COPY) == ERR_OK) {
            memmove(s->stage, s->stage + k, s->st_len - k);
            s->st_len -= k;
            s->taken += k;
            altcp_output(s->pcb);
        }
    }
    if (s->closing && s->st_len == 0) {
        drop_pcb(s, false);  // orderly close: lwIP sends what it holds, then FIN
        free_sock(s);
        return;
    }
    uint32_t grown = s->taken - s->reported;
    if (grown && (grown >= SNDWIN / 4 || s->st_len == 0)) {
        uint8_t b[4];
        put32(b, s->taken);
        if (link_event(ch, OP_WINDOW, b, 4)) {
            s->reported = s->taken;
        }
    }
    // peer -> host: DATA within the host's window, while the TX ring keeps its reserve
    static uint8_t tmp[MAX_PAYLOAD];
    while (s->rxq) {
        uint32_t credit = s->R - (s->data_sent - s->read);
        if (credit == 0 || (int32_t)credit < 0) {
            break;
        }
        if (!tx_room()) {
            break;
        }
        uint32_t k = s->rxq->tot_len;
        if (k > MAX_PAYLOAD) {
            k = MAX_PAYLOAD;
        }
        if (k > credit) {
            k = credit;
        }
        pbuf_copy_partial(s->rxq, tmp, (u16_t)k, 0);
        if (!link_event(ch, OP_DATA, tmp, k)) {
            link_want_tx();
            break;
        }
        s->data_sent += k;
        s->rxq = pbuf_free_header(s->rxq, (u16_t)k);
        if (s->pcb) {
            altcp_recved(s->pcb, (u16_t)k);
        }
    }
    if (s->tls == TLS_UP && !s->rxq && s->pcb) {
        tls_resume(s);  // pbufs are free again: decrypt what waits in the TLS layer
    }
    if (!s->rxq && s->peer_closed && !s->closed_sent) {
        uint8_t b[2];
        put16(b, (uint16_t)s->err);
        if (link_event(ch, OP_CLOSED, b, 2)) {
            s->closed_sent = true;
            s->state = S_CLOSED;
            drop_pcb(s, false);
        }
    }
}

void net_pump(void) {
    for (int i = 0; i < MAX_SOCKETS; i++) {
        if (socks[i].state != S_FREE) {
            pump_sock(&socks[i]);
        }
    }
}

void net_reset(void) {
    for (int i = 0; i < MAX_SOCKETS; i++) {
        free_sock(&socks[i]);
    }
    for (int i = 0; i < MAX_PENDING; i++) {
        if (pend[i].used) {
            pend_free(&pend[i]);
        }
    }
    mdns_clear();  // the host registers its services again (docs/link.md 4)
    dns_busy = false;
}

void net_tick(void) {
    wifi_tick();
    if (wifi_up()) {
        tls_wifi_up();  // SNTP, once
    }
    uint32_t t = now_ms();
    if (dns_busy && (int32_t)(t - dns_deadline) > 0) {
        dns_busy = false;
        link_reply(CH_NAMES, dns_seq, OP_RESOLVE, E_TIMEDOUT, NULL, 0);
    }
    for (int i = 0; i < MAX_SOCKETS; i++) {
        sock_t *s = &socks[i];
        if (s->state == S_CONNECTING && (int32_t)(t - s->connect_deadline) > 0) {
            drop_pcb(s, true);
            s->state = S_OPEN;
            link_reply(CH_SOCK + i, s->connect_seq, OP_CONNECT, E_TIMEDOUT, NULL, 0);
        }
        if (s->tls == TLS_WAIT_CLOCK && tls_clock_ok()) {
            tls_begin(s);
        } else if ((s->tls == TLS_WAIT_CLOCK || s->tls == TLS_HANDSHAKE) &&
                   (int32_t)(t - s->tls_deadline) > 0) {
            LOG("sock %d: TLS timeout (%s)\n", i, s->tls == TLS_WAIT_CLOCK ? "no clock" : "handshake");
            drop_pcb(s, true);
            tls_fail(s, E_TIMEDOUT, 0, 0);
        }
#if CCLINK_TLS_DIAG
        if (s->tls == TLS_UP) {
            tls_diag(s, i, t);
        }
#endif
    }
    net_pump();
}

void net_init(void) {
    for (int i = 0; i < MAX_SOCKETS; i++) {
        socks[i].state = S_FREE;
    }
    mdns_resp_init();
    if (store_load(w_ssid, sizeof(w_ssid), w_pass, sizeof(w_pass))) {
        LOG("wifi: stored credentials found (ssid_len=%u), joining\n", (unsigned)strlen(w_ssid));
        join_now(0);
        w_want = true;
    }
}
