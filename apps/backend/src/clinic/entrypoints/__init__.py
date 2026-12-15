"""Process entrypoints (backend LLD 6.8, ADR-201): one image, one command per process.

    python -m clinic.entrypoints.api        staff API (uvicorn, the Phase 1 app factory)
    python -m clinic.entrypoints.gateway    inbound webhooks on the hooks host
    python -m clinic.entrypoints.worker     outbox relay and queue consumers (--queues <list>)
    python -m clinic.entrypoints.scheduler  leader-elected schedules
    python -m clinic.entrypoints.migrate    pre-deploy Alembic upgrade as the migrator role

Each one validates its own settings class at start and exits non-zero on a missing or malformed value
(LLD 6.11). The voice agent (`clinic.entrypoints.voice_agent`) comes with E11.
"""
