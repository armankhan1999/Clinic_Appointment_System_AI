"""Envelope encryption of fields and payloads, and blind indexes for lookups (backend LLD 6.7; ADR-212).

Build one `Crypto` per process with `build_crypto(settings, sessions, platform_schema)` and take a tenant's
keys with `await crypto.keys(ctx)` before opening its unit of work. See `keys.py` for the usage pattern.
"""

import base64

from clinic.config import LocalKeySettings
from clinic.shared.crypto.envelope import BlindIndex, BlindIndexDomain, CipherError, Field, Sealed, normalise
from clinic.shared.crypto.keys import (
    MAX_KEY_AGE_SECONDS,
    MAX_KEY_USES,
    Crypto,
    DataKeyStore,
    KeySnapshot,
    TenantKeys,
    WrappedKey,
)
from clinic.shared.crypto.kms import (
    EncryptionContext,
    KeyPurpose,
    KeyUnavailableError,
    KeyWrapper,
    LocalKeyWrapper,
    UnconfiguredKeyWrapper,
)
from clinic.shared.crypto.store import SqlDataKeyStore
from clinic.shared.db.unit_of_work import SessionSource

__all__ = [
    "MAX_KEY_AGE_SECONDS",
    "MAX_KEY_USES",
    "BlindIndex",
    "BlindIndexDomain",
    "CipherError",
    "Crypto",
    "DataKeyStore",
    "EncryptionContext",
    "Field",
    "KeyPurpose",
    "KeySnapshot",
    "KeyUnavailableError",
    "KeyWrapper",
    "LocalKeyWrapper",
    "Sealed",
    "SqlDataKeyStore",
    "TenantKeys",
    "UnconfiguredKeyWrapper",
    "WrappedKey",
    "build_crypto",
    "key_wrapper",
    "normalise",
]


def key_wrapper(settings: LocalKeySettings) -> KeyWrapper:
    """The local key of decision D-69 when LOCAL_KMS_KEY is set; AWS KMS joins here with the cloud work."""
    if settings.local_kms_key is None:
        return UnconfiguredKeyWrapper()
    return LocalKeyWrapper(base64.b64decode(settings.local_kms_key.get_secret_value()))


def build_crypto(settings: LocalKeySettings, sessions: SessionSource, platform_schema: str) -> Crypto:
    return Crypto(SqlDataKeyStore(sessions, platform_schema), key_wrapper(settings))
