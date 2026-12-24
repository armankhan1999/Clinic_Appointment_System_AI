"""The compliance context's timer work (backend LLD 8.5): `rights_request_deadline` (E02-S04-AC3).

Listed in the release's timer work (`clinic.entrypoints.jobs`), which the scheduler and the worker both read.
Only the worker runs a timer, so only its copy is connected to the mail sender; the scheduler's copy names the
kind so that `timers.fire_due` claims it.
"""

from clinic.compliance.app.rights import RightsDeadline
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.timers import Timer


class RightsTimer:
    def __init__(self) -> None:
        self._work: RightsDeadline | None = None

    def connect(self, work: RightsDeadline) -> None:
        self._work = work

    async def __call__(self, timer: Timer, uow: UnitOfWork) -> None:
        if self._work is None:  # the queue retries it, and the lease brings it back to a connected worker
            raise RuntimeError("the rights deadline timer was not connected to its mail")
        await self._work(timer, uow)
