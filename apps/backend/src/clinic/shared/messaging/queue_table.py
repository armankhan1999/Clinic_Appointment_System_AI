"""The sixteen queues and their settings (backend LLD 8.4).

Queue names are fixed in code; the deployment adds the `<env>-` prefix and, for FIFO queues, `.fifo`
(LLD 11.2). Terraform creates the same queues (P4-S02-T01), and a test compares this table with the LLD's.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final


@dataclass(frozen=True, slots=True)
class QueueSpec:
    name: str
    visibility_timeout_s: float = 60.0
    max_receives: int = 5
    # FIFO queues handle the messages of one group in order (LLD 8.4 names each queue's group).
    fifo: bool = False
    retry_cap_s: float = 15 * 60.0  # the longest wait before a retry (LLD 8.7)


QUEUES: Final[Mapping[str, QueueSpec]] = MappingProxyType(
    {
        spec.name: spec
        for spec in (
            QueueSpec("inbox-messaging"),
            QueueSpec("inbox-payments"),
            QueueSpec("inbox-integration", visibility_timeout_s=30),
            # Two receives: a failing turn must not block its conversation for minutes.
            QueueSpec("agent-turns", max_receives=2, fifo=True),
            QueueSpec("events"),
            QueueSpec("events-ordered", fifo=True),
            QueueSpec("notifications"),
            QueueSpec("render", visibility_timeout_s=300),
            QueueSpec("embeddings", visibility_timeout_s=900),
            QueueSpec("ai-batch", visibility_timeout_s=300),
            QueueSpec("connector-sync", visibility_timeout_s=120, fifo=True),
            QueueSpec("outbound-webhooks", visibility_timeout_s=30, max_receives=12, retry_cap_s=12 * 3600),
            QueueSpec("metering"),
            QueueSpec("exports", visibility_timeout_s=900),
            QueueSpec("erasure", visibility_timeout_s=300, fifo=True),
            QueueSpec("jobs", visibility_timeout_s=900),
        )
    }
)


def queue_spec(name: str) -> QueueSpec:
    spec = QUEUES.get(name)
    if spec is None:
        raise ValueError("queue name is not in the queue table (backend LLD 8.4)")
    return spec
