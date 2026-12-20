"""Who called, as far as the connection tells."""

import ipaddress

from starlette.requests import HTTPConnection

from clinic.shared.origin import Origin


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


def origin_of(request: HTTPConnection) -> Origin:
    return Origin(client_key(request), request.headers.get("User-Agent", "")[:300] or None)


def ip_or_none(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """For an INET column: what `client_key` gives may be "unknown" or a header's text."""
    if value is None:
        return None
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None
