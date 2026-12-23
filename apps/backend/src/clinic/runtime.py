"""Composition root: builds the long-lived objects each process needs from Settings."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.agent.llm import GeminiLLM
from clinic.agent.loop import AgentLoop, db_audit_writer
from clinic.agent.memory import ConversationMemory
from clinic.agent.prompt import ACTIVE_PROMPT
from clinic.agent.tools import AgentServices, build_registry
from clinic.assistant.prompts.routing import RoutingTable, load_routing
from clinic.config import DbTarget, Settings
from clinic.conversation.service import ConversationService
from clinic.db.session import make_engine, make_session_factory
from clinic.org.app.directory import listed_doctor, patient_roster
from clinic.patients.app.phone_index import PhoneIndex
from clinic.services.alerts import AlertService
from clinic.services.availability import AvailabilityService, Listing
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.doctors import DoctorService
from clinic.services.faq import FaqService
from clinic.services.handoff import HandoffService
from clinic.services.patients import PatientService
from clinic.shared.crypto import build_crypto
from clinic.shared.db import install_context_guard


@dataclass(frozen=True)
class BotRuntime:
    engine: AsyncEngine
    conversation: ConversationService
    session_factory: async_sessionmaker[AsyncSession]
    clinic_settings: ClinicSettingsService
    routing: RoutingTable

    async def close(self) -> None:
        await self.engine.dispose()


def build_bot_runtime(settings: Settings) -> BotRuntime:
    routing = load_routing(timeout_override=settings.llm_timeout_seconds)
    routing.require_turn_budget(settings.agent_turn_budget_seconds)
    tools = build_registry()
    ACTIVE_PROMPT.require_tools(tools.specs)
    engine = make_engine(DbTarget.app(settings), settings)
    install_context_guard(engine)
    session_factory = make_session_factory(engine)
    agent = AgentLoop(
        GeminiLLM(settings.gemini_api_key),
        tools,
        db_audit_writer(session_factory),
        routing=routing,
        budget_seconds=settings.agent_turn_budget_seconds,  # each call is still capped by its route's limit
    )
    clinic_settings = ClinicSettingsService(session_factory)
    # The bot is a patient channel too: it names and books only the doctors the directory lists, at live
    # branches, the booking made on Confirm included (same rules as the assistant's wiring).
    listing = Listing(doctors=listed_doctor(), rosters=patient_roster())
    services = AgentServices(
        doctors=DoctorService(session_factory, listing=listing),
        availability=AvailabilityService(session_factory, clinic_settings, listing=listing),
        booking=BookingService(session_factory, clinic_settings, listing=listing),
        alerts=AlertService(session_factory),
        faq=FaqService(session_factory),
        handoff=HandoffService(session_factory),
    )
    conversation = ConversationService(
        patients=PatientService(
            session_factory, PhoneIndex(build_crypto(settings, session_factory, settings.db_platform_schema))
        ),
        settings=clinic_settings,
        agent=agent,
        memory=ConversationMemory(),
        services=services,
    )
    return BotRuntime(
        engine=engine,
        routing=routing,
        conversation=conversation,
        session_factory=session_factory,
        clinic_settings=clinic_settings,
    )
