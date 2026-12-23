"""Message templates of a channel account, per purpose and language (E03-S04-T02, T03, AC1, AC3, AC5; backend
LLD 7.3, 10.2).

A template is named after the purpose it serves (`reminder`, `confirmation`, ...), which is how notify()
finds it, and holds one row per language: both versions are stored together as drafts. Every placeholder
`{{n}}` must have a variable name, so a send cannot go out with a hole in it.

- `update`: a draft or rejected version's text and blanks change under If-Match; it is a draft again.
- `submit`: every draft or rejected language of the template goes to Meta, one call each, with no transaction
  open during the calls; each version keeps Meta's template id and state (`submitted`, or at once `approved`
  or `rejected`). A WhatsApp number connected before revision 0033 has no business account id and answers
  CHANNEL_NOT_CONFIGURED until it is connected again.
- `apply_status`: Meta's status webhooks move the version with that Meta id (AC3), with Meta's reason when
  rejected; the inbound processor calls it.

Another tenant's template, or one of an account outside the caller's branches, is 404 with
`security.cross_tenant_denied` logged. Submissions and edits are audited with ids, names and states only.
"""

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, NoReturn

import structlog
from sqlalchemy import select

from clinic.channels.domain.errors import ChannelNotConfigured
from clinic.channels.domain.outbound import PURPOSES, template_variables
from clinic.channels.infra.models import ChannelAccount, MessageTemplate
from clinic.channels.infra.whatsapp.templates import (
    TemplateDraft,
    TemplateStatusChange,
    TemplateSubmitFailed,
    WhatsAppTemplateApi,
    examples_for,
)
from clinic.identity.app.access import Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.services.availability import utc_now
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.crypto import Crypto, Field
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    Conflict,
    FieldProblem,
    NotFound,
    PreconditionFailed,
    ProviderUnavailable,
    ValidationProblem,
)
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

PLACEHOLDER: Final = re.compile(r"\{\{([0-9]{1,2})\}\}")
TEMPLATE_PURPOSES: Final = frozenset(PURPOSES) - {"reply", "staff_reply"}
EDITABLE: Final = ("draft", "rejected")
# The states a Meta status event may move a version out of (E03-S04-AC3).
PROVIDER_STATES: Final = ("submitted", "approved", "paused", "disabled")
CREDENTIALS: Final = Field("channel_accounts", "credentials_ct")
# Meta's reason codes, said plainly for the screen (rejected_reason holds 1 to 500 characters).
REASONS: Final[Mapping[str, str]] = {
    "INCORRECT_CATEGORY": "Meta says the category does not fit the text.",
    "INVALID_FORMAT": "Meta could not read the format of the text or its blanks.",
    "PROMOTIONAL": "Meta found the text promotional for its category.",
    "TAG_CONTENT_MISMATCH": "Meta says the text does not match its category.",
    "ABUSIVE_CONTENT": "Meta found content it does not allow.",
    "SCAM": "Meta flagged the text as a possible scam.",
    "CATEGORY_NOT_AVAILABLE": "This category is not available for the account.",
}


@dataclass(frozen=True, slots=True)
class Version:
    locale: str
    body_text: str
    variables: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TemplateView:
    id: uuid.UUID
    channel_account_id: uuid.UUID
    name: str
    locale: str
    category: str
    body_text: str
    variables: tuple[str, ...]
    approval_status: str
    rejected_reason: str | None
    updated_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class CreatedTemplates:
    items: list[TemplateView]
    replayed: bool


class Templates:
    def __init__(
        self,
        sessions: SessionSource,
        audit: AuditWriter,
        *,
        crypto: Crypto | None = None,
        meta: WhatsAppTemplateApi | None = None,
        clock: Callable[[], datetime] = utc_now,
        security_log: Callable[..., Any] | None = None,
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._crypto = crypto
        self._meta = meta
        self._clock = clock
        self._security_log = security_log or log.warning

    async def list(self, principal: StaffPrincipal, account_id: uuid.UUID | None) -> list[TemplateView]:
        reach = principal.access.authorize(Permission.CHANNELS_READ)
        query = (
            select(MessageTemplate)
            .join(ChannelAccount, ChannelAccount.id == MessageTemplate.channel_account_id)
            .where(within(reach, branch=ChannelAccount.branch_id, department=None))
            .order_by(MessageTemplate.name, MessageTemplate.locale)
            .limit(500)
        )
        if account_id is not None:
            query = query.where(MessageTemplate.channel_account_id == account_id)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            return [_view(row) for row in (await uow.session.scalars(query)).all()]

    async def get(self, principal: StaffPrincipal, template_id: uuid.UUID, origin: Origin) -> TemplateView:
        reach = principal.access.authorize(Permission.CHANNELS_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await uow.session.scalar(
                select(MessageTemplate)
                .join(ChannelAccount, ChannelAccount.id == MessageTemplate.channel_account_id)
                .where(
                    MessageTemplate.id == template_id,
                    within(reach, branch=ChannelAccount.branch_id, department=None),
                )
            )
            if row is None:
                self._denied(principal, origin)
            return _view(row)

    async def create(
        self,
        principal: StaffPrincipal,
        account_id: uuid.UUID,
        name: str,
        category: str,
        versions: Sequence[Version],
        origin: Origin,
        *,
        idempotency_key: str,
    ) -> CreatedTemplates:
        reach = principal.access.authorize(Permission.CHANNELS_MANAGE)
        _check(name, versions)
        actor = f"staff:{principal.user_id}"
        scope = f"{actor}:POST /message-templates"
        body = {
            "account": str(account_id),
            "name": name,
            "category": category,
            "versions": [[v.locale, v.body_text, list(v.variables)] for v in versions],
        }
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            account = await self._account(uow, principal, reach, account_id, origin)
            replay = await claim(uow.session, scope=scope, key=idempotency_key, actor=actor, body=body)
            if replay is not None:
                stored = await uow.session.scalars(
                    select(MessageTemplate).where(
                        MessageTemplate.channel_account_id == account.id, MessageTemplate.name == name
                    )
                )
                return CreatedTemplates([_view(row) for row in stored], replayed=True)
            taken = await uow.session.scalar(
                select(MessageTemplate.locale).where(
                    MessageTemplate.channel_account_id == account.id,
                    MessageTemplate.name == name,
                    MessageTemplate.locale.in_([v.locale for v in versions]),
                )
            )
            if taken is not None:
                raise Conflict(f"This account already has a {name} template in {taken}.")
            rows = [
                MessageTemplate(
                    id=uuid.uuid7(),
                    channel_account_id=account.id,
                    name=name,
                    locale=version.locale,
                    category=category,
                    body_text=version.body_text,
                    variables_doc={
                        "schema_version": 1,
                        "variables": [{"name": variable} for variable in version.variables],
                    },
                )
                for version in versions
            ]
            uow.session.add_all(rows)
            await uow.session.flush()
            for row in rows:
                self._audit.write(
                    uow.session,
                    AuditEntry(
                        action="message_template.created",
                        entity_type="message_template",
                        entity_id=str(row.id),
                        branch_id=account.branch_id,
                        args={"name": name, "locale": row.locale, "category": category},
                        ip=origin.ip,
                        user_agent=origin.user_agent,
                    ),
                )
            await complete(
                uow.session,
                scope=scope,
                key=idempotency_key,
                status=201,
                resource_type="message_template",
                resource_id=rows[0].id,
            )
            for row in rows:
                await uow.session.refresh(row)
            return CreatedTemplates([_view(row) for row in rows], replayed=False)

    async def update(
        self,
        principal: StaffPrincipal,
        template_id: uuid.UUID,
        version: Version,
        origin: Origin,
        expected_version: int,
    ) -> TemplateView:
        reach = principal.access.authorize(Permission.CHANNELS_MANAGE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await self._template(uow, principal, reach, template_id, origin, lock=True)
            _check(row.name, [version])
            if version.locale != row.locale:
                raise ValidationProblem(
                    "Check the template.",
                    [FieldProblem("/locale", "locale_fixed", "A version keeps its language.")],
                )
            if row.version != expected_version:
                raise PreconditionFailed("Someone changed this template. Reload and try again.")
            if row.approval_status not in EDITABLE:
                raise Conflict("Only a draft or a rejected template can be edited.")
            row.body_text = version.body_text
            row.variables_doc = {
                "schema_version": 1,
                "variables": [{"name": variable} for variable in version.variables],
            }
            row.approval_status, row.rejected_reason = "draft", None
            # A late status event for the earlier submission must never approve the edited text: the draft
            # gets a new Meta id when it is submitted again.
            row.provider_template_id, row.last_synced_at = None, None
            row.version += 1
            await uow.session.flush()
            self._record(uow, origin, "message_template.updated", row, None)
            await uow.session.refresh(row)
            return _view(row)

    async def submit(
        self, principal: StaffPrincipal, template_id: uuid.UUID, origin: Origin
    ) -> tuple[TemplateView, ...]:
        """Submits every draft or rejected language of the template; the others are left as they are."""
        reach = principal.access.authorize(Permission.CHANNELS_MANAGE)
        if self._meta is None or self._crypto is None or not self._meta.configured:
            raise ChannelNotConfigured("WhatsApp is not connected for this environment.")
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await self._template(uow, principal, reach, template_id, origin)
            account = await uow.session.get(ChannelAccount, row.channel_account_id)
            if account is None or account.channel != "whatsapp" or account.status != "active":
                raise ChannelNotConfigured("Connect this WhatsApp number before submitting its templates.")
            if account.business_account_id is None or account.credentials_ct is None:
                raise ChannelNotConfigured("Connect this WhatsApp number again before submitting templates.")
            versions = (
                await uow.session.scalars(
                    select(MessageTemplate).where(
                        MessageTemplate.channel_account_id == account.id,
                        MessageTemplate.name == row.name,
                        MessageTemplate.approval_status.in_(EDITABLE),
                    )
                )
            ).all()
            if not versions:
                raise Conflict("Every language of this template is already with Meta.")
            keys = await self._crypto.keys(ctx)
            token = keys.open_text(CREDENTIALS, account.id, account.credentials_ct)
            business_account, drafts = account.business_account_id, [_draft(each) for each in versions]
            ids = [each.id for each in versions]
        # Meta's calls run with no transaction open; a failure leaves the versions as they were.
        results = []
        for draft in drafts:
            try:
                results.append(await self._meta.submit(business_account, token, draft))
            except TemplateSubmitFailed as exc:
                log.warning("template_submit_failed", template=row.name, provider_code=exc.provider_code)
                if not results:
                    raise ProviderUnavailable("Meta did not take the template. Please try again.") from None
                break
        async with UnitOfWork(self._sessions, ctx) as uow:
            views: tuple[TemplateView, ...] = ()
            for version_id, submitted in zip(ids, results, strict=False):
                stored = await uow.session.get(MessageTemplate, version_id, with_for_update=True)
                if stored is None:
                    continue
                stored.provider_template_id = submitted.provider_template_id
                stored.approval_status = submitted.approval_status
                stored.rejected_reason = None
                stored.last_synced_at = self._clock()
                stored.version += 1
                await uow.session.flush()
                self._record(uow, origin, "message_template.submitted", stored, account.branch_id)
                await uow.session.refresh(stored)
                views += (_view(stored),)
            return views

    async def _template(
        self,
        uow: UnitOfWork,
        principal: StaffPrincipal,
        reach: Reach,
        template_id: uuid.UUID,
        origin: Origin,
        *,
        lock: bool = False,
    ) -> MessageTemplate:
        query = (
            select(MessageTemplate)
            .join(ChannelAccount, ChannelAccount.id == MessageTemplate.channel_account_id)
            .where(
                MessageTemplate.id == template_id,
                within(reach, branch=ChannelAccount.branch_id, department=None),
            )
        )
        row = await uow.session.scalar(query.with_for_update(of=MessageTemplate) if lock else query)
        if row is None:
            self._denied(principal, origin)
        return row

    def _record(
        self, uow: UnitOfWork, origin: Origin, action: str, row: MessageTemplate, branch_id: uuid.UUID | None
    ) -> None:
        self._audit.write(
            uow.session,
            AuditEntry(
                action=action,
                entity_type="message_template",
                entity_id=str(row.id),
                branch_id=branch_id,
                args={"name": row.name, "locale": row.locale, "status": row.approval_status},
                ip=origin.ip,
                user_agent=origin.user_agent,
            ),
        )

    async def _account(
        self, uow: UnitOfWork, principal: StaffPrincipal, reach: Reach, account_id: uuid.UUID, origin: Origin
    ) -> ChannelAccount:
        account = await uow.session.scalar(
            select(ChannelAccount).where(
                ChannelAccount.id == account_id,
                within(reach, branch=ChannelAccount.branch_id, department=None),
            )
        )
        if account is None:
            self._denied(principal, origin)
        return account

    def _denied(self, principal: StaffPrincipal, origin: Origin) -> NoReturn:
        self._security_log(
            "security.cross_tenant_denied",
            entity="message_template",
            actor=str(principal.user_id),
            client_ip=origin.ip,
        )
        raise NotFound()


# Data minimisation (E06-S05-AC3): a reminder may reach a family member's phone, so it never carries a reason
# for the visit or any clinical text.
ALLOWED_VARIABLES: Final[Mapping[str, frozenset[str]]] = {
    "reminder": frozenset({"person_name", "doctor", "branch", "date", "time"}),
}


def _check(name: str, versions: Sequence[Version]) -> None:
    problems: list[FieldProblem] = []
    if name not in TEMPLATE_PURPOSES:
        problems.append(
            FieldProblem("/name", "unknown_purpose", "Choose what the template is for from the list.")
        )
    locales = [version.locale for version in versions]
    if len(set(locales)) != len(locales):
        problems.append(FieldProblem("/versions", "duplicate_locale", "Each language can have one version."))
    for index, version in enumerate(versions):
        numbers = sorted({int(found) for found in PLACEHOLDER.findall(version.body_text)})
        if numbers and numbers != list(range(1, len(numbers) + 1)):
            problems.append(
                FieldProblem(
                    f"/versions/{index}/body_text",
                    "placeholders_out_of_order",
                    "Number the blanks {{1}}, {{2}} and so on in order.",
                )
            )
        if len(numbers) > len(version.variables):
            problems.append(
                FieldProblem(
                    f"/versions/{index}/variables", "unnamed_placeholder", "Name every blank, in order."
                )
            )
        allowed = ALLOWED_VARIABLES.get(name)
        if allowed is not None and not set(version.variables) <= allowed:
            problems.append(
                FieldProblem(
                    f"/versions/{index}/variables",
                    "variable_not_allowed",
                    "A reminder names only the person, the doctor, the branch, the date and the time.",
                )
            )
    if problems:
        raise ValidationProblem("Check the template.", problems)


async def apply_status(uow: UnitOfWork, business_account_id: str, change: TemplateStatusChange) -> bool:
    """Meta's status change for a template of this tenant's business account (E03-S04-AC3). False when no
    version of the account has that Meta id."""
    row = await uow.session.scalar(
        select(MessageTemplate)
        .join(ChannelAccount, ChannelAccount.id == MessageTemplate.channel_account_id)
        .where(
            MessageTemplate.provider_template_id == change.provider_template_id,
            ChannelAccount.business_account_id == business_account_id,
            # Provider events move submitted versions only; a draft is the hospital's until it is submitted.
            MessageTemplate.approval_status.in_(PROVIDER_STATES),
        )
        .with_for_update(of=MessageTemplate)
    )
    if row is None:
        return False
    row.approval_status = change.approval_status
    row.rejected_reason = (
        REASONS.get(change.reason or "", "Meta rejected the template.")
        if change.approval_status == "rejected"
        else None
    )
    row.last_synced_at = utc_now()
    row.version += 1
    log.info("template_status_changed", template_id=str(row.id), status=change.approval_status)
    return True


def _draft(row: MessageTemplate) -> TemplateDraft:
    names = template_variables(row.variables_doc)
    return TemplateDraft(
        row.name, row.locale, row.category, row.body_text, examples_for([names[n] for n in sorted(names)])
    )


def _view(row: MessageTemplate) -> TemplateView:
    names: Mapping[int, str] = template_variables(row.variables_doc)
    return TemplateView(
        id=row.id,
        channel_account_id=row.channel_account_id,
        name=row.name,
        locale=row.locale,
        category=row.category,
        body_text=row.body_text,
        variables=tuple(names[number] for number in sorted(names)),
        approval_status=row.approval_status,
        rejected_reason=row.rejected_reason,
        updated_at=row.updated_at,
        version=row.version,
    )
