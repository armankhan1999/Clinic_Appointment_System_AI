"""Documents settings (E15-S11-AC1 to AC3): the hold list and partner pharmacies apply where the admin
reaches, document settings and the on-call doctor are branch settings, every change is audited as
documents.settings_update with before and after, a tenant without F15 gets 403 and a tenant B row is 404."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.care.app.document_settings import DocumentSettings, PharmacyFields
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.config import Settings
from clinic.db.models import AuditLog
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.app.tenant_settings import TenantSettings
from clinic.platform.domain.entitlements import EntitlementSnapshot, Feature
from clinic.platform.infra.queued_messages import SqlQueuedMessages
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import (
    Conflict,
    FeatureNotInPlan,
    Forbidden,
    NotFound,
    PreconditionFailed,
    ValidationProblem,
)
from clinic.shared.origin import Origin
from clinic.shared.tenancy import TENANT_1_ID
from tests.unit.test_entitlements import AS_OF, FakeStore, grant

from ..scheduling.chain import build_chain
from ..test_identity_tables import add_tenant_b
from ..test_tenant_foundation import TENANT_B_ID, schema_tx

Factory = async_sessionmaker[AsyncSession]
AUDIT_KEY = b"documents-test-audit-key-0000000"
ADMIN = frozenset({"settings.read", "settings.write"})
DOCTOR = frozenset({"reports.hold", "reports.release"})
ORIGIN = Origin(ip="127.0.0.1", user_agent="pytest")
FEATURES = ("F15", "F17")


def plan(*codes: str) -> Entitlements:
    """A tenant whose plan switches on `codes` of F15 (e-prescriptions) and F17 (care journeys)."""
    features = {
        code: Feature(name=code, kind="switch", in_every_plan=False, lowest_limit=0) for code in FEATURES
    }
    snapshot = EntitlementSnapshot(
        as_of=AS_OF, features=features, grants={code: (grant(),) for code in codes}
    )
    return Entitlements(FakeStore({TENANT_1_ID: snapshot}))


def staff(permissions: frozenset[str], branch_id: uuid.UUID | None = None) -> StaffPrincipal:
    now = datetime.now(UTC)
    return StaffPrincipal(
        uuid.uuid7(), "admin", "Admin", "admin", uuid.uuid7(), TENANT_1_ID,
        Access([RoleGrant("role", permissions, branch_id)]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


def service(sessions: Factory, entitlements: Entitlements) -> DocumentSettings:
    return DocumentSettings(sessions, entitlements, SqlAuditWriter(AUDIT_KEY))


async def audit_rows(sessions: Factory) -> list[tuple[str | None, bool, bool]]:
    async with sessions() as session:
        rows = await session.execute(
            select(AuditLog.entity_type, AuditLog.before_hash.is_not(None), AuditLog.after_hash.is_not(None))
            .where(AuditLog.action == "documents.settings_update")
            .order_by(AuditLog.id)
        )
        return [(entity, before, after) for entity, before, after in rows]


async def test_ac1_ac3_the_hold_list_follows_the_admins_reach_and_every_change_is_audited(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory)
    documents = service(session_factory, plan("F15"))
    branch_admin = staff(ADMIN, chain.whitefield)

    added = [
        await documents.add_hold_rule(branch_admin, chain.whitefield, "test_code", code, None, f"hold-{code}")
        for code in ("HIV1", "HBSAG", "BIOPSY")
    ]
    replay = await documents.add_hold_rule(
        branch_admin, chain.whitefield, "test_code", "HIV1", None, "hold-HIV1"
    )
    assert (replay.replayed, replay.rule.id) == (True, added[0].rule.id)
    with pytest.raises(Conflict):
        await documents.add_hold_rule(branch_admin, chain.whitefield, "test_code", "HIV1", None, "hold-again")
    hospital_rule = await documents.add_hold_rule(
        staff(ADMIN), None, "category", "genetics", None, "hold-genetics"
    )
    with pytest.raises(Forbidden):  # a branch admin cannot add a rule for every branch
        await documents.add_hold_rule(branch_admin, None, "category", "oncology", None, "hold-oncology")
    with pytest.raises(NotFound):  # nor one for a branch outside their reach
        await documents.add_hold_rule(branch_admin, chain.koramangala, "test_code", "HIV1", None, "hold-kor")

    listed = await documents.hold_rules(staff(DOCTOR, chain.whitefield), chain.whitefield)
    assert sorted(rule.match_value for rule in listed) == ["BIOPSY", "HBSAG", "HIV1", "genetics"]
    assert [
        rule.match_value for rule in await documents.hold_rules(staff(ADMIN, chain.koramangala), None)
    ] == ["genetics"]
    with pytest.raises(NotFound):
        await documents.hold_rules(staff(DOCTOR, chain.whitefield), chain.koramangala)
    with pytest.raises(NotFound):  # the hospital's rule is not a branch admin's to remove
        await documents.remove_hold_rule(branch_admin, hospital_rule.rule.id)

    await documents.remove_hold_rule(branch_admin, added[0].rule.id)
    await documents.remove_hold_rule(branch_admin, added[0].rule.id)  # a repeat changes nothing
    back = await documents.add_hold_rule(
        branch_admin, chain.whitefield, "test_code", "HIV1", None, "hold-back"
    )
    assert back.rule.id == added[0].rule.id

    assert await audit_rows(session_factory) == [
        ("result_hold_rules", False, True),
        ("result_hold_rules", False, True),
        ("result_hold_rules", False, True),
        ("result_hold_rules", False, True),
        ("result_hold_rules", True, True),  # removed
        ("result_hold_rules", True, True),  # added again
    ]

    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    theirs = uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await conn.execute(
            text(
                "insert into result_hold_rules (tenant_id, id, match_kind, match_value) "
                "values (:t, :id, 'test_code', 'HIV1')"
            ),
            {"t": TENANT_B_ID, "id": theirs},
        )
    with pytest.raises(NotFound):
        await documents.remove_hold_rule(staff(ADMIN), theirs)
    assert len(await documents.hold_rules(staff(ADMIN), None)) == 4


async def test_partner_pharmacies_keep_opt_in_evidence_and_bind_changes_to_the_version_read(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory, patients=1)
    documents = service(session_factory, plan("F15"))
    admin = staff(ADMIN)
    opted_in = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)

    created = await documents.add_pharmacy(
        admin,
        PharmacyFields(
            name="Apollo Pharmacy Whitefield",
            branch_id=chain.whitefield,
            delivery_channel="whatsapp",
            delivery_address="+919876543210",
            whatsapp_opt_in_at=opted_in,
            whatsapp_opt_in_evidence="signed form DOC-17",
        ),
        "pharmacy-1",
    )
    with pytest.raises(ValidationProblem):
        await documents.add_pharmacy(
            admin,
            PharmacyFields(
                name="MedPlus",
                delivery_channel="email",
                delivery_address="orders@medplus.example",
                whatsapp_opt_in_at=opted_in,
                whatsapp_opt_in_evidence="form",
            ),
            "pharmacy-2",
        )
    with pytest.raises(PreconditionFailed):
        await documents.update_pharmacy(admin, created.pharmacy.id, PharmacyFields(name="Apollo"), 7)
    moved = await documents.update_pharmacy(
        admin,
        created.pharmacy.id,
        PharmacyFields(delivery_channel="email", delivery_address="rx@apollo.example"),
        created.pharmacy.version,
    )
    assert (moved.delivery_channel, moved.whatsapp_opt_in_at, moved.version) == ("email", None, 2)
    inactive = await documents.update_pharmacy(
        admin, created.pharmacy.id, PharmacyFields(status="inactive"), moved.version
    )
    assert inactive.status == "inactive"
    assert [row.status for row in await documents.pharmacies(staff(ADMIN, chain.whitefield))] == ["inactive"]
    assert await documents.pharmacies(staff(ADMIN, chain.koramangala)) == []
    with pytest.raises(NotFound):
        await documents.update_pharmacy(
            staff(ADMIN, chain.koramangala),
            created.pharmacy.id,
            PharmacyFields(name="Mine"),
            inactive.version,
        )
    assert [entity for entity, _, _ in await audit_rows(session_factory)] == ["partner_pharmacies"] * 3

    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    theirs = uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await conn.execute(
            text(
                "insert into partner_pharmacies (tenant_id, id, name, delivery_channel, delivery_address) "
                "values (:t, :id, 'Their Pharmacy', 'email', 'rx@their.example')"
            ),
            {"t": TENANT_B_ID, "id": theirs},
        )
    with pytest.raises(NotFound):
        await documents.update_pharmacy(admin, theirs, PharmacyFields(name="Mine"), 1)
    assert len(await documents.pharmacies(admin)) == 1


async def test_ac2_ac3_document_settings_need_f15_and_the_on_call_doctor_is_a_doctor_account(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory, patients=1)
    schema = settings.db_test_schema
    doctor_account, plain_account = uuid.uuid7(), uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(
            text(
                "insert into clinic_settings (clinic_name, phone, address, staff_hours_text, timezone, "
                "emergency_number) select 'Chain', '+918040001234', '1 Road', '9 to 5', 'Asia/Kolkata', "
                "'112' "
                "where not exists (select 1 from clinic_settings)"
            )
        )
        await conn.execute(
            text(
                "insert into staff_users (tenant_id, id, username, display_name, password_hash, role, "
                "doctor_id) values (:t, :doc, 'dr-rao', 'Dr. Kavya Rao', 'x', 'receptionist', :rao), "
                "(:t, :plain, 'desk', 'Front desk', 'x', 'receptionist', null)"
            ),
            {"t": TENANT_1_ID, "doc": doctor_account, "plain": plain_account, "rao": chain.rao},
        )
    admin = staff(ADMIN)

    clinic = DocumentSettings(session_factory, plan(), SqlAuditWriter(AUDIT_KEY))
    with pytest.raises(FeatureNotInPlan):
        await clinic.hold_rules(admin, None)
    with pytest.raises(FeatureNotInPlan):
        await clinic.add_pharmacy(
            admin, PharmacyFields(name="X", delivery_channel="email", delivery_address="a@b.example"), "k"
        )

    def tenant_settings(entitlements: Entitlements) -> TenantSettings:
        return TenantSettings(
            session_factory,
            ClinicSettingsService(session_factory),
            entitlements,
            SqlQueuedMessages(),
            key_service=True,
        )

    with pytest.raises(FeatureNotInPlan):
        await tenant_settings(plan()).update_branch(
            admin, chain.whitefield, 1, {"care.delivery_mode": "pdf"}, ORIGIN
        )
    with pytest.raises(ValidationProblem):
        await tenant_settings(plan("F15")).update_branch(
            admin, chain.whitefield, 1, {"alerts.on_call_doctor_staff_user_id": str(plain_account)}, ORIGIN
        )
    page = await tenant_settings(plan("F15")).update_branch(
        admin,
        chain.whitefield,
        1,
        {"care.delivery_mode": "pdf", "alerts.on_call_doctor_staff_user_id": str(doctor_account)},
        ORIGIN,
    )
    assert page.values["care.delivery_mode"].value == "pdf"
    assert page.values["care.signature_tier"].value == "image_signature"
    # Care journeys alone may name the on-call doctor too (E17-S07).
    journeys = await tenant_settings(plan("F17")).update_branch(
        admin, chain.koramangala, 1, {"alerts.on_call_doctor_staff_user_id": str(doctor_account)}, ORIGIN
    )
    assert journeys.values["alerts.on_call_doctor_staff_user_id"].value == str(doctor_account)

    async with session_factory() as session:
        audited = await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "documents.settings_update")
        )
    assert audited == 2  # one per saved branch; the refused saves wrote none

    await add_tenant_b(migrator_engine, schema)
    theirs = uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await conn.execute(
            text(
                "insert into branches (tenant_id, id, code, name, kind, address, city, state_code, pincode, "
                "phone, status) values (:t, :id, 'theirs', 'Theirs', 'clinic', '1 Road', 'Chennai', 'TN', "
                "'600001', '+914440001234', 'active')"
            ),
            {"t": TENANT_B_ID, "id": theirs},
        )
    with pytest.raises(NotFound):
        await tenant_settings(plan("F15")).update_branch(
            admin, theirs, 1, {"care.delivery_mode": "pdf"}, ORIGIN
        )
