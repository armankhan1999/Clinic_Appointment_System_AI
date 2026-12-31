"""The domain event registry: every event type with its schema version and payload schema (backend LLD 6.2,
6.6, 8.2).

A payload holds ids, short lower-case codes and aware times only, so names, phone numbers and clinical text
cannot reach the outbox or a queue: consumers re-read what they need inside their own tenant unit of work
(LLD 8.1). An event type that is not registered here cannot be written (P4-S01-T02). A new payload shape is a
new version, registered next to the old one while consumers move (LLD 8.2).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final, Literal
from uuid import UUID

from clinic.shared.messaging.queue_table import queue_spec

# id: a UUID; code: a short lower snake case code such as `bot` or `no_show`; time: a timezone-aware datetime,
# stored in UTC (ADR-229). There is deliberately no kind for text.
type FieldKind = Literal["id", "code", "time"]
type PayloadValue = str
type SerialisedPayload = dict[str, PayloadValue]

_CODE: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")


class UnregisteredEventError(LookupError):
    """An event type and version that the registry does not know; nothing is written."""


class EventPayloadError(ValueError):
    """A payload that does not match its event's schema. The message names fields, never their values."""


@dataclass(frozen=True, slots=True)
class EventSchema:
    type: str  # <aggregate>.<past-tense verb>, for example appointment.booked (LLD 8.2)
    version: int
    aggregate_type: str
    fields: Mapping[str, FieldKind]  # every field is required
    # Where the event's handlers may read it (LLD 8.2, last column). Part of the registration, so whether its
    # events need a FIFO queue is decided once, not by each subscription (messaging/subscriptions.py).
    queues: tuple[str, ...]
    # The payload id that, after the tenant, names the FIFO message group (`tenant_id:<id>`, LLD 8.3), for
    # events whose consumers must see one aggregate's changes in order.
    fifo_key: str | None = None

    def __post_init__(self) -> None:
        if self.version < 1:
            raise ValueError(f"{self.type}: version must be 1 or more")
        if self.fifo_key is not None and self.fields.get(self.fifo_key) != "id":
            raise ValueError(f"{self.type}: fifo_key must name an id field of the payload")
        if not self.queues:
            raise ValueError(f"{self.type}: name at least one queue")
        if len(set(self.queues)) != len(self.queues):
            raise ValueError(f"{self.type}: a queue is named twice")
        if self.fifo_key is None and any(queue_spec(queue).fifo for queue in self.queues):
            raise ValueError(f"{self.type}: a FIFO queue needs a fifo_key for its message group")
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))

    def serialise(self, payload: Mapping[str, object]) -> SerialisedPayload:
        """The JSON form of `payload`; EventPayloadError if a field is missing, extra or of the wrong kind."""
        extra = sorted(set(payload) - set(self.fields))
        missing = sorted(set(self.fields) - set(payload))
        if extra or missing:
            raise EventPayloadError(
                f"{self.type} v{self.version} payload: fields outside the schema {extra}, missing {missing}"
            )
        return {name: self._value(name, kind, payload[name]) for name, kind in self.fields.items()}

    def _value(self, name: str, kind: FieldKind, value: object) -> PayloadValue:
        match kind:
            case "id" if isinstance(value, UUID):
                return str(value)
            case "time" if isinstance(value, datetime) and value.utcoffset() is not None:
                return value.astimezone(UTC).isoformat()
            case "code" if isinstance(value, str) and _CODE.fullmatch(value):
                return value
        raise EventPayloadError(f"{self.type} v{self.version} payload: {name} must be a {kind}")


def registry(*schemas: EventSchema) -> Mapping[tuple[str, int], EventSchema]:
    entries: dict[tuple[str, int], EventSchema] = {}
    for schema in schemas:
        key = (schema.type, schema.version)
        if key in entries:
            raise ValueError(f"{schema.type} v{schema.version} is registered twice")
        entries[key] = schema
    return MappingProxyType(entries)


# Backend LLD 8.2 evt-appointment_booked. `source` is the appointment's booking source as stored (Phase 1:
# bot or staff). The catalogue's branch joins when appointments carry one (data LLD 3, revision 0011), as v2.
APPOINTMENT_BOOKED: Final = EventSchema(
    type="appointment.booked",
    version=1,
    aggregate_type="appointment",
    fields={
        "appointment_id": "id",
        "patient_id": "id",
        "doctor_id": "id",
        "start": "time",
        "source": "code",
    },
    queues=("events-ordered",),
    fifo_key="appointment_id",
)

# Backend LLD 8.2 evt-session_revoked. `extent` is all or one; with one, a consumer asks again which of the
# person's sessions still live. `reason` is the session row's revoke_reason.
SESSION_REVOKED: Final = EventSchema(
    type="session.revoked",
    version=1,
    aggregate_type="staff_user",
    fields={"staff_user_id": "id", "extent": "code", "reason": "code"},
    queues=("events",),
)

# The scheduler recorded a run of a recurring job for this tenant: the worker does it as the app role, or for
# maintenance_run as clinic_maintenance (LLD 8.5). `job_run_id` names the row of platform.job_runs.
JOB_RUN_STARTED: Final = EventSchema(
    type="job_run.started", version=1, aggregate_type="job_run", fields={"job_run_id": "id"}, queues=("jobs",)
)
MAINTENANCE_RUN_STARTED: Final = EventSchema(
    type="maintenance_run.started",
    version=1,
    aggregate_type="job_run",
    fields={"job_run_id": "id"},
    queues=("jobs",),
)

# A one-off timer fell due (LLD 8.5, timers.py); its handler reads the row of `scheduled_jobs`.
TIMER_FIRED: Final = EventSchema(
    type="timer.fired",
    version=1,
    aggregate_type="scheduled_job",
    fields={"scheduled_job_id": "id"},
    queues=("jobs",),
)

# A clinic notice (E4-S4) waits to be sent: its row in `notifications` holds the rest (P4-S01-T05).
NOTIFICATION_QUEUED: Final = EventSchema(
    type="notification.queued",
    version=1,
    aggregate_type="notification",
    fields={"notification_id": "id"},
    queues=("notifications",),
)

# A verified webhook stored in webhook_inbox and due for processing (P4-S04-T04; backend LLD 7.6, 8.4). The
# provider says which inbox queue's handler owns it; the body stays encrypted in the row.
WEBHOOK_RECEIVED: Final = EventSchema(
    type="webhook.received",
    version=1,
    aggregate_type="webhook_inbox",
    fields={"inbox_id": "id", "provider": "code"},
    queues=("inbox-messaging", "inbox-payments", "inbox-integration"),
)

# A contact's message stored for its conversation (E03-S02-T03; backend LLD 10.1). The assistant answers it
# (agent-turns); other handlers see it in order per conversation.
MESSAGE_RECEIVED: Final = EventSchema(
    type="message.received",
    version=1,
    aggregate_type="conversation",
    fields={"message_id": "id", "conversation_id": "id", "channel": "code", "sent_at": "time"},
    queues=("agent-turns", "events-ordered"),
    fifo_key="conversation_id",
)

# An outbound message moved forward (E03-S02-T03, P4-S07): `failed` starts the channel fallback.
MESSAGE_STATUS_CHANGED: Final = EventSchema(
    type="message.status_changed",
    version=1,
    aggregate_type="message",
    fields={"message_id": "id", "conversation_id": "id", "status": "code"},
    queues=("notifications", "events"),
)

# A patient message waits for its channel's adapter (P4-S07-T01; backend LLD 10.1 step 7): the `messages` row
# holds the encrypted content, so the event carries ids and the channel only.
MESSAGE_QUEUED: Final = EventSchema(
    type="message.queued",
    version=1,
    aggregate_type="message",
    fields={"message_id": "id", "channel": "code"},
    queues=("notifications",),
)

# Backend LLD 8.2 evt-handoff_requested: a chat waits for a person (E03-S05, E10-S07); the inbox shows it and
# its SLA timer runs. Codes and ids only, never the patient's words.
HANDOFF_REQUESTED: Final = EventSchema(
    type="handoff.requested",
    version=1,
    aggregate_type="handoff_ticket",
    fields={"conversation_id": "id", "reason": "code", "priority": "code"},
    queues=("events",),
)

# Backend LLD 8.2 evt-tenant_settings_changed: every process drops its cached settings of the tenant. One
# event per changed section; `scope` is `tenant` or `branch`, and `target_id` the tenant or the branch.
TENANT_SETTINGS_CHANGED: Final = EventSchema(
    type="tenant.settings_changed",
    version=1,
    aggregate_type="settings",
    fields={"scope": "code", "target_id": "id", "section": "code"},
    queues=("events",),
)

# Backend LLD 8.2 evt-branch_went_live and evt-branch_deactivated: the facility meter starts or stops
# (E01-S11), channel routes open or close. `actor_id` is the staff user who approved it.
BRANCH_WENT_LIVE: Final = EventSchema(
    type="branch.went_live",
    version=1,
    aggregate_type="branch",
    fields={"branch_id": "id", "effective_at": "time", "actor_id": "id"},
    queues=("events",),
)
BRANCH_DEACTIVATED: Final = EventSchema(
    type="branch.deactivated",
    version=1,
    aggregate_type="branch",
    fields={"branch_id": "id", "effective_at": "time", "actor_id": "id"},
    queues=("events",),
)

# A doctor's weekly sessions at one branch were replaced (E01-S04); scheduling recomputes availability.
ROSTER_CHANGED: Final = EventSchema(
    type="roster.changed",
    version=1,
    aggregate_type="doctor",
    fields={"doctor_id": "id", "branch_id": "id", "effective_at": "time"},
    queues=("events",),
)

# A doctor's profile was edited or published (E09-S01; backend LLD 8.2 doctor.changed): scheduling drops its
# slot caches and the integration pushes to the HIS where we are master. Consumers re-read the doctor.
DOCTOR_CHANGED: Final = EventSchema(
    type="doctor.changed",
    version=1,
    aggregate_type="doctor",
    fields={"doctor_id": "id", "changed_at": "time"},
    queues=("events",),
)

# Leave was recorded (E01-S04-AC3); consumers re-read the leave for its branch and hours.
LEAVE_ADDED: Final = EventSchema(
    type="leave.added",
    version=1,
    aggregate_type="doctor",
    fields={"doctor_id": "id", "leave_id": "id", "starts_at": "time", "ends_at": "time"},
    queues=("events",),
)

# Backend LLD 8.2 evt-ai_usage_recorded: one model call's ai_usage row (P6-S07). The catalogue's tokens, cost,
# model and price version are numbers and free text, so the metering consumer reads them from that row.
AI_USAGE_RECORDED: Final = EventSchema(
    type="ai.usage_recorded",
    version=1,
    aggregate_type="ai_usage",
    fields={"ai_usage_id": "id", "purpose": "code", "status": "code"},
    queues=("metering",),
)

# Backend LLD 8.2 evt-emergency_detected: an emergency phrase in a chat (E10-S02). The staff alert is the
# `emergency_alerts` row; ids only, never the patient's words.
EMERGENCY_DETECTED: Final = EventSchema(
    type="emergency.detected",
    version=1,
    aggregate_type="emergency_alert",
    fields={"alert_id": "id", "conversation_id": "id"},
    queues=("events",),
)

# Backend LLD 8.2 evt-agent_turn_completed: one assistant turn ended (E10-S01). Its model, tokens and timing
# are in its `agent_runs` row.
AGENT_TURN_COMPLETED: Final = EventSchema(
    type="agent.turn_completed",
    version=1,
    aggregate_type="agent_run",
    fields={"agent_run_id": "id", "conversation_id": "id", "outcome": "code"},
    queues=("events",),
)

# Backend LLD 8.2 evt-person_registered: a person joined a number (E06-S02). `source` is how: `patient_web`,
# `desk` or a channel. Integration pushes it to the HIS or MPI; compliance checks its consent.
PERSON_REGISTERED: Final = EventSchema(
    type="person.registered",
    version=1,
    aggregate_type="person",
    fields={"person_id": "id", "account_holder_id": "id", "source": "code"},
    queues=("events",),
)

# Backend LLD 8.2 evt-person_updated: a person's name, sex or date of birth changed, by a desk correction
# (`desk`), a caregiver's correction (`patient_web`) or an approved change request (`change_request`)
# (E06-S08-AC3). Duplicate matching scores the person again (E07-S05).
PERSON_UPDATED: Final = EventSchema(
    type="person.updated",
    version=1,
    aggregate_type="person",
    fields={"person_id": "id", "source": "code"},
    queues=("events",),
)

# Backend LLD 8.2 evt-payment_captured: the gateway confirmed a payment and its visit is booked (E19-S03). The
# receipt is rendered from it on `render` (E19-S06); consumers read the amount from the payment row.
PAYMENT_CAPTURED: Final = EventSchema(
    type="payment.captured",
    version=1,
    aggregate_type="payment",
    fields={"payment_id": "id", "payment_intent_id": "id"},
    queues=("events-ordered", "render"),
    fifo_key="payment_id",
)

# An approved access request's export is to be made (E02-S04-AC4): `compliance.rights_export` builds the file
# on `exports` from the request and its export job, both re-read in the tenant's unit of work.
RIGHTS_EXPORT_REQUESTED: Final = EventSchema(
    type="rights_request.export_requested",
    version=1,
    aggregate_type="rights_request",
    fields={"rights_request_id": "id", "export_job_id": "id"},
    queues=("exports",),
)

# Backend LLD 8.2 evt-erasure_approved. An approved erasure is to run (E02-S06-AC1): `compliance.erasure`
# takes the inventory and runs the steps on `erasure`, one request's messages in order (data LLD 5.3).
ERASURE_APPROVED: Final = EventSchema(
    type="erasure.approved",
    version=1,
    aggregate_type="rights_request",
    fields={"rights_request_id": "id", "erasure_job_id": "id"},
    queues=("erasure",),
    fifo_key="rights_request_id",
)

# Backend LLD 8.2 evt-erasure_step_completed. One store of an erasure is done or not applicable (E02-S07-T01):
# `compliance.erasure` advances the cascade from the next unfinished step.
ERASURE_STEP_COMPLETED: Final = EventSchema(
    type="erasure.step_completed",
    version=1,
    aggregate_type="rights_request",
    fields={"rights_request_id": "id", "erasure_job_id": "id", "step": "code"},
    queues=("erasure",),
    fifo_key="rights_request_id",
)

EVENTS: Final = registry(
    APPOINTMENT_BOOKED,
    SESSION_REVOKED,
    JOB_RUN_STARTED,
    MAINTENANCE_RUN_STARTED,
    TIMER_FIRED,
    NOTIFICATION_QUEUED,
    WEBHOOK_RECEIVED,
    MESSAGE_RECEIVED,
    MESSAGE_STATUS_CHANGED,
    MESSAGE_QUEUED,
    HANDOFF_REQUESTED,
    TENANT_SETTINGS_CHANGED,
    BRANCH_WENT_LIVE,
    BRANCH_DEACTIVATED,
    ROSTER_CHANGED,
    DOCTOR_CHANGED,
    LEAVE_ADDED,
    AI_USAGE_RECORDED,
    PERSON_REGISTERED,
    PERSON_UPDATED,
    EMERGENCY_DETECTED,
    AGENT_TURN_COMPLETED,
    PAYMENT_CAPTURED,
    RIGHTS_EXPORT_REQUESTED,
    ERASURE_APPROVED,
    ERASURE_STEP_COMPLETED,
)


def event_schema(event_type: str, version: int) -> EventSchema:
    try:
        return EVENTS[(event_type, version)]
    except KeyError:
        raise UnregisteredEventError(f"event {event_type!r} v{version} is not registered") from None
