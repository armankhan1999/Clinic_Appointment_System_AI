"""`backfill_account_holders` against the real schema, as the runtime role under row-level security
(E06-S01-T03): every qualifying Phase 1 patient ends with exactly one holder and one active `self` link
(E06-S01-AC1), and every number is stored sealed, found only by its blind index (E06-S01-AC4).

Revision 0013's SQL half is reproduced as it leaves the rows: a holder and a `self` link, under the patient's
id, for each Telegram patient, without a number.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Patient
from clinic.patients.app.family import HOLDER_PHONE, PERSON_PHONE
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.patients.jobs import BackfillCounts, backfill_account_holders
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
