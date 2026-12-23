# SPDX-License-Identifier: MIT
# network.WLAN over the link, with the calls weather.py uses: active, scan, connect,
# disconnect, isconnected, status, ifconfig, config.
import struct

from . import link as L

STA_IF, AP_IF = 0, 1
# status codes of the ESP32 port, so that the same application code works on both
STAT_IDLE = 1000
STAT_CONNECTING = 1001
STAT_GOT_IP = 1010
STAT_NO_AP_FOUND = 201
STAT_WRONG_PASSWORD = 202
STAT_BEACON_TIMEOUT = 200
STAT_ASSOC_FAIL = 203
STAT_HANDSHAKE_TIMEOUT = 204
STAT_CONNECT_FAIL = 203

# link states (docs/link.md WIFI_STATUS)
_DOWN, _JOINING, _NOIP, _UP, _FAILED, _NONET, _BADAUTH = 0, 1, 2, 3, 4, 5, 6
_MAP = {_DOWN: STAT_IDLE, _JOINING: STAT_CONNECTING, _NOIP: STAT_CONNECTING, _UP: STAT_GOT_IP,
        _FAILED: STAT_CONNECT_FAIL, _NONET: STAT_NO_AP_FOUND, _BADAUTH: STAT_WRONG_PASSWORD}

_state = [None, 0]  # link state, tick of the last update


def _on_event(op, payload, gap):
    if op == L.WIFI_STATE:
        _state[0] = payload[0]
        _state[1] = L.ticks_ms()


class WLAN:
    def __init__(self, interface=STA_IF):
        self.itf = interface
        self.lk = L.default()
        self.lk.handlers[L.CH_WIFI] = _on_event
        self._active = False

    def _sta(self):
        if self.itf != STA_IF:
            raise OSError(L.EOPNOTSUPP)

    def active(self, is_active=None):
        if is_active is None:
            return self._active
        if is_active:
            self._sta()
        self._active = bool(is_active)
        return None

    def _status(self):
        r = self.lk.request(L.CH_WIFI, L.WIFI_STATUS)
        st, rssi = r[0], struct.unpack("<b", r[1:2])[0]
        i = 2
        addrs = []
        for _ in range(4):
            a, i = L.unpack_addr(r, i)
            addrs.append(a[0])
        ssid, i = L.unpack_str(r, i)
        _state[0] = st
        _state[1] = L.ticks_ms()
        return st, rssi, addrs, ssid

    def connect(self, ssid=None, key=None, *, bssid=None):
        self._sta()
        self._active = True
        if ssid is not None:
            self.lk.request(L.CH_WIFI, L.WIFI_SET, L.pack_str(ssid) + L.pack_str(key or "") + b"\x01")
        self.lk.request(L.CH_WIFI, L.WIFI_JOIN, struct.pack("<H", 0))
        _state[0] = _JOINING
        _state[1] = L.ticks_ms()

    def disconnect(self):
        self.lk.request(L.CH_WIFI, L.WIFI_LEAVE)
        _state[0] = _DOWN

    def _fresh_state(self):
        self.lk.poll(0)
        if _state[0] is None or L.ticks_diff(L.ticks_ms(), _state[1]) > 1000:
            self._status()
        return _state[0]

    def isconnected(self):
        return self._fresh_state() == _UP

    def status(self, param=None):
        if param is None:
            return _MAP.get(self._fresh_state(), STAT_IDLE)
        if param == "rssi":
            return self._status()[1]
        raise ValueError("unknown status param")

    def scan(self):
        self._sta()
        r = self.lk.request(L.CH_WIFI, L.WIFI_SCAN, timeout_ms=15000)
        out = []
        i = 1
        for _ in range(r[0]):
            ssid, i = L.unpack_str(r, i)
            bssid = bytes(r[i:i + 6])
            ch, rssi, sec, hidden = struct.unpack("<BbBB", r[i + 6:i + 10])
            i += 10
            out.append((ssid, bssid, ch, rssi, sec, hidden))
        return out

    def ifconfig(self, cfg=None):
        if cfg is not None:
            raise OSError(L.EOPNOTSUPP)  # static addresses: not in version 1
        return tuple(self._status()[2])

    def config(self, *args, **kw):
        if kw:
            raise OSError(L.EOPNOTSUPP)
        if args and args[0] in ("essid", "ssid"):
            return self._status()[3].decode()
        raise ValueError("unknown config param")
