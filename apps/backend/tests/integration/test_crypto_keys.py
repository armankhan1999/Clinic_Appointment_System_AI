"""Tenant data keys in the database through platform revision p008 (P4-S04-T03; data LLD 5.5; ADR-212).

The store runs as clinic_test_app, the runtime role, with the local key wrapper (decision D-69). Covered: the
first use by two processes at once ends with one key that both use, a tenant reads and makes only its own
keys, no runtime role can change or delete one, and nothing secret reaches an error or the audit log.
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import column, func, select, table, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import Settings
from clinic.shared.crypto import CipherError, Crypto, Field, LocalKeyWrapper, SqlDataKeyStore
from clinic.shared.db import DbRouter
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import Actor, TenantContext

from .test_platform_schema import add_cluster, add_tenant, on_schema

FIELD = Field("patients", "phone_ct")
type Two = tuple[uuid.UUID, uuid.UUID]


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
async def tenants(owner: AsyncConnection) -> tuple[uuid.UUID, uuid.UUID]:
    cluster = await add_cluster(owner)
    return (
        await add_tenant(owner, cluster, "sunrise-hospitals", status="active"),
        await add_tenant(owner, cluster, "dawn-clinic", status="active"),
    )


@pytest.fixture
def wrapper() -> LocalKeyWrapper:
    return LocalKeyWrapper(os.urandom(32))


def process(settings: Settings, engine: AsyncEngine, wrapper: LocalKeyWrapper) -> Crypto:
    """One process's keys: its own cache, the shared database."""
    return Crypto(SqlDataKeyStore(DbRouter(engine), settings.db_test_platform_schema), wrapper)


def ctx(tenant: uuid.UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant, actor=Actor("system", "keys-test"), source="job", request_id="req-keys"
    )


async def key_rows(owner: AsyncConnection, tenant: uuid.UUID) -> list[tuple[str, int]]:
    rows = await owner.execute(
        text("select purpose, key_version from tenant_data_keys where tenant_id = :t order by purpose"),
        {"t": tenant},
    )
    return [(row.purpose, row.key_version) for row in rows]


async def test_two_processes_making_the_first_key_at_once_both_use_the_one_that_was_stored(
    settings: Settings, test_engine: AsyncEngine, owner: AsyncConnection, tenants: Two,
    wrapper: LocalKeyWrapper,
) -> None:  # fmt: skip
    tenant, _ = tenants
    first, second = process(settings, test_engine, wrapper), process(settings, test_engine, wrapper)

    keys_one, keys_two = await asyncio.gather(first.keys(ctx(tenant)), second.keys(ctx(tenant)))

    row = uuid.uuid7()
    sealed = keys_one.seal(FIELD, row, b"+919800000001")
    assert keys_two.open(FIELD, row, sealed.ciphertext) == b"+919800000001"
    assert keys_one.blind_index("phone", "+919800000001") == keys_two.blind_index("phone", "+919800000001")
    assert await key_rows(owner, tenant) == [("blind_index", 1), ("field_encryption", 1)]
    fresh = process(settings, test_engine, wrapper)  # a third process later reads the same keys
    assert (await fresh.keys(ctx(tenant))).open(FIELD, row, sealed.ciphertext) == b"+919800000001"


async def test_a_tenant_reads_and_makes_only_its_own_keys(
    settings: Settings, test_engine: AsyncEngine, owner: AsyncConnection, tenants: Two,
    wrapper: LocalKeyWrapper,
) -> None:  # fmt: skip
    tenant_a, tenant_b = tenants
    keys_a = await process(settings, test_engine, wrapper).keys(ctx(tenant_a))
    sealed = keys_a.seal(FIELD, uuid.uuid7(), b"secret text")
    keys_of_a = await wrapped_keys(owner, tenant_a)
    schema = settings.db_test_platform_schema

    async with UnitOfWork(DbRouter(test_engine), ctx(tenant_b)) as uow:
        keys_table = table("tenant_data_keys", column("tenant_id"), schema=schema)
        seen = await uow.session.execute(select(keys_table.c.tenant_id))
        assert seen.all() == []  # A's keys are not visible to B
    keys_b = await process(settings, test_engine, wrapper).keys(ctx(tenant_b))
    async with UnitOfWork(DbRouter(test_engine), ctx(tenant_b)) as uow:
        # B offering another first key changes nothing: not A's, and not its own first one.
        await uow.session.execute(
            select(getattr(func, schema).add_first_tenant_data_key("field_encryption", b"\x01" * 40))
        )

    assert await wrapped_keys(owner, tenant_a) == keys_of_a
    assert [(purpose, version) for purpose, version, _ in await wrapped_keys(owner, tenant_b)] == [
        ("blind_index", 1),
        ("field_encryption", 1),
    ]
    assert b"\x01" * 40 not in [wrapped for _, _, wrapped in await wrapped_keys(owner, tenant_b)]
    with pytest.raises(CipherError):
        keys_b.open(FIELD, uuid.uuid7(), sealed.ciphertext)


async def wrapped_keys(owner: AsyncConnection, tenant: uuid.UUID) -> list[tuple[str, int, bytes]]:
    rows = await owner.execute(
        text(
            "select purpose, key_version, wrapped_key from tenant_data_keys where tenant_id = :t "
            "order by purpose"
        ),
        {"t": tenant},
    )
    return [(row.purpose, row.key_version, bytes(row.wrapped_key)) for row in rows]


@pytest.mark.parametrize(
    "statement",
    [
        "update {s}.tenant_data_keys set status = 'retired'",
        "delete from {s}.tenant_data_keys",
        "insert into {s}.tenant_data_keys (tenant_id, purpose, key_version, wrapped_key, kms_key_arn) "
        "values ('{t}', 'field_encryption', 2, '\\x01', 'local:key-file')",
    ],
    ids=["update", "delete", "insert"],
)
async def test_no_runtime_role_changes_a_key_directly(
    statement: str, settings: Settings, test_engine: AsyncEngine, tenants: tuple[uuid.UUID, uuid.UUID],
    wrapper: LocalKeyWrapper,
) -> None:  # fmt: skip
    tenant, _ = tenants
    await process(settings, test_engine, wrapper).keys(ctx(tenant))
    sql = statement.format(s=settings.db_test_platform_schema, t=tenant)
    with pytest.raises(DBAPIError, match="permission denied"):
        async with UnitOfWork(DbRouter(test_engine), ctx(tenant)) as uow:
            await uow.session.execute(text(sql))


async def test_without_a_tenant_the_functions_fail_closed(
    settings: Settings, test_engine: AsyncEngine, tenants: tuple[uuid.UUID, uuid.UUID]
) -> None:
    schema = settings.db_test_platform_schema
    async with test_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="tenant context is not set"):
            await conn.execute(select(getattr(func, schema).tenant_kms_key_ref()))


async def test_a_wrong_purpose_or_key_is_refused_with_a_fixed_message(
    settings: Settings, test_engine: AsyncEngine, tenants: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tenant, _ = tenants
    add = getattr(func, settings.db_test_platform_schema).add_first_tenant_data_key
    for purpose, wrapped, message in (
        ("phone_numbers", b"\x07" * 40, "unknown data key purpose"),
        ("field_encryption", b"", "wrapped key must be 1 to 4096 bytes"),
    ):
        with pytest.raises(DBAPIError, match=message) as raised:
            async with UnitOfWork(DbRouter(test_engine), ctx(tenant)) as uow:
                await uow.session.execute(select(add(purpose, wrapped)))
        assert "\\x07" not in str(raised.value.orig)


async def test_key_creation_is_audited_without_the_wrapped_key_or_its_reference(
    settings: Settings, test_engine: AsyncEngine, owner: AsyncConnection, tenants: Two,
    wrapper: LocalKeyWrapper,
) -> None:  # fmt: skip
    tenant, _ = tenants
    await process(settings, test_engine, wrapper).keys(ctx(tenant))

    rows = await owner.execute(
        text(
            "select actor_type, action, target_type, after_image::text as image from platform_audit_log "
            "where tenant_id = :t order by after_image->>'purpose'"
        ),
        {"t": tenant},
    )
    audited = rows.all()
    assert [(row.actor_type, row.action, row.target_type) for row in audited] == [
        ("system", "tenant_data_keys.insert", "tenant_data_key")
    ] * 2
    assert all("wrapped_key" not in row.image and "local:key-file" not in row.image for row in audited)
