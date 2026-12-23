# SPDX-License-Identifier: MIT
# tls (MicroPython 1.23 and later; micropython-lib's requests imports it): the same as ssl here.
from ssl import SSLContext, PROTOCOL_TLS_CLIENT, PROTOCOL_TLS_SERVER  # noqa: F401
from ssl import CERT_NONE, CERT_OPTIONAL, CERT_REQUIRED  # noqa: F401
