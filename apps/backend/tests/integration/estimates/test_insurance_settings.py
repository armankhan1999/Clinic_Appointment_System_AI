"""Payers, non-payables, checklists and the estimate validity (E20-S09-AC1 to AC3), and revision 0054's round
trip: a case keeps the checklist it opened with, the validity is 1 to 90 days, every change is audited, and
another tenant's payer is not found."""

import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.config import Settings
from clinic.db.models import AuditLog
from clinic.estimates.app.cases import InsuranceCases, NewCase
from clinic.estimates.app.insurance_settings import InsuranceSettings, PayerFields
from clinic.estimates.domain.insurance import PayerItem
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.entitlements import EntitlementSnapshot, Feature
from clinic.services.availability import utc_now
from clinic.shared.api.pagination import Cursors
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.errors import Forbidden, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.tenancy import TENANT_1_ID
from tests.unit.test_crypto import FakeKeyStore
from tests.unit.test_entitlements import AS_OF, FakeStore, grant

from ..conftest import run_alembic
from ..scheduling.chain import build_chain
from ..test_identity_tables import add_tenant_b
from ..test_tenant_foundation import TENANT_B_ID, schema_tx

Factory = async_sessionmaker[AsyncSession]
AUDIT_KEY = b"estimates-test-audit-key-0000000"
# One key store for the module, so every service built here opens what another one sealed.
CRYPTO = Crypto(FakeKeyStore(), LocalKeyWrapper(os.urandom(32)))
INSURANCE = Feature(
    name="Cost estimates and cashless insurance", kind="switch", in_every_plan=False, lowest_limit=0
)
FINANCE = frozenset({"payers.read", "payers.manage"})
TPA = frozenset({"payers.read", "insurance.manage"})


def entitlements() -> Entitlements:
    plan = EntitlementSnapshot(as_of=AS_OF, features={"F20": INSURANCE}, grants={"F20": (grant(),)})
    return Entitlements(FakeStore({TENANT_1_ID: plan}))


STAFF_ID = uuid.UUID("01900000-0000-7000-8000-00000000e020")


def staff(permissions: frozenset[str], branch_id: uuid.UUID | None = None) -> StaffPrincipal:
    """A principal backed by the staff row `add_counters` makes: settings and cases name it in updated_by."""
    now = datetime.now(UTC)
    return StaffPrincipal(
        STAFF_ID, "desk", "Desk", "admin", uuid.uuid7(), TENANT_1_ID,
        Access([RoleGrant("role", permissions, branch_id)]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def add_counters(engine: AsyncEngine, schema: str, tenant_id: uuid.UUID = TENANT_1_ID) -> None:
    """clean_db empties tenant_counters (revision 0054 made these rows for every tenant) and staff_users."""
    async with schema_tx(engine, schema, tenant_id) as conn:
        await conn.execute(
            text(
                "insert into tenant_counters (tenant_id, counter, prefix) values "
                "(:t, 'estimate', 'EST'), (:t, 'insurance_case', 'INS') on conflict do nothing"
            ),
            {"t": tenant_id},
        )
        await conn.execute(
            text(
                "insert into staff_users (tenant_id, id, username, display_name, password_hash, role) "
                "values (:t, :id, 'tpa-desk', 'TPA Desk', 'x', 'receptionist') on conflict do nothing"
            ),
            {"t": tenant_id, "id": STAFF_ID},
        )


def cases(sessions: Factory, clock: Callable[[], datetime] = utc_now) -> InsuranceCases:
    cursors = Cursors(os.urandom(32), "insurance-cases")
    return InsuranceCases(sessions, entitlements(), SqlAuditWriter(AUDIT_KEY), CRYPTO, cursors, clock=clock)


NON_PAYABLES = tuple(PayerItem(f"np_{i}", f"Non-payable item {i}") for i in range(5))
CHECKLIST = tuple(PayerItem(f"doc_{i}", f"Document {i}", i < 4) for i in range(6))


async def test_ac1_a_payers_lists_apply_to_cases_opened_after_saving_and_a_change_only_afterwards(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory)
    await add_counters(migrator_engine, settings.db_test_schema)
    service = InsuranceSettings(session_factory, entitlements(), SqlAuditWriter(AUDIT_KEY))
    finance = staff(FINANCE)
    fields = PayerFields(
        name="Star Health",
        kind="insurer",
        desk_contact="tpa@star.example.in",
        non_payables=NON_PAYABLES,
        checklist=CHECKLIST,
    )

    created = await service.create(finance, "star_health", fields, "payer-create-1")
    again = await service.create(finance, "star_health", fields, "payer-create-1")

    assert (len(created.payer.non_payables), len(created.payer.checklist)) == (5, 6)
    assert (again.replayed, again.payer.id) == (True, created.payer.id)
    desk = staff(TPA, chain.whitefield)
    opened = await cases(session_factory).open(
        desk,
        NewCase(chain.patients[0], chain.whitefield, created.payer.id, policy_number="P/2026/77812"),
        "case-1",
    )
    assert len(opened.detail.checklist) == 6
    assert opened.detail.case.reference == "INS-000001"
    assert opened.detail.case.policy_number_last4 == "7812"

    changed = await service.update(finance, created.payer.id, PayerFields(checklist=CHECKLIST[:2]), 1)
    with pytest.raises(PreconditionFailed):
        await service.update(finance, created.payer.id, PayerFields(name="Star"), 1)

    assert (changed.version, len(changed.checklist)) == (2, 2)
    kept = await cases(session_factory).get(desk, opened.detail.case.id)
    assert len(kept.checklist) == 6  # the case keeps the list it opened with
    later = await cases(session_factory).open(
        desk, NewCase(chain.patients[1], chain.whitefield, created.payer.id), "case-2"
    )
    assert (len(later.detail.checklist), later.detail.case.reference) == (2, "INS-000002")


async def test_ac2_ac3_validity_is_1_to_90_days_changes_are_audited_and_other_tenants_payers_are_not_found(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    await build_chain(session_factory)
    schema = settings.db_test_schema
    await add_counters(migrator_engine, schema)
    service = InsuranceSettings(session_factory, entitlements(), SqlAuditWriter(AUDIT_KEY))
    finance = staff(FINANCE)
    current = await service.validity(finance)
    assert current.validity_days == 7

    for days in (0, 91):
        with pytest.raises(ValidationProblem) as refused:
            await service.set_validity(finance, days, current.version)
        assert [e["pointer"] for e in refused.value.extensions["errors"]] == ["/validity_days"]
    saved = await service.set_validity(finance, 30, current.version)
    unchanged = await service.set_validity(finance, 30, saved.version)

    assert (saved.validity_days, saved.version, unchanged.version) == (30, current.version + 1, saved.version)
    async with session_factory() as session:
        actions = list(
            await session.scalars(
                select(AuditLog.action).where(AuditLog.action == "insurance.settings_update")
            )
        )
    assert actions == ["insurance.settings_update"]  # the no-op save wrote nothing

    await add_tenant_b(migrator_engine, schema)
    theirs = uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await conn.execute(
            text(
                "insert into payers (tenant_id, id, code, name, kind) "
                "values (:t, :id, 'acko', 'Acko', 'insurer')"
            ),
            {"t": TENANT_B_ID, "id": theirs},
        )
    with pytest.raises(NotFound):
        await service.update(finance, theirs, PayerFields(name="Mine now"), 1)
    assert await service.payers(finance) == []
    with pytest.raises(Forbidden):
        await service.set_validity(staff(TPA), 10, saved.version)
    with pytest.raises(Forbidden):
        await service.create(staff(TPA), "acko", PayerFields(name="Acko", kind="insurer"), "payer-create-2")


async def test_a_case_names_only_a_live_patient_of_the_branch_record_group_and_never_says_which_failed(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory, patients=3)
    schema = settings.db_test_schema
    await add_counters(migrator_engine, schema)
    payer = await InsuranceSettings(session_factory, entitlements(), SqlAuditWriter(AUDIT_KEY)).create(
        staff(FINANCE), "star_health", PayerFields(name="Star Health", kind="insurer"), "payer-scope-1"
    )
    other_group, merged, live = chain.patients
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(
            text("update patients set record_group = 'kor_llp' where id = :id"), {"id": other_group}
        )
        await conn.execute(
            text("update patients set merged_into_id = :into, merged_at = now() where id = :id"),
            {"into": live, "id": merged},
        )
    desk, service = staff(TPA, chain.whitefield), cases(session_factory)
    answers = []
    for index, patient in enumerate((other_group, merged, uuid.uuid7())):
        with pytest.raises(ValidationProblem) as refused:
            await service.open(
                desk, NewCase(patient, chain.whitefield, payer.payer.id), f"case-scope-{index}"
            )
        answers.append(refused.value.extensions["errors"])

    assert answers[0] == answers[1] == answers[2]
    assert [e["pointer"] for e in answers[0]] == ["/patient_id"]
    opened = await service.open(desk, NewCase(live, chain.whitefield, payer.payer.id), "case-scope-ok")
    assert opened.detail.case.patient_id == live


async def test_revision_0054_round_trip_keeps_the_column_and_the_counters(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    try:
        run_alembic(settings, "downgrade", "0053")
        await migrator_engine.dispose()
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            column = await conn.scalar(
                text(
                    "select count(*) from information_schema.columns where table_schema = :s "
                    "and table_name = 'insurance_cases' and column_name = 'checklist_doc'"
                ),
                {"s": schema},
            )
        assert column == 0
    finally:
        run_alembic(settings, "upgrade", "head")
        await migrator_engine.dispose()
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        counters = (await conn.execute(text("select counter, prefix from tenant_counters order by 1"))).all()
    assert [tuple(row) for row in counters] == [("estimate", "EST"), ("insurance_case", "INS")]
