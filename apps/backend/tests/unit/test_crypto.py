"""P4-S04-T03: per-tenant envelope encryption and blind indexes (backend LLD 6.7; data LLD 5.5, 5.6; ADR-212).

The key store is faked at its port (the SQL store is proven on Postgres in
tests/integration/test_crypto_keys.py); the wrapper is the real local adapter of decision D-69. All values are
synthetic.
"""

import base64
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import ValidationError

from clinic.config import LocalKeySettings
from clinic.shared.crypto import (
    MAX_KEY_AGE_SECONDS,
    MAX_KEY_USES,
    CipherError,
    Crypto,
    EncryptionContext,
    Field,
    KeyPurpose,
    KeySnapshot,
    KeyUnavailableError,
    LocalKeyWrapper,
    UnconfiguredKeyWrapper,
    WrappedKey,
    key_wrapper,
    normalise,
)
from clinic.shared.crypto.kms import LOCAL_KEY_REF
from clinic.shared.tenancy import Actor, TenantContext

TENANT_A = uuid.UUID("0190a5f2-0000-7000-8000-00000000000a")
TENANT_B = uuid.UUID("0190a5f2-0000-7000-8000-00000000000b")
PHONE = Field("account_holders", "phone_ct")
EMAIL = Field("account_holders", "email_ct")
NUMBER = "+919800000001"  # synthetic: a valid Indian mobile series, not a real subscriber


@dataclass
class FakeKeyStore:
    """platform.tenant_data_keys for several tenants, as the p008 policy and functions expose it."""

    rows: dict[uuid.UUID, list[WrappedKey]] = field(default_factory=dict)
    reads: int = 0
    added: list[tuple[uuid.UUID, KeyPurpose]] = field(default_factory=list)
    # Another process wins the race: its key lands between this process's read and its insert.
    competitor: LocalKeyWrapper | None = None

    async def load(self, ctx: TenantContext) -> KeySnapshot:
        return self._snapshot(ctx.tenant_id)

    async def add_first_keys(self, ctx: TenantContext, wrapped: Mapping[KeyPurpose, bytes]) -> KeySnapshot:
        rows = self.rows.setdefault(ctx.tenant_id, [])
        for purpose, wrapped_key in wrapped.items():
            self.added.append((ctx.tenant_id, purpose))
            if self.competitor is not None and not any(row.purpose == purpose for row in rows):
                context = EncryptionContext(ctx.tenant_id, purpose, 1)
                theirs = await self.competitor.new_data_key(LOCAL_KEY_REF, context)
                rows.append(WrappedKey(purpose, 1, theirs.wrapped, LOCAL_KEY_REF, "active"))
            if not any(row.purpose == purpose and row.key_version == 1 for row in rows):  # ON CONFLICT
                rows.append(WrappedKey(purpose, 1, wrapped_key, LOCAL_KEY_REF, "active"))
        return self._snapshot(ctx.tenant_id)

    def _snapshot(self, tenant_id: uuid.UUID) -> KeySnapshot:
        self.reads += 1
        usable = [row for row in self.rows.get(tenant_id, []) if row.status in ("active", "decrypt_only")]
        return KeySnapshot(LOCAL_KEY_REF, usable)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def local_wrapper() -> LocalKeyWrapper:
    return LocalKeyWrapper(os.urandom(32))


def crypto(store: FakeKeyStore, wrapper: LocalKeyWrapper | None = None, clock: Clock | None = None) -> Crypto:
    return Crypto(store, wrapper or local_wrapper(), clock=clock or Clock())


def ctx(tenant_id: uuid.UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id, actor=Actor("system", "crypto-test"), source="job", request_id="req-crypto"
    )


async def test_ac1_a_body_sealed_for_tenant_a_does_not_open_as_tenant_b() -> None:
    service = crypto(FakeKeyStore())
    row = uuid.uuid7()
    keys_a = await service.keys(ctx(TENANT_A))
    keys_b = await service.keys(ctx(TENANT_B))
    sealed = keys_a.seal(PHONE, row, NUMBER)

    assert keys_a.open_text(PHONE, row, sealed.ciphertext) == NUMBER
    with pytest.raises(CipherError):
        keys_b.open(PHONE, row, sealed.ciphertext)


async def test_a_ciphertext_moved_to_another_row_column_or_tenant_fails_to_open() -> None:
    service = crypto(FakeKeyStore())
    row, other_row = uuid.uuid7(), uuid.uuid7()
    keys = await service.keys(ctx(TENANT_A))
    sealed = keys.seal(PHONE, row, NUMBER)

    for wrong_field, wrong_row in ((PHONE, other_row), (EMAIL, row), (Field("patients", "phone_ct"), row)):
        with pytest.raises(CipherError):
            keys.open(wrong_field, wrong_row, sealed.ciphertext)
    tampered = bytearray(sealed.ciphertext)
    tampered[-1] ^= 0x01
    with pytest.raises(CipherError):
        keys.open(PHONE, row, bytes(tampered))


async def test_the_ciphertext_layout_is_version_key_version_nonce_body_tag() -> None:
    keys = await crypto(FakeKeyStore()).keys(ctx(TENANT_A))
    plaintext = b"synthetic payload"
    sealed = keys.seal(Field("webhook_inbox", "payload_ct"), uuid.uuid7(), plaintext)

    assert sealed.key_version == 1
    assert sealed.ciphertext[0] == 0x01
    assert int.from_bytes(sealed.ciphertext[1:3], "big") == 1
    assert len(sealed.ciphertext) == 1 + 2 + 12 + len(plaintext) + 16
    assert plaintext not in sealed.ciphertext


async def test_two_seals_of_one_value_differ_but_open_to_it() -> None:
    keys = await crypto(FakeKeyStore()).keys(ctx(TENANT_A))
    row = uuid.uuid7()
    first, second = keys.seal(PHONE, row, NUMBER), keys.seal(PHONE, row, NUMBER)

    assert first.ciphertext != second.ciphertext
    assert keys.open_text(PHONE, row, second.ciphertext) == NUMBER


async def test_a_truncated_or_unknown_envelope_is_refused_without_naming_its_bytes() -> None:
    keys = await crypto(FakeKeyStore()).keys(ctx(TENANT_A))
    row = uuid.uuid7()
    sealed = keys.seal(PHONE, row, NUMBER)
    unknown_version = sealed.ciphertext[:1] + (9).to_bytes(2, "big") + sealed.ciphertext[3:]

    for bad in (b"", sealed.ciphertext[:20], b"\x02" + sealed.ciphertext[1:], unknown_version):
        with pytest.raises(CipherError) as caught:
            keys.open(PHONE, row, bad)
        assert not bad or bad.hex() not in str(caught.value)


async def test_blind_index_is_stable_per_tenant_and_differs_between_tenants_and_domains() -> None:
    service = crypto(FakeKeyStore())
    keys_a = await service.keys(ctx(TENANT_A))
    keys_b = await service.keys(ctx(TENANT_B))

    index = keys_a.blind_index("phone", NUMBER)
    assert index.key_version == 1
    assert len(index.value) == 32
    assert keys_a.blind_index("phone", NUMBER) == index
    assert keys_b.blind_index("phone", NUMBER).value != index.value
    assert keys_a.blind_index("wa_id", NUMBER.removeprefix("+")).value != index.value
    assert keys_a.blind_index_candidates("phone", NUMBER) == (index.value,)


async def test_the_index_key_is_not_the_field_key() -> None:
    store = FakeKeyStore()
    await crypto(store).keys(ctx(TENANT_A))

    purposes = {row.purpose: row.wrapped_key for row in store.rows[TENANT_A]}
    assert set(purposes) == {"field_encryption", "blind_index"}
    assert purposes["field_encryption"] != purposes["blind_index"]


@pytest.mark.parametrize(
    ("domain", "raw", "expected"),
    [
        ("phone", NUMBER, NUMBER),
        ("wa_id", "919800000001", "919800000001"),
        ("telegram_chat", "-1001234", "-1001234"),
        ("telegram_chat", "0042", "42"),
        ("email", "  Asha.Verma@Example.COM ", "asha.verma@example.com"),
    ],
)
def test_values_are_normalised_before_hashing(domain: str, raw: str, expected: str) -> None:
    assert normalise(domain, raw) == expected


@pytest.mark.parametrize(
    ("domain", "raw"),
    [
        ("phone", "98000 00001"),  # not E.164: callers normalise with normalise_phone first
        ("phone", "+91 98000 00001"),
        ("phone", "+910000000000"),
        ("wa_id", "+919800000001"),
        ("telegram_chat", "12a"),
        ("email", "no-at-sign"),
        ("email", "two@@example.com"),
        ("unknown", "1"),
    ],
)
def test_a_value_outside_its_domain_is_refused_without_echoing_it(domain: str, raw: str) -> None:
    with pytest.raises(ValueError, match="domain") as caught:
        normalise(domain, raw)
    assert raw not in str(caught.value)


async def test_first_use_creates_both_keys_once_and_then_reads_from_the_cache() -> None:
    store = FakeKeyStore()
    service = crypto(store)

    await service.keys(ctx(TENANT_A))
    await service.keys(ctx(TENANT_A))

    assert sorted(store.added) == [(TENANT_A, "blind_index"), (TENANT_A, "field_encryption")]
    assert store.reads == 2  # the empty read, then the read-back after creating; the second call is cached


async def test_the_loser_of_a_first_use_race_encrypts_with_the_winners_key() -> None:
    """Coordinator condition on p008: after add_first_tenant_data_key the caller uses the stored key."""
    wrapper = local_wrapper()  # one KMS key per tenant: both processes wrap under it
    store = FakeKeyStore(competitor=wrapper)
    loser = crypto(store, wrapper)
    row = uuid.uuid7()

    sealed = (await loser.keys(ctx(TENANT_A))).seal(PHONE, row, NUMBER)

    winner_only = FakeKeyStore(rows={TENANT_A: list(store.rows[TENANT_A])})
    reader = crypto(winner_only, wrapper)
    assert (await reader.keys(ctx(TENANT_A))).open_text(PHONE, row, sealed.ciphertext) == NUMBER
    assert len(store.rows[TENANT_A]) == 2  # one key per purpose: the loser's candidates were never stored


async def test_cached_keys_are_reloaded_after_five_minutes() -> None:
    store, clock = FakeKeyStore(), Clock()
    service = crypto(store, clock=clock)
    await service.keys(ctx(TENANT_A))
    reads = store.reads

    clock.now += MAX_KEY_AGE_SECONDS - 1
    await service.keys(ctx(TENANT_A))
    assert store.reads == reads
    clock.now += 2
    await service.keys(ctx(TENANT_A))
    assert store.reads == reads + 1


async def test_cached_keys_are_reloaded_after_ten_thousand_uses() -> None:
    store = FakeKeyStore()
    service = crypto(store)
    keys = await service.keys(ctx(TENANT_A))
    reads = store.reads
    for _ in range(MAX_KEY_USES - 1):
        keys.blind_index("phone", NUMBER)
    await service.keys(ctx(TENANT_A))
    assert store.reads == reads

    keys.blind_index("phone", NUMBER)
    await service.keys(ctx(TENANT_A))
    assert store.reads == reads + 1


async def test_rotation_seals_with_the_active_version_and_still_opens_the_old_one() -> None:
    wrapper = local_wrapper()
    store = FakeKeyStore()
    clock = Clock()
    service = crypto(store, wrapper, clock)
    row = uuid.uuid7()
    old = (await service.keys(ctx(TENANT_A))).seal(PHONE, row, NUMBER)
    old_index = (await service.keys(ctx(TENANT_A))).blind_index("phone", NUMBER)
    purposes: tuple[KeyPurpose, ...] = ("field_encryption", "blind_index")
    for purpose in purposes:
        rows = store.rows[TENANT_A]
        rows[:] = [
            WrappedKey(r.purpose, r.key_version, r.wrapped_key, r.kms_key_arn, "decrypt_only")
            if r.purpose == purpose
            else r
            for r in rows
        ]
        new = await wrapper.new_data_key(LOCAL_KEY_REF, EncryptionContext(TENANT_A, purpose, 2))
        rows.append(WrappedKey(purpose, 2, new.wrapped, LOCAL_KEY_REF, "active"))
    clock.now += MAX_KEY_AGE_SECONDS + 1

    keys = await service.keys(ctx(TENANT_A))
    fresh = keys.seal(PHONE, row, NUMBER)

    assert fresh.key_version == 2
    assert keys.open_text(PHONE, row, old.ciphertext) == NUMBER
    assert keys.blind_index("phone", NUMBER).key_version == 2
    candidates = keys.blind_index_candidates("phone", NUMBER)
    assert old_index.value in candidates
    assert len(candidates) == 2


async def test_a_wrapped_key_opens_only_under_its_own_context() -> None:
    wrapper = local_wrapper()
    context = EncryptionContext(TENANT_A, "field_encryption", 1)
    key = await wrapper.new_data_key(LOCAL_KEY_REF, context)

    assert await wrapper.unwrap(LOCAL_KEY_REF, key.wrapped, context) == key.plaintext
    for wrong in (
        EncryptionContext(TENANT_B, "field_encryption", 1),
        EncryptionContext(TENANT_A, "blind_index", 1),
        EncryptionContext(TENANT_A, "field_encryption", 2),
    ):
        with pytest.raises(KeyUnavailableError):
            await wrapper.unwrap(LOCAL_KEY_REF, key.wrapped, wrong)
    with pytest.raises(KeyUnavailableError):
        await local_wrapper().unwrap(LOCAL_KEY_REF, key.wrapped, context)


async def test_the_local_wrapper_refuses_a_key_reference_it_does_not_hold() -> None:
    wrapper = local_wrapper()
    context = EncryptionContext(TENANT_A, "field_encryption", 1)
    arn = "arn:aws:kms:ap-south-1:000000000000:key/synthetic"
    with pytest.raises(KeyUnavailableError) as caught:
        await wrapper.new_data_key(arn, context)
    assert arn not in str(caught.value)


async def test_errors_and_reprs_never_carry_key_material() -> None:
    wrapper = local_wrapper()
    context = EncryptionContext(TENANT_A, "field_encryption", 1)
    key = await wrapper.new_data_key(LOCAL_KEY_REF, context)
    with pytest.raises(KeyUnavailableError) as caught:
        await wrapper.unwrap(LOCAL_KEY_REF, key.wrapped, EncryptionContext(TENANT_B, "field_encryption", 1))

    text = f"{caught.value!s} {caught.value!r} {key!r} {wrapper!r}"
    for secret in (key.plaintext, key.wrapped):
        assert secret.hex() not in text
        assert base64.b64encode(secret).decode() not in text
    assert LOCAL_KEY_REF not in str(caught.value)


async def test_without_a_key_provider_crypto_fails_with_a_typed_error() -> None:
    service = Crypto(FakeKeyStore(), UnconfiguredKeyWrapper())
    with pytest.raises(KeyUnavailableError) as caught:
        await service.keys(ctx(TENANT_A))
    assert caught.value.status == 503
    assert caught.value.code == "SERVICE_UNAVAILABLE"


def test_field_names_and_row_ids_cannot_forge_associated_data() -> None:
    for table, column in (("account_holders|x", "phone_ct"), ("Account", "phone_ct"), ("t", "")):
        with pytest.raises(ValueError, match="identifier"):
            Field(table, column)


async def test_a_row_id_with_the_separator_is_refused() -> None:
    keys = await crypto(FakeKeyStore()).keys(ctx(TENANT_A))
    with pytest.raises(ValueError, match="row id"):
        keys.seal(PHONE, "1|2", NUMBER)


def local_settings(**overrides: Any) -> LocalKeySettings:
    # Pinned, so a LOCAL_KMS_KEY in the environment cannot leak in.
    values: dict[str, Any] = {"env": "development", "local_kms_key": None, **overrides}
    return LocalKeySettings(_env_file=None, **values)


def test_local_kms_key_must_be_32_bytes_of_base64() -> None:
    good = base64.b64encode(os.urandom(32)).decode()
    assert local_settings(local_kms_key=good).local_kms_key is not None
    for bad in (base64.b64encode(os.urandom(16)).decode(), "not base64 at all!", "replace-with-a-key"):
        with pytest.raises(ValidationError) as caught:
            local_settings(local_kms_key=bad)
        assert bad not in str(caught.value)


def test_the_local_key_is_refused_in_production() -> None:
    with pytest.raises(ValidationError, match="production"):
        local_settings(env="production", local_kms_key=base64.b64encode(os.urandom(32)).decode())


def test_the_wrapper_comes_from_settings() -> None:
    configured = local_settings(local_kms_key=base64.b64encode(os.urandom(32)).decode())
    assert isinstance(key_wrapper(configured), LocalKeyWrapper)
    assert isinstance(key_wrapper(local_settings()), UnconfiguredKeyWrapper)
