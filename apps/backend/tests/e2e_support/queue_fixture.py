"""Waiting OPD tokens for new synthetic patients, and a synthetic doctor for a break (E13-S03 browser pass).

    uv run python -m tests.e2e_support.queue_fixture --count 2

Picks the first two active doctors (by name) at the main branch whose roster has a session there today, as
a transfer needs. The `count` patients each get a walk-in token in the first doctor's queue from the queue's
own `issue_token`, so the tokens take the day's next labels and sequence numbers under the branch lock. The
break doctor is a new marked doctor at the main branch with no hours: Pause and Resume act on it, so no real
doctor's queue stops, and clean-up deletes it with its breaks. The patients have fictional phones and no
Telegram link, so a transfer finds nobody to message. Prints {"branch_id", "from_doctor", "to_doctor",
"break_doctor", "patients": [...], "tokens": [{id, label, patient_id}]}.

With `--called-room ROOM` (E13-S04 browser pass) the first token is marked called now in that room, as Call
next would leave it, without calling a real doctor's queue or messaging anyone; a waiting-hall screen for
ROOM shows it.

A token's history (queue_events) is append-only, so clean-up cancels these tokens instead of deleting them.
"""

import argparse
import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Doctor
from clinic.org.infra.models import DoctorBranch
from clinic.scheduling.app.queue import issue_token
from clinic.scheduling.app.queue_moves import _open_on
from clinic.scheduling.infra.models import QueueToken
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.db import tenant_session
from clinic.shared.tenancy import TENANT_1_MAIN_BRANCH_ID
from tests.e2e_support.common import (
    MARKER,
    Fixture,
    FixtureError,
    describe_doctor,
    describe_patient,
    new_patient,
    random_letters,
    run,
)


def _arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--count", type=int, default=2, choices=range(1, 6))
    parser.add_argument("--called-room", default=None)
    return parser.parse_args(argv)


def fixture(args: argparse.Namespace) -> Fixture:
    async def create(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
        branch_id = TENANT_1_MAIN_BRANCH_ID
        branch = await ClinicSettingsService(session_factory).get(branch_id)
        now = datetime.now(UTC)
        today = now.astimezone(branch.tz).date()
        async with tenant_session(session_factory) as session:
            at_branch = await session.scalars(
                select(Doctor)
                .join(DoctorBranch, DoctorBranch.doctor_id == Doctor.id)
                .where(
                    Doctor.active.is_(True),
                    DoctorBranch.branch_id == branch_id,
                    DoctorBranch.status == "active",
                )
                .order_by(Doctor.name)
            )
            in_today = [
                doctor for doctor in at_branch.all() if await _open_on(session, doctor.id, branch_id, today)
            ]
            if len(in_today) < 2:
                raise FixtureError(
                    f"a transfer needs two active doctors with a session at the branch on {today}"
                )
            from_doctor, to_doctor = in_today[0], in_today[1]

            break_doctor = Doctor(
                name=f"{MARKER}Queue Doctor {random_letters()}", specialty="General Physician"
            )
            session.add(break_doctor)
            await session.flush()
            session.add(DoctorBranch(doctor_id=break_doctor.id, branch_id=branch_id))

            patients, tokens = [], []
            for _ in range(args.count):
                patient = await new_patient(session, "Queue", now)
                token, _new = await issue_token(
                    session,
                    branch_id=branch_id,
                    doctor_id=from_doctor.id,
                    department_id=None,
                    patient_id=patient.id,
                    appointment_id=None,
                    actor=None,
                    now=now,
                    branch=branch,
                )
                patients.append(describe_patient(patient))
                tokens.append({"id": token.id, "label": token.token_label, "patient_id": patient.id})
            if args.called_room is not None:
                first = await session.get(QueueToken, tokens[0]["id"])
                if first is None:
                    raise FixtureError("the first token was not stored")
                first.status, first.called_at, first.room = "called", now, args.called_room
            await session.flush()
            return {
                "branch_id": branch_id,
                "from_doctor": describe_doctor(from_doctor),
                "to_doctor": describe_doctor(to_doctor),
                "break_doctor": describe_doctor(break_doctor),
                "patients": patients,
                "tokens": tokens,
            }

    return create


if __name__ == "__main__":
    sys.exit(run(fixture(_arguments(sys.argv[1:]))))
