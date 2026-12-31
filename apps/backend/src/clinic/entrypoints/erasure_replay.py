"""`python -m clinic.entrypoints.erasure_replay`: re-apply every erasure to a restored database (E02-S06-AC4).

The restore runbook runs it after a restore and before the database serves traffic (data LLD 5.4). For every
tenant it calls `erasure_replay.replay` as clinic_maintenance, under that tenant's context, in one transaction
per tenant. It reads the replay log from LOCAL_OBJECT_DIR (D-69; the audit archive bucket with the S3
adapter). Exits 0 when every entry was replayed, 1 when a tenant or an entry failed (logged by tenant, job id
and error code, never by person), 78 when the settings are incomplete.
"""

import asyncio
import sys
from collections.abc import Sequence

import structlog

from clinic.compliance.app.erasure_replay import Replayed, replay
from clinic.compliance.app.erasure_steps import runners
from clinic.config import DbTarget, WorkerSettings
from clinic.db.session import make_session_factory
from clinic.entrypoints.startup import EXIT_CONFIG, load_settings
from clinic.observability import safe_exception_fields
from clinic.services.availability import utc_now
from clinic.shared.crypto import build_crypto
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork
from clinic.shared.db.due_tenants import scheduled_tenants
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.observability import new_request_id
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

log = structlog.get_logger(__name__)

ACTOR = Actor(kind="system", audit_id="erasure_replay")


async def replay_all(settings: WorkerSettings) -> int:
    store = LocalObjectStore.from_settings(settings)
    app = DbRouter.from_settings(settings, DbTarget.app(settings))
    maintenance = DbRouter.from_settings(settings, DbTarget.worker_maintenance(settings))
    try:
        crypto = build_crypto(
            settings, make_session_factory(app.engine_for(POOLED_ROUTE)), settings.db_platform_schema
        )
        steps = runners(settings.db_agent_state_schema, store)
        failed = 0
        for tenant in await scheduled_tenants(app.engine_for(POOLED_ROUTE), settings.db_platform_schema):
            ctx = TenantContext(
                tenant_id=tenant.tenant_id, actor=ACTOR, source="job", request_id=new_request_id()
            )
            with tenant_scope(ctx):
                try:
                    async with UnitOfWork(maintenance, ctx) as uow:
                        done: Replayed = await replay(
                            uow,
                            crypto,
                            store,
                            steps,
                            state_schema=settings.db_agent_state_schema,
                            now=utc_now(),
                        )
                except Exception as exc:  # this tenant's replay rolled back; the others go on
                    failed += 1
                    log.error("erasure_replay_failed", **safe_exception_fields(exc))
                    continue
            for job_id, code in done.failed.items():
                failed += 1
                log.error("erasure_replay_entry_failed", erasure_job_id=job_id, code=code)
        return 1 if failed else 0
    finally:
        await app.dispose()
        await maintenance.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    del argv  # no options: it replays every tenant of the environment's schemas
    settings = load_settings("erasure_replay", WorkerSettings)
    if settings.local_object_dir is None:
        log.error("erasure_replay_refused", reason="LOCAL_OBJECT_DIR is not set, so there is no replay log")
        return EXIT_CONFIG
    if settings.db_maintenance_password is None:
        log.error("erasure_replay_refused", reason="DB_MAINTENANCE_PASSWORD is not set")
        return EXIT_CONFIG
    log.info("process_started", process="erasure_replay")
    code = asyncio.run(replay_all(settings))
    log.info("process_finished", process="erasure_replay", exit_code=code)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
