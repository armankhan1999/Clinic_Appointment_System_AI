"""Erasure (E02-S06-T01, T02; E02-S06-AC1, AC3, AC6, AC7; data LLD 5.3).

The database step: a seeded patient and account holder keep no identifier outside what retained records need,
a rerun changes nothing, a held subject is left untouched, another tenant's ids reach nothing, and append-only
rows change only through revision 0058's function, which only the maintenance role may call.

The orchestration: an approved request runs every store in order with the database last, waits under a hold
and resumes after it, audits only hashes, and a DPO cannot log an erasure for another tenant's person.
"""

import hashlib
import json
import secrets
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Select, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.compliance.app.erasure import COMPLETED, FINAL, STEPS, Erasure, redrive
from clinic.compliance.app.erasure_db import ERASED_NAME, RowsErased, Subject, erase_rows, identifiers_left
from clinic.compliance.app.erasure_steps import Database, StepDone, StepRun, StepRunner
from clinic.compliance.infra.models import ErasureJob, ErasureStep
from clinic.config import Settings
from clinic.db.models import OutboxEvent
from clinic.identity.infra.patient_access import SqlPatientAccess
from clinic.services.availability import utc_now
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.errors import NotFound
from clinic.shared.events import ERASURE_APPROVED
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.tenancy import TENANT_1_ID, TENANT_1_MAIN_BRANCH_ID, current_tenant

from ...unit.test_crypto import FakeKeyStore
from ..test_identity_tables import add_tenant_b
from ..test_outbox_relay import context
from ..test_tenant_foundation import TENANT_B_ID, schema_tx
from .test_consent_desk import Factory, person
from .test_privacy_settings import ORIGIN, KeptAudit
from .test_retention_functions import _call, _chat, _hold, _person, maintenance
from .test_rights_decisions import Desk, request_row

__all__ = ["maintenance"]


def _bidx(seed: str) -> bytes:
    return hashlib.sha256(seed.encode()).digest()


async def _staff(conn: AsyncConnection, tenant: uuid.UUID) -> uuid.UUID:
    staff = uuid.uuid7()
    await conn.execute(
        text("insert into staff_users (tenant_id, id, email, display_name) values (:t, :id, :email, 'DPO')"),
        {"t": tenant, "id": staff, "email": f"dpo-e-{staff.hex[-12:]}@hospital.example"},
    )
    return staff


async def _seed(
    conn: AsyncConnection, tenant: uuid.UUID, phone: str, staff: uuid.UUID
) -> dict[str, uuid.UUID]:
    """A patient with a self-linked holder, their chat, a call, a portal session and code, a UHID and an ABHA
    number, a consent given and an assistant run with staff feedback (append-only)."""
    person, holder = await _person(conn, tenant, phone)
    now = datetime.now(UTC)
    await conn.execute(
        text(
            "update patients set date_of_birth = '1980-02-01', pincode = '834001', name_phonetic = 'RVKMR', "
            "phone_ct = '\\x01', phone_bidx = :b, phone_last4 = '0001', enc_key_version = 1, "
            "bidx_key_version = 1 where id = :id"
        ),
        {"id": person, "b": _bidx(f"p{phone}")},
    )
    await conn.execute(
        text(
            "update account_holders set display_name = 'Ravi', phone_ct = '\\x01', phone_bidx = :b, "
            "phone_last4 = '0001', enc_key_version = 1, bidx_key_version = 1 where id = :id"
        ),
        {"id": holder, "b": _bidx(f"h{phone}")},
    )
    chat = await _chat(conn, tenant, holder, person, now, 2)
    call = await _call(conn, tenant, holder, now)
    await conn.execute(
        text(
            "update calls set remote_number_ct = '\\x01', remote_number_bidx = :b, "
            "remote_number_last4 = '0001', bidx_key_version = 1 where id = :id"
        ),
        {"id": call, "b": _bidx(f"h{phone}")},
    )
    await conn.execute(
        text(
            "insert into patient_sessions (tenant_id, account_holder_id, token_hash, verified_by, "
            "expires_at) values (:t, :h, :b, 'otp_sms', now() + interval '1 day')"
        ),
        {"t": tenant, "h": holder, "b": _bidx(f"s{tenant}{phone}")},
    )
    await conn.execute(
        text(
            "insert into otp_challenges (tenant_id, destination_bidx, destination_last4, channel, purpose, "
            "code_hash, salt, expires_at) values (:t, :b, '0001', 'sms', 'patient_login', :b, "
            "'\\x00112233445566778899aabbccddeeff', now() + interval '5 minutes')"
        ),
        {"t": tenant, "b": _bidx(f"h{phone}")},
    )
    for kind, issuer in (("uhid", "hospital"), ("abha_number", "abdm")):
        await conn.execute(
            text(
                "insert into person_identifiers (tenant_id, patient_id, kind, issuer, value_ct, value_bidx, "
                "value_last4, enc_key_version, bidx_key_version, status) values (:t, :p, :kind, :issuer, "
                "'\\x01', :b, '0001', 1, 1, 'active')"
            ),
            {"t": tenant, "p": person, "kind": kind, "issuer": issuer, "b": _bidx(f"{kind}{tenant}{phone}")},
        )
    notice = uuid.uuid7()
    await conn.execute(
        text(
            "insert into notice_versions (tenant_id, id, kind, locale, version_no, body_text, body_sha256, "
            "status, approved_by, published_at) values (:t, :id, 'consent_text', 'en', 1, 'Your number.', "
            "sha256('n'), 'published', :staff, now())"
        ),
        {"t": tenant, "id": notice, "staff": staff},
    )
    await conn.execute(
        text(
            "insert into consent_records (tenant_id, patient_id, account_holder_id, purpose, action, "
            "notice_version_id, locale, channel, actor_kind, evidence_ref) values (:t, :p, :h, "
            "'booking_and_reminders', 'given', :n, 'en', 'whatsapp', 'patient', 'chat:1')"
        ),
        {"t": tenant, "p": person, "h": holder, "n": notice},
    )
    run = uuid.uuid7()
    await conn.execute(
        text(
            "insert into agent_runs (tenant_id, id, conversation_id, thread_id, graph_name, model) "
            "values (:t, :id, :c, :thread, 'knowledge', 'gemini')"
        ),
        {"t": tenant, "id": run, "c": chat, "thread": f"{tenant}:{chat}"},
    )
    await conn.execute(
        text(
            "insert into answer_feedback (tenant_id, agent_run_id, staff_user_id, helpful, comment_redacted) "
            "values (:t, :run, :staff, false, 'wrong timing for <PERSON>')"
        ),
        {"t": tenant, "run": run, "staff": staff},
    )
    abdm = {"checked": uuid.uuid7(), "lookup": uuid.uuid7()}
    for exchange in abdm.values():
        await conn.execute(
            text(
                "insert into abdm_transactions (tenant_id, id, kind, patient_id, account_holder_id, "
                "request_id, gateway_txn_id, status) values (:t, :id, 'abha_verify_otp', :p, :h, :r, :g, "
                "'succeeded')"
            ),
            {
                "t": tenant,
                "id": exchange,
                "p": person,
                "h": holder,
                "r": uuid.uuid7(),
                "g": f"gw-{exchange.hex}",
            },
        )
    await conn.execute(
        text(
            "insert into identity_verifications (tenant_id, patient_id, account_holder_id, method, outcome, "
            "abdm_transaction_id) values (:t, :p, :h, 'abha_otp', 'passed', :x)"
        ),
        {"t": tenant, "p": person, "h": holder, "x": abdm["checked"]},
    )
    return {"person": person, "holder": holder, "chat": chat, "call": call, **abdm}


VISIT = (
    "insert into appointments (tenant_id, patient_id, doctor_id, branch_id, start_time, end_time, source, "
    "status, hold_expires_at, booked_by_account_holder_id) values (:t, :p, :d, :b, "
    "now() + make_interval(days => :days), now() + make_interval(days => :days, mins => 15), 'staff', "
    ":status, case when :status = 'pending_payment' then now() + interval '10 minutes' end, :booker) "
    "returning id"
)


async def _visits(
    conn: AsyncConnection,
    tenant: uuid.UUID,
    person: uuid.UUID,
    plan: Sequence[tuple[str, int, uuid.UUID | None]],
) -> list[uuid.UUID]:
    """One visit per (status, days from now, booking holder), with a doctor of its own."""
    doctor = await conn.scalar(
        text(
            "insert into doctors (tenant_id, name, specialty) values (:t, 'Dr. Erasure', 'GP') returning id"
        ),
        {"t": tenant},
    )
    made = []
    for status, days, booker in plan:
        made.append(
            await conn.scalar(
                text(VISIT),
                {
                    "t": tenant,
                    "p": person,
                    "d": doctor,
                    "b": TENANT_1_MAIN_BRANCH_ID,
                    "days": days,
                    "status": status,
                    "booker": booker,
                },
            )
        )
    return made


async def _statuses(conn: AsyncConnection, ids: list[uuid.UUID]) -> list[str]:
    rows = await conn.execute(text("select id, status from appointments where id = any(:ids)"), {"ids": ids})
    found: dict[uuid.UUID, str] = {row.id: row.status for row in rows}
    return [found[i] for i in ids]


async def _erase(router: DbRouter, tenant: uuid.UUID, subject: Subject, staff: uuid.UUID) -> RowsErased:
    async with UnitOfWork(router, context(tenant)) as uow:
        return await erase_rows(uow.session, uuid.uuid7(), subject, staff, datetime.now(UTC))


async def _left(router: DbRouter, tenant: uuid.UUID, subject: Subject, *, retained: bool) -> dict[str, int]:
    async with UnitOfWork(router, context(tenant)) as uow:
        found = await identifiers_left(
            uow.session, subject, identity_retained=retained, now=datetime.now(UTC)
        )
    return {name: count for name, count in found.items() if count}


async def test_ac1_ac7_the_subject_keeps_no_identifier_and_another_tenant_is_untouched(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        staff = await _staff(conn, TENANT_1_ID)
        seeded = await _seed(conn, TENANT_1_ID, "+919800500001", staff)
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        other = await _seed(conn, TENANT_B_ID, "+919800500001", await _staff(conn, TENANT_B_ID))
    subject = Subject(seeded["person"], seeded["holder"])
    stranger = Subject(other["person"], other["holder"])
    assert await _left(maintenance, TENANT_1_ID, subject, retained=False)  # the seed carries identifiers

    reached = await _erase(maintenance, TENANT_1_ID, stranger, staff)  # B's ids under A's context
    erased = await _erase(maintenance, TENANT_1_ID, subject, staff)
    again = await _erase(maintenance, TENANT_1_ID, subject, staff)

    assert not any(reached.counts.values())
    counts = erased.counts
    assert (counts["messages"], counts["answer_feedback"], counts["consent_records"]) == (2, 1, 1)
    assert counts["person_identifiers"] == 2  # no retained records: the UHID goes too
    assert await _left(maintenance, TENANT_1_ID, subject, retained=False) == {}
    assert (again.counts["consent_records"], again.counts["messages"]) == (0, 0)
    assert len(await _left(maintenance, TENANT_B_ID, stranger, retained=False)) > 5
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        patient = (
            await conn.execute(
                text("select full_name, date_of_birth, deleted_at from patients where id = :p"),
                {"p": seeded["person"]},
            )
        ).one()
        withdrawn = await conn.scalar(
            text("select evidence_ref from consent_records where patient_id = :p and action = 'withdrawn'"),
            {"p": seeded["person"]},
        )
        conversation = await conn.scalar(
            text("select status from conversations where id = :c"), {"c": seeded["chat"]}
        )
    assert (patient.full_name, patient.date_of_birth) == (ERASED_NAME, None)
    assert patient.deleted_at is not None
    assert str(withdrawn).startswith("erasure:")
    assert conversation == "closed"


async def test_ac1_retained_records_keep_the_name_birth_date_and_hospital_number(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        staff = await _staff(conn, TENANT_1_ID)
        seeded = await _seed(conn, TENANT_1_ID, "+919800500002", staff)
        await conn.execute(
            text(
                "insert into documents (tenant_id, patient_id, kind, source, object_key, content_type, "
                "size_bytes, sha256) values (:t, :p, 'report', 'his', :key, 'application/pdf', 10, "
                "sha256('r'))"
            ),
            {"t": TENANT_1_ID, "p": seeded["person"], "key": f"{TENANT_1_ID}/reports/r.pdf"},
        )
    subject = Subject(seeded["person"], seeded["holder"])

    erased = await _erase(maintenance, TENANT_1_ID, subject, staff)

    assert erased.identity_retained
    assert erased.counts["person_identifiers"] == 1
    assert await _left(maintenance, TENANT_1_ID, subject, retained=True) == {}
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        kept = (
            await conn.execute(
                text(
                    "select p.full_name, p.date_of_birth, p.pincode, "
                    "(select array_agg(kind) from person_identifiers where patient_id = p.id) as kinds "
                    "from patients p where p.id = :p"
                ),
                {"p": seeded["person"]},
            )
        ).one()
    assert (kept.full_name, str(kept.date_of_birth), kept.pincode, kept.kinds) == (
        "Ravi Kumar", "1980-02-01", None, ["uhid"]
    )  # fmt: skip


async def test_ac1_the_persons_own_copies_keep_no_identity(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    """A data export and chat media are the person's own copies, not records the hospital must keep."""
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        staff = await _staff(conn, TENANT_1_ID)
        seeded = await _seed(conn, TENANT_1_ID, "+919800500008", staff)
        for kind in ("export", "message_media"):
            await conn.execute(
                text(
                    "insert into documents (tenant_id, patient_id, kind, source, object_key, content_type, "
                    "size_bytes, sha256) values (:t, :p, :kind, 'generated', :key, 'application/json', 10, "
                    "sha256('e'))"
                ),
                {"t": TENANT_1_ID, "p": seeded["person"], "kind": kind, "key": f"{TENANT_1_ID}/x/{kind}"},
            )
    subject = Subject(seeded["person"], seeded["holder"])

    erased = await _erase(maintenance, TENANT_1_ID, subject, staff)

    assert not erased.identity_retained
    assert await _left(maintenance, TENANT_1_ID, subject, retained=False) == {}


async def test_ac1_abdm_exchanges_go_unless_an_identity_check_points_at_them(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    """An exchange an identity check (evidence) or another patient's scan token points at stays, without the
    gateway's reference; an unclaimed scan of the subject's goes first (security review)."""
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        staff = await _staff(conn, TENANT_1_ID)
        seeded = await _seed(conn, TENANT_1_ID, "+919800500009", staff)
        scans = await _scans(conn, TENANT_1_ID, seeded["person"], seeded["holder"])
    subject = Subject(seeded["person"], seeded["holder"])

    erased = await _erase(maintenance, TENANT_1_ID, subject, staff)

    assert erased.counts["abdm_transactions"] == 4  # two deleted, two cleared
    assert erased.counts["scan_share_tokens"] == 1  # the unclaimed scan; another patient's token stays
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        rows = await conn.execute(
            text("select id, gateway_txn_id from abdm_transactions where id = any(:ids)"),
            {"ids": [seeded["checked"], seeded["lookup"], scans["scanned"], scans["shared"]]},
        )
        left = {row.id: row.gateway_txn_id for row in rows}
        tokens = set(await conn.scalars(text("select abdm_transaction_id from scan_share_tokens")))
    assert left == {seeded["checked"]: None, scans["shared"]: None}
    assert tokens == {scans["shared"]}
    assert await _left(maintenance, TENANT_1_ID, subject, retained=False) == {}


async def _scans(
    conn: AsyncConnection, tenant: uuid.UUID, person: uuid.UUID, holder: uuid.UUID
) -> dict[str, uuid.UUID]:
    """Two of the subject's ABDM exchanges from a counter scan: one no profile has claimed yet, and one
    another patient's token was linked to."""
    other, _ = await _person(conn, tenant, "+919800500019")
    counter = await conn.scalar(
        text(
            "insert into abdm_counters (tenant_id, branch_id, code, name) values (:t, :b, 'OPD9', 'OPD 9') "
            "returning id"
        ),
        {"t": tenant, "b": TENANT_1_MAIN_BRANCH_ID},
    )
    scans = {"scanned": uuid.uuid7(), "shared": uuid.uuid7()}
    for name, exchange in scans.items():
        await conn.execute(
            text(
                "insert into abdm_transactions (tenant_id, id, kind, patient_id, account_holder_id, "
                "request_id, gateway_txn_id, status) values (:t, :id, 'abha_verify_otp', :p, :h, :r, :g, "
                "'succeeded')"
            ),
            {"t": tenant, "id": exchange, "p": person, "h": holder, "r": uuid.uuid7(), "g": f"gw-{name}"},
        )
        await conn.execute(
            text(
                "insert into scan_share_tokens (tenant_id, abdm_counter_id, abdm_transaction_id, patient_id, "
                "token_label, expires_at, profile_ct, enc_key_version) values (:t, :c, :x, :p, :label, "
                "now() + interval '1 hour', '\\x01', 1)"
            ),
            {
                "t": tenant,
                "c": counter,
                "x": exchange,
                "p": other if name == "shared" else None,
                "label": f"A-{name[:3]}",
            },
        )
    return scans


async def test_ac3_a_held_subject_is_left_untouched(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        staff = await _staff(conn, TENANT_1_ID)
        seeded = await _seed(conn, TENANT_1_ID, "+919800500003", staff)
        hold = await _hold(conn, TENANT_1_ID, seeded["person"])
    before = await _left(
        maintenance, TENANT_1_ID, Subject(seeded["person"], seeded["holder"]), retained=False
    )

    # The holder alone is covered too: the held patient is linked to them.
    for subject in (Subject(seeded["person"], None), Subject(None, seeded["holder"])):
        erased = await _erase(maintenance, TENANT_1_ID, subject, staff)
        assert (erased.held_by, erased.counts) == ((hold,), {})

    after = await _left(maintenance, TENANT_1_ID, Subject(seeded["person"], seeded["holder"]), retained=False)
    assert after == before


async def test_ac1_every_visit_still_holding_a_slot_is_cancelled(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    """Awaiting payment, awaiting the HIS, booked and pay at the counter: all four are live and all go; a past
    visit stays as it was."""
    schema = settings.db_test_schema
    live = ["pending_payment", "pending_his", "booked", "booked_pay_at_counter"]
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        staff = await _staff(conn, TENANT_1_ID)
        seeded = await _seed(conn, TENANT_1_ID, "+919800500007", staff)
        plan = [(status, 3 + n, None) for n, status in enumerate(live)] + [("booked", -3, None)]
        visits = await _visits(conn, TENANT_1_ID, seeded["person"], plan)
    subject = Subject(seeded["person"], None)
    assert (await _left(maintenance, TENANT_1_ID, subject, retained=False))["future_visits"] == 4

    erased = await _erase(maintenance, TENANT_1_ID, subject, staff)

    assert erased.counts["appointments_cancelled"] == 4
    assert await _left(maintenance, TENANT_1_ID, subject, retained=False) == {}
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        assert await _statuses(conn, visits) == ["cancelled"] * 4 + ["booked"]


async def test_ac3_rows_shared_with_a_held_holder_are_kept_and_listed(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    """Patient A's chat runs through holder B; B is covered by the hold on C, another patient B looks after.
    Erasing A alone leaves the chat, its messages, the A-B link and the ABDM exchanges B made for A, and lists
    them; A's own rows go."""
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        staff = await _staff(conn, TENANT_1_ID)
        seeded = await _seed(conn, TENANT_1_ID, "+919800500005", staff)
        other, _ = await _person(conn, TENANT_1_ID, "+919800500006")
        await conn.execute(
            text(
                "insert into family_links (tenant_id, account_holder_id, patient_id, relationship) "
                "values (:t, :holder, :person, 'parent')"
            ),
            {"t": TENANT_1_ID, "holder": seeded["holder"], "person": other},
        )
        hold = await _hold(conn, TENANT_1_ID, other)
        plan = [("booked", 3, seeded["holder"]), ("pending_payment", 4, None)]
        by_holder, own = await _visits(conn, TENANT_1_ID, seeded["person"], plan)
    subject = Subject(seeded["person"], None)

    erased = await _erase(maintenance, TENANT_1_ID, subject, staff)

    assert erased.held_by == ()  # A is not held; only what A shares with B is
    assert erased.kept_for_holds == {
        "conversations": 1,
        "messages": 2,
        "family_links": 1,
        "appointments": 1,
        "abdm_transactions": 2,
    }
    assert erased.counts["appointments_cancelled"] == 1
    assert erased.counts.get("messages", 0) == 0
    assert erased.counts["person_identifiers"] == 2
    assert await _left(maintenance, TENANT_1_ID, subject, retained=False) == {}
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        kept = await conn.scalar(
            text("select count(*) from messages where conversation_id = :c and body_ct is not null"),
            {"c": seeded["chat"]},
        )
        still_held = await conn.scalar(text("select status from legal_holds where id = :id"), {"id": hold})
        statuses = await _statuses(conn, [by_holder, own])
    assert (kept, still_held, statuses) == (2, "active", ["booked", "cancelled"])


async def test_append_only_rows_change_only_through_the_function_and_the_maintenance_role(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        staff = await _staff(conn, TENANT_1_ID)
        seeded = await _seed(conn, TENANT_1_ID, "+919800500004", staff)
        feedback = await conn.scalar(text("select id from answer_feedback"))
    call = "select erase_append_only(:table, array[cast(:id as uuid)], :job)"

    async def owner_with_override() -> None:
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text("select set_config('app.append_only_override', 'x', true)"))
            await conn.execute(
                text("update consent_records set evidence_ref = 'x' where patient_id = :p"),
                {"p": seeded["person"]},
            )

    async def delete_after_a_call() -> None:
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(
                text(call), {"table": "survey_responses", "id": uuid.uuid7(), "job": uuid.uuid7()}
            )
            await conn.execute(text("delete from answer_feedback where id = :id"), {"id": feedback})

    async def call_as(engine: AsyncEngine, table: str) -> None:
        async with schema_tx(engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text(call), {"table": table, "id": feedback, "job": uuid.uuid7()})

    # The owner with the override set still cannot touch a table off the allow-list.
    with pytest.raises(DBAPIError, match="append-only"):
        await owner_with_override()
    with pytest.raises(DBAPIError, match="not erasable"):
        await call_as(migrator_engine, "consent_records")
    with pytest.raises(DBAPIError, match="permission denied"):
        await call_as(test_engine, "answer_feedback")
    # The override does not outlive the call: a later delete in the same transaction is refused.
    with pytest.raises(DBAPIError, match="append-only"):
        await delete_after_a_call()
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        assert await conn.scalar(text("select count(*) from answer_feedback")) == 1


def _approved(request_id: uuid.UUID, job_id: uuid.UUID) -> Envelope:
    return Envelope(
        event_id=uuid.uuid7(),
        type=ERASURE_APPROVED.type,
        version=1,
        tenant_id=current_tenant().tenant_id,
        occurred_at=datetime.now(UTC),
        aggregate_type="rights_request",
        aggregate_id=request_id,
        traceparent=None,
        payload={"rights_request_id": str(request_id), "erasure_job_id": str(job_id)},
    )


class Stores:
    """The stores this release has no runner for, as fakes that find nothing; the database step is real."""

    def __init__(self, settings: Settings, root: Path) -> None:
        self.state_schema = settings.db_test_agent_state_schema
        self.objects = LocalObjectStore(root)  # the certificates and the replay log
        self.order: list[str] = []
        self.runners: dict[str, StepRunner] = {
            name: self._fake(name) for name in ("vectors", "caches", "his_notice")
        }
        self.runners["db_rows"] = self._database
        self._db_rows = Database(self.state_schema)

    def erasure(self, audit: KeptAudit | None = None, clock: Callable[[], datetime] = utc_now) -> Erasure:
        crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32)))
        return Erasure(
            crypto,
            audit or KeptAudit(),
            self.runners,
            access=SqlPatientAccess(),
            state_schema=self.state_schema,
            objects=self.objects,
            replay_log=self.objects,
            clock=clock,
        )

    def _fake(self, name: str) -> StepRunner:
        async def run(_run: StepRun) -> StepDone:
            self.order.append(name)
            return StepDone("done", 0, {"found": 0})

        return run

    async def _database(self, run: StepRun) -> StepDone:
        self.order.append("db_rows")
        return await self._db_rows(run)


async def _approve_erasure(
    desk: Desk, sessions: Factory
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """A holder's verified erasure request for the person they registered as themselves, approved."""
    dpo = await desk.dpo()
    person_id, holder_id = await person(sessions, None)
    asked = await desk.rights.log_by_holder(
        holder_id, "erasure", "web", person_id, ORIGIN, signed_in_with_otp=True
    )
    approved = await desk.decisions.decide(dpo, asked.id, "approved", asked.version, ORIGIN)
    assert approved.status == "approved"
    async with sessions() as session:
        job = (
            await session.scalars(select(ErasureJob).where(ErasureJob.rights_request_id == asked.id))
        ).one()
        queued = await session.scalar(_sent(asked.id))
    assert (job.patient_id, job.account_holder_id, job.status, queued) == (person_id, holder_id, "pending", 1)
    return asked.id, job.id, person_id, holder_id


def _sent(request_id: uuid.UUID) -> Select[int]:
    return select(func.count()).where(
        OutboxEvent.event_type == ERASURE_APPROVED.type, OutboxEvent.aggregate_id == request_id
    )


async def _steps(router: DbRouter, job_id: uuid.UUID) -> dict[str, tuple[str, int | None]]:
    async with UnitOfWork(router, current_tenant()) as uow:
        rows = await uow.session.scalars(select(ErasureStep).where(ErasureStep.erasure_job_id == job_id))
        return {row.step: (row.status, row.items_affected) for row in rows}


async def test_ac1_ac6_an_approved_erasure_runs_every_store_then_the_database_and_audits_hashes_only(
    settings: Settings, session_factory: Factory, maintenance: DbRouter, tmp_path: Path
) -> None:
    desk = Desk(session_factory)
    request_id, job_id, person_id, holder_id = await _approve_erasure(desk, session_factory)
    stores, audit = Stores(settings, tmp_path), KeptAudit()
    erasure = stores.erasure(audit)

    for _ in range(2):  # a repeated delivery runs nothing again
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            await erasure.advance(_approved(request_id, job_id), uow)

    assert stores.order == ["vectors", "caches", "his_notice", "db_rows"]  # the database last
    steps = await _steps(maintenance, job_id)
    assert set(steps) == set(STEPS)
    assert all(status in FINAL for status, _ in steps.values())
    assert steps["db_rows"][0] == "done"
    assert (steps["db_rows"][1] or 0) > 0
    assert steps["checkpoints"] == ("not_applicable", 0)  # nothing in the inventory
    row = await request_row(session_factory, request_id)
    assert row.status == "completed"  # with the certificate (E02-S06-T04; test_erasure_certificate.py)
    [entry] = audit.entries
    assert (entry.action, entry.entity_type, entry.entity_id, entry.patient_id) == (
        COMPLETED,
        "rights_requests",
        str(request_id),
        None,
    )
    assert set(entry.args) == {"subject", "account", "hash_key_version", "steps"}
    written = json.dumps(dict(entry.args))
    assert all(len(str(entry.args[name])) == 64 for name in ("subject", "account"))
    assert str(person_id) not in written
    assert str(holder_id) not in written
    assert "Ravi" not in written
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        left = await identifiers_left(
            uow.session, Subject(person_id, holder_id), identity_retained=False, now=datetime.now(UTC)
        )
    assert {name: count for name, count in left.items() if count} == {}


async def test_ac3_a_held_subject_waits_and_the_progress_job_resumes_it_after_the_release(
    settings: Settings,
    session_factory: Factory,
    maintenance: DbRouter,
    migrator_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    desk = Desk(session_factory)
    tenant = current_tenant().tenant_id
    request_id, job_id, person_id, _ = await _approve_erasure(desk, session_factory)
    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        hold = await _hold(conn, tenant, person_id)
    stores = Stores(settings, tmp_path)
    erasure = stores.erasure()

    async with UnitOfWork(maintenance, current_tenant()) as uow:
        await erasure.advance(_approved(request_id, job_id), uow)
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        job = await uow.session.get(ErasureJob, job_id)
        assert job is not None
        assert job.status == "blocked_by_hold"
    assert (await _steps(maintenance, job_id), stores.order) == ({}, [])

    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        await conn.execute(
            text(
                "update legal_holds set status = 'released', released_at = now(), released_by = placed_by, "
                "release_reason = 'Order lifted' where id = :id"
            ),
            {"id": hold},
        )
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        assert await redrive(uow, datetime.now(UTC)) == 1
        sent = await uow.session.scalar(_sent(request_id))
    assert sent == 2  # the approval's and the job's
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        await erasure.advance(_approved(request_id, job_id), uow)

    assert stores.order[-1] == "db_rows"
    assert all(status in FINAL for status, _ in (await _steps(maintenance, job_id)).values())
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        assert await redrive(uow, datetime.now(UTC)) == 0  # nothing waits any more


async def test_ac7_a_dpo_cannot_log_an_erasure_for_another_tenants_person(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    await add_tenant_b(migrator_engine, settings.db_test_schema)
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_B_ID) as conn:
        elsewhere, _ = await _person(conn, TENANT_B_ID, "+919800500009")
    desk = Desk(session_factory)

    with pytest.raises(NotFound):
        await desk.rights.log_by_staff(await desk.dpo(), "erasure", "email", elsewhere, ORIGIN)
