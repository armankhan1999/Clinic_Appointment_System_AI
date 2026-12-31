"""Seals the number of one E2E patient onto its row, as registration does in the dual-write window
(PhoneIndex.seal), so the desk's search by mobile number finds it. Fixture patients are written with the
plaintext number only, which that search does not read. Touches only live patients named with the E2E marker.

    uv run python -m tests.e2e_support.seal_fixture <patient id>
"""

import argparse
import sys
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.config import get_settings
from clinic.db.models import Patient
from clinic.patients.app.phone_index import PhoneIndex
from clinic.shared.crypto import build_crypto
from clinic.shared.db import tenant_session
from clinic.shared.tenancy import current_tenant
from tests.e2e_support.common import MARKER, Fixture, FixtureError, run


def sealing(patient_id: uuid.UUID) -> Fixture:
    async def seal(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
        settings = get_settings()
        crypto = build_crypto(settings, session_factory, settings.db_platform_schema)
        if not crypto.configured:
            raise FixtureError("no wrapping key is configured, so no number can be sealed")
        keys = await crypto.keys(current_tenant())
        async with tenant_session(session_factory) as session:
            patient = await session.scalar(
                select(Patient).where(
                    Patient.id == patient_id,
                    Patient.full_name.startswith(MARKER),
                    Patient.deleted_at.is_(None),
                )
            )
            if patient is None:
                raise FixtureError("no live E2E patient has that id")
            if not PhoneIndex.seal(keys, patient):
                raise FixtureError("the patient's number could not be sealed")
        return {"sealed": str(patient_id)}

    return seal


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("patient_id", type=uuid.UUID)
    sys.exit(run(sealing(parser.parse_args().patient_id)))
