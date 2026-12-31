"""Tenant data keys in process memory, and the one service that encrypts fields and computes blind indexes
(backend LLD 6.7; data LLD 5.5, 5.6; ADR-212).

    keys = await crypto.keys(ctx)  # before the unit of work: a cache miss uses its own short transactions
    async with UnitOfWork(router, ctx) as uow:
        sealed = keys.seal(Field("account_holders", "phone_ct"), holder_id, phone)  # _ct, enc_key_version
        index = keys.blind_index("phone", phone)  # _bidx, bidx_key_version
        lookup = keys.blind_index_candidates("phone", phone)  # WHERE phone_bidx IN (...)

Keys come from platform.tenant_data_keys through the `DataKeyStore` port, wrapped by the tenant's KMS key.
A tenant's first use creates version 1 of each purpose in a transaction of its own that commits before the
key is used, so a caller's rollback never leaves a key in memory that the database does not hold. The store
keeps the first key written and every caller then uses the stored one, so two processes racing to create it
still encrypt with the same key. No transaction is open during a call to the key service.

Plaintext keys stay in memory for at most MAX_KEY_AGE_SECONDS and MAX_KEY_USES uses per key (Proposed); a
`TenantKeys` taken before a limit is reached may finish its unit of work, and the next `keys()` reloads.
"""

import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal, Protocol
from uuid import UUID

import structlog

from clinic.shared.crypto.envelope import (
    BlindIndex,
    BlindIndexDomain,
    CipherError,
    Field,
    Sealed,
    associated_data,
    blind_index,
    key_version_of,
    open_sealed,
    seal,
)
from clinic.shared.crypto.kms import (
    EncryptionContext,
    KeyPurpose,
    KeyUnavailableError,
    KeyWrapper,
    UnconfiguredKeyWrapper,
)
from clinic.shared.tenancy import TenantContext

log = structlog.get_logger(__name__)

type KeyStatus = Literal["active", "decrypt_only"]

PURPOSES: Final[tuple[KeyPurpose, ...]] = ("field_encryption", "blind_index")
MAX_KEY_AGE_SECONDS: Final = 300.0
MAX_KEY_USES: Final = 10_000
# Bounds memory: a process serves at most the tenants of its database cluster (NFR-SCAL-1 sizes 1,000).
MAX_CACHED_TENANTS: Final = 2_000


@dataclass(frozen=True, slots=True, repr=False)
class WrappedKey:
    """One row of platform.tenant_data_keys that may still be used (active or decrypt_only)."""

    purpose: KeyPurpose
    key_version: int
    wrapped_key: bytes
    kms_key_arn: str
    status: KeyStatus


@dataclass(frozen=True, slots=True, repr=False)
class KeySnapshot:
    """The tenant's usable keys, and the reference of the KMS key that wraps new ones."""

    kms_key_ref: str
    keys: Sequence[WrappedKey]


class DataKeyStore(Protocol):
    """platform.tenant_data_keys as the tenant of `ctx` sees it (platform revision p008). Each call is one
    committed transaction of its own."""

    async def load(self, ctx: TenantContext) -> KeySnapshot: ...

    async def add_first_keys(self, ctx: TenantContext, wrapped: Mapping[KeyPurpose, bytes]) -> KeySnapshot:
        """Stores version 1 of each purpose the tenant does not have yet, never replacing a stored key, and
        returns what is stored once that has committed."""
        ...


@dataclass(slots=True, repr=False)
class _Ring:
    tenant_id: UUID
    loaded_at: float
    plaintext: dict[tuple[KeyPurpose, int], bytes]
    active: dict[KeyPurpose, int]
    uses: dict[tuple[KeyPurpose, int], int] = field(default_factory=dict)

    def use(self, purpose: KeyPurpose, version: int) -> bytes:
        key = self.plaintext.get((purpose, version))
        if key is None:
            raise CipherError("the value names a key version this tenant does not hold")
        self.uses[purpose, version] = self.uses.get((purpose, version), 0) + 1
        return key

    def fresh(self, now: float) -> bool:
        young = now - self.loaded_at < MAX_KEY_AGE_SECONDS
        return young and all(count < MAX_KEY_USES for count in self.uses.values())


class TenantKeys:
    """One tenant's keys for the length of a unit of work. Never logged: it holds plaintext keys."""

    def __init__(self, ring: _Ring) -> None:
        self._ring = ring

    def __repr__(self) -> str:
        return f"TenantKeys(tenant_id={self._ring.tenant_id})"

    @property
    def tenant_id(self) -> UUID:
        return self._ring.tenant_id

    def seal(self, field: Field, row_id: UUID | str, plaintext: bytes | str) -> Sealed:
        version = self._ring.active["field_encryption"]
        key = self._ring.use("field_encryption", version)
        data = plaintext.encode() if isinstance(plaintext, str) else plaintext
        aad = associated_data(self.tenant_id, field, row_id)
        return Sealed(ciphertext=seal(key, version, aad, data), key_version=version)

    def open(self, field: Field, row_id: UUID | str, ciphertext: bytes) -> bytes:
        key = self._ring.use("field_encryption", key_version_of(ciphertext))
        return open_sealed(key, associated_data(self.tenant_id, field, row_id), ciphertext)

    def open_text(self, field: Field, row_id: UUID | str, ciphertext: bytes) -> str:
        try:
            return self.open(field, row_id, ciphertext).decode()
        except UnicodeDecodeError:
            raise CipherError("the value is not text") from None

    def blind_index(self, domain: BlindIndexDomain, value: str) -> BlindIndex:
        """The index to store with a new or changed value, under the active index key."""
        version = self._ring.active["blind_index"]
        return BlindIndex(blind_index(self._ring.use("blind_index", version), domain, value), version)

    @property
    def blind_index_versions(self) -> frozenset[int]:
        """The blind-index key versions this tenant still holds, active or decrypt-only."""
        return frozenset(v for p, v in self._ring.plaintext if p == "blind_index")

    def blind_index_candidates(self, domain: BlindIndexDomain, value: str) -> tuple[bytes, ...]:
        """The index under every live key version, newest first: during a rotation a lookup or a uniqueness
        check also matches rows not yet rewritten (data LLD 5.6)."""
        versions = sorted((v for p, v in self._ring.plaintext if p == "blind_index"), reverse=True)
        return tuple(blind_index(self._ring.use("blind_index", v), domain, value) for v in versions)


class Crypto:
    """The process's one field-encryption service (backend LLD 6.7): repositories never see a key."""

    def __init__(
        self, store: DataKeyStore, wrapper: KeyWrapper, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._store = store
        self._wrapper = wrapper
        self._clock = clock
        self._rings: OrderedDict[UUID, _Ring] = OrderedDict()

    @property
    def configured(self) -> bool:
        """Whether a wrapping key is set (LOCAL_KMS_KEY today): without one every use answers 503."""
        return not isinstance(self._wrapper, UnconfiguredKeyWrapper)

    async def keys(self, ctx: TenantContext) -> TenantKeys:
        """The keys of the tenant of `ctx`, from memory or from the store."""
        ring = self._rings.get(ctx.tenant_id)
        if ring is None or not ring.fresh(self._clock()):
            ring = await self._load(ctx)
            self._rings[ctx.tenant_id] = ring
            self._rings.move_to_end(ctx.tenant_id)
            while len(self._rings) > MAX_CACHED_TENANTS:
                self._rings.popitem(last=False)
        return TenantKeys(ring)

    async def _load(self, ctx: TenantContext) -> _Ring:
        tenant_id = ctx.tenant_id
        snapshot = await self._store.load(ctx)
        rows = snapshot.keys
        missing = [p for p in PURPOSES if not any(r.purpose == p and r.status == "active" for r in rows)]
        if missing:
            candidates: dict[KeyPurpose, bytes] = {}
            for purpose in missing:
                context = EncryptionContext(tenant_id, purpose, 1)
                candidates[purpose] = (
                    await self._wrapper.new_data_key(snapshot.kms_key_ref, context)
                ).wrapped
            # The key stored first wins; this process's candidates count only if they were the ones stored.
            rows = (await self._store.add_first_keys(ctx, candidates)).keys
            log.info("data_keys_first_use", tenant_id=str(tenant_id), purposes=missing)
        active: dict[KeyPurpose, int] = {r.purpose: r.key_version for r in rows if r.status == "active"}
        if set(active) != set(PURPOSES):
            raise KeyUnavailableError("the tenant has no active data key")
        plaintext = {
            (r.purpose, r.key_version): await self._wrapper.unwrap(
                r.kms_key_arn, r.wrapped_key, EncryptionContext(tenant_id, r.purpose, r.key_version)
            )
            for r in rows
        }
        return _Ring(tenant_id=tenant_id, loaded_at=self._clock(), plaintext=plaintext, active=active)
