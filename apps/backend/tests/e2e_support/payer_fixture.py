"""A synthetic payer for the cashless insurance browser pass (E20), or switching one off afterwards.

    uv run python -m tests.e2e_support.payer_fixture
    uv run python -m tests.e2e_support.payer_fixture --deactivate <payer id>

Only a finance manager with hospital-wide reach adds payers, and no E2E account can be given that role, so the
payer is made here: a TPA named "Playwright Payer ..." with two documents and one non-payable item. A payer a
case uses cannot be deleted, so the spec switches it off instead. Prints {"id", "name"} or {"deactivated"}.
"""

import argparse
import sys
import uuid
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.estimates.domain.insurance import PayerItem, checklist_doc, non_payables_doc
from clinic.estimates.infra.models import Payer
from clinic.shared.db import tenant_session
from tests.e2e_support.common import MARKER, Fixture, FixtureError, random_letters, run


async def create(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    letters = random_letters(8)
    payer = Payer(
        id=uuid.uuid7(),
        code=f"e2e_{letters.lower()}",  # ck_payers_code: lowercase only
        name=f"{MARKER}Payer {letters}",
        kind="tpa",
        status="active",
        non_payables_doc=non_payables_doc([PayerItem("gloves_and_masks", "Gloves and masks")]),
        checklist_doc=checklist_doc(
            [PayerItem("policy_card", "Policy card"), PayerItem("photo_id", "Photo ID")]
        ),
    )
    async with tenant_session(session_factory) as session:
        session.add(payer)
    return {"id": str(payer.id), "name": payer.name}


def deactivate(payer_id: uuid.UUID) -> Fixture:
    async def switch_off(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
        async with tenant_session(session_factory) as session:
            changed = await session.scalar(
                update(Payer)
                .where(Payer.id == payer_id, Payer.name.startswith(MARKER))
                .values(status="inactive", version=Payer.version + 1)
                .returning(Payer.id)
            )
        if changed is None:
            raise FixtureError(f"no {MARKER.strip()} payer {payer_id}")
        return {"deactivated": str(payer_id)}

    return switch_off


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--deactivate", type=uuid.UUID)
    args = parser.parse_args(sys.argv[1:])
    sys.exit(run(deactivate(args.deactivate) if args.deactivate else create))
