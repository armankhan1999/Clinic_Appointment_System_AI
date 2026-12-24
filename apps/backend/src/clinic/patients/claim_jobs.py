"""The profile-claim job (backend LLD 8.5): `profile_claims.complete_due`, every 5 minutes, completes each
pending profile claim whose dispute window has ended (E06-S06, D-92).

Listed with the release's jobs (`clinic.entrypoints.jobs`), which the scheduler and the worker both read. The
scheduler only starts runs; the worker connects the completion (it sends notices) before it consumes.
"""

from datetime import datetime

from clinic.patients.app.claim_window import JOB_NAME, ClaimCompletion
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.jobs import Every, Job


class ClaimJobs:
    def __init__(self) -> None:
        self._completion: ClaimCompletion | None = None

    def connect(self, completion: ClaimCompletion) -> None:
        self._completion = completion

    @property
    def jobs(self) -> tuple[Job, ...]:
        # A window is hours long, so a few minutes late changes nothing; patient-facing, so a suspended
        # tenant's claims wait until it is active again.
        return (Job(JOB_NAME, Every(minutes=5), "patient_facing", self._complete_due),)

    async def _complete_due(self, uow: UnitOfWork, now: datetime) -> int:
        if self._completion is None:
            raise RuntimeError("the claims job was not connected to its completion")
        return await self._completion.complete_due(uow, now)
