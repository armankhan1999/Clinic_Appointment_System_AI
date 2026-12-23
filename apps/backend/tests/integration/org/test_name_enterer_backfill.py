"""Revision 0036's backfill of who entered a doctor's name (security review, E09-S01-AC3): it is set only when
created_by and every staff actor who created the doctor or sent its name are one person. Anywhere else it
stays NULL, so the registration check refuses every one of them. A doctor.update audit row lists the fields
sent and, separately, those that changed. All names are synthetic."""

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import Connection, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from batching import BackfillResult, run_backfill
from clinic.config import Settings
from clinic.db.models import AuditLog, Doctor, StaffUser
from clinic.shared.tenancy import TENANT_1_ID

from ..api_harness import add_staff, api_client, login
from ..scheduling.chain import NOW, build_chain

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")
VERSIONS = Path(__file__).resolve().parents[3] / "migrations" / "tenant" / "versions"


def revision_0036() -> ModuleType:
    spec = importlib.util.spec_from_file_location("revision_0036", VERSIONS / "0036_registration_enterers.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def backfill_as_0036(engine: AsyncEngine, schema: str) -> BackfillResult:
    """As the revision runs it: AUTOCOMMIT with search_path on the schema, once per tenant."""
    tenant = str(TENANT_1_ID)

    def run(sync: Connection) -> BackfillResult:
        job = revision_0036().NAME_ENTERERS
        return run_backfill(sync, job, tenant_id=tenant, parameters={"tenant_id": tenant})

    async with engine.connect() as conn:
        auto = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await auto.execute(text("select set_config('search_path', :s, false)"), {"s": schema})
        try:
            return await auto.run_sync(run)
        finally:
            await auto.execute(text("reset search_path"))


async def test_the_name_enterer_is_backfilled_only_when_it_is_one_person(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory, patients=0)
    for name in ("wendy", "victor", "uma"):
        await add_staff(session_factory, name, "admin")
    created: dict[str, uuid.UUID] = {}
    async with api_client(settings, session_factory, clock=lambda: NOW) as w:
        w_csrf = await login(w, "wendy")
        for key in ("alone", "renamed", "specialty", "resent"):
            response = await w.post(
                "/api/v1/doctors",
                json={"name": f"Dr. {key.title()} Nair", "specialty": "Dermatology"},
                headers={**w_csrf, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert response.status_code == 201, response.text
            created[key] = uuid.UUID(response.json()["id"])
    async with api_client(settings, session_factory, clock=lambda: NOW) as v:
        v_csrf = await login(v, "victor")
        edits = {
            "renamed": {"name": "Dr. Renamed Nair Menon"},
            "specialty": {"specialty": "Dermatology and Venereology"},
            "resent": {"name": "Dr. Resent Nair", "specialty": "Dermatology"},
        }
        for key, body in edits.items():
            response = await v.patch(f"/api/v1/doctors/{created[key]}", json=body, headers=v_csrf)
            assert response.status_code == 200, response.text

    async with session_factory() as session:
        users = {user.username: user.id for user in await session.scalars(select(StaffUser))}
        audited = {
            row.args_json["doctor_id"]: (row.args_json["fields"], row.args_json["changed"])
            for row in await session.scalars(select(AuditLog).where(AuditLog.action == "doctor.update"))
        }
        assert audited == {
            str(created["renamed"]): (["name"], ["name"]),
            str(created["specialty"]): (["specialty"], ["specialty"]),
            str(created["resent"]): (["name", "specialty"], []),
        }, "the fields sent, and separately the fields that changed"
        # As before 0036: no enterer recorded. The chain's doctors have no audit rows; two get a creator.
        await session.execute(update(Doctor).values(name_entered_by=None))
        await session.execute(update(Doctor).where(Doctor.id == chain.rao).values(created_by=users["uma"]))
        await session.execute(
            update(Doctor).where(Doctor.id == created["alone"]).values(created_by=users["uma"])
        )
        await session.commit()

    result = await backfill_as_0036(migrator_engine, settings.db_test_schema)

    async with session_factory() as session:
        entered = {doctor.id: doctor.name_entered_by for doctor in await session.scalars(select(Doctor))}
    assert entered[created["specialty"]] == users["wendy"], "a specialty edit does not enter the name"
    assert entered[chain.rao] == users["uma"], "created_by alone"
    assert entered[created["alone"]] is None, "created_by and the creating actor differ"
    assert entered[created["renamed"]] is None, "renamed by a second person"
    assert entered[created["resent"]] is None, "the sender of the name is a candidate"
    assert entered[chain.mehta] is None, "nobody is known"
    assert result.rows_written == 2
