"""Branch list and details through the real API and database, row-level security on (E01-S01-AC2 to AC4).
The hospitals are described in `tests/integration/hospitals.py`.
"""

import uuid
from typing import Any

import pytest
from structlog.testing import capture_logs

from clinic.identity.app.staff_auth import staff_context
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import NotFound
from clinic.shared.origin import Origin
from clinic.shared.tenancy import tenant_scope

from ..hospitals import Hospitals, hospitals, pointers
from ..test_staff_sign_in_api import world

__all__ = ["hospitals", "world"]

BRANCHES = "/api/v1/branches"


def one(path: str) -> str:
    return f"{BRANCHES}/{path}"


async def stored(hospitals: Hospitals, branch: str) -> Any:
    [row] = await hospitals.run(
        hospitals.world.north,
        "select code, phone, timezone, address, version from branches where id = :id",
        id=hospitals.ids[branch],
    )
    return row


async def test_the_list_shows_this_hospitals_branches_only(hospitals: Hospitals) -> None:
    answer = await hospitals.world.client.get(BRANCHES)
    assert answer.status_code == 200, answer.text
    assert [each["code"] for each in answer.json()["items"]] == ["koramangala", "main", "whitefield"]
    whitefield = await hospitals.world.client.get(one(str(hospitals.ids["whitefield"])))
    assert (whitefield.headers["ETag"], whitefield.json()["phone"]) == ('"1"', "+918040001235")


async def test_ac2_every_invalid_field_is_named_and_nothing_changes(hospitals: Hospitals) -> None:
    path = one(str(hospitals.ids["whitefield"]))
    body = {"timezone": "India/Delhi", "code": "koramangala", "phone": "080 4000 1235"}
    refused = await hospitals.patch(path, body, '"1"')
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "VALIDATION_ERROR"
    assert pointers(refused) == {
        "/timezone": "invalid_time_zone",
        "/code": "already_used",
        "/phone": "invalid_phone",
    }
    row = await stored(hospitals, "whitefield")
    assert (row.code, row.phone, row.timezone, row.version) == ("whitefield", "+918040001235", None, 1)
    assert await hospitals.audit(hospitals.world.north, "branch.updated") == []


async def test_ac2_valid_details_save_and_bump_the_version(hospitals: Hospitals) -> None:
    path = one(str(hospitals.ids["whitefield"]))
    saved = await hospitals.patch(path, {"timezone": "Asia/Kolkata", "phone": "+91 80 4000 9999"}, '"1"')
    assert saved.status_code == 200, saved.text
    assert (saved.headers["ETag"], saved.json()["phone"], saved.json()["timezone"]) == (
        '"2"',
        "+918040009999",
        "Asia/Kolkata",
    )
    stale = await hospitals.patch(path, {"name": "Whitefield East"}, '"1"')
    assert (stale.status_code, stale.json()["code"]) == (412, "PRECONDITION_FAILED")
    assert (await hospitals.world.client.patch(path, json={"name": "X"})).status_code == 428


async def test_ac3_another_tenants_branch_is_not_found_and_logged(hospitals: Hospitals) -> None:
    path = one(str(hospitals.ids["chennai"]))
    with capture_logs() as logs:
        read = await hospitals.world.client.get(path)
        write = await hospitals.world.client.patch(path, json={"name": "Mine"}, headers={"If-Match": '"1"'})
        unknown = await hospitals.world.client.get(one(str(uuid.uuid7())))
    assert (read.status_code, write.status_code, unknown.status_code) == (404, 404, 404)
    assert read.json() | {"request_id": None, "instance": None} == unknown.json() | {
        "request_id": None,
        "instance": None,
    }, "the answer for another tenant's branch equals the answer for no branch"
    denied = [line for line in logs if line["event"] == "security.cross_tenant_denied"]
    assert len(denied) == 3
    assert {line["actor"] for line in denied} == {str(hospitals.world.staff[hospitals.world.north])}
    [row] = await hospitals.run(hospitals.world.south, "select name from branches")
    assert row.name == "Chennai"


async def test_ac3_a_branch_admin_of_one_branch_cannot_reach_another(hospitals: Hospitals) -> None:
    service = hospitals.branches()
    principal = await hospitals.principal("branch_admin", "whitefield")
    origin = Origin("203.0.113.9", "pytest")
    with tenant_scope(staff_context(hospitals.world.north, principal.user_id)):
        assert [each.code for each in await service.list(principal)] == ["whitefield"]
        with pytest.raises(NotFound):
            await service.get(principal, hospitals.ids["koramangala"], origin)
        with pytest.raises(NotFound):
            await service.update(principal, hospitals.ids["koramangala"], 1, {"name": "Mine"}, origin)
        changed = await service.update(
            principal, hospitals.ids["whitefield"], 1, {"name": "Whitefield East"}, origin
        )
    assert changed.name == "Whitefield East"


async def test_ac4_the_change_is_audited_and_the_next_message_uses_the_new_address(
    hospitals: Hospitals,
) -> None:
    north, whitefield = hospitals.world.north, hospitals.ids["whitefield"]
    with tenant_scope(staff_context(north, uuid.uuid7())):
        before = await ClinicSettingsService(hospitals.factory).get(whitefield)
    assert (before.address, before.phone) == ("2 Lake Road, Bengaluru 560066", "+918040001235")
    saved = await hospitals.patch(one(str(whitefield)), {"address": "12 Lake Road"}, '"1"')
    assert saved.status_code == 200, saved.text
    [row] = await hospitals.run(
        north, "select actor_type, actor_id, args_json from audit_log where action = 'branch.updated'"
    )
    assert (row.actor_type, row.actor_id) == ("staff", str(hospitals.world.staff[north]))
    audit = row.args_json
    assert (audit["entity"], audit["entity_id"], audit["keys"]) == ("branch", str(whitefield), ["address"])
    assert len(audit["before_hash"]) == len(audit["after_hash"]) == 64
    assert audit["before_hash"] != audit["after_hash"]
    assert "Lake Road" not in str(audit), "free text is kept as a hash"
    with tenant_scope(staff_context(north, uuid.uuid7())):
        after = await ClinicSettingsService(hospitals.factory).get(whitefield)
    assert (after.address, after.phone) == ("12 Lake Road, Bengaluru 560066", "+918040001235")
