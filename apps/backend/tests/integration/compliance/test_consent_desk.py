"""Consent recorded at the front desk (E02-S02-AC5 to AC7; backend LLD 7.3 compliance): the ledger row names
the staff member and the notice version read out, the person is sent the notice, a child's optional consent is
refused while health-service consent goes on, and another hospital's person answers like an unknown id."""

import uuid
from datetime import UTC, date, datetime, timedelta
from itertools import count

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.channels.app.outbound import Notice as Message
from clinic.channels.app.outbound import Sent
from clinic.compliance.app.desk_consents import RECORDED, ChildConsentNotVerifiable, DeskConsent, DeskConsents
from clinic.compliance.app.notices import Notices
from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.infra.consents import SqlConsents
from clinic.config import Settings
from clinic.identity.app.access import StaffPrincipal
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import Forbidden, NotFound, ValidationProblem
from clinic.shared.ports import ConsentPurpose, NoticeKind
from clinic.shared.tenancy import current_tenant

from ..test_identity_tables import add_tenant_b
from ..test_tenant_foundation import TENANT_B_ID, schema_tx
from .test_privacy_settings import (
    DPO_PERMISSIONS,
    ORIGIN,
    STEP_UP,
    KeptAudit,
    KeptMail,
    in_test_schema,
    principal,
    staff,
)

Factory = async_sessionmaker[AsyncSession]
# The front desk template of revision p006, as far as this service uses it.
DESK_PERMISSIONS = frozenset({"consents.record", "consents.read", "tenant.read"})
OPTIONAL: tuple[ConsentPurpose, ...] = ("marketing", "survey")
NUMBERS = count(1)


class KeptMessages:
    def __init__(self) -> None:
        self.sent: list[Message] = []

    async def notify(self, uow: UnitOfWork, notice: Message) -> Sent:
        self.sent.append(notice)
        return Sent("queued", uuid.uuid7())


async def publish(sessions: Factory, kind: NoticeKind, body: str) -> uuid.UUID:
    dpo = principal(await staff(sessions, f"dpo-{kind}@hospital.example"), "dpo", DPO_PERMISSIONS)
    notices = Notices(sessions, KeptAudit(), PrivacyMail(KeptMail()), step_up_max_age=STEP_UP)
    draft = await notices.draft(dpo, kind, "en", body, ORIGIN)
    return (await notices.publish(dpo, draft.id, ORIGIN)).id


async def person(
    sessions: Factory, born: date | None, relationship: str = "self", *, guardian: bool = False
) -> tuple[uuid.UUID, uuid.UUID]:
    """A person, and the account holder who books for them and gets their messages (`guardian`: the holder is
    the person's parent or guardian, as for a child)."""
    person_id, holder_id, number = uuid.uuid7(), uuid.uuid7(), next(NUMBERS)
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into patients (id, phone, full_name, date_of_birth, registered_via) "
                "values (:id, :phone, 'Ravi Kumar', :born, 'staff')"
            ),
            {"id": person_id, "phone": f"+91980000{number:04d}", "born": born},
        )
        await uow.session.execute(
            text("insert into account_holders (id, telegram_user_id) values (:id, :telegram)"),
            {"id": holder_id, "telegram": 7000 + number},
        )
        await uow.session.execute(
            text(
                "insert into family_links (account_holder_id, patient_id, relationship, is_guardian) "
                "values (:holder, :person, :relationship, :guardian)"
            ),
            {"holder": holder_id, "person": person_id, "relationship": relationship, "guardian": guardian},
        )
    return person_id, holder_id


async def ledger_size(sessions: Factory, person_id: uuid.UUID) -> int:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        count = await uow.session.scalar(
            text("select count(*) from consent_records where patient_id = :id"), {"id": person_id}
        )
    return int(count or 0)


async def desk(sessions: Factory) -> tuple[StaffPrincipal, DeskConsents, KeptAudit, KeptMessages]:
    audit, messages = KeptAudit(), KeptMessages()
    executive = principal(await staff(sessions, "desk@hospital.example"), "front_desk", DESK_PERMISSIONS)
    return executive, DeskConsents(sessions, SqlConsents(), audit, messages), audit, messages


async def test_ac5_desk_consent_names_the_staff_member_and_the_notice_and_sends_the_notice(
    session_factory: Factory,
) -> None:
    executive, consents, audit, messages = await desk(session_factory)
    text_id = await publish(session_factory, "consent_text", "I agree to booking messages.")
    guardian_text = await publish(session_factory, "guardian_consent", "I agree for my child.")
    person_id, holder_id = await person(session_factory, date(1990, 5, 1))

    with pytest.raises(ValidationProblem):  # a notice of the wrong kind for an adult is not the one read out
        await consents.record(
            executive, person_id, DeskConsent("booking_and_reminders", guardian_text), ORIGIN
        )
    assert await ledger_size(session_factory, person_id) == 0
    assert messages.sent == []

    view = await consents.record(
        executive, person_id, DeskConsent("booking_and_reminders", text_id, "voice"), ORIGIN
    )

    assert (view.actor_kind, view.actor_id, view.notice_version_id) == (
        "staff_verbal",
        executive.user_id,
        text_id,
    )
    assert (view.channel, view.purpose, view.action) == ("voice", "booking_and_reminders", "given")
    assert view.on_behalf_of_minor is False
    [sent] = messages.sent
    assert (sent.purpose, sent.account_holder_id, sent.patient_id) == ("privacy_notice", holder_id, person_id)
    assert sent.idempotency_key == f"privacy_notice:{view.id}"
    [entry] = audit.entries
    assert (entry.action, entry.entity_id, entry.patient_id) == (RECORDED, str(view.id), person_id)
    assert entry.args["notice_version_id"] == str(text_id)

    page = await consents.ledger(executive, person_id, page=1, page_size=50)
    assert (page.total, [item.id for item in page.items]) == (1, [view.id])


async def test_ac6_a_childs_optional_consent_is_refused_and_health_consent_is_the_guardians(
    session_factory: Factory,
) -> None:
    executive, consents, _, messages = await desk(session_factory)
    adult_text = await publish(session_factory, "consent_text", "I agree to booking messages.")
    guardian_text = await publish(session_factory, "guardian_consent", "I agree for my child.")
    child, _ = await person(session_factory, datetime.now(UTC).date() - timedelta(days=365 * 10), "child")
    unknown_age, _ = await person(session_factory, None)

    for purpose in OPTIONAL:
        with pytest.raises(ChildConsentNotVerifiable):
            await consents.record(executive, child, DeskConsent(purpose, guardian_text), ORIGIN)
        with pytest.raises(ChildConsentNotVerifiable):
            await consents.record(executive, unknown_age, DeskConsent(purpose, adult_text), ORIGIN)
    with pytest.raises(ValidationProblem):  # a child's consent is given under the guardian text
        await consents.record(executive, child, DeskConsent("booking_and_reminders", adult_text), ORIGIN)
    assert await ledger_size(session_factory, child) == 0

    health = await consents.record(
        executive, child, DeskConsent("booking_and_reminders", guardian_text), ORIGIN
    )
    no_birth_date = await consents.record(
        executive, unknown_age, DeskConsent("booking_and_reminders", adult_text), ORIGIN
    )

    assert (health.actor_kind, health.on_behalf_of_minor, health.actor_id) == (
        "guardian",
        True,
        executive.user_id,
    )
    assert (no_birth_date.actor_kind, no_birth_date.on_behalf_of_minor) == ("staff_verbal", False)
    assert len(messages.sent) == 2


async def test_ac7_another_hospitals_person_is_not_found_and_a_role_without_the_permission_is_refused(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    executive, consents, audit, messages = await desk(session_factory)
    text_id = await publish(session_factory, "consent_text", "I agree to booking messages.")
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    theirs = uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await conn.execute(
            text(
                "insert into patients (tenant_id, id, phone, full_name, registered_via) "
                "values (:t, :id, '+919800000004', 'Meera Iyer', 'staff')"
            ),
            {"t": TENANT_B_ID, "id": theirs},
        )

    with pytest.raises(NotFound):
        await consents.record(executive, theirs, DeskConsent("booking_and_reminders", text_id), ORIGIN)
    with pytest.raises(NotFound):
        await consents.ledger(executive, theirs, page=1, page_size=50)
    with pytest.raises(NotFound):
        await consents.ledger(executive, uuid.uuid7(), page=1, page_size=50)
    mine, _ = await person(session_factory, date(1990, 5, 1))
    doctor = principal(executive.user_id, "doctor", frozenset({"tenant.read", "patients.read"}))
    with pytest.raises(Forbidden):
        await consents.record(doctor, mine, DeskConsent("booking_and_reminders", text_id), ORIGIN)
    with pytest.raises(Forbidden):
        await consents.ledger(doctor, mine, page=1, page_size=50)
    assert (audit.entries, messages.sent) == ([], [])
