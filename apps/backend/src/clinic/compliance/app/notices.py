"""Notice and consent wording per language, versioned (E02-S01-T02, AC1; backend LLD 7.3 consent notices).

A DPO writes a draft; publishing it, after a fresh sign-in, retires the version published before it for the
same kind and language in the same transaction. New consents then point at the new version, while every
`consent_records` row keeps the version it was given under: a published version never changes
(trigger notice_versions_frozen, revision 0012).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID, uuid7

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.domain.privacy import NOTICE_LOCALES, has_invisible, text_sha256
from clinic.compliance.infra.models import NoticeVersion
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.payments.app.common import require_fresh_sign_in
from clinic.services.availability import utc_now
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, ValidationProblem
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter, NoticeKind
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

MAX_BODY_CHARS: Final = 20_000
MAX_LISTED: Final = 500


@dataclass(frozen=True, slots=True)
class NoticeView:
    id: UUID
    kind: str
    locale: str
    version_no: int
    status: str
    body_text: str
    published_at: datetime | None
    version: int


def _view(row: NoticeVersion) -> NoticeView:
    return NoticeView(
        row.id, row.kind, row.locale, row.version_no, row.status, row.body_text, row.published_at, row.version
    )


class Notices:
    def __init__(
        self,
        sessions: SessionSource,
        audit: AuditWriter,
        mail: PrivacyMail,
        *,
        step_up_max_age: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._mail = mail
        self._step_up_max_age = step_up_max_age
        self._clock = clock

    async def list(self, principal: StaffPrincipal) -> tuple[NoticeView, ...]:
        principal.access.authorize(Permission.CONSENT_NOTICES_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = await uow.session.scalars(
                select(NoticeVersion)
                .order_by(NoticeVersion.kind, NoticeVersion.locale, NoticeVersion.version_no.desc())
                .limit(MAX_LISTED)
            )
            return tuple(_view(row) for row in rows)

    async def draft(
        self, principal: StaffPrincipal, kind: NoticeKind, locale: str, body: str, origin: Origin
    ) -> NoticeView:
        principal.access.authorize(Permission.CONSENT_NOTICES_MANAGE, HOSPITAL)
        body = _checked_body(body)
        if locale not in NOTICE_LOCALES:
            raise ValidationProblem(
                "Choose English or Hindi.", [FieldProblem("/locale", "unsupported", "Use en or hi.")]
            )
        try:
            async with UnitOfWork(self._sessions, current_tenant()) as uow:
                newest = await uow.session.scalar(
                    select(func.max(NoticeVersion.version_no)).where(
                        NoticeVersion.kind == kind, NoticeVersion.locale == locale
                    )
                )
                row = NoticeVersion(
                    id=uuid7(),
                    kind=kind,
                    locale=locale,
                    version_no=max(newest or 0, 0) + 1,
                    body_text=body,
                    body_sha256=text_sha256(body),
                )
                uow.session.add(row)
                await uow.session.flush()
                self._audit.write(
                    uow.session,
                    AuditEntry(
                        action="privacy.notice_drafted",
                        entity_type="notice_versions",
                        entity_id=str(row.id),
                        after=_audit_doc(row),
                        ip=origin.ip,
                        user_agent=origin.user_agent,
                    ),
                )
                view = _view(row)
        except IntegrityError as exc:  # another draft took the same number at the same moment
            raise Conflict(
                "Another version was saved at the same time. Please reload and try again."
            ) from exc
        log.info("notice_drafted", kind=kind, locale=locale, version_no=view.version_no)
        return view

    async def publish(self, principal: StaffPrincipal, notice_id: UUID, origin: Origin) -> NoticeView:
        principal.access.authorize(Permission.CONSENT_NOTICES_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await require_fresh_sign_in(
                uow, principal, self._step_up_max_age, "Please sign in again to publish this wording."
            )
            row = await uow.session.scalar(
                select(NoticeVersion).where(NoticeVersion.id == notice_id).with_for_update()
            )
            if row is None:
                raise NotFound()
            if row.status != "draft":
                raise Conflict("This version is already published or retired; write a new draft instead.")
            current = await uow.session.scalar(
                select(NoticeVersion)
                .where(
                    NoticeVersion.kind == row.kind,
                    NoticeVersion.locale == row.locale,
                    NoticeVersion.status == "published",
                )
                .with_for_update()
            )
            before = _audit_doc(current) if current is not None else None
            if current is not None:
                current.status = "retired"
                current.version += 1
                await uow.session.flush()  # ux_notice_versions_published allows one published per language
            row.status = "published"
            row.approved_by = principal.user_id
            row.published_at = self._clock()
            row.version += 1
            await uow.session.flush()
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="privacy.notice_published",
                    entity_type="notice_versions",
                    entity_id=str(row.id),
                    before=before,
                    after=_audit_doc(row),
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            pending = await self._mail.prepare(
                uow, f"{row.kind.replace('_', ' ')} wording", principal.display_name
            )
            view = _view(row)
        await self._mail.send(pending)
        log.info("notice_published", kind=view.kind, locale=view.locale, version_no=view.version_no)
        return view


def _checked_body(body: str) -> str:
    body = body.strip()
    if not 1 <= len(body) <= MAX_BODY_CHARS:
        raise ValidationProblem(
            "Write the wording.", [FieldProblem("/body_text", "length", "Use 1 to 20,000 characters.")]
        )
    if has_invisible(body):
        raise ValidationProblem(
            "The wording has invisible characters.",
            [FieldProblem("/body_text", "invisible_characters", "Remove invisible or control characters.")],
        )
    return body


def _audit_doc(row: NoticeVersion) -> dict[str, object]:
    return {
        "kind": row.kind,
        "locale": row.locale,
        "version_no": row.version_no,
        "status": row.status,
        "body_sha256": row.body_sha256.hex(),
    }
