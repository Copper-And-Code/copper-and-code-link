# SPDX-License-Identifier: MIT
# network for boards whose WiFi is on a Copper and Code Link companion (frozen; R1).
from cclink.wlan import *  # noqa: F401,F403
from cclink.wlan import WLAN, STA_IF, AP_IF  # noqa: F401


def hostname(name=None):
    """As network.hostname() on the ESP32 port: the name for DHCP and mDNS (name.local)."""
    from cclink import mdns

    r = mdns.hostname(name)
    return r if name is None else None


def country(code=None):
    if code is None:
        return "XX"
    raise OSError(95)
