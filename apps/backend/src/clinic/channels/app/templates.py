"""Message templates of a channel account, per purpose and language (E03-S04-T03, AC1, AC5; backend LLD 7.3).

A template is named after the purpose it serves (`reminder`, `confirmation`, ...), which is how notify()
finds it, and holds one row per language: both versions are stored together as drafts, which E03-S04-T02
submits to Meta and updates from Meta's status webhooks. Every placeholder `{{n}}` must have a variable name,
so a send cannot go out with a hole in it. Another tenant's template, or one of an account outside the
caller's branches, is 404 with `security.cross_tenant_denied` logged.
"""

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, NoReturn

import structlog
from sqlalchemy import select

from clinic.channels.domain.outbound import PURPOSES, template_variables
from clinic.channels.infra.models import ChannelAccount, MessageTemplate
from clinic.identity.app.access import Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, ValidationProblem
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

PLACEHOLDER: Final = re.compile(r"\{\{([0-9]{1,2})\}\}")
TEMPLATE_PURPOSES: Final = frozenset(PURPOSES) - {"reply", "staff_reply"}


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


@dataclass(frozen=True, slots=True)
class CreatedTemplates:
    items: list[TemplateView]
    replayed: bool


class Templates:
    def __init__(
        self, sessions: SessionSource, audit: AuditWriter, *, security_log: Callable[..., Any] | None = None
    ) -> None:
        self._sessions = sessions
        self._audit = audit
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
    if problems:
        raise ValidationProblem("Check the template.", problems)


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
    )
