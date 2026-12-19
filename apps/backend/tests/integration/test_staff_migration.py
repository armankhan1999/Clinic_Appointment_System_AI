"""The move of the Phase 1 accounts to a work email, and a hospital's first chain admin
(P3-S03-AC1, AC4, AC5)."""

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import StaffUser
from clinic.identity.jobs import FIRST_ADMIN_JOB, staff_jobs
from clinic.shared.db import tenant_session
from clinic.shared.errors import Conflict
from clinic.shared.tenancy import TENANT_1_ID, Actor, TenantContext, tenant_scope

from .api_harness import PASSWORD as OLD_PASSWORD
from .api_harness import add_staff, api_client
from .test_staff_accounts_api import ACCEPT, token_in_mail
from .test_staff_sign_in_api import LOGIN, ME, World, world
from .test_tenant_foundation import schema_tx

__all__ = ["world"]

PEOPLE = ("desk.one", "owner", "left", "no.email", "clash")
EMAILS = {
    "desk.one": "desk.one@clinic.example",
    "owner": "owner@clinic.example",
    "left": "left@clinic.example",
    "clash": "owner@clinic.example",
}


async def register_phase1_hospital(world: World) -> None:
    """Every real platform schema lists tenant 1 from p001; the test one starts empty."""
    await world.platform(
        "insert into tenants (id, slug, legal_name, display_name, status, db_cluster_id, kms_key_arn) "
        "select :id, 'phase-one', 'Phase One Clinic', 'Phase One Clinic', 'active', id, 'local:key-file' "
        "from db_clusters limit 1",
        id=TENANT_1_ID,
    )
    await world.platform("insert into tenant_controls (tenant_id) values (:id)", id=TENANT_1_ID)


async def test_phase1_accounts_move_with_their_role_and_without_their_password(
    world: World, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await register_phase1_hospital(world)
    for username in PEOPLE:
        await add_staff(session_factory, username, "admin" if username == "owner" else "receptionist")
    async with tenant_session(session_factory) as session:
        await session.execute(update(StaffUser).where(StaffUser.username == "left").values(active=False))
        hashes = list(await session.scalars(select(StaffUser.password_hash)))
    settings = world.settings.model_copy(
        update={
            "db_platform_schema": world.settings.db_test_platform_schema,
            "staff_app_origin": "https://staff.example.test",
        }
    )
    job = staff_jobs(settings, session_factory, world.mail).phase1_migration

    world.mail.down = True
    failed = await job.run({"desk.one": EMAILS["desk.one"]})
    world.mail.down = False
    report = {each.username: each.outcome for each in await job.run(EMAILS)}
    again = {each.username: each.outcome for each in await job.run(EMAILS)}

    assert {each.username: each.outcome for each in failed}["desk.one"] == "mail_failed"
    # In the order of the usernames: "clash" asks first for the address it shares with "owner".
    assert report == {
        "clash": "migrated",
        "desk.one": "migrated",
        "left": "inactive",
        "no.email": "no_email",
        "owner": "email_taken",
    }
    assert again == {**report, "clash": "already", "desk.one": "already"}
    letters = "".join(mail.text for mail in world.mail.mails)
    assert not [each for each in hashes if each and each in letters]
    async with schema_tx(world.tenants, world.settings.db_test_schema, TENANT_1_ID) as conn:
        roles = await conn.execute(
            text(
                "select s.username, r.code, m.branch_id from memberships m join roles r on r.id = m.role_id "
                "join staff_users s on s.id = m.staff_user_id where m.status = 'active' order by 1"
            )
        )
        assert [tuple(row) for row in roles] == [
            ("clash", "front_desk_executive", None),
            ("desk.one", "front_desk_executive", None),
        ]
        audited = await conn.scalar(text("select count(*) from audit_log where action = 'staff.migrated'"))
    assert audited == 3, "one per person and run that got as far as an invitation"

    token = token_in_mail(world)  # the last letter went to desk.one
    old = {"username": "desk.one", "password": OLD_PASSWORD}
    async with api_client(world.settings, session_factory, mail=world.mail) as client:
        assert (await client.post(LOGIN, json=old)).status_code == 200, "nobody is locked out by the move"
        new = {"token": token, "password": "a long enough password"}
        assert (await client.post(ACCEPT, json=new)).status_code == 204
        assert (await client.get(ME)).status_code == 401, "the old session ends with the old password"
        assert (await client.post(LOGIN, json=old)).status_code == 401
        me = await world.sign_in(client, EMAILS["desk.one"])
    assert me["scopes"] == [{"role": "front_desk_executive", "branch_id": None, "department_id": None}]


async def test_a_hospital_gets_one_first_chain_admin(
    world: World, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    settings = world.settings.model_copy(
        update={
            "db_platform_schema": world.settings.db_test_platform_schema,
            "staff_app_origin": "https://staff.example.test",
        }
    )
    job = staff_jobs(settings, session_factory, world.mail).first_chain_admin
    context = TenantContext(
        tenant_id=world.south,
        actor=Actor(kind="system", audit_id=FIRST_ADMIN_JOB),
        source="job",
        request_id="first-admin-test",
    )
    with tenant_scope(context):
        await job.run("owner@south.example", "Olivia Owner")
        with pytest.raises(Conflict):
            await job.run("second@south.example", "Second Owner")
    token = token_in_mail(world)
    async with api_client(world.settings, session_factory, mail=world.mail) as client:
        accepted = await client.post(ACCEPT, json={"token": token, "password": "a long enough password"})
        assert accepted.status_code == 204
        me = await world.sign_in(client, "owner@south.example")
    assert (me["tenant"]["name"], [each["role"] for each in me["scopes"]]) == (
        "South Hospital",
        ["chain_admin"],
    )
    async with tenant_session(session_factory) as session:
        others = await session.scalar(
            select(func.count()).select_from(StaffUser).where(StaffUser.email.is_not(None))
        )
    assert others == 0, "tenant 1 got nothing"
