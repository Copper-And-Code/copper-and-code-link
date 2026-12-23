# SPDX-License-Identifier: MIT
# ssl for boards whose network is on a Copper and Code Link companion (frozen; R1). TLS runs on
# the companion (docs/link.md TLS_START): the socket stays the same object and carries plain
# bytes. The root certificates live on the companion (cclink.tls.roots_put); a client only.
#
#   s = socket.socket(); s.connect(addr)
#   s = ssl.wrap_socket(s, server_hostname="example.com", cert_reqs=ssl.CERT_REQUIRED)
#   ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)        # verify_mode CERT_REQUIRED
#   s = ctx.wrap_socket(s, server_hostname="example.com")
PROTOCOL_TLS_CLIENT = 0
PROTOCOL_TLS_SERVER = 1
CERT_NONE = 0
CERT_OPTIONAL = 1  # here as CERT_NONE: the companion either refuses or does not check
CERT_REQUIRED = 2
_EOPNOTSUPP = 95


class SSLContext:
    def __init__(self, protocol=PROTOCOL_TLS_CLIENT):
        if protocol != PROTOCOL_TLS_CLIENT:
            raise OSError(_EOPNOTSUPP)  # no TLS server on the companion
        self.verify_mode = CERT_REQUIRED

    def load_verify_locations(self, cafile=None, cadata=None):
        # the roots are the companion's: cclink.tls.roots_put() changes them for every app
        raise OSError(_EOPNOTSUPP)

    def load_cert_chain(self, certfile, keyfile=None):
        raise OSError(_EOPNOTSUPP)  # no client certificates

    def set_ciphers(self, ciphers):
        pass  # chosen by the companion

    def wrap_socket(self, sock, server_side=False, do_handshake_on_connect=True, server_hostname=None):
        if server_side:
            raise OSError(_EOPNOTSUPP)
        return sock._tls_start(server_hostname, self.verify_mode == CERT_REQUIRED)


def wrap_socket(sock, server_side=False, key=None, cert=None, cert_reqs=CERT_NONE, cadata=None,
                server_hostname=None, do_handshake=True):
    """MicroPython's legacy call: no check of the certificate unless cert_reqs=CERT_REQUIRED."""
    if key or cert or cadata:
        raise OSError(_EOPNOTSUPP)
    ctx = SSLContext(PROTOCOL_TLS_SERVER if server_side else PROTOCOL_TLS_CLIENT)
    ctx.verify_mode = cert_reqs
    return ctx.wrap_socket(sock, server_hostname=server_hostname)
