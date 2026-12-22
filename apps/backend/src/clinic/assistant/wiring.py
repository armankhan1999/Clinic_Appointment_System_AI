"""The assistant's objects for each process (backend LLD 9; ADR-213).

The API gets the staff side: settings, the AI switch, usage and reply drafts. The worker gets the chat turn
runner (`assistant.app.turns`). Each process builds one gate, one meter and one model gateway; the redactor
loads its language model on first use, so a process that never calls a model never loads it.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.assistant.app.admin import AssistantAdmin
from clinic.assistant.app.drafts import ReplyDrafts
from clinic.assistant.app.gate import TenantAiGate
from clinic.assistant.app.metering import AiUsageMeter
from clinic.assistant.app.tasks import GuardedAiTasks
from clinic.assistant.guards.redaction import Redactor
from clinic.assistant.infra.ai_state import SqlAiStateStore
from clinic.assistant.infra.presidio import build_redactor
from clinic.assistant.infra.vertex import GeminiGateway, build_model_gateway
from clinic.assistant.prompts.routing import load_routing
from clinic.config import AppRoleSettings
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.infra.entitlements import SqlEntitlementStore
from clinic.services.availability import utc_now
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.crypto import Crypto
from clinic.shared.ports import AuditWriter

type Closer = Callable[[], Coroutine[Any, Any, None]]


@dataclass(frozen=True, slots=True)
class ModelServices:
    """What every model call of a process goes through."""

    gateway: GeminiGateway | None
    gate: TenantAiGate
    meter: AiUsageMeter
    tasks: GuardedAiTasks
    redactor: Callable[[], Redactor]
    closers: tuple[Closer, ...]


def model_services(
    settings: AppRoleSettings,
    sessions: async_sessionmaker[AsyncSession],
    api_key: SecretStr | None,
    *,
    timeout_override: float | None = None,
) -> ModelServices:
    gateway = build_model_gateway(settings.env, api_key)
    gate = TenantAiGate(SqlAiStateStore(sessions, settings.db_platform_schema))
    meter = AiUsageMeter(gate)
    redactor = functools.cache(
        lambda: build_redactor(settings.redaction_spacy_model, max_chars=settings.redaction_max_chars)
    )
    routing = load_routing(timeout_override=timeout_override)
    tasks = GuardedAiTasks(sessions, gateway, gate, redactor, meter, routing)
    closers: tuple[Closer, ...] = (gateway.aclose,) if gateway is not None else ()
    return ModelServices(gateway, gate, meter, tasks, redactor, closers)


@dataclass(frozen=True, slots=True)
class StaffAssistant:
    admin: AssistantAdmin
    drafts: ReplyDrafts
    closers: tuple[Closer, ...]


def staff_assistant(
    settings: AppRoleSettings,
    sessions: async_sessionmaker[AsyncSession],
    crypto: Crypto,
    audit: AuditWriter,
    api_key: SecretStr | None,
    *,
    step_up_max_age: timedelta,
    timeout_override: float | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> StaffAssistant:
    models = model_services(settings, sessions, api_key, timeout_override=timeout_override)
    entitlements = Entitlements(SqlEntitlementStore(sessions, settings.db_platform_schema))
    admin = AssistantAdmin(
        sessions,
        audit,
        entitlements,
        models.gate,
        settings.db_platform_schema,
        step_up_max_age=step_up_max_age,
        clock=clock,
    )
    drafts = ReplyDrafts(sessions, crypto, audit, models.tasks, ClinicSettingsService(sessions), clock=clock)
    return StaffAssistant(admin, drafts, models.closers)
