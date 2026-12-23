"""Adding, activating and deactivating branches against Postgres with row-level security on (E01-S02-AC1
to AC6, and the attempts of E01-S02-T06). North Hospital (tests/integration/hospitals.py) starts with three
active branches; its chain admin is built from the `chain_admin` role template.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from clinic.identity.app.access import StaffPrincipal
from clinic.identity.app.staff_auth import staff_context
from clinic.org.app.branches import Branches
from clinic.org.contracts import BranchView
from clinic.org.domain.branch import UPGRADE_URL
from clinic.org.domain.errors import BranchHasFutureAppointments, GoLiveChecklistIncomplete
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import (
    Conflict,
    FeatureNotInPlan,
    Forbidden,
    IdempotencyConflict,
    NotFound,
    PlanLimitReached,
)
from clinic.shared.origin import Origin
from clinic.shared.tenancy import tenant_scope

from ..hospitals import Hospitals, hospitals
from ..test_staff_sign_in_api import world

__all__ = ["hospitals", "world"]

ORIGIN = Origin("203.0.113.9", "pytest")
DETAILS = {
    "code": "hebbal",
    "name": "Hebbal",
    "kind": "clinic",
    "address": "4 Outer Ring Road",
    "city": "Bengaluru",
    "state_code": "KA",
    "pincode": "560024",
    "phone": "+918040001237",
}


class Chain:
    """North Hospital's chain admin calling the branch service, as the API does after sign-in."""

    def __init__(self, hospitals: Hospitals, principal: StaffPrincipal, service: Branches) -> None:
        self.hospitals, self.principal, self.service = hospitals, principal, service

    def scope(self) -> Any:
        return tenant_scope(staff_context(self.hospitals.world.north, self.principal.user_id))

    async def add(self, key: str = "add-hebbal-0001", **changes: Any) -> BranchView:
        with self.scope():
            created = await self.service.create(
                self.principal, DETAILS | changes, ORIGIN, idempotency_key=key
            )
        return created.branch

    async def activate(self, branch_id: uuid.UUID) -> BranchView:
        with self.scope():
            return await self.service.activate(self.principal, branch_id, ORIGIN)

    async def deactivate(self, branch_id: uuid.UUID) -> BranchView:
        with self.scope():
            return await self.service.deactivate(self.principal, branch_id, ORIGIN)

    async def statuses(self) -> dict[str, str]:
        rows = await self.hospitals.run(self.hospitals.world.north, "select code, status from branches")
        return {row.code: row.status for row in rows}


async def chain_of(
    hospitals: Hospitals, *, features: dict[str, int | None], privacy_contacts: bool = True
) -> Chain:
    """North's chain admin; with the DPO and breach contacts compliance asks for before go-live by default."""
    for code, limit in features.items():
        await hospitals.entitle(hospitals.world.north, code, limit)
    if privacy_contacts:
        await hospitals.run(
            hospitals.world.north,
            "insert into privacy_contacts (role, name, email) values "
            "('dpo', 'Data Officer', 'dpo@north.example'), "
            "('breach_contact', 'Security Desk', 'security@north.example')",
        )
    principal = await hospitals.principal("chain_admin")
    return Chain(hospitals, principal, hospitals.branches())


async def setup_branch(hospitals: Hospitals, code: str) -> uuid.UUID:
    branch = uuid.uuid7()
    await hospitals.run(
        hospitals.world.north,
        "insert into branches (id, code, name, kind, address, city, state_code, pincode, phone) values "
        "(:id, :code, :code, 'clinic', '5 New Road', 'Bengaluru', 'KA', '560001', '+918040001299')",
        id=branch,
        code=code,
    )
    return branch


async def test_ac5_a_hospital_without_the_chain_feature_cannot_add_branches(hospitals: Hospitals) -> None:
    chain = await chain_of(hospitals, features={})
    with pytest.raises(FeatureNotInPlan) as refused:
        await chain.add()
    assert refused.value.extensions["feature"] == "F1.chain"
    assert "hebbal" not in await chain.statuses()


async def test_ac1_a_new_branch_starts_in_setup_and_stays_hidden_from_patients(hospitals: Hospitals) -> None:
    chain = await chain_of(hospitals, features={"F1.chain": None})
    hebbal = await chain.add()
    assert (hebbal.status, hebbal.version) == ("setup", 1)
    with chain.scope():
        assert hebbal.id not in {each.id for each in await chain.service.active()}
    [audit] = await hospitals.audit(hospitals.world.north, "branch.created")
    assert (audit["entity_id"], audit["status"]) == (str(hebbal.id), "setup")


async def test_ac1_a_retried_add_returns_the_first_branch_and_nobody_else_gets_it(
    hospitals: Hospitals,
) -> None:
    """Backend LLD 6.6: the key's scope includes the caller, so another person's same key is a new request."""
    chain = await chain_of(hospitals, features={"F1.chain": None})
    first = await chain.add()
    with chain.scope():
        again = await chain.service.create(
            chain.principal, DETAILS, ORIGIN, idempotency_key="add-hebbal-0001"
        )
    assert (again.replayed, again.branch.id) == (True, first.id)
    with chain.scope(), pytest.raises(IdempotencyConflict):
        await chain.service.create(
            chain.principal, DETAILS | {"name": "Hebbal East"}, ORIGIN, idempotency_key="add-hebbal-0001"
        )
    stranger = StaffPrincipal(
        uuid.uuid7(), "ravi", "Ravi", "admin", uuid.uuid7(), hospitals.world.north, chain.principal.access
    )
    with chain.scope():
        theirs = await chain.service.create(
            stranger, DETAILS | {"code": "hebbal_two"}, ORIGIN, idempotency_key="add-hebbal-0001"
        )
    assert (theirs.replayed, theirs.branch.code) == (False, "hebbal_two")
    assert len(await hospitals.audit(hospitals.world.north, "branch.created")) == 2


async def test_ac2_open_go_live_items_block_activation(hospitals: Hospitals) -> None:
    chain = await chain_of(hospitals, features={"F1.chain": None, "limit.branches": 5})
    hebbal = await chain.add()
    for code, status in (("doctors_added", "pending"), ("payments_ready", "blocked"), ("hours_set", "done")):
        await hospitals.run(
            hospitals.world.north,
            "insert into onboarding_checklists (branch_id, item_code, status) "
            "values (:branch, :code, :status)",
            branch=hebbal.id,
            code=code,
            status=status,
        )
    with pytest.raises(GoLiveChecklistIncomplete) as refused:
        await chain.activate(hebbal.id)
    assert refused.value.extensions["open_items"] == [
        {"item_code": "doctors_added", "status": "pending"},
        {"item_code": "payments_ready", "status": "blocked"},
    ]
    assert (await chain.statuses())["hebbal"] == "setup"


async def test_missing_privacy_contacts_block_go_live(hospitals: Hospitals) -> None:
    """Security review: the gate also reads compliance's items, so a hospital with no DPO or breach contact
    cannot take a branch live (E02-S01-AC3)."""
    features: dict[str, int | None] = {"F1.chain": None, "limit.branches": 5}
    chain = await chain_of(hospitals, features=features, privacy_contacts=False)
    hebbal = await setup_branch(hospitals, "hebbal")
    with pytest.raises(GoLiveChecklistIncomplete) as refused:
        await chain.activate(hebbal)
    assert refused.value.extensions["open_items"] == [{"item_code": "privacy_contacts", "status": "blocked"}]
    assert (await chain.statuses())["hebbal"] == "setup"


async def test_ac3_and_ac6_activation_stops_at_the_contracted_facilities(hospitals: Hospitals) -> None:
    chain = await chain_of(hospitals, features={"F1.chain": None, "limit.branches": 4})
    hebbal, yelahanka = await setup_branch(hospitals, "hebbal"), await setup_branch(hospitals, "yelahanka")
    live = await chain.activate(hebbal)
    assert live.status == "active"
    assert live.went_live_at is not None
    with pytest.raises(PlanLimitReached) as refused:
        await chain.activate(yelahanka)
    assert refused.value.extensions == {
        "reason": "branches",
        "limit": "limit.branches",
        "limit_value": 4,
        "upgrade_url": UPGRADE_URL,
    }
    [audit] = await hospitals.audit(hospitals.world.north, "branch.activated")
    assert (audit["entity_id"], audit["status"]) == (str(hebbal), "active")
    events = await hospitals.run(
        hospitals.world.north,
        "select event_type, payload from outbox_events where event_type = 'branch.went_live'",
    )
    assert [row.payload["branch_id"] for row in events] == [str(hebbal)]


async def test_t06_parallel_activations_never_pass_the_limit(hospitals: Hospitals) -> None:
    chain = await chain_of(hospitals, features={"F1.chain": None, "limit.branches": 4})
    branches = [await setup_branch(hospitals, code) for code in ("hebbal", "yelahanka", "jayanagar")]
    outcomes = await asyncio.gather(*(chain.activate(each) for each in branches), return_exceptions=True)
    assert sum(isinstance(each, BranchView) for each in outcomes) == 1
    assert sum(isinstance(each, PlanLimitReached) for each in outcomes) == 2
    assert list((await chain.statuses()).values()).count("active") == 4


async def test_t06_a_branch_admin_cannot_activate_and_another_tenants_branch_is_not_found(
    hospitals: Hospitals,
) -> None:
    chain = await chain_of(hospitals, features={"F1.chain": None, "limit.branches": 5})
    hebbal = await setup_branch(hospitals, "hebbal")
    branch_admin = Chain(hospitals, await hospitals.principal("branch_admin"), chain.service)
    with pytest.raises(Forbidden):
        await branch_admin.activate(hebbal)
    with pytest.raises(NotFound):
        await chain.activate(hospitals.ids["chennai"])
    [south] = await hospitals.run(hospitals.world.south, "select status from branches")
    assert south.status == "active"


async def book(
    hospitals: Hospitals, branch: uuid.UUID, starts: list[datetime], status: str = "booked"
) -> None:
    north = hospitals.world.north
    doctor, patient = uuid.uuid7(), uuid.uuid7()
    await hospitals.run(
        north, "insert into doctors (id, name, specialty) values (:id, 'Dr Rao', 'Cardiology')", id=doctor
    )
    await hospitals.run(
        north,
        "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via) "
        "values (:id, :phone, 'Ravi Nair', now(), 'staff_verbal', 'staff')",
        id=patient,
        phone=f"+1202555{uuid.uuid4().int % 10_000:04d}",
    )
    for start in starts:
        await hospitals.run(
            north,
            "insert into appointments (id, doctor_id, branch_id, patient_id, start_time, end_time, status, "
            "source, cancelled_at, cancelled_by_kind) values (:id, :doctor, :branch, :patient, :start, :end, "
            ":status, 'staff', CASE WHEN :status = 'cancelled' THEN now() END, "
            "CASE WHEN :status = 'cancelled' THEN 'staff' END)",
            id=uuid.uuid7(),
            doctor=doctor,
            branch=branch,
            patient=patient,
            start=start,
            end=start + timedelta(minutes=15),
            status=status,
        )


async def test_ac4_future_bookings_block_deactivation_until_they_are_moved(hospitals: Hospitals) -> None:
    chain = await chain_of(hospitals, features={})
    whitefield = hospitals.ids["whitefield"]
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    await book(hospitals, whitefield, [tomorrow + timedelta(minutes=15 * slot) for slot in range(12)])
    await book(hospitals, whitefield, [datetime.now(UTC) - timedelta(days=1)])
    await book(hospitals, whitefield, [tomorrow + timedelta(hours=5)], status="cancelled")
    with pytest.raises(BranchHasFutureAppointments) as refused:
        await chain.deactivate(whitefield)
    assert refused.value.extensions == {"count": 12}
    await hospitals.run(
        hospitals.world.north,
        "update appointments set status = 'cancelled', cancelled_at = now(), cancelled_by_kind = 'staff' "
        "where branch_id = :id and start_time > now()",
        id=whitefield,
    )
    assert (await chain.deactivate(whitefield)).status == "inactive"
    [audit] = await hospitals.audit(hospitals.world.north, "branch.deactivated")
    assert audit["entity_id"] == str(whitefield)
    events = await hospitals.run(
        hospitals.world.north, "select payload from outbox_events where event_type = 'branch.deactivated'"
    )
    assert [row.payload["branch_id"] for row in events] == [str(whitefield)]


async def test_the_last_active_branch_cannot_be_deactivated(hospitals: Hospitals) -> None:
    chain = await chain_of(hospitals, features={})
    await chain.deactivate(hospitals.ids["whitefield"])
    await chain.deactivate(hospitals.ids["koramangala"])
    with pytest.raises(Conflict) as refused:
        await chain.deactivate(hospitals.ids["main"])
    assert refused.value.extensions == {"reason": "last_active_branch"}


class FailsAfterWriting(Branches):
    """Fails after the audit row and the event are added, before the transaction commits."""

    @staticmethod
    def _transition(*args: Any, **kwargs: Any) -> None:
        Branches._transition(*args, **kwargs)
        raise RuntimeError("injected failure before commit")


async def test_ac6_a_failed_activation_leaves_no_audit_row_and_no_event(hospitals: Hospitals) -> None:
    chain = await chain_of(hospitals, features={"F1.chain": None, "limit.branches": 5})
    hebbal = await setup_branch(hospitals, "hebbal")
    failing = Chain(
        hospitals,
        chain.principal,
        FailsAfterWriting(
            hospitals.factory,
            ClinicSettingsService(hospitals.factory),
            hospitals.entitlements(),
            clock=lambda: datetime.now(UTC),
        ),
    )
    with pytest.raises(RuntimeError):
        await failing.activate(hebbal)
    assert (await chain.statuses())["hebbal"] == "setup"
    assert await hospitals.audit(hospitals.world.north, "branch.activated") == []
    assert (
        await hospitals.run(
            hospitals.world.north, "select 1 from outbox_events where event_type like 'branch.%'"
        )
        == []
    )
