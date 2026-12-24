"""The assistant's objects for each process (backend LLD 9; ADR-213).

The API gets the staff side: settings, the AI switch, usage, reply drafts and approved answers. The worker
gets the chat turn runner (`assistant.app.turns`). Each process builds one gate, one meter and one model
gateway; the redactor loads its language model on first use, so a process that never calls a model never
loads it.
"""

from __future__ import annotations

import functools
import secrets
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.agent.tools import AgentServices, ToolRegistry, build_registry
from clinic.assistant.app.admin import AssistantAdmin
from clinic.assistant.app.drafts import ReplyDrafts
from clinic.assistant.app.gate import TenantAiGate
from clinic.assistant.app.metering import AiUsageMeter
from clinic.assistant.app.phrase_cases import SettingsChanged
from clinic.assistant.app.privacy import ChatPrivacy
from clinic.assistant.app.tasks import GuardedAiTasks
from clinic.assistant.app.translation import draft_translation
from clinic.assistant.app.turns import TURN_BUDGET_S, TurnRunner
from clinic.assistant.contracts import AiGate, AiTasks, Embedder, ModelGateway
from clinic.assistant.domain.settings import section_of
from clinic.assistant.graph.nodes import TEXTS
from clinic.assistant.graph.subgraphs import SUBGRAPHS, Route, entitled_routes
from clinic.assistant.graph.supervisor import build_graph
from clinic.assistant.guards.emergency import EMERGENCY_KEY, NATIONAL_NUMBERS, emergency_texts
from clinic.assistant.guards.redaction import Redactor
from clinic.assistant.infra.ai_state import SqlAiStateStore
from clinic.assistant.infra.checkpointer import build_checkpointer
from clinic.assistant.infra.presidio import TenantPatterns, build_redactor
from clinic.assistant.infra.prompt_cohorts import PromptCohorts
from clinic.assistant.infra.prompt_versions import PromptVersionIds
from clinic.assistant.infra.routing_cohorts import RoutingCohorts
from clinic.assistant.infra.vertex import build_model_gateway
from clinic.assistant.prompts.registry import hashes, load_prompt
from clinic.assistant.prompts.routing import RoutingTable, load_routing
from clinic.assistant.tools.knowledge import SEARCH_KNOWLEDGE
from clinic.assistant.tools.org import GET_FEE, LIST_DOCTORS, ListedDoctors, VisitFees
from clinic.channels.app.outbound import Outbound
from clinic.compliance.app.rights import RightsRequests
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.compliance.infra.consents import SqlConsents
from clinic.config import AppRoleSettings
from clinic.db.models import ClinicSettings
from clinic.knowledge.app.answers import AnswerApprovals
from clinic.knowledge.app.documents import Documents
from clinic.knowledge.app.retrieval import KnowledgeSearch
from clinic.org.app.directory import Directory, listed_doctor, patient_roster
from clinic.org.app.fee_master import FeeMaster
from clinic.patients.app.registry import Registry
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.app.texts import Catalogue, Drafter, FixedTexts
from clinic.platform.infra.entitlements import SqlEntitlementStore
from clinic.scheduling.app.availability import Availability
from clinic.scheduling.contracts import last_completed_visit
from clinic.services.alerts import AlertService
from clinic.services.availability import AvailabilityService, Listing, utc_now
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.doctors import DoctorService
from clinic.services.faq import FaqService
from clinic.services.handoff import HandoffService
from clinic.shared.api.pagination import Cursors
from clinic.shared.crypto import Crypto
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.ports import AuditEntry, AuditWriter

type Closer = Callable[[], Coroutine[Any, Any, None]]


# The chat reuses the evaluated Phase 1 booking prompt and its eight tools until the Phase 2 routes ship.
CHAT_PROMPT: Final = ("booking", 2)
KNOWLEDGE_PROMPT: Final = ("knowledge", 1)


@dataclass(frozen=True, slots=True)
class ModelServices:
    """What every model call of a process goes through."""

    gateway: ModelGateway | None
    embedder: Embedder | None
    gate: AiGate
    meter: AiUsageMeter
    tasks: GuardedAiTasks
    redactor: Callable[[], Redactor]
    routing: RoutingTable
    patterns: TenantPatterns
    closers: tuple[Closer, ...]
    # The routing version per tenant cohort (P6-S02-T03); without it every tenant uses `routing`.
    cohorts: RoutingCohorts | None = None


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
    cohorts = RoutingCohorts(settings.db_platform_schema, routing, turn_budget_s=TURN_BUDGET_S)
    patterns = TenantPatterns()
    tasks = GuardedAiTasks(sessions, gateway, gate, redactor, meter, routing, patterns, cohorts=cohorts)
    closers: tuple[Closer, ...] = (gateway.aclose,) if gateway is not None else ()
    return ModelServices(gateway, gateway, gate, meter, tasks, redactor, routing, patterns, closers, cohorts)


@dataclass(frozen=True, slots=True)
class StaffAssistant:
    admin: AssistantAdmin
    drafts: ReplyDrafts
    answers: AnswerApprovals
    texts: FixedTexts
    documents: Documents
    closers: tuple[Closer, ...]
    tasks: AiTasks  # the guarded chain for other contexts' staff drafts, such as doctor bios (E09-S05)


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
    answers = AnswerApprovals(sessions, audit, clock=clock)
    texts = FixedTexts(
        sessions, audit, fixed_text_catalogue(), _drafter(models.tasks), assistant_languages, clock=clock
    )
    documents = Documents(sessions, audit, clock=clock)
    return StaffAssistant(admin, drafts, answers, texts, documents, models.closers, models.tasks)


def fixed_text_catalogue() -> Catalogue:
    """The product's approved fixed texts that a hospital may word its own way (E10-S05-T02)."""
    emergency = emergency_texts()
    return Catalogue(
        {locale: {**texts, EMERGENCY_KEY: emergency[locale]} for locale, texts in TEXTS.items()},
        required_numbers={EMERGENCY_KEY: NATIONAL_NUMBERS},
    )


def _drafter(tasks: AiTasks) -> Drafter:
    async def draft(english: str, locale: str) -> str | None:
        return await draft_translation(tasks, english, locale)

    return draft


async def assistant_languages(uow: UnitOfWork) -> tuple[str, ...]:
    """The languages the hospital's assistant replies in (E10-S12 settings)."""
    row = await uow.session.scalar(select(ClinicSettings))
    return tuple(section_of(row.settings_doc if row else {}).languages)


def plan_routes(entitlements: Entitlements) -> Callable[[], Coroutine[Any, Any, frozenset[Route]]]:
    """The subgraphs of the tenant in context, from its plan switches (cached up to 60 s)."""

    async def routes() -> frozenset[Route]:
        return entitled_routes(await entitlements.enabled())

    return routes


class StatelessAuditWriter:
    """The worker's audit rows: actions with arguments but no before or after state. State hashes are keyed
    with the API's secret, which the worker does not hold, so a row with state is refused, not hashed."""

    def __init__(self) -> None:
        self._rows = SqlAuditWriter(secrets.token_bytes(32))  # never used: no state reaches it

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        if entry.before is not None or entry.after is not None:
            raise ValueError(f"{entry.action}: the worker audits actions without state")
        self._rows.write(session, entry)


def chat_registry() -> ToolRegistry:
    """The chat's tools: Phase 1's, with list_doctors reading the published directory, and the knowledge
    subgraph's two."""
    kept = (spec for spec in build_registry().specs if spec.name != LIST_DOCTORS.name)
    return ToolRegistry([*kept, LIST_DOCTORS, SEARCH_KNOWLEDGE, GET_FEE])


@dataclass(frozen=True, slots=True)
class ChatAssistant:
    turns: TurnRunner
    settings_changed: SettingsChanged
    closers: tuple[Closer, ...]


def chat_assistant(
    settings: AppRoleSettings,
    sessions: async_sessionmaker[AsyncSession],
    crypto: Crypto,
    outbound: Outbound,
    api_key: SecretStr | None,
    agent_state_password: SecretStr | None,
    *,
    timeout_override: float | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> ChatAssistant:
    """The patient chat assistant of the worker's agent-turns queue (E10-S01-T05)."""
    models = model_services(settings, sessions, api_key, timeout_override=timeout_override)
    checkpoints = build_checkpointer(settings, agent_state_password, schema=settings.db_agent_state_schema)
    phase1 = build_registry()
    prompt = load_prompt(CHAT_PROMPT[0], CHAT_PROMPT[1])
    prompt.require_tools(phase1.specs)
    registry = chat_registry()
    knowledge_prompt = load_prompt(*KNOWLEDGE_PROMPT)
    knowledge_prompt.require_tools(s for s in registry.specs if s.name in SUBGRAPHS["knowledge"].tools)
    clinic_settings = ClinicSettingsService(sessions)
    fee_master = FeeMaster(last_visit=last_completed_visit)
    directory = Directory(
        sessions,
        clinic_settings,
        fee_master,
        Availability(sessions, clinic_settings, clock=clock).next_free,
        # The tool reads the first page only, so no cursor leaves this process.
        Cursors(secrets.token_bytes(32), "assistant-doctors"),
    )
    # Patients book only listed doctors at live branches: every slot check, the one in the booking's
    # transaction on Confirm too, applies the directory's rules.
    listing = Listing(doctors=listed_doctor(), rosters=patient_roster())
    services = AgentServices(
        doctors=DoctorService(sessions),
        availability=AvailabilityService(sessions, clinic_settings, listing=listing),
        booking=BookingService(sessions, clinic_settings, listing=listing),
        alerts=AlertService(sessions),
        faq=FaqService(sessions),
        handoff=HandoffService(sessions),
        knowledge=KnowledgeSearch(sessions, models.embedder, models.meter),
        fees=VisitFees(sessions, fee_master, clinic_settings),
        directory=ListedDoctors(directory),
    )
    audit = StatelessAuditWriter()
    turns = TurnRunner(
        crypto,
        audit,
        outbound,
        clinic_settings,
        models,
        build_graph(checkpoints.saver),
        services,
        registry,
        prompt,
        clock=clock,
        routes=plan_routes(Entitlements(SqlEntitlementStore(sessions, settings.db_platform_schema))),
        route_prompts={"knowledge": knowledge_prompt},
        prompt_ids=PromptVersionIds(
            settings.db_platform_schema,
            {
                (p.key, p.version): hashes(p.key, p.version, registry.specs)[1]
                for p in (prompt, knowledge_prompt)
            },
        ),
        cohorts=PromptCohorts(settings.db_platform_schema, registry.specs),
        privacy=ChatPrivacy(
            crypto, SqlConsents(), RightsRequests(sessions, audit, clock=clock), audit, Registry()
        ),
    )
    # The turns' settings cache is dropped on tenant.settings_changed, so the next message reads the change.
    changed = SettingsChanged(crypto, (clinic_settings,))
    return ChatAssistant(turns, changed, models.closers + checkpoints.closers)
