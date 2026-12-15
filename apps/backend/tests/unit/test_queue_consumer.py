"""The queue consumer base refuses messages without a trustworthy tenant (P2-S03-AC4, P2-S03-T03;
backend LLD 6.3, 8.4, 8.7; CTL-17).

A message whose `tenant_id` attribute is absent, not a canonical tenant id, or different from the tenant in
its body never reaches its handler and never touches the database: it goes to the dead-letter queue with
reason `missing_tenant` and an alert-level log line that holds no body, attribute value or personal data.
The path with a valid tenant, which needs Postgres, is in tests/integration/test_consumer_tenancy.py.
"""

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import event
from sqlalchemy.engine.interfaces import Dialect

from clinic.config import DbTarget
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork
from clinic.shared.messaging.consumer import QueueConsumer
from clinic.shared.messaging.envelope import TENANT_ID_ATTRIBUTE, Envelope
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.queue import DEAD_LETTER_REASON_ATTRIBUTE, OutgoingMessage
from clinic.shared.observability import configure_logging

from .test_config import make_settings

QUEUE = "events"
TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-7000-8000-00000000000b")
PHONE = "+12025550150"  # synthetic (NANPA fictional range): must never reach a log line
VISIBILITY_S = 60.0


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class ConnectAttemptedError(Exception):
    """Raised by the do_connect listener so no network connection is ever opened."""


@pytest.fixture
async def router() -> AsyncIterator[DbRouter]:
    settings = make_settings(db_ssl="disable")
    router = DbRouter.from_settings(settings, DbTarget.test(settings))
    yield router
    await router.dispose()


@pytest.fixture
def connects(router: DbRouter) -> list[dict[str, Any]]:
    """Every connection attempt; each is stopped before any network I/O."""
    attempts: list[dict[str, Any]] = []

    def capture(_dialect: Dialect, _record: object, _cargs: list[Any], cparams: dict[str, Any]) -> None:
        attempts.append(dict(cparams))
        raise ConnectAttemptedError

    event.listen(router.engine_for(POOLED_ROUTE).sync_engine, "do_connect", capture)
    return attempts


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def queue(clock: FakeClock) -> LocalQueue:
    return LocalQueue(visibility_timeout_s=VISIBILITY_S, max_receives=2, clock=clock)


class RecordingHandler:
    def __init__(self) -> None:
        self.calls: list[Envelope] = []

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        self.calls.append(envelope)


def body(tenant_id: UUID | str = TENANT_A) -> str:
    return json.dumps(
        {
            "event_id": "0193f6c2-7b1e-7c4a-9d0e-2f5a1c3b8e47",
            "type": "appointment.booked",
            "version": 1,
            "tenant_id": str(tenant_id),
            "occurred_at": "2027-01-14T04:31:07.120000+00:00",
            "aggregate": {"type": "appointment", "id": "0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7d"},
            "traceparent": None,
            "payload": {"appointment_id": "0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7d", "note": PHONE},
        }
    )


def consumer(queue: LocalQueue, router: DbRouter, handler: RecordingHandler) -> QueueConsumer:
    return QueueConsumer(name="tests.consumer", queue=QUEUE, port=queue, sessions=router, handler=handler)


def log_events(captured: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in captured.splitlines() if line.startswith("{")]


@pytest.mark.parametrize(
    ("attributes", "problem"),
    [
        ({"event_type": "appointment.booked"}, "absent"),
        ({TENANT_ID_ATTRIBUTE: PHONE, "event_type": "appointment.booked"}, "invalid"),
        ({TENANT_ID_ATTRIBUTE: "", "event_type": "appointment.booked"}, "invalid"),
        ({TENANT_ID_ATTRIBUTE: str(TENANT_B), "event_type": "appointment.booked"}, "mismatch"),
    ],
)
async def test_a_message_without_a_trustworthy_tenant_is_dead_lettered_and_alerted_without_its_handler(
    queue: LocalQueue,
    router: DbRouter,
    connects: list[dict[str, Any]],
    clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
    attributes: dict[str, str],
    problem: str,
) -> None:
    configure_logging("INFO")
    sent = await queue.send(QUEUE, OutgoingMessage(body=body(TENANT_A), attributes=attributes))
    handler = RecordingHandler()

    assert await consumer(queue, router, handler).poll_once(max_messages=10, wait_seconds=0) == [
        "dead_lettered"
    ]

    assert handler.calls == []  # the handler is not called
    assert connects == []  # and the database is never reached
    [dead] = queue.dead_letters(QUEUE)
    assert dead.message_id == sent
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "missing_tenant"
    clock.now += VISIBILITY_S
    assert await queue.receive(QUEUE, max_messages=10, wait_seconds=0) == []  # removed from the source queue

    output = capsys.readouterr().out
    [alert] = [e for e in log_events(output) if e["event"] == "queue_message_missing_tenant"]
    assert alert["level"] == "critical"
    assert (alert["reason"], alert["problem"]) == ("missing_tenant", problem)
    assert (alert["consumer"], alert["queue"], alert["message_id"], alert["receive_count"]) == (
        "tests.consumer",
        QUEUE,
        sent,
        1,
    )
    assert "tenant_id" not in alert  # no tenant was trusted, so none is bound to the line
    assert PHONE.removeprefix("+") not in output
    assert str(TENANT_B) not in output


async def test_a_malformed_body_with_a_valid_tenant_is_left_for_redelivery_then_redriven(
    queue: LocalQueue,
    router: DbRouter,
    connects: list[dict[str, Any]],
    clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    attributes = {TENANT_ID_ATTRIBUTE: str(TENANT_A)}
    await queue.send(QUEUE, OutgoingMessage(body=f"not an envelope {PHONE}", attributes=attributes))
    handler = RecordingHandler()
    worker = consumer(queue, router, handler)

    assert await worker.poll_once(max_messages=10, wait_seconds=0) == ["failed"]
    assert queue.dead_letters(QUEUE) == []  # poison: retried until the maximum receives (LLD 8.7)
    clock.now += VISIBILITY_S
    assert await worker.poll_once(max_messages=10, wait_seconds=0) == ["failed"]
    clock.now += VISIBILITY_S
    assert await worker.poll_once(max_messages=10, wait_seconds=0) == []
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "max_receives"

    assert handler.calls == []
    assert connects == []
    output = capsys.readouterr().out
    failures = [e for e in log_events(output) if e["event"] == "queue_message_failed"]
    assert [(e["error_class"], e["receive_count"]) for e in failures] == [("malformed", 1), ("malformed", 2)]
    assert PHONE.removeprefix("+") not in output


def test_consumer_names_fit_the_dedupe_table_and_queue_names_the_queue_table(
    queue: LocalQueue, router: DbRouter
) -> None:
    handler = RecordingHandler()
    for name in ("", "Tests", "x" * 101, "has space"):
        with pytest.raises(ValueError, match="consumer name"):
            QueueConsumer(name=name, queue=QUEUE, port=queue, sessions=router, handler=handler)
    with pytest.raises(ValueError, match="queue name"):
        QueueConsumer(name="tests.consumer", queue="Events", port=queue, sessions=router, handler=handler)
