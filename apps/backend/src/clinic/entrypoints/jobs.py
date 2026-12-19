"""The recurring jobs of this release (backend LLD 8.5). The scheduler starts their runs and the worker does
them, so both read this one list; a feature adds its own jobs here.

`timers.fire_due` (clinic.shared.timers) joins the list with the first kind of timer that has a handler: until
then it would only record a run per tenant every minute.
"""

from datetime import time
from typing import Final

from clinic.shared.jobs import Daily, Job, jobs
from clinic.shared.messaging.purge import purge_consumed, purge_outbox
from clinic.shared.timers import purge_ended

JOBS: Final[tuple[Job, ...]] = jobs(
    # At night in the tenant's zone, when the clinics are quiet; ten minutes apart, so they do not compete.
    Job("outbox.purge", Daily(time(2, 0)), "compliance", purge_outbox, role="maintenance"),
    Job("consumed_events.purge", Daily(time(2, 10)), "compliance", purge_consumed, role="maintenance"),
    Job("timers.purge", Daily(time(2, 20)), "compliance", purge_ended, role="maintenance"),
)
