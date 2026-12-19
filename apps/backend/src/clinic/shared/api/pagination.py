"""Cursor pages of every Phase 2 list (backend LLD 7.2)."""

import base64
import binascii
import hashlib
import hmac
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from pydantic import Field

from clinic.shared.api.schemas import QueryParams
from clinic.shared.errors import ProblemError
from clinic.shared.tenancy import current_tenant

_TAG_BYTES: Final = 16
_CURSOR_CHARS: Final = 43  # 16 bytes of id and 16 of tag in base64url without padding


class InvalidCursor(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """A cursor of another list or tenant, or an altered one."""

    code = "INVALID_CURSOR"
    status = 422
    title = "Start the list again"


class CursorQuery(QueryParams):
    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=_CURSOR_CHARS)


@dataclass(frozen=True)
class CursorPage[T]:
    items: list[T]
    next_cursor: str | None


class Cursors:
    """Cursors of one list. A cursor is the id of the last row, so it holds no personal data such as the name
    a list is sorted by, and a tag that binds it to this list and to the tenant of the request."""

    def __init__(self, secret: bytes, name: str) -> None:
        self._secret = secret
        self._name = name.encode()

    def _tag(self, row_id: UUID) -> bytes:
        tenant = current_tenant().tenant_id.bytes
        message = b"cursor-v1\0" + tenant + row_id.bytes + self._name
        return hmac.digest(self._secret, message, hashlib.sha256)[:_TAG_BYTES]

    def encode(self, row_id: UUID) -> str:
        return base64.urlsafe_b64encode(row_id.bytes + self._tag(row_id)).rstrip(b"=").decode()

    def decode(self, cursor: str) -> UUID:
        try:
            raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        except binascii.Error, ValueError:
            raw = b""
        if len(raw) == 16 + _TAG_BYTES:
            row_id = UUID(bytes=raw[:16])
            if hmac.compare_digest(raw[16:], self._tag(row_id)):
                return row_id
        raise InvalidCursor("This page link no longer works. Please start the list again.")

    def page[T](self, rows: Sequence[T], limit: int, ids: Sequence[UUID]) -> CursorPage[T]:
        """`rows` was read with `limit + 1`: the extra row only says that there is another page."""
        more = len(rows) > limit
        return CursorPage(list(rows[:limit]), self.encode(ids[limit - 1]) if more else None)
