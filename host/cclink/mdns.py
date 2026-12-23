# SPDX-License-Identifier: MIT
# The companion's mDNS responder (docs/link.md, channel 2, draft 0.5): the board's name and
# the services it offers, such as an ESPHome native API server (_esphomelib._tcp, port 6053).
#
#   from cclink import mdns
#   mdns.hostname("panel")                      # panel.local
#   sid = mdns.add_service("Panel", "_esphomelib", "_tcp", 6053, {"version": "2025.6.0"})
#   mdns.remove_service(sid)
#
# The companion forgets the services when it restarts; this module registers them again.
import struct

from . import link as L

_services = {}  # our id -> [instance, service, proto, port, txt, companion id or None]
_name = [None]  # the host name set by the application, None: the companion's own
_next = [0]
_hooked = []


def _lk():
    lk = L.default()
    if lk not in _hooked:
        _hooked.append(lk)
        lk.after_hello.append(_again)
    return lk


def _again():
    # after a HELLO: the companion has none of our services (docs/link.md 4)
    if _name[0]:
        _set_name(_name[0])
    for sid, v in _services.items():
        v[5] = None
        _register(sid)


def _set_name(name):
    r = _lk().request(L.CH_NAMES, L.HOSTNAME, L.pack_str(name or ""))
    return L.unpack_str(r, 0)[0].decode()


def hostname(name=None):
    """The board's name on the network (DHCP and name.local). With name: set it."""
    if name is None:
        return _set_name("")
    if not name or len(name) > 63:
        raise OSError(L.EINVAL)
    _name[0] = name
    return _set_name(name)


def _register(sid):
    inst, svc, proto, port, txt = _services[sid][:5]
    pl = L.pack_str(inst) + L.pack_str(svc) + bytes([proto]) + struct.pack("<H", port)
    items = ["%s=%s" % (k, v) for k, v in txt.items()]
    pl += bytes([len(items)]) + b"".join(L.pack_str(t) for t in items)
    r = _lk().request(L.CH_NAMES, L.MDNS_ADD, pl)
    _services[sid][5] = r[0]


def add_service(instance, service, proto="_tcp", port=0, txt=None):
    """Announce a service, as instance._service._proto.local; returns an id for remove."""
    if proto not in ("_tcp", "_udp"):
        raise OSError(L.EINVAL)
    sid = _next[0]
    _next[0] += 1
    _services[sid] = [instance, service, 1 if proto == "_tcp" else 0, port, dict(txt or {}), None]
    try:
        _register(sid)
    except OSError:
        del _services[sid]
        raise
    return sid


def remove_service(sid):
    v = _services.pop(sid, None)
    if v is not None and v[5] is not None:
        _lk().request(L.CH_NAMES, L.MDNS_DEL, bytes([v[5]]))
