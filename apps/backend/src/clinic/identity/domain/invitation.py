"""The token of an invitation link (P3-S03-T01). Pure functions, no I/O.

The link is opened before anybody is signed in, so the token says which hospital it belongs to. The tag makes
that ours: nobody can write a token that names another hospital. The random part is stored only as a hash.
"""

import base64
import binascii
import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Final
from uuid import UUID

INVITATION_LIFETIME: Final = timedelta(days=7)  # P3-S03-AC2
_RANDOM_BYTES: Final = 32
_TAG_BYTES: Final = 16
TOKEN_CHARS: Final = 86  # 64 bytes in base64url without padding


@dataclass(frozen=True, slots=True)
class InvitationToken:
    tenant_id: UUID
    text: str = field(repr=False)

    @property
    def hash(self) -> bytes:
        return hashlib.sha256(self.text.encode()).digest()


def _tag(secret: bytes, body: bytes) -> bytes:
    return hmac.digest(secret, b"staff-invitation-v1\0" + body, hashlib.sha256)[:_TAG_BYTES]


def new_invitation_token(secret: bytes, tenant_id: UUID) -> InvitationToken:
    body = tenant_id.bytes + secrets.token_bytes(_RANDOM_BYTES)
    text = base64.urlsafe_b64encode(body + _tag(secret, body)).rstrip(b"=").decode()
    return InvitationToken(tenant_id, text)


def read_invitation_token(secret: bytes, text: str) -> InvitationToken | None:
    """None for anything this server did not make."""
    if len(text) != TOKEN_CHARS:
        return None
    try:
        raw = base64.b64decode(text + "==", altchars=b"-_", validate=True)
    except binascii.Error, ValueError:
        return None
    body, tag = raw[:-_TAG_BYTES], raw[-_TAG_BYTES:]
    # The last character carries spare bits, so only the spelling we make ourselves is accepted.
    spelled = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    if spelled != text or not hmac.compare_digest(tag, _tag(secret, body)):
        return None
    return InvitationToken(UUID(bytes=body[:16]), text)
