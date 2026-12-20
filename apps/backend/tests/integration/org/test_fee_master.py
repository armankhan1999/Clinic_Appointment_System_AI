"""The price list through the real app (E09-S02-T02, E01-S05-T02): rupee text to paise, the most specific
dated row, overlaps named, history kept on a dated change, HIS-mastered branches read-only, another
tenant's item 404 and every change audited with old and new paise."""

import uuid
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import AuditLog
from clinic.org.app.fee_master import FeeMaster
from clinic.org.contracts import FeeQuery
from clinic.org.infra.models import Branch, FeeSchedule
from clinic.scheduling.app.booking import BookingRequest
from clinic.scheduling.contracts import last_completed_visit
from clinic.shared.db import tenant_session

from ..api_harness import add_staff, api_client, login
from ..scheduling.chain import MONDAY, NOW, at, build_chain, scheduling
from ..test_identity_tables import add_tenant_b
from ..test_tenant_foundation import TENANT_B_ID, schema_tx

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")
APRIL_1 = date(2031, 4, 1)


def keyed(csrf: dict[str, str]) -> dict[str, str]:
    return {**csrf, "Idempotency-Key": f"fee-{uuid.uuid4().hex}"}


async def test_central_price_branch_override_and_the_rules_of_a_change(
    settings: Settings, session_factory: Factory
) -> None:
    chain = await build_chain(session_factory, patients=0)
    async with session_factory() as session:
        await session.execute(update(Branch).where(Branch.id == chain.indiranagar).values(price_master="his"))
        await session.commit()
    await add_staff(session_factory, "boss", "admin")
    await add_staff(session_factory, "desk", "receptionist")
    central = {
        "visit_type": "new",
        "department_id": str(chain.ortho),
        "fee": "800",
        "effective_from": "2031-03-01",
    }

    async with api_client(settings, session_factory, clock=lambda: NOW) as client:
        csrf = await login(client, "boss")
        typos = [
            await client.post("/api/v1/fee-items", json={**central, "fee": fee}, headers=keyed(csrf))
            for fee in ("-5", "12.345", "eight hundred")
        ]
        made = await client.post("/api/v1/fee-items", json=central, headers=keyed(csrf))
        override = {
            **central,
            "branch_id": str(chain.whitefield),
            "fee": "1000",
            "effective_from": "2031-04-01",
        }
        key = keyed(csrf)
        first, again = [await client.post("/api/v1/fee-items", json=override, headers=key) for _ in range(2)]
        overlap = await client.post("/api/v1/fee-items", json={**central, "fee": "900"}, headers=keyed(csrf))
        his = await client.post(
            "/api/v1/fee-items", json={**override, "branch_id": str(chain.indiranagar)}, headers=keyed(csrf)
        )
        listed = await client.get("/api/v1/fee-items", params={"department_id": str(chain.ortho)})
        item = made.json()
        stale = await client.patch(
            f"/api/v1/fee-items/{item['id']}",
            json={"fee": "850", "effective_from": "2031-05-01"},
            headers={**csrf, "If-Match": '"9"'},
        )
        dated = await client.patch(
            f"/api/v1/fee-items/{item['id']}",
            json={"fee": "850", "effective_from": "2031-05-01"},
            headers={**csrf, "If-Match": made.headers["ETag"]},
        )
        missing = await client.patch(
            f"/api/v1/fee-items/{uuid.uuid4()}", json={"fee": "1"}, headers={**csrf, "If-Match": '"1"'}
        )
        await client.post("/api/v1/auth/logout", headers=csrf)
        desk = await login(client, "desk")
        desk_reads = await client.get("/api/v1/fee-items", params={"central": "true"})
        desk_writes = await client.post("/api/v1/fee-items", json=central, headers=keyed(desk))

    assert [r.status_code for r in typos] == [422, 422, 422], "E01-S05-AC2"
    assert {e["code"] for r in typos for e in r.json()["errors"]} == {"invalid_amount"}
    assert (made.status_code, item["fee_paise"], item["effective_from"]) == (201, 80_000, "2031-03-01")
    assert (first.status_code, again.status_code, again.headers.get("Idempotent-Replayed")) == (
        201,
        201,
        "true",
    )
    assert again.json()["id"] == first.json()["id"]
    assert overlap.status_code == 409, "E09-S02-AC2"
    assert overlap.json()["reason"] == "fee_period_overlap"
    assert overlap.json()["period"] == {
        "fee_item_id": item["id"],
        "effective_from": "2031-03-01",
        "effective_to": None,
    }
    assert (his.status_code, his.json()["code"]) == (409, "MANAGED_BY_HIS"), "E01-S05-AC4"
    assert [(i["branch_id"], i["fee_paise"]) for i in listed.json()["items"]] == [
        (None, 80_000),
        (str(chain.whitefield), 100_000),
    ]
    assert (stale.status_code, missing.status_code) == (412, 404)
    assert dated.status_code == 200, dated.text
    changed = dated.json()
    assert (changed["item"]["fee_paise"], changed["item"]["effective_from"]) == (85_000, "2031-05-01")
    assert (changed["previous"]["id"], changed["previous"]["effective_to"]) == (item["id"], "2031-05-01"), (
        "E01-S05-AC3: the old price stays for dates before the change"
    )
    assert (desk_reads.status_code, [i["fee_paise"] for i in desk_reads.json()["items"]]) == (
        200,
        [80_000, 85_000],
    )
    assert desk_writes.status_code == 403

    fees = FeeMaster(last_visit=last_completed_visit)
    on_april_1 = at(APRIL_1, 10)

    def query(branch: uuid.UUID) -> FeeQuery:
        return FeeQuery(chain.rao, branch, chain.ortho, "new", on_april_1, ZoneInfo("Asia/Kolkata"))

    async with tenant_session(session_factory) as session:
        whitefield = await fees.fee_for(session, query(chain.whitefield))
        koramangala = await fees.fee_for(session, query(chain.koramangala))
        audit = (await session.scalars(select(AuditLog).where(AuditLog.action == "fees.price_changed"))).all()
    assert whitefield is not None
    assert koramangala is not None
    assert (whitefield.fee_paise, koramangala.fee_paise) == (100_000, 80_000), "E01-S05-AC1"
    assert whitefield.fee_schedule_id == uuid.UUID(first.json()["id"]), "E09-S02-AC5"
    assert len(audit) == 3, "E09-S02-AC6: two creations and the dated change; refusals write nothing"
    assert all(len(row.after_hash or b"") == 32 for row in audit)
    dated_row = next(row for row in audit if row.entity_id == changed["item"]["id"])
    assert (dated_row.args_json["old_paise"], dated_row.args_json["new_paise"]) == (80_000, 85_000)


async def test_a_used_price_changes_only_from_a_later_date_his_rows_are_read_only_and_tenants_apart(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory)
    async with session_factory() as session:
        used = FeeSchedule(
            branch_id=chain.whitefield,
            visit_type="new",
            fee_paise=50_000,
            effective_from=MONDAY - timedelta(days=30),
        )
        synced = FeeSchedule(
            branch_id=chain.koramangala,
            visit_type="new",
            fee_paise=70_000,
            effective_from=MONDAY,
            source="his",
        )
        session.add_all([used, synced])
        await session.commit()
    booked = await scheduling(session_factory).booking.book(
        BookingRequest(chain.patients[0], chain.rao, chain.whitefield, at(MONDAY, 9), "desk")
    )
    assert booked.fee_schedule_id == used.id
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        theirs = await conn.scalar(
            text(
                "insert into fee_schedules (tenant_id, visit_type, fee_paise, effective_from) "
                "values (:t, 'new', 90000, date '2031-01-01') returning id"
            ),
            {"t": TENANT_B_ID},
        )
    await add_staff(session_factory, "boss", "admin")
    async with api_client(settings, session_factory, clock=lambda: NOW) as client:
        csrf = await login(client, "boss")
        version = {**csrf, "If-Match": '"1"'}
        in_place = await client.patch(f"/api/v1/fee-items/{used.id}", json={"fee": "600"}, headers=version)
        later = await client.patch(
            f"/api/v1/fee-items/{used.id}",
            json={"fee": "600", "effective_from": "2031-03-18"},
            headers=version,
        )
        from_his = await client.patch(f"/api/v1/fee-items/{synced.id}", json={"fee": "600"}, headers=version)
        listed = await client.get("/api/v1/fee-items", params={"branch_id": str(chain.koramangala)})
        other_tenant = await client.patch(f"/api/v1/fee-items/{theirs}", json={"fee": "1"}, headers=version)
        all_items = await client.get("/api/v1/fee-items")

    assert (in_place.status_code, in_place.json()["reason"]) == (409, "fee_in_use"), (
        "the booking's price stays"
    )
    assert later.status_code == 200, later.text
    assert (later.json()["previous"]["effective_to"], later.json()["item"]["fee_paise"]) == (
        "2031-03-18",
        60_000,
    )
    assert (from_his.status_code, from_his.json()["code"]) == (409, "MANAGED_BY_HIS")
    [shown] = listed.json()["items"]
    assert (shown["source"], shown["read_only"]) == ("his", True), "E01-S05-AC4: shown as From HIS"
    assert other_tenant.status_code == 404, "E01-S05-AC5"
    assert str(theirs) not in {item["id"] for item in all_items.json()["items"]}
