"""Fail closed for Python networking in the analysis and CLI processes.

This is layered protection, not a native process sandbox. The web worker has a
different policy, installed before the first connection in sources.network.
"""

from __future__ import annotations
import ipaddress
import sys

_ATTEMPTS = 0
_INSTALLED = False


def _local(name):
    if isinstance(name, bytes):
        name = name.decode("ascii", "replace")
    if name in ("localhost", "::1", "127.0.0.1"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except (TypeError, ValueError):
        return False


def _audit(event, args):
    global _ATTEMPTS
    if not event.startswith("socket."):
        return
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"):
        addr = args[-1]
        if isinstance(addr, tuple) and addr and _local(addr[0]):
            return
    elif event in (
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getaddrinfo",
        "socket.getnameinfo",
    ):
        value = args[0]
        if _local(value[0] if isinstance(value, tuple) else value):
            return
    else:
        return
    _ATTEMPTS += 1
    raise PermissionError("External networking disabled in the local engine")


def install():
    global _INSTALLED
    if not _INSTALLED:
        sys.addaudithook(_audit)
        _INSTALLED = True


def denied_count():
    return _ATTEMPTS
