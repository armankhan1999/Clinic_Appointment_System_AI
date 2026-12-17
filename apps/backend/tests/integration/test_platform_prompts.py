"""The prompt registry of platform revision p005 on `platform_test` (P6-S05-T08; data LLD 2.5, 3.2; backend
LLD 9.9; ADR-216).

Storage for P6-S05-AC1 (a version with its hash and evaluation report), AC2 (a rollout reaches only the
tenants of its stage, and every change is audited) and AC3 (a rollback puts the previous version back). Rows
are arranged as clinic_migrator, the owner; runtime reads run as clinic_test_app.
"""

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import SchemaSet, Settings

from .test_platform_identity import NO_SESSION, AppRole, acting_as, add_operator, sign_in, two_tenants
from .test_platform_schema import on_schema, sqlstate

REPORT = "evals/runs/2026-12-15-0001"
REGISTER = text(
    "insert into prompt_versions (id, prompt_key, version, content_sha256, source_ref, status, "
    "eval_report_ref) values (:id, :key, :version, :sha256, :source, :status, :report)"
)
APPROVE = text("select approve_prompt_version(:session, :id)")
START = text(
    "insert into prompt_rollouts (id, prompt_version_id, tenant_id, percent, status) "
    "values (:id, :version, :tenant, :percent, :status)"
)
MOVE = text("update prompt_rollouts set status = :status where id = :id")
SEEN = text(
    "select v.version, r.tenant_id, r.percent from prompt_rollouts r "
    "join prompt_versions v on v.id = r.prompt_version_id order by v.version, r.percent"
)


@pytest.fixture
def roles(settings: Settings) -> SchemaSet:
    return SchemaSet.named(settings, "test")


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    """clinic_migrator on `platform_test`; each statement commits so the app role sees the rows."""
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app(settings: Settings, test_engine: AsyncEngine) -> AppRole:
    return AppRole(test_engine, settings.db_test_platform_schema)


def version_values(version: int, status: str = "evaluated") -> dict[str, object]:
    """A version as the deploy job registers it: the file's hash, path and commit, and its eval report."""
    return {
        "id": uuid.uuid7(),
        "key": "booking.supervisor",
        "version": version,
        "sha256": hashlib.sha256(f"prompt text {version}".encode()).digest(),
        "source": f"assistant/prompts/booking.supervisor/v{version:03}.md@0f1e2d3",
        "status": status,
        "report": None if status == "draft" else REPORT,
    }


async def register(owner: AsyncConnection, version: int, *, status: str = "evaluated") -> uuid.UUID:
    values = version_values(version, status)
    await owner.execute(REGISTER, values)
    return uuid.UUID(str(values["id"]))


async def approved(owner: AsyncConnection, operator: uuid.UUID, *versions: int) -> list[uuid.UUID]:
    session = await sign_in(owner, operator)
    ids = [await register(owner, version) for version in versions]
    for version_id in ids:
        assert await owner.scalar(APPROVE, {"session": session, "id": version_id}) == version_id
    return ids


async def start(
    owner: AsyncConnection,
    version_id: uuid.UUID,
    *,
    tenant: uuid.UUID | None = None,
    percent: int = 100,
    status: str = "active",
) -> uuid.UUID:
    rollout_id = uuid.uuid7()
    await owner.execute(
        START,
        {"id": rollout_id, "version": version_id, "tenant": tenant, "percent": percent, "status": status},
    )
    return rollout_id


async def refused(owner: AsyncConnection, statement: str, message: str, **parameters: object) -> None:
    with pytest.raises(DBAPIError, match=message) as caught:
        await owner.execute(text(statement), parameters)
    assert sqlstate(caught.value) == "42501", statement


async def test_a_version_keeps_the_text_it_was_registered_with(owner: AsyncConnection) -> None:
    """P6-S05-AC1: a version is one key, number, hash and source for good, approved or not, so a changed
    prompt needs a new version. The report is fixed once the version is evaluated."""
    ravi = await add_operator(owner, "ravi")
    draft = await register(owner, 1, status="draft")
    [live] = await approved(owner, ravi, 2)
    before = (await owner.execute(text("select * from prompt_versions order by version"))).all()
    for change in (
        "update prompt_versions set content_sha256 = sha256('other')",
        "update prompt_versions set source_ref = 'assistant/prompts/booking.supervisor/v009.md@0000000'",
        "update prompt_versions set prompt_key = 'router'",
        "update prompt_versions set version = 9",
        "update prompt_versions set created_at = now() - interval '1 day'",
        "update prompt_versions set id = gen_random_uuid()",
    ):
        for version_id in (draft, live):
            await refused(owner, f"{change} where id = :id", "a prompt version keeps its text", id=version_id)
    await refused(
        owner,
        "update prompt_versions set eval_report_ref = 'evals/runs/other' where id = :id",
        "the evaluation report is recorded before approval",
        id=live,
    )
    await refused(owner, "delete from prompt_versions where id = :id", "retired, not deleted", id=draft)
    assert (await owner.execute(text("select * from prompt_versions order by version"))).all() == before
    with pytest.raises(IntegrityError, match="uq_prompt_versions_prompt_key_version"):
        await register(owner, 2)


async def test_the_registry_refuses_malformed_versions(owner: AsyncConnection) -> None:
    for constraint, overrides in (
        ("ck_prompt_versions_content_sha256", {"sha256": b"short"}),
        ("ck_prompt_versions_prompt_key", {"key": "Booking supervisor"}),
        ("ck_prompt_versions_version", {"version": 0}),
        ("ck_prompt_versions_source_ref", {"source": ""}),
        ("ck_prompt_versions_eval_report", {"report": None}),
    ):
        with pytest.raises(IntegrityError, match=constraint):
            await owner.execute(REGISTER, version_values(1) | overrides)
    assert await owner.scalar(text("select count(*) from prompt_versions")) == 0


async def test_an_operator_approves_only_an_evaluated_version(owner: AsyncConnection) -> None:
    """Backend LLD 9.9: the approver is the operator of the presented session, and only an evaluated version
    is approved. Nothing else writes an approval, not even the table owner acting for the operator."""
    ravi, asha = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    draft, evaluated = await register(owner, 1, status="draft"), await register(owner, 2)
    session = await sign_in(owner, ravi)
    for bad in (None, b"", hashlib.sha256(b"unknown").digest()):
        with pytest.raises(DBAPIError, match=NO_SESSION) as caught:
            await owner.scalar(APPROVE, {"session": bad, "id": evaluated})
        assert sqlstate(caught.value) == "42501"
    with pytest.raises(DBAPIError) as caught:
        await owner.scalar(APPROVE, {"session": session, "id": None})
    assert sqlstate(caught.value) == "22023"
    assert await owner.scalar(APPROVE, {"session": session, "id": draft}) is None
    assert await owner.scalar(APPROVE, {"session": session, "id": uuid.uuid7()}) is None
    forged = (
        "update prompt_versions set status = 'approved', approved_by_operator_id = :who, approved_at = now() "
        "where id = :id"
    )
    await refused(owner, forged, "approved by the acting operator", who=ravi, id=evaluated)
    async with acting_as(owner, asha):
        await refused(owner, forged, "approved by the acting operator", who=ravi, id=evaluated)
    await refused(
        owner,
        "update prompt_versions set approved_by_operator_id = :who where id = :id",
        "an approval is recorded when the version is approved",
        who=ravi,
        id=evaluated,
    )
    for status in ("approved", "retired", "live"):
        with pytest.raises(DBAPIError, match="starts as a draft or evaluated"):
            await register(owner, 3, status=status)

    assert await owner.scalar(APPROVE, {"session": session, "id": evaluated}) == evaluated
    assert await owner.scalar(APPROVE, {"session": session, "id": evaluated}) is None
    row = (
        await owner.execute(
            text(
                "select status, approved_by_operator_id, approved_at <= now() and approved_at >= created_at "
                "from prompt_versions where id = :id"
            ),
            {"id": evaluated},
        )
    ).one()
    assert tuple(row) == ("approved", ravi, True)


async def test_a_version_moves_forward_only_and_is_not_retired_while_it_rolls_out(
    owner: AsyncConnection,
) -> None:
    ravi = await add_operator(owner, "ravi")
    draft = await register(owner, 1, status="draft")
    [live] = await approved(owner, ravi, 2)
    move = text("update prompt_versions set status = :status, eval_report_ref = :report where id = :id")
    await owner.execute(move, {"status": "evaluated", "report": REPORT, "id": draft})
    await refused(
        owner, "update prompt_versions set status = 'draft' where id = :id", "moves forward only", id=draft
    )
    rollout = await start(owner, live, status="planned")
    retire = "update prompt_versions set status = 'retired' where id = :id"
    for status in ("active", "paused"):
        await refused(owner, retire, "end its rollouts first", id=live)
        await owner.execute(MOVE, {"status": status, "id": rollout})
    await refused(owner, retire, "end its rollouts first", id=live)
    await owner.execute(MOVE, {"status": "rolled_back", "id": rollout})
    for version_id in (draft, live):
        await owner.execute(text(retire), {"id": version_id})
        await refused(
            owner,
            "update prompt_versions set status = 'evaluated' where id = :id",
            "moves forward only",
            id=version_id,
        )
    retired = await owner.execute(
        text(
            "select version, approved_by_operator_id from prompt_versions where status = 'retired' "
            "order by version"
        )
    )
    assert [tuple(row) for row in retired] == [(1, None), (2, ravi)]


async def test_only_an_approved_version_rolls_out(owner: AsyncConnection) -> None:
    """CTL-51 and backend LLD 9.9: a version whose gate did not pass never reaches a tenant."""
    ravi = await add_operator(owner, "ravi")
    draft, evaluated = await register(owner, 1, status="draft"), await register(owner, 2)
    [live] = await approved(owner, ravi, 3)
    await owner.execute(text("update prompt_versions set status = 'retired' where id = :id"), {"id": live})
    for version_id in (draft, evaluated, live, uuid.uuid7()):
        for status in ("planned", "active"):
            with pytest.raises(DBAPIError, match="only an approved prompt version rolls out") as caught:
                await start(owner, version_id, status=status)
            assert sqlstate(caught.value) == "42501"
    assert await owner.scalar(text("select count(*) from prompt_rollouts")) == 0


async def test_a_rollout_widens_in_place_ends_and_can_be_rolled_back(owner: AsyncConnection) -> None:
    """P6-S05-AC2 and AC3: the stages of a rollout, with the database's times. A completed rollout can still
    be rolled back, so the last completed version becomes the previous one again."""
    tenant_a, _ = await two_tenants(owner)
    ravi = await add_operator(owner, "ravi")
    [first, second] = await approved(owner, ravi, 1, 2)
    canary = await start(owner, second, tenant=tenant_a)
    everyone = await start(owner, second, percent=10, status="planned")
    with pytest.raises(IntegrityError, match="ux_prompt_rollouts_live"):
        await start(owner, second, percent=50)
    with pytest.raises(IntegrityError, match="ck_prompt_rollouts_percent"):
        await owner.execute(text("update prompt_rollouts set percent = 101 where id = :id"), {"id": everyone})
    for change, value in (
        ("update prompt_rollouts set prompt_version_id = :value where id = :id", first),
        ("update prompt_rollouts set tenant_id = :value where id = :id", tenant_a),
    ):
        await refused(owner, change, "a rollout keeps its version and tenant", value=value, id=everyone)
    for status in ("paused", "completed"):
        await refused(
            owner,
            "update prompt_rollouts set status = :status where id = :id",
            "a rollout moves",
            status=status,
            id=everyone,
        )
    await owner.execute(MOVE, {"status": "active", "id": everyone})
    await owner.execute(text("update prompt_rollouts set percent = 100 where id = :id"), {"id": everyone})
    await owner.execute(MOVE, {"status": "completed", "id": everyone})
    await owner.execute(MOVE, {"status": "completed", "id": canary})
    await refused(
        owner, "update prompt_rollouts set percent = 10 where id = :id", "ended rollout", id=everyone
    )
    await refused(
        owner, "update prompt_rollouts set status = 'active' where id = :id", "a rollout moves", id=everyone
    )
    await owner.execute(MOVE, {"status": "rolled_back", "id": everyone})
    await refused(
        owner,
        "update prompt_rollouts set status = 'completed' where id = :id",
        "a rollout moves",
        id=everyone,
    )
    await refused(owner, "delete from prompt_rollouts where id = :id", "ended, not deleted", id=canary)
    # The same version rolls out again only as a new rollout; a forged time is replaced by the database's.
    forged = uuid.uuid7()
    await owner.execute(
        text(
            "insert into prompt_rollouts (id, prompt_version_id, percent, status, started_at, ended_at) "
            "values (:id, :version, 100, 'active', '2020-01-01', '2020-01-02')"
        ),
        {"id": forged, "version": second},
    )
    rows = (
        await owner.execute(
            text(
                "select id, status, percent, version, started_at > now() - interval '5 minutes' as started, "
                "ended_at >= started_at as ended from prompt_rollouts order by created_at"
            )
        )
    ).all()
    assert [tuple(row) for row in rows] == [
        (canary, "completed", 100, 2, True, True),
        (everyone, "rolled_back", 100, 5, True, True),
        (forged, "active", 100, 1, True, None),
    ]


async def test_a_tenant_reads_only_its_own_and_the_shared_rollouts(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P6-S05-AC2: tenant A's canary is visible to tenant A alone; a rollout for every tenant to both. A read
    without a tenant fails, and the app role changes neither table."""
    tenant_a, tenant_b = await two_tenants(owner)
    ravi = await add_operator(owner, "ravi")
    [first, second] = await approved(owner, ravi, 1, 2)
    await start(owner, first, percent=100)
    # Even while every rollout is shared, a read without a tenant is refused, not answered.
    async with app.connect() as conn:
        with pytest.raises(DBAPIError, match="tenant context is not set"):
            await conn.execute(SEEN)
    await start(owner, second, tenant=tenant_a)
    async with app.connect(tenant_a) as conn:
        assert [tuple(row) for row in await conn.execute(SEEN)] == [(1, None, 100), (2, tenant_a, 100)]
    async with app.connect(tenant_b) as conn:
        assert [tuple(row) for row in await conn.execute(SEEN)] == [(1, None, 100)]
        # The registry itself holds no tenant's data (template T3).
        assert await conn.scalar(text("select count(*) from prompt_versions")) == 2
    for statement in (
        "update prompt_rollouts set percent = 0",
        "update prompt_versions set status = 'retired'",
        "delete from prompt_rollouts",
        "insert into prompt_rollouts (prompt_version_id, percent) values (gen_random_uuid(), 100)",
        "select approve_prompt_version(sha256('x'), gen_random_uuid())",
    ):
        async with app.connect(tenant_b) as conn:
            with pytest.raises(DBAPIError) as caught:
                await conn.execute(text(statement))
            assert sqlstate(caught.value) == "42501", statement


async def test_prompt_privileges_are_no_wider_than_the_registry_needs(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    """The ops role registers versions and moves rollouts, and cannot name an approver, a hash or a time on
    an existing row. Only the assistant (the app role) reads rollouts."""
    schema = settings.db_test_platform_schema
    runtime = [roles.app_role, roles.gateway_role, roles.maintenance_role, roles.platform_ops_role]
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select r, t, p from unnest(cast(:roles as text[])) r, "
                "unnest(array['prompt_versions', 'prompt_rollouts']) t, "
                "unnest(array['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', "
                "'TRIGGER']) p "
                "where has_table_privilege(r, format('%I.%I', cast(:schema as text), t), p)"
            ),
            {"roles": runtime, "schema": schema},
        )
        tables = {tuple(row) for row in rows}
        rows = await conn.execute(
            text(
                "select r, c.relname, a.attname, p from unnest(cast(:roles as text[])) r, pg_attribute a "
                "join pg_class c on c.oid = a.attrelid join pg_namespace n on n.oid = c.relnamespace, "
                "unnest(array['INSERT', 'UPDATE']) p where n.nspname = :schema and a.attnum > 0 "
                "and c.relname in ('prompt_versions', 'prompt_rollouts') "
                "and has_column_privilege(r, c.oid, a.attnum, p)"
            ),
            {"roles": runtime, "schema": schema},
        )
        columns = {tuple(row) for row in rows}
    ops = roles.platform_ops_role
    assert tables == {(role, "prompt_versions", "SELECT") for role in runtime} | {
        (role, "prompt_rollouts", "SELECT") for role in (roles.app_role, ops)
    }
    writable = {
        ("prompt_versions", "INSERT"): (
            "id", "prompt_key", "version", "content_sha256", "source_ref", "status", "eval_report_ref",
        ),
        ("prompt_versions", "UPDATE"): ("status", "eval_report_ref"),
        ("prompt_rollouts", "INSERT"): ("id", "prompt_version_id", "tenant_id", "percent", "status"),
        ("prompt_rollouts", "UPDATE"): ("percent", "status"),
    }  # fmt: skip
    assert columns == {
        (ops, table, column, privilege) for (table, privilege), names in writable.items() for column in names
    }


async def test_every_change_of_a_version_or_rollout_is_audited(owner: AsyncConnection) -> None:
    """P6-S05-AC2: approval names the operator; a promotion keeps the percentage before and after."""
    tenant_a, _ = await two_tenants(owner)
    ravi = await add_operator(owner, "ravi")
    [version_id] = await approved(owner, ravi, 1)
    rollout = await start(owner, version_id, tenant=tenant_a, percent=10)
    await owner.execute(text("update prompt_rollouts set percent = 100 where id = :id"), {"id": rollout})
    rows = (
        await owner.execute(
            text(
                "select action, actor_type, case actor_type when 'operator' then actor_id end as operator, "
                "tenant_id, target_id, before_image ->> 'percent' as was, after_image ->> 'percent' as now, "
                "after_image ->> 'status' as status, after_image ? 'content_sha256' as hashed "
                "from platform_audit_log order by id"
            )
        )
    ).all()
    assert [tuple(row) for row in rows] == [
        ("prompt_versions.insert", "system", None, None, str(version_id), None, None, "evaluated", True),
        (
            "prompt_versions.update",
            "operator",
            str(ravi),
            None,
            str(version_id),
            None,
            None,
            "approved",
            True,
        ),
        ("prompt_rollouts.insert", "system", None, tenant_a, str(rollout), None, "10", "active", False),
        ("prompt_rollouts.update", "system", None, tenant_a, str(rollout), "10", "100", "active", False),
    ]


async def test_a_rollout_and_a_retirement_at_the_same_time_cannot_both_win(
    settings: Settings, platform_engine: AsyncEngine, owner: AsyncConnection
) -> None:
    """The version's row lock settles the race: the second of the two waits, then sees the first."""
    ravi = await add_operator(owner, "ravi")
    [version_id] = await approved(owner, ravi, 1)
    async with on_schema(platform_engine, settings.db_test_platform_schema) as other:
        await other.execute(
            START,
            {"id": uuid.uuid7(), "version": version_id, "tenant": None, "percent": 5, "status": "planned"},
        )
        retire = asyncio.create_task(
            refused(
                owner,
                "update prompt_versions set status = 'retired' where id = :id",
                "end its rollouts first",
                id=version_id,
            )
        )
        await asyncio.sleep(1)
        assert not retire.done()
        await other.commit()
        await retire
