"""A per-source-address limit for a webhook route whose checks cost a lookup before the signature is known
(the payment webhooks, security review of 23 Dec 2026).

Requests are counted per address in fixed minutes. At most `max_sources` addresses are remembered, the least
recent forgotten first, so a spread of addresses costs bounded memory: a forgotten one only starts again at
zero. The address is the client uvicorn reports (`clinic.shared.webhooks.verify` says how far that is
trusted). One limiter per process, used from its event loop.
"""

import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Final

import structlog
from starlette.requests import Request

log = structlog.get_logger(__name__)

WINDOW_SECONDS: Final = 60.0
MAX_SOURCES: Final = 10_000


class SourceLimiter:
    def __init__(
        self,
        per_minute: int,
        *,
        max_sources: int = MAX_SOURCES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if per_minute < 1 or max_sources < 1:
            raise ValueError("per_minute and max_sources must be at least 1")
        self._limit = per_minute
        self._max_sources = max_sources
        self._clock = clock
        self._counts: OrderedDict[str, tuple[int, int]] = OrderedDict()  # address -> (minute, requests)

    def admit(self, request: Request, provider: str) -> bool:
        """Whether this request is within its address's limit; the first one over it is logged."""
        source = request.client.host if request.client is not None else ""
        minute = int(self._clock() // WINDOW_SECONDS)
        seen_in, count = self._counts.pop(source, (minute, 0))
        count = count + 1 if seen_in == minute else 1
        self._counts[source] = (minute, count)
        while len(self._counts) > self._max_sources:
            self._counts.popitem(last=False)
        if count == self._limit + 1:
            log.warning("webhook_rate_limited", provider=provider, per_minute=self._limit)
        return count <= self._limit
