"""The recurring jobs of this release (backend LLD 8.5). The scheduler starts their runs and the worker does
them, so both read this one list; a feature adds its own jobs here."""

from typing import Final

from clinic.shared.jobs import Job, jobs

JOBS: Final[tuple[Job, ...]] = jobs()
