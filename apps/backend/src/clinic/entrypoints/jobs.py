"""The recurring jobs of this release (backend LLD 8.5). The scheduler starts their runs and the worker does
them, so both read this one list; a feature adds its own jobs here.

`timers.fire_due` (clinic.shared.timers) fires the one-off timers whose kind is in TIMER_WORK; the worker
builds it with its own lease (TIMER_LEASE_SECONDS) and also runs `timers.run`. The scheduler only starts the
runs, so JOBS carries the default lease.

The payments jobs (`clinic.payments.jobs`) need the payments services, and the profile-claim job
(`clinic.patients.claim_jobs`) its completion, which the worker connects before it consumes; the scheduler
only starts their runs, so JOBS carries unconnected copies. The rights-request deadline timer
(`clinic.compliance.timers`) mails the DPO, so the worker connects its copy to the mail sender the same way.
"""

from collections.abc import Mapping
from datetime import time
from typing import Final

from clinic.assistant.app.retention import prune_checkpoints
from clinic.channels.app.delivery import release_held
from clinic.channels.app.escalation import EmergencyEscalation
from clinic.channels.app.inbox import HandoffSla
from clinic.compliance.app.audit_chain import JOB_NAME as AUDIT_CHAIN_JOB
from clinic.compliance.app.audit_chain import SWEEP_JOB_NAME as AUDIT_SWEEP_JOB
from clinic.compliance.app.audit_chain import seal as seal_audit_chain
from clinic.compliance.app.audit_chain import sweep as sweep_audit_chain
from clinic.compliance.app.erasure import PROGRESS_JOB as ERASURE_PROGRESS_JOB
from clinic.compliance.app.erasure import redrive as redrive_erasures
from clinic.compliance.app.retention import JOB_NAME as RETENTION_JOB
from clinic.compliance.app.retention import apply_retention
from clinic.compliance.app.rights import TIMER_KIND as RIGHTS_DEADLINE
from clinic.compliance.timers import RightsTimer
from clinic.estimates.app.clock import IrdaiTimer
from clinic.estimates.domain.insurance import DISCHARGE_TIMER, PREAUTH_TIMER
from clinic.org.app.claims_recheck import JOB_NAME as CLAIMS_RECHECK_JOB
from clinic.org.app.claims_recheck import recheck_published
from clinic.patients.app.majority import JOB_NAME as MAJORITY_JOB
from clinic.patients.app.majority import flag_new_adults
from clinic.patients.claim_jobs import ClaimJobs
from clinic.payments.jobs import PaymentJobs
from clinic.services.notifications import queue_due
from clinic.shared.jobs import Daily, Every, Job, OnPlatform, jobs, purge_runs
from clinic.shared.messaging.purge import purge_consumed, purge_outbox
from clinic.shared.timers import Timers, TimerWork, purge_ended


def timer_work(rights: RightsTimer, irdai: IrdaiTimer) -> Mapping[str, TimerWork]:
    """The work of each kind of one-off timer (revision 0004's kinds); a feature adds its own. The IRDAI
    clocks' timers (`clinic.estimates.app.clock`) mail the TPA desk, so the worker connects its copy too."""
    return {
        "handoff_sla": HandoffSla(),
        "emergency_escalation": EmergencyEscalation(),
        RIGHTS_DEADLINE: rights,
        PREAUTH_TIMER: irdai,
        DISCHARGE_TIMER: irdai,
    }


TIMER_WORK: Final[Mapping[str, TimerWork]] = timer_work(RightsTimer(), IrdaiTimer())


def release_jobs(timers: Timers, payments: PaymentJobs, claims: ClaimJobs) -> tuple[Job, ...]:
    """This release's jobs, with `timers.fire_due` from `timers`, the payments jobs from `payments` and the
    profile-claim job from `claims`."""
    return jobs(
        # Retries of clinic notices, and any whose message was lost (P4-S01-T05). They concern appointments
        # that are already booked, so a suspended tenant keeps them (D-72).
        Job("notifications.queue_due", Every(minutes=1), "reminder", queue_due),
        # Phase 2 notices held for quiet hours or an open breaker, and any whose event was lost
        # (P4-S07-AC3).
        Job("notifications.release_held", Every(minutes=1), "reminder", release_held),
        # Published doctor profiles against the banned-claim list in force (E09-S06-AC4).
        Job(CLAIMS_RECHECK_JOB, Daily(time(1, 40)), "patient_facing", recheck_published),
        # Persons consented for as children who have turned 18 (E06-S07-AC3).
        Job(MAJORITY_JOB, Daily(time(1, 30)), "compliance", flag_new_adults),
        # Profile claims whose dispute window ended with no dispute (E06-S06, D-92).
        *claims.jobs,
        # At night in the tenant's zone, when the clinics are quiet; ten minutes apart, so they do not
        # compete.
        Job("outbox.purge", Daily(time(2, 0)), "compliance", purge_outbox, role="maintenance"),
        Job("consumed_events.purge", Daily(time(2, 10)), "compliance", purge_consumed, role="maintenance"),
        Job("timers.purge", Daily(time(2, 20)), "compliance", purge_ended, role="maintenance"),
        Job("job_runs.purge", Daily(time(2, 30)), "compliance", OnPlatform(purge_runs), role="maintenance"),
        # Assistant checkpoints older than 30 days (E10-S08-T05, HLD RET-AI).
        Job("checkpoints.prune", Daily(time(2, 40)), "compliance", prune_checkpoints, role="maintenance"),
        # The DPO's enabled retention rules (E02-S05-AC2). 02:00 is outbox.purge's slot, so 02:50 (the
        # criterion's time is Proposed).
        Job(RETENTION_JOB, Daily(time(2, 50)), "compliance", apply_retention, role="maintenance"),
        # Erasures waiting on a step or a hold, sent on again (E02-S06; backend LLD job table, data LLD 5.3).
        Job(ERASURE_PROGRESS_JOB, Every(minutes=5), "compliance", redrive_erasures, role="maintenance"),
        # The tenant's audit rows into its hash chain, by one sealer at a time (E02-S09-AC1).
        Job(AUDIT_CHAIN_JOB, Every(minutes=1), "compliance", seal_audit_chain, role="maintenance"),
        # Audit rows the per-minute sealer can no longer reach, chained and alerted on before the anchor.
        Job(AUDIT_SWEEP_JOB, Daily(time(0, 15)), "compliance", sweep_audit_chain, role="maintenance"),
        # Payment holds, link cancels, the status poll and gateway tokens (E19).
        *payments.jobs,
        timers.job,
    )


JOBS: Final[tuple[Job, ...]] = release_jobs(Timers(TIMER_WORK), PaymentJobs(), ClaimJobs())
