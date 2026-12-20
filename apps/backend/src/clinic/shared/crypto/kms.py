"""Makes and unwraps tenant data keys (data LLD 5.5; ADR-212): AWS KMS later, a local key now (D-69).

Every call names an encryption context {tenant_id, purpose, key_version}. KMS binds it to the wrapped key and
refuses to unwrap under any other; the local adapter does the same with AES-GCM associated data. So a wrapped
key copied to another tenant, purpose or version cannot be opened.

Nothing here logs or raises with a key, a wrapped key or a key reference: errors carry fixed text only.
"""

import os
from dataclasses import dataclass
from typing import Final, Literal, Protocol
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from clinic.shared.errors import ServiceUnavailableError

type KeyPurpose = Literal["field_encryption", "blind_index"]

DATA_KEY_BYTES: Final = 32  # AES-256 and HMAC-SHA256 keys alike
# The reference platform revision p001 gives tenants on the local adapter (tenants.kms_key_arn).
LOCAL_KEY_REF: Final = "local:key-file"
_LOCAL_FORMAT: Final = b"\x01"
_NONCE_BYTES: Final = 12
_TAG_BYTES: Final = 16


class KeyUnavailableError(ServiceUnavailableError):
    """No data key could be made or opened: the key service is unreachable, refuses, or holds no such key.

    Answered as 503, so a caller retries later; other tenants are unaffected (data LLD 5.5, P2-S11-AC3).
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)


@dataclass(frozen=True, slots=True)
class EncryptionContext:
    """IDs only: AWS logs an encryption context in plain text in CloudTrail (data LLD 5.5)."""

    tenant_id: UUID
    purpose: KeyPurpose
    key_version: int

    def as_bytes(self) -> bytes:
        return f"slotsense-key:v1|{self.tenant_id}|{self.purpose}|{self.key_version}".encode()


@dataclass(frozen=True, slots=True, repr=False)
class NewDataKey:
    """A fresh data key: the plaintext for this process's memory and the wrapped form for the database."""

    plaintext: bytes
    wrapped: bytes


class KeyWrapper(Protocol):
    """The key service port: `aws_kms` (later) and `LocalKeyWrapper` implement it."""

    async def new_data_key(self, key_ref: str, context: EncryptionContext) -> NewDataKey: ...

    async def unwrap(self, key_ref: str, wrapped: bytes, context: EncryptionContext) -> bytes: ...


class LocalKeyWrapper:
    """Wraps data keys with AES-256-GCM under the one key from LOCAL_KMS_KEY (development and tests only).

    Wrapped form: 0x01 | nonce (12) | wrapped key | tag (16), with the encryption context as associated data.
    Settings refuse the local key when ENV=production.
    """

    def __init__(self, key: bytes) -> None:
        if len(key) != DATA_KEY_BYTES:
            raise ValueError(f"the local key must be {DATA_KEY_BYTES} bytes")
        self._aead = AESGCM(key)

    def __repr__(self) -> str:
        return "LocalKeyWrapper()"

    def _check_ref(self, key_ref: str) -> None:
        if key_ref != LOCAL_KEY_REF:
            raise KeyUnavailableError("the tenant's key is not held by the local key service")

    async def new_data_key(self, key_ref: str, context: EncryptionContext) -> NewDataKey:
        self._check_ref(key_ref)
        plaintext = os.urandom(DATA_KEY_BYTES)
        nonce = os.urandom(_NONCE_BYTES)
        wrapped = _LOCAL_FORMAT + nonce + self._aead.encrypt(nonce, plaintext, context.as_bytes())
        return NewDataKey(plaintext=plaintext, wrapped=wrapped)

    async def unwrap(self, key_ref: str, wrapped: bytes, context: EncryptionContext) -> bytes:
        self._check_ref(key_ref)
        expected = len(_LOCAL_FORMAT) + _NONCE_BYTES + DATA_KEY_BYTES + _TAG_BYTES
        if len(wrapped) != expected or wrapped[:1] != _LOCAL_FORMAT:
            raise KeyUnavailableError("a stored data key is not in the local key service's format")
        nonce, body = wrapped[1 : 1 + _NONCE_BYTES], wrapped[1 + _NONCE_BYTES :]
        try:
            return self._aead.decrypt(nonce, body, context.as_bytes())
        except InvalidTag:
            raise KeyUnavailableError(
                "a stored data key does not open under its tenant and purpose"
            ) from None


class UnconfiguredKeyWrapper:
    """Stands in when no key service is configured: every call answers 503 instead of failing at start-up,
    so processes and screens that never touch an encrypted field keep working."""

    async def new_data_key(self, key_ref: str, context: EncryptionContext) -> NewDataKey:
        raise KeyUnavailableError("no key service is configured (LOCAL_KMS_KEY)")

    async def unwrap(self, key_ref: str, wrapped: bytes, context: EncryptionContext) -> bytes:
        raise KeyUnavailableError("no key service is configured (LOCAL_KMS_KEY)")
