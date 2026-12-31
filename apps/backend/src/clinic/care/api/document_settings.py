"""Staff endpoints of the documents settings: the result hold list and partner pharmacies (E15-S11-T02;
backend LLD 7.3 api-care). Document settings and the on-call doctor are branch settings (platform API).

Every route names its permission and the use case checks it again with the caller's reach. Creating writes
take an Idempotency-Key; a pharmacy change takes If-Match.
"""

import re
import uuid
from datetime import datetime
from typing import Annotated, Final, Literal, Self

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from clinic.care.app.document_settings import (
    DocumentSettings,
    HoldRuleView,
    PharmacyFields,
    PharmacyView,
)
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.domain.branch import e164
from clinic.platform.domain.texts import has_hidden_characters
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, Instant, RequestBody

router = APIRouter(tags=["care"], route_class=StrictRoute)

FEATURE: Final = "F15"
_EMAIL: Final = re.compile(r"[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{1,60}")

SettingsReader = Annotated[StaffPrincipal, requires(Permission.SETTINGS_READ)]
HoldListReader = Annotated[StaffPrincipal, requires(Permission.SETTINGS_READ, Permission.REPORTS_HOLD)]
SettingsWriter = Annotated[StaffPrincipal, requires(Permission.SETTINGS_WRITE)]


def document_settings(request: Request) -> DocumentSettings:
    service: DocumentSettings = request.app.state.document_settings
    return service


Settings = Annotated[DocumentSettings, Depends(document_settings)]


def _visible(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text or "\n" in text or has_hidden_characters(text):
        raise ValueError("not_plain_text")
    return text


class HoldRuleIn(RequestBody):
    branch_id: Identifier | None = None  # null: every branch
    match_kind: Literal["test_code", "category"]
    match_value: str = Field(min_length=1, max_length=200)
    notify_role_id: Identifier | None = None

    @field_validator("match_value")
    @classmethod
    def _plain(cls, value: str) -> str:
        return _visible(value) or ""


def _address(channel: str | None, address: str | None) -> str | None:
    """A WhatsApp number in E.164 form (+91...), or an email address in lower case."""
    if address is None or channel is None:
        return address
    if channel == "whatsapp":
        number = e164(address)
        if number is None:
            raise ValueError("Write the WhatsApp number with its country code, such as +91 98765 43210.")
        return number
    text = address.strip().lower()
    if not _EMAIL.fullmatch(text):
        raise ValueError("Enter an email address such as orders@pharmacy.example.")
    return text


class PharmacyIn(RequestBody):
    name: str = Field(min_length=1, max_length=120)
    branch_id: Identifier | None = None  # null: every branch
    delivery_channel: Literal["whatsapp", "email"]
    delivery_address: str = Field(min_length=3, max_length=254)
    whatsapp_opt_in_at: Instant | None = None
    whatsapp_opt_in_evidence: str | None = Field(default=None, min_length=1, max_length=255)

    @field_validator("name", "whatsapp_opt_in_evidence")
    @classmethod
    def _plain(cls, value: str | None) -> str | None:
        return _visible(value)

    @model_validator(mode="after")
    def _normalised(self) -> Self:
        self.delivery_address = _address(self.delivery_channel, self.delivery_address) or ""
        return self


class PharmacyPatch(RequestBody):
    """A field left out keeps its value; null is allowed only where it means something."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    branch_id: Identifier | None = None  # null: every branch
    delivery_channel: Literal["whatsapp", "email"] | None = None
    delivery_address: str | None = Field(default=None, min_length=3, max_length=254)
    whatsapp_opt_in_at: Instant | None = None  # null: the opt-in was withdrawn
    whatsapp_opt_in_evidence: str | None = Field(default=None, min_length=1, max_length=255)
    status: Literal["active", "inactive"] | None = None

    @field_validator("name", "whatsapp_opt_in_evidence")
    @classmethod
    def _plain(cls, value: str | None) -> str | None:
        return _visible(value)

    @field_validator(
        "name", "delivery_channel", "delivery_address", "whatsapp_opt_in_evidence", "status", mode="before"
    )
    @classmethod
    def _refuse_null(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("null_not_allowed", "Leave the field out to keep its value.")
        return value

    @model_validator(mode="after")
    def _together(self) -> Self:
        if (self.delivery_address is None) != (self.delivery_channel is None):
            raise ValueError("Change the channel and the address together.")
        self.delivery_address = _address(self.delivery_channel, self.delivery_address)
        return self


@router.get("/result-hold-rules")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def list_hold_rules(
    principal: HoldListReader, settings: Settings, branch_id: Annotated[uuid.UUID | None, Query()] = None
) -> list[HoldRuleView]:
    return await settings.hold_rules(principal, branch_id)


@router.post("/result-hold-rules", status_code=201)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="W")
async def add_hold_rule(
    body: HoldRuleIn,
    key: IdempotencyKeyHeader,
    response: Response,
    principal: SettingsWriter,
    settings: Settings,
) -> HoldRuleView:
    created = await settings.add_hold_rule(
        principal, body.branch_id, body.match_kind, body.match_value, body.notify_role_id, key
    )
    if created.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return created.rule


@router.delete("/result-hold-rules/{rule_id}", status_code=204)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="natural", rate_limit="W")
async def remove_hold_rule(rule_id: uuid.UUID, principal: SettingsWriter, settings: Settings) -> Response:
    await settings.remove_hold_rule(principal, rule_id)
    return Response(status_code=204)


@router.get("/partner-pharmacies")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def list_pharmacies(principal: SettingsReader, settings: Settings) -> list[PharmacyView]:
    return await settings.pharmacies(principal)


@router.post("/partner-pharmacies", status_code=201)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="W")
async def add_pharmacy(
    body: PharmacyIn,
    key: IdempotencyKeyHeader,
    response: Response,
    principal: SettingsWriter,
    settings: Settings,
) -> PharmacyView:
    fields = PharmacyFields(
        name=body.name,
        branch_id=body.branch_id,
        delivery_channel=body.delivery_channel,
        delivery_address=body.delivery_address,
        whatsapp_opt_in_at=body.whatsapp_opt_in_at,
        whatsapp_opt_in_evidence=body.whatsapp_opt_in_evidence,
    )
    created = await settings.add_pharmacy(principal, fields, key)
    if created.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    response.headers["ETag"] = etag(created.pharmacy.version)
    return created.pharmacy


@router.patch("/partner-pharmacies/{pharmacy_id}")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="natural", rate_limit="W")
async def update_pharmacy(
    pharmacy_id: uuid.UUID,
    body: PharmacyPatch,
    version: ExpectedVersion,
    response: Response,
    principal: SettingsWriter,
    settings: Settings,
) -> PharmacyView:
    named = body.model_fields_set
    opt_in: datetime | None = body.whatsapp_opt_in_at
    fields = PharmacyFields(
        name=body.name,
        branch_id=body.branch_id,
        all_branches="branch_id" in named and body.branch_id is None,
        delivery_channel=body.delivery_channel,
        delivery_address=body.delivery_address,
        whatsapp_opt_in_at=opt_in,
        whatsapp_opt_in_evidence=body.whatsapp_opt_in_evidence,
        clear_opt_in="whatsapp_opt_in_at" in named and opt_in is None,
        status=body.status,
    )
    view = await settings.update_pharmacy(principal, pharmacy_id, fields, version)
    response.headers["ETag"] = etag(view.version)
    return view
