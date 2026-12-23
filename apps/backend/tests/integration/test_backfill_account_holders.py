"""`backfill_account_holders` against the real schema, as the runtime role under row-level security
(E06-S01-T03): every qualifying Phase 1 patient ends with exactly one holder and one active `self` link
(E06-S01-AC1), and every number is stored sealed, found only by its blind index (E06-S01-AC4).

Revision 0013's SQL half is reproduced as it leaves the rows: a holder and a `self` link, under the patient's
id, for each Telegram patient, without a number.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Patient
from clinic.patients.app.family import HOLDER_PHONE, PERSON_PHONE
from clinic.patients.app.phone_index import PhoneIndex
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.patients.jobs import BackfillCounts, _batch, _pending, backfill_account_holders
from clinic.services.patients import PatientService, PhoneCheck, RegistrationOutcome
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import TENANT_1_ID, current_tenant

from .factories import fictional_phone, make_patient
from .patient_doubles import local_crypto


async def test_the_backfill_seals_every_number_and_completes_one_holder_per_patient(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    telegram_phone, walk_in_phone, taken_phone = fictional_phone(), fictional_phone(), fictional_phone()
    async with session_factory() as session, session.begin():
        on_telegram = await make_patient(session, phone=telegram_phone, telegram_user_id=7_001)
        walk_in = await make_patient(session, phone=walk_in_phone)
        signed_in_first = await make_patient(session, phone=taken_phone)
        deleted = await make_patient(session, name="Deleted patient")
        deleted.phone, deleted.deleted_at = None, datetime.now(UTC)
        session.add(AccountHolder(id=on_telegram.id, telegram_user_id=7_001, preferred_channel="telegram"))
        await session.flush()
        session.add(
            FamilyLink(id=on_telegram.id, account_holder_id=on_telegram.id, patient_id=on_telegram.id,
                       relationship="self")
        )  # fmt: skip
    crypto = local_crypto()
    keys = await crypto.keys(current_tenant())
    # The web sign-in of P8 made a holder of its own for this number before the job ran.
    web_holder = uuid.uuid7()
    async with session_factory() as session, session.begin():
        sealed, index = (
            keys.seal(HOLDER_PHONE, web_holder, taken_phone),
            keys.blind_index("phone", taken_phone),
        )
        session.add(
            AccountHolder(id=web_holder, phone_ct=sealed.ciphertext, phone_bidx=index.value,
                          phone_last4=taken_phone[-4:], enc_key_version=sealed.key_version,
                          bidx_key_version=index.key_version)
        )  # fmt: skip

    first = await backfill_account_holders(session_factory, crypto, [TENANT_1_ID], batch_size=2)

    assert first == BackfillCounts(
        tenants=1, patients_sealed=3, holders_completed=1, holders_created=1, numbers_taken=1
    )
    async with session_factory() as session:
        for patient, phone in ((on_telegram, telegram_phone), (walk_in, walk_in_phone)):
            holder = await session.get_one(AccountHolder, patient.id)
            assert holder.phone_ct is not None
            assert phone.encode() not in holder.phone_ct
            assert keys.open_text(HOLDER_PHONE, holder.id, holder.phone_ct) == phone
            assert holder.phone_last4 == phone[-4:]
            found = await session.scalar(
                select(AccountHolder.id).where(
                    AccountHolder.phone_bidx.in_(keys.blind_index_candidates("phone", phone))
                )
            )
            assert found == patient.id
            links = (
                await session.scalars(
                    select(FamilyLink).where(
                        FamilyLink.patient_id == patient.id, FamilyLink.status == "active"
                    )
                )
            ).all()
            assert [(link.account_holder_id, link.relationship) for link in links] == [(patient.id, "self")]
        for patient, phone in (
            (on_telegram, telegram_phone), (walk_in, walk_in_phone), (signed_in_first, taken_phone)
        ):  # fmt: skip
            row = await session.get_one(Patient, patient.id, populate_existing=True)
            assert row.phone_ct is not None
            assert keys.open_text(PERSON_PHONE, row.id, row.phone_ct) == phone
            assert row.phone_bidx in keys.blind_index_candidates("phone", phone)
        # The number belongs to the web holder: no second holder, and the person waits for the desk.
        assert await session.get(AccountHolder, signed_in_first.id) is None
        assert await session.get(AccountHolder, deleted.id) is None
        holders = await session.scalar(select(func.count()).select_from(AccountHolder))
        assert holders == 3

    again = await backfill_account_holders(session_factory, crypto, [TENANT_1_ID], batch_size=2)

    assert again == BackfillCounts(tenants=1, numbers_taken=1)


async def test_a_patient_erased_after_the_batch_read_them_gets_no_holder_and_no_seal(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session, session.begin():
        walk_in = await make_patient(session, phone=fictional_phone())
    keys = await local_crypto().keys(current_tenant())
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        rows = await _pending(uow.session, None, 10)
        assert [row.id for row in rows] == [walk_in.id]
        # The batch holds the row lock that delete_patient takes: an erasure waits for the batch.
        async with session_factory() as other, other.begin():
            with pytest.raises(DBAPIError) as waited:
                await other.execute(
                    select(Patient.id)
                    .where(Patient.id == walk_in.id)
                    .with_for_update(key_share=True, nowait=True)
                )
            assert getattr(waited.value.orig, "sqlstate", None) == "55P03"  # lock_not_available
        # And were the erasure to land between the read and the writes, nothing is written for the person.
        await uow.session.execute(
            update(Patient)
            .where(Patient.id == walk_in.id)
            .values(phone=None, full_name="Deleted patient", deleted_at=func.now())
        )
        counts = await _batch(uow.session, keys, rows)
    assert (counts.patients_sealed, counts.holders_created) == (0, 0)
    async with session_factory() as session:
        assert await session.get(AccountHolder, walk_in.id) is None
        row = await session.get_one(Patient, walk_in.id)
        assert row.phone_ct is None


async def test_a_phase1_registration_seals_the_number_and_is_found_again_by_its_blind_index(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    crypto = local_crypto()
    service = PatientService(session_factory, PhoneIndex(crypto))
    phone = fictional_phone()
    registered = await service.register_from_telegram(
        telegram_user_id=7_101, phone=phone, full_name="Asha Rao", consented_at=datetime.now(UTC)
    )
    assert registered.outcome is RegistrationOutcome.REGISTERED
    assert registered.patient is not None
    keys = await crypto.keys(current_tenant())
    async with session_factory() as session, session.begin():
        row = await session.get_one(Patient, registered.patient.id)
        assert row.phone_ct is not None
        assert keys.open_text(PERSON_PHONE, row.id, row.phone_ct) == phone
        row.phone = None  # only the sealed copy is left, as after the contract revision
    assert await service.check_phone(phone, telegram_user_id=7_102) is PhoneCheck.LINKED_ELSEWHERE
    assert await service.check_phone(fictional_phone(), telegram_user_id=7_102) is PhoneCheck.AVAILABLE


async def test_a_registration_links_a_record_found_by_its_sealed_copy_and_restores_its_number(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Security review of fcf2788: a walk-in whose plaintext number is empty (only the sealed copy holds it)
    is linked to the Telegram user, and gets the number back where Phase 1 reads it."""
    crypto = local_crypto()
    keys = await crypto.keys(current_tenant())
    phone = fictional_phone()
    async with session_factory() as session, session.begin():
        walk_in = await make_patient(session, phone=phone)
        PhoneIndex.seal(keys, walk_in)
        walk_in.phone = None
    registered = await PatientService(session_factory, PhoneIndex(crypto)).register_from_telegram(
        telegram_user_id=7_201, phone=phone, full_name="Asha Rao", consented_at=datetime.now(UTC)
    )
    assert registered.outcome is RegistrationOutcome.LINKED_WALK_IN
    assert registered.patient is not None
    assert (registered.patient.id, registered.patient.phone) == (walk_in.id, phone)
    async with session_factory() as session:
        row = await session.get_one(Patient, walk_in.id)
        assert (row.phone, row.telegram_user_id) == (phone, 7_201)


async def test_a_number_another_record_group_holds_registers_like_a_new_number_and_leaves_that_record(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Security review of f7bac08: the plaintext column is unique across the tenant, so a number held by a
    record of group B must neither fail the bot's registration in group A nor show that B has it."""
    crypto = local_crypto()
    held, fresh = fictional_phone(), fictional_phone()
    async with session_factory() as session, session.begin():
        theirs = await make_patient(session, phone=held, name="Kamla Rao")
        theirs.record_group = "kor_llp"
    service = PatientService(session_factory, PhoneIndex(crypto))
    before = await service.check_phone(held, telegram_user_id=7_301)

    results = [
        await service.register_from_telegram(
            telegram_user_id=user, phone=number, full_name="Asha Rao", consented_at=datetime.now(UTC)
        )
        for user, number in ((7_301, held), (7_302, fresh))
    ]

    assert before is PhoneCheck.AVAILABLE
    assert [(r.outcome, r.patient.phone if r.patient else None) for r in results] == [
        (RegistrationOutcome.REGISTERED, held),
        (RegistrationOutcome.REGISTERED, fresh),
    ]
    keys = await crypto.keys(current_tenant())
    async with session_factory() as session:
        mine = await session.scalar(select(Patient).where(Patient.telegram_user_id == 7_301))
        assert mine is not None
        assert (mine.phone, mine.record_group, mine.phone_ct is not None) == (None, "default", True)
        assert keys.open_text(PERSON_PHONE, mine.id, mine.phone_ct or b"") == held
        untouched = await session.get_one(Patient, theirs.id)
        assert (untouched.phone, untouched.telegram_user_id, untouched.version) == (held, None, 1)
