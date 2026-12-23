"""Privacy settings: notice versions, the retention floor, contacts and their audit and mail (E02-S01-AC1 to
AC5; revisions 0012, 0022, 0044 and platform p012), and the old DPO address hearing of its replacement."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import TextClause, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.compliance.app.notices import Notices
from clinic.compliance.app.privacy_contacts import Contact, PrivacyContacts, missing_contacts
from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.app.retention_policies import PolicyChange, RetentionPolicies
from clinic.compliance.contracts import ChecklistItem, Compliance
from clinic.compliance.domain.privacy import RetentionBelowMinimum
from clinic.compliance.infra.consents import SqlConsents
from clinic.config import Settings, get_settings
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import Forbidden, PreconditionFailed, StepUpRequired
from clinic.shared.mail import Mail
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, ConsentGiven
from clinic.shared.tenancy import current_tenant

ORIGIN = Origin(ip="203.0.113.7", user_agent="privacy-settings-test")
# The DPO template of revision p006, as the privacy services use it; every role holds tenant.read.
DPO_PERMISSIONS = frozenset(
    {"consent_notices.manage", "retention.manage", "privacy_contacts.manage", "tenant.read"}
)
STEP_UP = timedelta(minutes=5)


class KeptAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.entries.append(entry)


class KeptMail:
    def __init__(self) -> None:
        self.sent: list[Mail] = []

    async def send(self, mail: Mail) -> None:
        self.sent.append(mail)


def principal(
    user_id: uuid.UUID, role: str, permissions: frozenset[str], *, signed_in_ago: timedelta = timedelta()
) -> StaffPrincipal:
    now = datetime.now(UTC)
    return StaffPrincipal(
        user_id, "meena", "Meena Joshi", "admin", uuid.uuid7(), current_tenant().tenant_id,
        Access([RoleGrant(role, permissions, None)]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now - signed_in_ago),
    )  # fmt: skip


async def in_test_schema(uow: UnitOfWork) -> None:
    """text() is not schema-translated: this transaction resolves table names in the test schema."""
    schema = get_settings().db_test_schema
    await uow.session.execute(text("SELECT set_config('search_path', :schema, true)"), {"schema": schema})


async def execute_raw(sessions: async_sessionmaker[AsyncSession], statement: TextClause) -> None:
    """One unit of work that runs `statement` in the test schema."""
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(statement)


async def staff(
    sessions: async_sessionmaker[AsyncSession], email: str, *, chain_admin: bool = False
) -> uuid.UUID:
    user_id = uuid.uuid7()
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text("insert into staff_users (id, email, display_name) values (:id, :email, 'Staff')"),
            {"id": user_id, "email": email},
        )
        if chain_admin:
            role = uuid.uuid7()
            await uow.session.execute(
                text(
                    "insert into roles (id, code, name, template_code) "
                    "values (:id, 'chain_admin', 'CA', 'chain_admin')"
                ),
                {"id": role},
            )
            await uow.session.execute(
                text("insert into memberships (staff_user_id, role_id) values (:staff, :role)"),
                {"staff": user_id, "role": role},
            )
    return user_id


@pytest.fixture
def kept() -> tuple[KeptAudit, KeptMail]:
    return KeptAudit(), KeptMail()


async def test_ac1_publishing_wording_retires_the_old_version_and_old_consents_keep_theirs(
    session_factory: async_sessionmaker[AsyncSession], kept: tuple[KeptAudit, KeptMail]
) -> None:
    audit, mail = kept
    dpo = principal(
        await staff(session_factory, "dpo@hospital.example"), "data_protection_officer", DPO_PERMISSIONS
    )
    notices = Notices(session_factory, audit, PrivacyMail(mail), step_up_max_age=STEP_UP)
    first = await notices.publish(
        dpo, (await notices.draft(dpo, "consent_text", "hi", "मैं सहमत हूँ।", ORIGIN)).id, ORIGIN
    )
    patient = uuid.uuid7()
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into patients (id, telegram_user_id, phone, full_name, registered_via) "
                "values (:id, 7001, '+919800000001', 'Kiran Rao', 'bot')"
            ),
            {"id": patient},
        )
        notice = await SqlConsents().published_notice(uow.session, "consent_text", "hi")
        assert notice is not None
        old_consent = await SqlConsents().record(
            uow.session,
            ConsentGiven("booking_and_reminders", notice, "web", "patient", patient_id=patient),
        )

    second = await notices.publish(
        dpo, (await notices.draft(dpo, "consent_text", "hi", "मैं बुकिंग के लिए सहमत हूँ।", ORIGIN)).id, ORIGIN
    )

    assert (first.version_no, second.version_no) == (1, 2)
    listed = {view.version_no: view.status for view in await notices.list(dpo)}
    assert listed == {1: "retired", 2: "published"}
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await in_test_schema(uow)
        current = await SqlConsents().published_notice(uow.session, "consent_text", "hi")
        kept_version = await uow.session.scalar(
            text("select notice_version_id from consent_records where id = :id"), {"id": old_consent}
        )
    assert current is not None
    assert current.notice_version_id == second.id
    assert kept_version == first.id
    assert [entry.action for entry in audit.entries].count("privacy.notice_published") == 2


async def test_ac2_log_retention_below_365_days_is_refused_by_the_api_and_the_database(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession], kept: tuple[KeptAudit, KeptMail]
) -> None:
    audit, mail = kept
    dpo = principal(
        await staff(session_factory, "dpo@hospital.example"), "data_protection_officer", DPO_PERMISSIONS
    )
    retention = RetentionPolicies(
        session_factory, audit, PrivacyMail(mail), settings.db_test_platform_schema, step_up_max_age=STEP_UP
    )
    view = await retention.read(dpo)
    floors = {policy.data_category: policy.floor_days for policy in view.policies}
    assert floors["audit_log"] == floors["security_log"] == 365

    with pytest.raises(RetentionBelowMinimum) as refused:
        await retention.update(dpo, [PolicyChange("audit_log", 364, "delete")], view.version, ORIGIN)
    assert refused.value.extensions == {"data_category": "audit_log", "minimum_days": 365}

    saved = await retention.update(dpo, [PolicyChange("audit_log", 365, "delete")], view.version, ORIGIN)
    assert saved.version == view.version + 1
    with pytest.raises(PreconditionFailed):
        await retention.update(dpo, [PolicyChange("audit_log", 400, "delete")], view.version, ORIGIN)

    with pytest.raises(DBAPIError, match="ck_retention_policies_log_floor"):
        await execute_raw(session_factory, text("update retention_policies set period_days = 30"))


async def test_ac4_a_branch_admin_without_the_dpo_role_gets_403(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession], kept: tuple[KeptAudit, KeptMail]
) -> None:
    audit, mail = kept
    branch_admin = principal(uuid.uuid7(), "branch_admin", frozenset({"settings.write", "tenant.read"}))
    retention = RetentionPolicies(
        session_factory, audit, PrivacyMail(mail), settings.db_test_platform_schema, step_up_max_age=STEP_UP
    )
    contacts = PrivacyContacts(session_factory, audit, PrivacyMail(mail), step_up_max_age=STEP_UP)
    notices = Notices(session_factory, audit, PrivacyMail(mail), step_up_max_age=STEP_UP)
    with pytest.raises(Forbidden):
        await retention.update(branch_admin, [PolicyChange("audit_log", 400, "delete")], 1, ORIGIN)
    with pytest.raises(Forbidden):
        await contacts.update(
            branch_admin, {"dpo": Contact("dpo", "X", "x@h.example", None, True)}, 1, ORIGIN
        )
    with pytest.raises(Forbidden):
        await notices.draft(branch_admin, "privacy_notice", "en", "We use your data to book visits.", ORIGIN)
    assert audit.entries == []
    assert mail.sent == []


async def test_ac3_ac5_contacts_are_audited_as_hashes_and_mailed_to_the_dpo_and_chain_admins(
    session_factory: async_sessionmaker[AsyncSession], kept: tuple[KeptAudit, KeptMail]
) -> None:
    audit, mail = kept
    await staff(session_factory, "owner@hospital.example", chain_admin=True)
    dpo = principal(
        await staff(session_factory, "meena@hospital.example"), "data_protection_officer", DPO_PERMISSIONS
    )
    contacts = PrivacyContacts(session_factory, audit, PrivacyMail(mail), step_up_max_age=STEP_UP)
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        assert await missing_contacts(uow.session) == ("dpo", "breach_contact")
        assert await Compliance().checklist_items(uow.session) == (
            ChecklistItem("privacy_contacts", "blocked", "Privacy contacts missing"),
        )

    first = await contacts.read(dpo)
    saved = await contacts.update(
        dpo,
        {
            "dpo": Contact("dpo", "Meena Joshi", "dpo@hospital.example", "+919800000002", True),
            "breach_contact": Contact("breach_contact", "IT desk", "security@hospital.example", None, False),
        },
        first.version,
        ORIGIN,
    )

    async with UnitOfWork(session_factory, current_tenant()) as uow:
        assert await missing_contacts(uow.session) == ()
        ((item_code, status),) = [
            (i.item_code, i.status) for i in await Compliance().checklist_items(uow.session)
        ]
    assert (item_code, status) == ("privacy_contacts", "done")
    assert saved.version == first.version + 2
    (entry,) = audit.entries
    assert entry.action == "privacy.contacts_changed"
    assert entry.args == {"roles": ["breach_contact", "dpo"]}
    assert sorted(m.to for m in mail.sent) == ["dpo@hospital.example", "owner@hospital.example"]
    assert all("Meena Joshi" in m.text and "+91" not in m.text for m in mail.sent)


async def test_replacing_the_dpo_address_needs_a_fresh_sign_in_and_mails_the_old_and_the_new_address(
    session_factory: async_sessionmaker[AsyncSession], kept: tuple[KeptAudit, KeptMail]
) -> None:
    audit, mail = kept
    user = await staff(session_factory, "meena@hospital.example")
    dpo = principal(user, "data_protection_officer", DPO_PERMISSIONS)
    contacts = PrivacyContacts(session_factory, audit, PrivacyMail(mail), step_up_max_age=STEP_UP)
    first = await contacts.update(
        dpo,
        {"dpo": Contact("dpo", "Meena Joshi", "dpo@hospital.example", None, True)},
        (await contacts.read(dpo)).version,
        ORIGIN,
    )
    mail.sent.clear()

    stale = principal(user, "data_protection_officer", DPO_PERMISSIONS, signed_in_ago=STEP_UP * 2)
    taken = Contact("dpo", "Someone", "dpo@elsewhere.example", None, True)
    with pytest.raises(StepUpRequired):
        await contacts.update(stale, {"dpo": taken}, first.version, ORIGIN)
    assert (await contacts.read(dpo)).version == first.version
    assert mail.sent == []
    assert len(audit.entries) == 1

    replaced = Contact("dpo", "Ravi Iyer", "New-DPO@hospital.example", None, True)
    second = await contacts.update(dpo, {"dpo": replaced}, first.version, ORIGIN)

    assert second.version == first.version + 1
    assert sorted(m.to for m in mail.sent) == ["dpo@hospital.example", "new-dpo@hospital.example"]
