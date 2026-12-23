"""The staff API of the assistant (E10-S12-T02, P6-S08-T03, E10-S11-T06, E10-S09-T02; backend LLD 6.x).

Settings, the AI switch and usage belong to the chain admin (`assistant.settings.manage`,
`assistant.usage.read`); reply drafts to staff who may reply in the inbox. Nothing here sends a message: a
draft goes back to the editor, and only the staff reply endpoint of the inbox sends.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from clinic.assistant.app.admin import SettingsPatch, SettingsView, UsageRow
from clinic.assistant.app.drafts import DraftView
from clinic.assistant.domain.settings import Language, Weekday
from clinic.assistant.wiring import StaffAssistant
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.knowledge.api.answers import router as answers_router
from clinic.knowledge.api.documents import router as documents_router
from clinic.platform.api.texts import router as texts_router
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import ClockTime, IsoDate, PlainText, QueryParams, RequestBody

router = APIRouter(tags=["assistant"], route_class=StrictRoute)
# Approved answers (E10-S12-T03) are served with the assistant's staff routes, from its services.
router.include_router(answers_router)
router.include_router(documents_router)
router.include_router(texts_router)

AssistantManager = Annotated[StaffPrincipal, requires(Permission.ASSISTANT_SETTINGS_MANAGE)]
UsageReader = Annotated[StaffPrincipal, requires(Permission.ASSISTANT_USAGE_READ)]
Replier = Annotated[StaffPrincipal, requires(Permission.CONVERSATIONS_REPLY)]

DEFAULT_USAGE_DAYS: Final = 30


def assistant_services(request: Request) -> StaffAssistant:
    services: StaffAssistant = request.app.state.assistant
    return services


Assistant = Annotated[StaffAssistant, Depends(assistant_services)]


class HandoffHoursIn(RequestBody):
    time_zone: str = Field(min_length=1, max_length=64)
    days: list[Weekday] = Field(min_length=1, max_length=7)
    start: ClockTime
    end: ClockTime


class HandoffHoursOut(RequestBody):
    time_zone: str
    days: list[Weekday]
    start: str
    end: str


class SettingsIn(RequestBody):
    enabled: bool | None = None
    languages: list[Language] | None = Field(default=None, min_length=1, max_length=8)
    handoff_hours: HandoffHoursIn | None = None


class SettingsOut(RequestBody):
    enabled: bool
    languages: list[Language]
    handoff_hours: HandoffHoursOut
    # Where the chat's emergency reply sends patients; set in the tenant settings, per branch if needed.
    emergency_number: str
    emergency_phrase_count: int
    version: int


def settings_out(view: SettingsView) -> SettingsOut:
    hours = view.settings.handoff_hours
    return SettingsOut(
        enabled=view.settings.enabled,
        languages=list(view.settings.languages),
        handoff_hours=HandoffHoursOut(
            time_zone=hours.time_zone,
            days=list(hours.days),
            start=hours.start.isoformat(timespec="minutes"),
            end=hours.end.isoformat(timespec="minutes"),
        ),
        emergency_number=view.emergency_number,
        emergency_phrase_count=view.emergency_phrase_count,
        version=view.version,
    )


class SwitchIn(RequestBody):
    ai_enabled: bool
    reason: PlainText | None = Field(default=None, max_length=500)


class SwitchOut(RequestBody):
    ai_enabled: bool


class UsageParams(QueryParams):
    start: IsoDate | None = Field(default=None, alias="from")
    end: IsoDate | None = Field(default=None, alias="to")


class UsageRowOut(RequestBody):
    day: date
    channel: str
    purpose: str
    calls: int
    tokens_in: int
    tokens_out: int
    conversations: int
    cost_paise: int


class UsageOut(RequestBody):
    start: date
    end: date
    rows: list[UsageRowOut]
    # Prices come with the rate cards (E05-S07); until then every row is unpriced and costs 0.
    priced: Literal[False] = False


def usage_row(row: UsageRow) -> UsageRowOut:
    return UsageRowOut(
        day=row.day,
        channel=row.channel,
        purpose=row.purpose,
        calls=row.calls,
        tokens_in=row.tokens_in,
        tokens_out=row.tokens_out,
        conversations=row.conversations,
        cost_paise=row.cost_paise,
    )


class DraftOut(RequestBody):
    id: UUID
    text: str
    status: str


@router.get("/assistant/settings")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_assistant_settings(
    response: Response, principal: AssistantManager, assistant: Assistant
) -> SettingsOut:
    view = await assistant.admin.settings(principal)
    response.headers["ETag"] = etag(view.version)
    return settings_out(view)


@router.patch("/assistant/settings")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def patch_assistant_settings(
    body: SettingsIn,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: AssistantManager,
    assistant: Assistant,
) -> SettingsOut:
    hours = body.handoff_hours
    patch = SettingsPatch(
        enabled=body.enabled,
        languages=tuple(body.languages) if body.languages is not None else None,
        handoff_hours=(hours.time_zone, tuple(hours.days), hours.start, hours.end) if hours else None,
    )
    view = await assistant.admin.update_settings(principal, patch, origin_of(request), version)
    response.headers["ETag"] = etag(view.version)
    return settings_out(view)


@router.get("/assistant/kill-switch")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_ai_switch(principal: AssistantManager, assistant: Assistant) -> SwitchOut:
    return SwitchOut(ai_enabled=(await assistant.admin.switch_state(principal)).ai_enabled)


@router.post("/assistant/kill-switch")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def set_ai_switch(
    body: SwitchIn, request: Request, principal: AssistantManager, assistant: Assistant
) -> SwitchOut:
    view = await assistant.admin.set_switch(principal, body.ai_enabled, body.reason, origin_of(request))
    return SwitchOut(ai_enabled=view.ai_enabled)


@router.get("/assistant/usage")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_ai_usage(
    query: Annotated[UsageParams, Query()], principal: UsageReader, assistant: Assistant
) -> UsageOut:
    end = query.end or datetime.now(UTC).date()
    start = query.start or end - timedelta(days=DEFAULT_USAGE_DAYS - 1)
    rows = await assistant.admin.usage(principal, start, end)
    return UsageOut(start=start, end=end, rows=[usage_row(row) for row in rows])


@router.post("/conversations/{conversation_id}/reply-drafts", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="W")
async def suggest_reply(
    conversation_id: UUID, request: Request, principal: Replier, assistant: Assistant
) -> DraftOut:
    view: DraftView = await assistant.drafts.suggest(principal, conversation_id, origin_of(request))
    return DraftOut(id=view.id, text=view.text, status=view.status)
