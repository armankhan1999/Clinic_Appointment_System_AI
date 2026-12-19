"""Revision 0030: a family member's name may be 2 to 100 characters (E06-S02-AC2), and a downgrade never
shortens one."""

import subprocess
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import Settings
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .test_tenant_foundation import reset_engines, schema_tx

ADD_PATIENT = text("insert into patients (id, full_name, registered_via) values (:id, :name, 'staff')")


async def add_patient(engine: AsyncEngine, schema: str, name: str) -> None:
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        await conn.execute(ADD_PATIENT, {"id": uuid.uuid7(), "name": name})


async def test_a_name_may_be_100_characters_and_a_downgrade_never_shortens_one(
    settings: Settings, migrator_engine: AsyncEngine, test_engine: AsyncEngine, clean_db: None
) -> None:
    schema = settings.db_test_schema
    longest = "Ka" * 50
    await add_patient(migrator_engine, schema, longest)
    for refused in ("K" * 101, "Kamla 2", "K"):
        with pytest.raises(IntegrityError, match="ck_patients_full_name"):
            await add_patient(migrator_engine, schema, refused)
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0023")
        assert "0030 downgrade refused: 1 patient name(s) are longer than 60" in caught.value.stderr
        assert longest not in caught.value.stderr + caught.value.stdout
        await reset_engines(migrator_engine)
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text("update patients set full_name = 'Kamla Devi'"))
        run_alembic(settings, "downgrade", "0023")
        await reset_engines(migrator_engine, test_engine)
        with pytest.raises(IntegrityError, match="ck_patients_full_name"):
            await add_patient(migrator_engine, schema, "K" * 61)
        [name] = await names(migrator_engine, schema)
        assert name == "Kamla Devi", "the downgrade keeps the rows as they are"
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
    await add_patient(migrator_engine, schema, longest)


async def names(engine: AsyncEngine, schema: str) -> list[str]:
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        return list((await conn.execute(text("select full_name from patients order by id"))).scalars())
