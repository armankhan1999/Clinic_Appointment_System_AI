"""Tenant context (backend LLD 6.3; P2-S02-T01): built once at the edge, carried by a ContextVar, never
guessed."""

import asyncio
from typing import Any
from uuid import UUID

import pytest

from clinic.shared.errors import MissingTenantContext, ProblemError
from clinic.shared.tenancy import Actor, TenantContext, current_tenant, tenant_scope

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-7000-8000-00000000000b")
STAFF = Actor(kind="staff", audit_id="0193f6c2-7d1e-7000-8000-000000000001")


def context(tenant_id: UUID = TENANT_A, *, request_id: str = "req-12345678") -> TenantContext:
    return TenantContext(tenant_id=tenant_id, actor=STAFF, source="staff", request_id=request_id)


def test_current_tenant_without_a_context_raises_missing_tenant_context() -> None:
    with pytest.raises(MissingTenantContext) as caught:
        current_tenant()
    assert isinstance(caught.value, ProblemError)
    assert (caught.value.code, caught.value.status) == ("TENANT_CONTEXT_MISSING", 500)
    assert caught.value.source == "process"


def test_tenant_scope_sets_the_context_and_restores_the_previous_one() -> None:
    outer, inner = context(TENANT_A), context(TENANT_B)
    with tenant_scope(outer):
        assert current_tenant() is outer
        with tenant_scope(inner):
            assert current_tenant() is inner
        assert current_tenant() is outer
    with pytest.raises(MissingTenantContext):
        current_tenant()


def test_tenant_scope_is_reset_when_the_block_raises() -> None:
    with pytest.raises(RuntimeError), tenant_scope(context()):
        raise RuntimeError("handler failed")
    with pytest.raises(MissingTenantContext):
        current_tenant()


async def test_context_follows_tasks_started_inside_the_scope_but_not_sibling_requests() -> None:
    seen: dict[str, UUID] = {}

    async def child(name: str) -> None:
        await asyncio.sleep(0)
        seen[name] = current_tenant().tenant_id

    async def request(name: str, tenant_id: UUID) -> None:
        with tenant_scope(context(tenant_id)):
            await asyncio.create_task(child(name))

    await asyncio.gather(request("a", TENANT_A), request("b", TENANT_B))
    assert seen == {"a": TENANT_A, "b": TENANT_B}


def test_actor_label_is_the_app_actor_setting() -> None:
    assert STAFF.label == "staff:0193f6c2-7d1e-7000-8000-000000000001"
    assert Actor(kind="system", audit_id="reminders.send").label == "system:reminders.send"


@pytest.mark.parametrize("audit_id", ["", "x" * 129])
def test_actor_rejects_an_empty_or_oversized_audit_id(audit_id: str) -> None:
    with pytest.raises(ValueError, match="audit_id"):
        Actor(kind="staff", audit_id=audit_id)


def test_tenant_context_rejects_an_untyped_tenant_id_that_is_not_a_uuid() -> None:
    # Raw SQL rows are untyped, so a text tenant id can reach the constructor without mypy noticing.
    untyped_row_value: Any = str(TENANT_A)
    with pytest.raises(TypeError, match="tenant_id"):
        context(untyped_row_value)


@pytest.mark.parametrize("request_id", ["", "r" * 129])
def test_tenant_context_rejects_an_empty_or_oversized_request_id(request_id: str) -> None:
    with pytest.raises(ValueError, match="request_id"):
        context(request_id=request_id)


def test_tenant_context_defaults_to_the_pooled_database() -> None:
    ctx = context()
    assert (ctx.db_route, ctx.locale, ctx.branch_id) == ("pooled", "en", None)
