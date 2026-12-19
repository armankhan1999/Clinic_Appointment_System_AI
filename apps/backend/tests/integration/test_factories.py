"""The test factories themselves: their synthetic rows must not collide with the seed's or with each other."""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Patient

from .factories import make_patient

Factory = async_sessionmaker[AsyncSession]


async def test_two_factory_patients_in_one_process_take_neither_each_others_nor_a_seeded_number(
    session_factory: Factory,
) -> None:
    """The seed numbers patients from +1 202-555-0101; ux_patients_tenant_phone takes each number once."""
    async with session_factory() as session:
        session.add(
            Patient(
                phone="+12025550101",
                full_name="Seeded Patient",
                consent_at=datetime.now(UTC),
                consent_source="staff_verbal",
                registered_via="staff",
            )
        )
        await session.flush()
        first = await make_patient(session)
        second = await make_patient(session)
        await session.commit()
    phones = {first.phone, second.phone}
    assert len(phones) == 2
    assert not any(phone is None or phone.startswith("+1202") for phone in phones)
