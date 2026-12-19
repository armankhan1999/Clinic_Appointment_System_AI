"""Tenant revision 0025: payments, refunds and reconciliation, tariffs, estimates and cashless-insurance cases
(data LLD 3.12, 3.13, 4.1; E19, E20).

What every table must have (columns, keys, checks, forced policies) is in test_schema_matches_models.py. All
names and numbers here are synthetic.
"""

import asyncio
import subprocess
import uuid

import pytest
from rollback_proof import schema_objects
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import Settings
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .isolation import ISOLATED, isolation_of
from .test_care_tables import PARENTS as CARE_PARENTS
from .test_care_tables import ROWS as CARE_ROWS
from .test_identity_tables import add_tenant_b, phase1_rows
from .test_operations_tables import codes, with_id
from .test_tenant_foundation import TENANT_B_ID, reset_engines, schema_tx
from .test_tenant_policies import deleting, every, run_each, updating

# One row per table, parents first. A tenant's rows share one id, so each reference names it.
PARENTS = {**CARE_PARENTS, "documents": CARE_ROWS["documents"]}
ROWS = {
    "payment_gateway_accounts": "insert into payment_gateway_accounts (id, provider, merchant_account_id) "
    "values (:x, 'razorpay', 'acc_' || cast(:x as text))",
    "payers": "insert into payers (id, code, name, kind) "
    "values (:x, 'star_health', 'Star Health', 'insurer')",
    "tariffs": "insert into tariffs (id, branch_id, payer_id, code, name, kind, amount_paise, "
    "effective_from) "
    "values (:x, :x, :x, 'CONSULT', 'Consultation', 'service', 50000, '2031-01-01')",
    "estimates": "insert into estimates (id, reference, patient_id, branch_id, procedure_ct, "
    "enc_key_version) "
    "values (:x, 'EST-1', :x, :x, 'sealed', 1)",
    "estimate_lines": "insert into estimate_lines (estimate_id, line_no, description, tariff_id, "
    "unit_price_paise, amount_paise, payable_by) values (:x, 1, 'Consultation', :x, 50000, 50000, 'patient')",
    "insurance_cases": "insert into insurance_cases (id, reference, patient_id, branch_id, payer_id) "
    "values (:x, 'IC-1', :x, :x, :x)",
    "insurance_case_events": "insert into insurance_case_events (insurance_case_id, event, source, actor) "
    "values (:x, 'documents_complete', 'desk', 'staff:' || cast(:x as text))",
    "insurance_case_documents": "insert into insurance_case_documents (insurance_case_id, document_id, "
    "doc_type) values (:x, :x, 'policy_card')",
    "payment_intents": "insert into payment_intents (id, gateway_account_id, purpose, appointment_id, "
    "amount_paise, channel, expires_at, idempotency_key, request_hash) "
    "values (:x, :x, 'opd_pay_to_confirm', :x, 50000, 'payment_link', now(), 'pay-1', sha256('pay-1'))",
    "payments": "insert into payments (id, payment_intent_id, gateway_account_id, provider_payment_id, "
    "method, "
    "amount_paise, status, verified_via) values (:x, :x, :x, 'pay_1', 'upi', 50000, 'captured', 'webhook')",
    "refunds": "insert into refunds (id, payment_id, amount_paise, rule, reason_code, idempotency_key, "
    "needs_approval) values (:x, :x, 20000, 'auto_late_payment', 'slot_gone', 'refund-1', false)",
    "payment_events": "insert into payment_events (payment_id, source, event_type, new_status, occurred_at) "
    "values (:x, 'webhook', 'payment.captured', 'captured', now())",
    "settlements": "insert into settlements (gateway_account_id, provider_settlement_id, settled_on, "
    "amount_paise) values (:x, 'setl_1', '2031-01-07', 49000)",
    "reconciliation_runs": "insert into reconciliation_runs (id, gateway_account_id, business_date) "
    "values (:x, :x, '2031-01-06')",
    "reconciliation_items": "insert into reconciliation_items (reconciliation_run_id, category) "
    "values (:x, 'missing_his_receipt')",
    "payment_receipts": "insert into payment_receipts (payment_id, receipt_no) values (:x, 'RC-1')",
}
APPEND_ONLY = {"insurance_case_events", "payment_events"}
LEGAL_HOLD = (
    "insert into legal_holds (scope, insurance_case_id, reason, placed_by) "
    "values ('insurance_case', {}, 'Claim dispute', :x)"
)


async def test_the_payment_tables_keep_tenants_apart_and_a_hold_names_a_real_case(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """As the app role: the same references in two tenants, and no way from one to the other."""
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    ids = {TENANT_1_ID: uuid.uuid7(), TENANT_B_ID: uuid.uuid7()}
    for tenant_id, x in ids.items():
        async with schema_tx(test_engine, schema, tenant_id) as conn:
            assert await run_each(conn, with_id({**PARENTS, **ROWS}, x)) == every({**PARENTS, **ROWS}, 1)

    mutable = [table for table in ROWS if table not in APPEND_ONLY]
    report = await isolation_of(test_engine, schema, mutable, me=TENANT_B_ID, other=TENANT_1_ID)
    assert report == dict.fromkeys(mutable, ISOLATED)

    own = {table: f"select from {table}" for table in APPEND_ONLY}
    inserts = {table: f"insert into {table} (tenant_id) values ('{TENANT_1_ID}')" for table in ROWS}  # noqa: S608  # constants
    holds = {
        "nowhere": LEGAL_HOLD.format("gen_random_uuid()"),
        "other tenant's case": LEGAL_HOLD.format(f"'{ids[TENANT_1_ID]}'"),
        "own case": LEGAL_HOLD.format(":x"),
    }
    async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
        assert codes(await run_each(conn, inserts)) == every(ROWS, "42501")
        assert await run_each(conn, own) == every(APPEND_ONLY, 1)
        # Rule M-15: legal_holds.insurance_case_id (0022) now takes the tenant's own case only.
        assert codes(await run_each(conn, with_id(holds, ids[TENANT_B_ID]))) == {
            "nowhere": "23503",
            "other tenant's case": "23503",
            "own case": 1,
        }
    for engine, message in (
        (test_engine, "permission denied for table {}"),
        (migrator_engine, "{} is append-only"),
    ):
        async with schema_tx(engine, schema, TENANT_B_ID) as conn:
            for changes in (updating(APPEND_ONLY), deleting(APPEND_ONLY)):
                assert await run_each(conn, changes) == every(APPEND_ONLY, f"42501 {message}")


ABOVE = "23514 the refunds of a payment do not exceed it"
NOT_CAPTURED = "23514 only a captured payment is refunded"


async def test_refunds_never_add_up_to_more_than_a_captured_payment(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """refunds_total_guard (E19-S07): the payment of 500 rupees already has a refund of 200 from ROWS."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    refund = (
        "insert into refunds (payment_id, amount_paise, rule, reason_code, idempotency_key, status, "
        "requested_by, needs_approval) values (:x, {}, 'staff_request', 'goodwill', '{}', '{}', :x, false)"
    )
    authorized = (
        "insert into payments (id, payment_intent_id, gateway_account_id, provider_payment_id, method, "
        "amount_paise, status, verified_via) "
        "values ({}, :x, :x, 'pay_2', 'card', 50000, 'authorized', 'webhook')"
    )
    steps = {
        "the rest": refund.format(30000, "refund-2", "requested"),
        "one paisa more": refund.format(1, "refund-3", "requested"),
        "a failed one on top": refund.format(30000, "refund-4", "failed"),
        "the failed one back": "update refunds set status = 'processing' where idempotency_key = 'refund-4'",
        "a larger first refund": "update refunds set amount_paise = 20001 where idempotency_key = 'refund-1'",
        "a smaller first refund": "update refunds set amount_paise = 10000 "
        "where idempotency_key = 'refund-1'",
        "processed": "update refunds set status = 'processed' where idempotency_key = 'refund-2'",
        "an authorized payment": authorized.format("gen_random_uuid()"),
        "its refund": "insert into refunds (payment_id, amount_paise, rule, reason_code, idempotency_key, "
        "requested_by) select id, 100, 'staff_request', 'goodwill', 'refund-5', :x from payments "
        "where status = 'authorized'",
    }
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, with_id({**PARENTS, **ROWS}, x)) == every({**PARENTS, **ROWS}, 1)
        assert await run_each(conn, with_id(steps, x)) == {
            "the rest": 1,
            "one paisa more": ABOVE,
            "a failed one on top": 1,
            "the failed one back": ABOVE,
            "a larger first refund": ABOVE,
            "a smaller first refund": 1,
            "processed": 1,
            "an authorized payment": 1,
            "its refund": NOT_CAPTURED,
        }


STAFF_REFUND = (
    "insert into refunds (payment_id, amount_paise, rule, reason_code, idempotency_key, requested_by, "
    "needs_approval, status) values (:x, 100, 'staff_request', 'goodwill', '{}', {}, {}, '{}')"
)
KEPT = "23514 a refund keeps its rule, requester and approval need"


def violates(check: str) -> str:
    return f'23514 new row for relation "refunds" violates check constraint "{check}"'


async def test_a_refund_outside_the_rule_waits_for_a_second_person(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """E19-S07-AC2: the service marks an exception needs_approval when it is requested; from then on only a
    finance manager other than the requester moves it on. A refund inside the rule, or an automatic one, needs
    no approver (AC1)."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    steps = {
        "a second staff user": "insert into staff_users (email, display_name) "
        "values ('second@hospital.example', 'Second')",
        "a staff request with no requester": STAFF_REFUND.format("r-a", "null", "false", "requested"),
        "an automatic refund with a requester": "insert into refunds (payment_id, amount_paise, rule, "
        "reason_code, idempotency_key, requested_by, needs_approval) "
        "values (:x, 100, 'auto_doctor_no_show', 'no_join', 'r-b', :x, false)",
        "an exception inserted as processed": STAFF_REFUND.format("r-c", ":x", "true", "processed"),
        "an exception": STAFF_REFUND.format("r-d", ":x", "true", "requested"),
        "its need dropped": "update refunds set needs_approval = false where idempotency_key = 'r-d'",
        "its requester changed": "update refunds set requested_by = "
        "(select id from staff_users where email = 'second@hospital.example') where idempotency_key = 'r-d'",
        "made automatic": "update refunds set rule = 'auto_late_payment', requested_by = null "
        "where idempotency_key = 'r-d'",
        "processed with no approver": "update refunds set status = 'processed' where idempotency_key = 'r-d'",
        "approved by its requester": "update refunds set approved_by = :x, status = 'approved' "
        "where idempotency_key = 'r-d'",
        "approved by a second person": "update refunds set status = 'approved', approved_by = "
        "(select id from staff_users where email = 'second@hospital.example') where idempotency_key = 'r-d'",
        "then processed": "update refunds set status = 'processed' where idempotency_key = 'r-d'",
        "inside the rule": STAFF_REFUND.format("r-e", ":x", "false", "processed"),
        "inside the rule but called approved": STAFF_REFUND.format("r-f", ":x", "false", "approved"),
        "the automatic refund processed": "update refunds set status = 'processed' "
        "where idempotency_key = 'refund-1'",
    }
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, with_id({**PARENTS, **ROWS}, x)) == every({**PARENTS, **ROWS}, 1)
        assert await run_each(conn, with_id(steps, x)) == {
            "a second staff user": 1,
            "a staff request with no requester": violates("ck_refunds_requester"),
            "an automatic refund with a requester": violates("ck_refunds_requester"),
            "an exception inserted as processed": violates("ck_refunds_approval"),
            "an exception": 1,
            "its need dropped": KEPT,
            "its requester changed": KEPT,
            "made automatic": KEPT,
            "processed with no approver": violates("ck_refunds_approval"),
            "approved by its requester": violates("ck_refunds_two_person"),
            "approved by a second person": 1,
            "then processed": 1,
            "inside the rule": 1,
            "inside the rule but called approved": violates("ck_refunds_approval"),
            "the automatic refund processed": 1,
        }


STAYS = "23514 a payment with refunds stays captured"


async def test_a_payment_never_drops_below_its_refunds(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """payments_refund_guard: the other side of refunds_total_guard. The payment of 500 rupees has a live
    refund of 200 from ROWS."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    steps = {
        "below its refunds": "update payments set amount_paise = 19999",
        "down to its refunds": "update payments set amount_paise = 20000",
        "failed with a live refund": "update payments set status = 'failed'",
        "back to authorized": "update payments set status = 'authorized'",
        "partially refunded": "update payments set status = 'partially_refunded'",
        "the refund failed": "update refunds set status = 'failed'",
        "then the payment failed": "update payments set status = 'failed'",
        "and shrank": "update payments set amount_paise = 1",
    }
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, with_id({**PARENTS, **ROWS}, x)) == every({**PARENTS, **ROWS}, 1)
        assert await run_each(conn, steps) == {
            "below its refunds": ABOVE,
            "down to its refunds": 1,
            "failed with a live refund": STAYS,
            "back to authorized": STAYS,
            "partially refunded": 1,
            "the refund failed": 1,
            "then the payment failed": 1,
            "and shrank": 1,
        }


# 200 rupees each: either fits in the 300 left of the payment, both together do not.
AT_ONCE = (
    "insert into refunds (payment_id, amount_paise, rule, reason_code, idempotency_key, needs_approval, "
    "status) values (:x, 20000, 'auto_late_payment', 'slot_gone', '{}', false, 'processing')"
)


async def waits_for_a_lock(engine: AsyncEngine, marker: str) -> bool:
    """True once a session of the app role waits for a lock in a statement whose text holds `marker`."""
    seen = text(
        "select exists (select from pg_stat_activity where wait_event_type = 'Lock' "
        "and position(:marker in query) > 0)"
    )
    for _ in range(60):
        async with engine.connect() as conn:
            if await conn.scalar(seen, {"marker": marker}):
                return True
        await asyncio.sleep(0.5)
    return False


async def test_two_refunds_at_once_never_exceed_the_payment(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """E19-S07-AC3: the second refund waits for the payment's lock, then counts the first one."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, with_id({**PARENTS, **ROWS}, x)) == every({**PARENTS, **ROWS}, 1)
    first_holds, release = asyncio.Event(), asyncio.Event()

    async def first() -> str:
        async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text(AT_ONCE.format("refund-a")), {"x": x})
            first_holds.set()
            await release.wait()
        return "accepted"

    async def second() -> str:
        await first_holds.wait()
        try:
            async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
                await conn.execute(text(AT_ONCE.format("refund-b")), {"x": x})
        except DBAPIError as error:
            return str(getattr(error.orig, "sqlstate", None))
        return "accepted"

    both = asyncio.gather(first(), second())
    try:
        await asyncio.wait_for(first_holds.wait(), 60)
        waited = await waits_for_a_lock(test_engine, "refund-b")
    finally:
        release.set()
    assert list(await both) == ["accepted", "23514"]
    assert waited
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        live = "select sum(amount_paise) from refunds where status not in ('failed', 'rejected')"
        assert await conn.scalar(text(live)) == 40000


async def test_the_refund_guards_refuse_a_stricter_isolation_level(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """There the sums would read a snapshot older than the payment's lock and let a refund through."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, with_id({**PARENTS, **ROWS}, x)) == every({**PARENTS, **ROWS}, 1)
    attempts = {
        "a refund": AT_ONCE.format("refund-c"),
        "a smaller payment": "update payments set amount_paise = 40000",
        "a failed refund": "update refunds set status = 'failed'",
    }
    async with test_engine.connect() as raw:
        conn = await raw.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            await conn.execute(
                text(
                    "select set_config('search_path', :schema, true), "
                    "set_config('app.tenant_id', :tenant, true)"
                ),
                {"schema": schema, "tenant": str(TENANT_1_ID)},
            )
            outcome = await run_each(conn, with_id(attempts, x))
    only = "refunds are checked in a READ COMMITTED transaction only"
    assert outcome == {
        "a refund": f"25000 refunds_total_guard: {only}",
        "a smaller payment": f"25000 payments_refund_guard: {only}",
        # A refund that fails or is rejected takes nothing from the payment, so it needs no count.
        "a failed refund": 1,
    }


async def test_round_trip_refuses_to_drop_payment_rows(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rule M-12, and the upgrade after the downgrade gives the same objects."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    at_head = await schema_objects(settings, schema)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        rows = {**PARENTS, **ROWS}
        assert await run_each(conn, with_id(rows, x)) == every(rows, 1)
    before = await phase1_rows(migrator_engine, schema)
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0024")
        assert "0025 downgrade refused: rows" in caught.value.stderr
        assert "hospital.example" not in caught.value.stderr + caught.value.stdout
        run_alembic(settings, "-x", "allow_data_loss=0025", "downgrade", "0024")
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
        assert await schema_objects(settings, schema) == at_head
        assert await phase1_rows(migrator_engine, schema) == before
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
