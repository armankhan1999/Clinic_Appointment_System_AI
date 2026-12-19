"""Tenant revision 0025: payments, refunds and reconciliation, tariffs, estimates and cashless-insurance cases
(data LLD 3.12, 3.13, 4.1; E19, E20).

What every table must have (columns, keys, checks, forced policies) is in test_schema_matches_models.py. All
names and numbers here are synthetic.
"""

import subprocess
import uuid

import pytest
from rollback_proof import schema_objects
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
    "refunds": "insert into refunds (id, payment_id, amount_paise, rule, reason_code, idempotency_key) "
    "values (:x, :x, 20000, 'auto_late_payment', 'slot_gone', 'refund-1')",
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
        "insert into refunds (payment_id, amount_paise, rule, reason_code, idempotency_key, status) "
        "values (:x, {}, 'staff_request', 'goodwill', '{}', '{}')"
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
        "its refund": "insert into refunds (payment_id, amount_paise, rule, reason_code, idempotency_key) "
        "select id, 100, 'staff_request', 'goodwill', 'refund-5' from payments where status = 'authorized'",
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
