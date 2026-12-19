"""The shared API helpers of backend LLD 7.2: If-Match versions, Idempotency-Key headers and cursor pages.

The store behind Idempotency-Key (claim and replay in the business transaction) needs Postgres and is tested
with the endpoints that use it.
"""

import uuid
from typing import Annotated

import httpx
import pytest
from fastapi import FastAPI, Query
from starlette.requests import Request

from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.idempotency import IdempotencyKeyHeader, request_hash
from clinic.shared.api.pagination import CursorPage, CursorQuery, Cursors, InvalidCursor
from clinic.shared.errors import ProblemError
from clinic.shared.problems import problem_handler
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope


def app() -> FastAPI:
    api = FastAPI()
    api.add_exception_handler(ProblemError, problem_handler)

    @api.patch("/things/{thing_id}")
    async def change(thing_id: uuid.UUID, version: ExpectedVersion) -> dict[str, int]:
        return {"version": version}

    @api.post("/things")
    async def create(key: IdempotencyKeyHeader) -> dict[str, str]:
        return {"key": key}

    @api.get("/things")
    async def things(request: Request, query: Annotated[CursorQuery, Query()]) -> dict[str, object]:
        return {"limit": query.limit, "cursor": query.cursor}

    return api


async def call(method: str, path: str, headers: dict[str, str] | None = None) -> httpx.Response:
    transport = httpx.ASGITransport(app=app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, headers=headers or {})


def test_an_etag_is_the_quoted_row_version() -> None:
    assert etag(7) == '"7"'


@pytest.mark.parametrize(
    ("header", "status", "code"),
    [
        (None, 428, "PRECONDITION_REQUIRED"),
        ('"0"', 412, "PRECONDITION_FAILED"),
        ("7", 412, "PRECONDITION_FAILED"),
        ('W/"7"', 412, "PRECONDITION_FAILED"),
        ('"12345678901"', 412, "PRECONDITION_FAILED"),
    ],
)
async def test_if_match_is_required_and_must_be_a_version(header: str | None, status: int, code: str) -> None:
    answer = await call("PATCH", f"/things/{uuid.uuid7()}", {"If-Match": header} if header else None)
    assert (answer.status_code, answer.json()["code"]) == (status, code)


async def test_a_version_in_if_match_reaches_the_endpoint() -> None:
    answer = await call("PATCH", f"/things/{uuid.uuid7()}", {"If-Match": ' "42" '})
    assert (answer.status_code, answer.json()) == (200, {"version": 42})


@pytest.mark.parametrize(
    ("key", "status", "code"),
    [
        (None, 428, "IDEMPOTENCY_KEY_REQUIRED"),
        ("short", 422, "VALIDATION_ERROR"),
        ("has space in it", 422, "VALIDATION_ERROR"),
        ("x" * 129, 422, "VALIDATION_ERROR"),
    ],
)
async def test_creating_posts_need_a_well_formed_idempotency_key(
    key: str | None, status: int, code: str
) -> None:
    answer = await call("POST", "/things", {"Idempotency-Key": key} if key else None)
    assert (answer.status_code, answer.json()["code"]) == (status, code)


async def test_a_well_formed_idempotency_key_reaches_the_endpoint() -> None:
    key = str(uuid.uuid4())
    answer = await call("POST", "/things", {"Idempotency-Key": key})
    assert (answer.status_code, answer.json()) == (200, {"key": key})


def test_the_request_hash_ignores_key_order_and_sees_every_value() -> None:
    assert request_hash({"a": 1, "b": "x"}) == request_hash({"b": "x", "a": 1})
    assert request_hash({"a": 1, "b": "x"}) != request_hash({"a": 2, "b": "x"})
    assert len(request_hash({})) == 32


def context(tenant: uuid.UUID) -> TenantContext:
    return TenantContext(tenant, Actor(kind="staff", audit_id="tests"), "staff", "req-helpers")


def test_a_cursor_works_only_for_its_list_and_tenant() -> None:
    north, south, row = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    staff, roles = Cursors(b"secret", "staff"), Cursors(b"secret", "roles")
    with tenant_scope(context(north)):
        cursor = staff.encode(row)
        assert staff.decode(cursor) == row
        with pytest.raises(InvalidCursor):
            roles.decode(cursor)
        with pytest.raises(InvalidCursor):
            staff.decode(cursor[:-2] + ("AA" if cursor[-2:] != "AA" else "BB"))
        with pytest.raises(InvalidCursor):
            staff.decode("not base64 at all!")
    with tenant_scope(context(south)), pytest.raises(InvalidCursor):
        staff.decode(cursor)


def test_a_page_has_a_next_cursor_only_when_a_row_is_left() -> None:
    ids = [uuid.uuid7() for _ in range(3)]
    cursors = Cursors(b"secret", "things")
    with tenant_scope(context(uuid.uuid7())):
        full = cursors.page(["a", "b", "c"], 2, ids)
        assert full.items == ["a", "b"]
        assert full.next_cursor is not None
        assert cursors.decode(full.next_cursor) == ids[1]
        assert cursors.page(["a", "b"], 2, ids) == CursorPage(["a", "b"], None)
