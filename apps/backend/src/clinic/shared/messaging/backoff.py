"""The pause before something that failed is tried again: a queue that cannot be polled or sent to, an event,
the outbox relay (backend LLD 8.3, 8.4)."""

import random
from typing import Final

RETRY_BASE_S: Final = 1.0
RETRY_CAP_S: Final = 30.0
_jitter: Final = random.SystemRandom()


def retry_delay(failures: int) -> float:
    """Between half and all of min(cap, base x 2^(failures - 1)): spread out, and never close to zero."""
    doublings = min(failures - 1, 32)  # past the cap; keeps the power small in a long outage
    ceiling = min(RETRY_CAP_S, RETRY_BASE_S * 2.0**doublings)
    return _jitter.uniform(ceiling / 2, ceiling)
