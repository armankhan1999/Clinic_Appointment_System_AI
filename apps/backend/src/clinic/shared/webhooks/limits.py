"""Per-source-address limits for a webhook route whose checks can cost a lookup before the signature is known
(the payment webhooks, security reviews of 23 Dec 2026).

Requests are counted per source in fixed minutes. A source is the client address uvicorn reports
(`clinic.shared.webhooks.verify` says how far that is trusted); an IPv6 address counts as its /64, the block
one host is usually given, so one sender cannot step through addresses. At most `max_sources` sources are
remembered, the least recent forgotten first, so many sources cost bounded memory: a forgotten one only starts
again at zero. One limiter per process, used from its event loop.
"""

import ipaddress
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Final

import structlog
from starlette.requests import Request

log = structlog.get_logger(__name__)

WINDOW_SECONDS: Final = 60.0
MAX_SOURCES: Final = 10_000
IPV6_PREFIX: Final = 64


def source_of(request: Request) -> str:
    """The key a request is counted under: its IPv4 address, its IPv6 /64, or the raw host otherwise."""
    host = request.client.host if request.client is not None else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network((address, IPV6_PREFIX), strict=False))
    return str(address)


class SourceLimiter:
    def __init__(
        self,
        per_minute: int,
        *,
        name: str = "requests",
        max_sources: int = MAX_SOURCES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if per_minute < 1 or max_sources < 1:
            raise ValueError("per_minute and max_sources must be at least 1")
        self._limit = per_minute
        self._name = name
        self._max_sources = max_sources
        self._clock = clock
        self._counts: OrderedDict[str, tuple[int, int]] = OrderedDict()  # source -> (minute, count)

    def admit(self, request: Request, provider: str) -> bool:
        """Count one for the request's source; whether it is within the limit. The first one over is
        logged."""
        source, minute = source_of(request), self._minute()
        seen_in, count = self._counts.pop(source, (minute, 0))
        count = count + 1 if seen_in == minute else 1
        self._counts[source] = (minute, count)
        while len(self._counts) > self._max_sources:
            self._counts.popitem(last=False)
        if count == self._limit + 1:
            log.warning("webhook_rate_limited", provider=provider, limit=self._name, per_minute=self._limit)
        return count <= self._limit

    def spent(self, request: Request) -> bool:
        """Whether the request's source has used up this minute's allowance, without counting."""
        seen_in, count = self._counts.get(source_of(request), (None, 0))
        return seen_in == self._minute() and count >= self._limit

    def _minute(self) -> int:
        return int(self._clock() // WINDOW_SECONDS)
