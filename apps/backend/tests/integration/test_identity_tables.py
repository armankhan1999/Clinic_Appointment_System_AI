"""Tenant revision 0010 on Postgres: the identity tables keep tenants apart, Phase 1 accounts survive the
round trip, and a downgrade never drops an account silently (P3-S01-T03; data LLD 3.3, 4.1 rule M-12)."""

import subprocess
import uuid

import pytest
from rollback_proof import schema_objects
from sqlalchemy import insert, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import StaffUser
from clinic.identity.infra.models import Membership
from clinic.shared.tenancy import TENANT_1_ID
from fingerprint import TableFingerprint, fingerprint_tables

from .conftest import run_alembic
from .factories import (
    future_slot,
    make_appointment,
    make_clinic_settings,
    make_doctor,
    make_patient,
)
from .isolation import ISOLATED, isolation_of
from .test_tenant_foundation import TENANT_B_ID, reset_engines, schema_tx

Factory = async_sessionmaker[AsyncSession]
IDS = ("staff", "reviewer", "role", "mapping", "review", "holder")

# One row per table, parents first; every `:name` in IDS is an id of the tenant in context.
ROWS = {
    "staff_users": "insert into staff_users (id, email, cognito_sub, display_name) values "
    "(:staff, 'nurse@hospital.example', 'sub-nurse', 'Nurse One'), "
    "(:reviewer, 'admin@hospital.example', 'sub-admin', 'Admin One')",
    "roles": "insert into roles (id, code, name) values (:role, 'front_desk', 'Front desk')",
    "role_permissions": "insert into role_permissions (role_id, permission_code) values "
    "(:role, 'appointments.overbook')",
    "idp_group_mappings": "insert into idp_group_mappings (id, idp_connection_id, group_name, role_id) "
    "values (:mapping, gen_random_uuid(), 'SH-FrontDesk', :role)",
    "memberships": "insert into memberships (staff_user_id, role_id, idp_group_mapping_id) values "
    "(:staff, :role, :mapping)",
    "patient_sessions": "insert into patient_sessions (account_holder_id, token_hash, verified_by, "
    "expires_at) values (:holder, sha256(uuid_send(:staff)), 'otp_sms', "
    "now() + interval '2 hours')",
    "otp_challenges": "insert into otp_challenges (destination_bidx, destination_last4, channel, purpose, "
    "code_hash, salt, expires_at) values (sha256('a'), '0101', 'sms', 'patient_login', sha256('b'), "
    "decode(repeat('00', 16), 'hex'), now() + interval '5 minutes')",
    "staff_invitations": "insert into staff_invitations (staff_user_id, token_hash, email, expires_at) "
    "values (:staff, sha256(uuid_send(:role)), 'nurse@hospital.example', "
    "now() + interval '7 days')",
    "access_reviews": "insert into access_reviews (id, period_label, due_date) values "
    "(:review, '2027-Q2', '2027-06-30')",
    "access_review_items": "insert into access_review_items (access_review_id, staff_user_id, snapshot_doc) "
    "values (:review, :staff, '{\"schema_version\": 1}')",
}
# Who signs in. The table and the session's key to it come with revision 0013, after 0010.
HOLDER = "insert into account_holders (id, telegram_user_id) values (:holder, 7001)"


async def write_rows(conn: AsyncConnection, *first: str) -> dict[str, uuid.UUID]:
    ids = {name: uuid.uuid7() for name in IDS}
    for statement in (*first, *ROWS.values()):
        clause = text(statement)
        await conn.execute(clause, {name: ids[name] for name in clause.compile().params})
    return ids


async def add_tenant_b(engine: AsyncEngine, schema: str) -> None:
    async with schema_tx(engine, schema, TENANT_B_ID) as conn:
        await conn.execute(
            text(
                "insert into organisations (tenant_id, legal_name, display_name, kind) "
                "values (:t, 'Sunrise Hospitals', 'Sunrise Hospitals', 'chain')"
            ),
            {"t": TENANT_B_ID},
        )


async def phase1_rows(engine: AsyncEngine, schema: str) -> dict[str, TableFingerprint]:
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        result: dict[str, TableFingerprint] = await conn.run_sync(
            lambda sync: fingerprint_tables(sync, schema)
        )
        return result


async def test_the_identity_tables_keep_tenants_apart(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """The same e-mail address and role code in two tenants, and no way from one to the other."""
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    ids: dict[uuid.UUID, dict[str, uuid.UUID]] = {}
    for tenant_id in (TENANT_1_ID, TENANT_B_ID):
        async with schema_tx(test_engine, schema, tenant_id) as conn:
            ids[tenant_id] = await write_rows(conn, HOLDER)

    report = await isolation_of(test_engine, schema, ROWS, me=TENANT_B_ID, other=TENANT_1_ID)
    assert report == dict.fromkeys(ROWS, ISOLATED)

    with pytest.raises(IntegrityError) as caught:
        async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
            await conn.execute(
                text("insert into memberships (staff_user_id, role_id) values (:staff, :role)"),
                {"staff": ids[TENANT_B_ID]["reviewer"], "role": ids[TENANT_1_ID]["role"]},
            )
    assert getattr(caught.value.orig, "sqlstate", None) == "23503"


async def test_a_membership_scope_exists_once_even_for_every_branch(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """NULL means every branch, so two NULL scopes are the same grant (NULLS NOT DISTINCT)."""
    schema = settings.db_test_schema
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        ids = await write_rows(conn, HOLDER)
    again = insert(Membership).values(staff_user_id=ids["staff"], role_id=ids["role"])
    with pytest.raises(IntegrityError) as caught:
        async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(again)
    assert "uq_memberships_scope" in str(caught.value.orig)


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        ("insert into staff_users (display_name) values ('No Login')", "ck_staff_users_identity"),
        (
            "insert into staff_users (display_name, email) values ('Mixed', 'Mixed@hospital.example')",
            "ck_staff_users_email",
        ),
        (
            "insert into staff_users (display_name, email, federated_subject) "
            "values ('Half', 'half@hospital.example', 'subject-1')",
            "ck_staff_users_federated",
        ),
    ],
)
async def test_an_account_needs_a_usable_identity(
    settings: Settings, clean_db: None, test_engine: AsyncEngine, statement: str, constraint: str
) -> None:
    with pytest.raises(DBAPIError) as caught:
        async with schema_tx(test_engine, settings.db_test_schema, TENANT_1_ID) as conn:
            await conn.execute(text(statement))
    assert constraint in str(caught.value.orig)


async def test_round_trip_keeps_phase1_rows_and_refuses_to_drop_accounts(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_clinic_settings(session)  # 0011 makes the branch from them on the way back up
        doctor, patient = await make_doctor(session), await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        session.add(
            StaffUser(
                username="seed_desk",
                display_name="Seed Desk",
                password_hash="placeholder-hash",
                role="receptionist",
            )
        )
        await session.commit()
    before = await phase1_rows(migrator_engine, schema)
    try:
        run_alembic(settings, "downgrade", "0009")
        at_0009 = await schema_objects(settings, schema)
        await reset_engines(migrator_engine, test_engine)
        assert await phase1_rows(migrator_engine, schema) == before

        run_alembic(settings, "upgrade", "0010")
        await reset_engines(migrator_engine, test_engine)
        assert await phase1_rows(migrator_engine, schema) == before

        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await write_rows(conn)
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "-x", "allow_data_loss=0010", "downgrade", "0009")
        assert "0010 downgrade refused: 2 staff account(s)" in caught.value.stderr

        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(
                text(
                    "update staff_users set username = cast(id as text), password_hash = 'placeholder-hash', "
                    "role = 'admin' where username is null"
                )
            )
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0009")
        assert "0010 downgrade refused" in caught.value.stderr
        assert "'staff_users': 2" in caught.value.stderr
        assert "'memberships': 1" in caught.value.stderr
        assert "hospital.example" not in caught.value.stderr + caught.value.stdout

        run_alembic(settings, "-x", "allow_data_loss=0010", "downgrade", "0009")
        assert await schema_objects(settings, schema) == at_0009
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
