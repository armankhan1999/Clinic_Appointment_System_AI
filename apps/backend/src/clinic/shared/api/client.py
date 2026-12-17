"""Who called, as far as the connection tells."""

import ipaddress

from starlette.requests import HTTPConnection


def client_key(request: HTTPConnection) -> str:
    """The browser's address: the Next.js rewrite on loopback appends it to X-Forwarded-For."""
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("X-Forwarded-For", "")
    try:
        from_proxy = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        from_proxy = False
    if from_proxy and forwarded:
        return forwarded.split(",")[-1].strip()
    return peer
