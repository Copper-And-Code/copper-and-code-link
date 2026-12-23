// SPDX-License-Identifier: MIT
// lwIP options of the companion: NO_SYS with the CYW43 background arch, sized for the
// companion (4 TCP sockets, a server, UDP, DNS), with statistics on to read the pools.
#ifndef _LWIPOPTS_H
#define _LWIPOPTS_H

#define NO_SYS                      1
#define LWIP_SOCKET                 0
#define LWIP_NETCONN                0
#define MEM_LIBC_MALLOC             0
#define MEM_ALIGNMENT               4
#define MEM_SIZE                    16000
#define MEMP_NUM_TCP_SEG            32
#define MEMP_NUM_ARP_QUEUE          10
#define MEMP_NUM_TCP_PCB            12  // 4 sockets, 4 waiting, TIME_WAIT
#define MEMP_NUM_TCP_PCB_LISTEN     4
#define MEMP_NUM_UDP_PCB            9   // DHCP, DNS, mDNS, SNTP, 4 sockets
#define PBUF_POOL_SIZE              24
#define LWIP_ARP                    1
#define LWIP_ETHERNET               1
#define LWIP_ICMP                   1
#define LWIP_RAW                    1
#define TCP_MSS                     1460
// A whole TLS record (16384 B of data + overhead, about 16.4 KB on the wire) is held unacknowledged
// by the TLS layer until it is complete: the window must hold one plus an MSS to announce, or the
// peer is told 0 and the record never completes (12-04: 12 MSS left 1224 B, 6 downloads in 20 hung)
#define TCP_WND                     (14 * TCP_MSS)
#define TCP_SND_BUF                 (8 * TCP_MSS)
#define TCP_SND_QUEUELEN            ((4 * (TCP_SND_BUF) + (TCP_MSS - 1)) / (TCP_MSS))
#define LWIP_NETIF_STATUS_CALLBACK  1
#define LWIP_NETIF_LINK_CALLBACK    1
#define LWIP_NETIF_HOSTNAME         1
#define LWIP_NETIF_TX_SINGLE_PBUF   1
#define DHCP_DOES_ARP_CHECK         0
#define LWIP_DHCP_DOES_ACD_CHECK    0
#define LWIP_CHKSUM_ALGORITHM       3
#define LWIP_DHCP                   1
#define LWIP_IPV4                   1
#define LWIP_TCP                    1
#define LWIP_UDP                    1
#define LWIP_DNS                    1
#define LWIP_TCP_KEEPALIVE          1
#define SO_REUSE                    1   // a server bound again at once (docs/link.md BIND)
#define LWIP_IGMP                   1   // mDNS multicast
#define LWIP_MDNS_RESPONDER         1
#define MDNS_MAX_SERVICES           4
#define LWIP_NUM_NETIF_CLIENT_DATA  1
#define LWIP_NETIF_EXT_STATUS_CALLBACK 1
#define MEMP_NUM_SYS_TIMEOUT        (LWIP_NUM_SYS_TIMEOUT_INTERNAL + 8)
#define LWIP_STATS                  1
#define MEM_STATS                   1
#define MEMP_STATS                  1
#define LWIP_STATS_DISPLAY          0
#define LINK_STATS                  0
#define IP_STATS                    0
#define ICMP_STATS                  0
#define TCP_STATS                   0
#define UDP_STATS                   0
#define SYS_STATS                   0

// TLS (phase N4): altcp with mbedTLS; the certificate result is checked by net.c after the
// handshake (OPTIONAL), so that a socket can also go without the check (MicroPython's CERT_NONE)
#define LWIP_ALTCP                  1
#define LWIP_ALTCP_TLS              1
#define LWIP_ALTCP_TLS_MBEDTLS      1
#define ALTCP_MBEDTLS_AUTHMODE      MBEDTLS_SSL_VERIFY_OPTIONAL
// SNTP for the certificate dates (tls.c)
#include <stdint.h>
void tls_set_time_sntp(uint32_t sec, uint32_t us);
#define SNTP_SERVER_DNS             1
#define SNTP_SET_SYSTEM_TIME_US(sec, us) tls_set_time_sntp((uint32_t)(sec), (uint32_t)(us))
#endif
