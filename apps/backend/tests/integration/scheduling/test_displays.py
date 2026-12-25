"""Waiting-hall screen pairing against Postgres with row-level security on (E13-S04-AC1, AC4): the code works
once and only for 10 minutes, a paired screen cannot be re-coded, revoking clears its token, only hashes are
stored, another branch's admin gets 404 and the front desk 403."""

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.scheduling.app.displays import Displays, device_token_hash
from clinic.scheduling.infra.models import DisplayDevice
from clinic.shared.errors import FeatureNotInPlan, Forbidden, NotFound, ValidationProblem
from clinic.shared.tenancy import current_tenant

from .chain import build_chain, queue_plan
from .test_doctor_desk import CLIENT, NOW, KeptAudit, tap

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")


MANAGE = frozenset({"queue.displays.manage"})


def admin(branch: uuid.UUID, permissions: frozenset[str] = MANAGE) -> StaffPrincipal:
    now = datetime.now(UTC)
    return StaffPrincipal(
        uuid.uuid7(), "ba", "Branch admin", "admin", uuid.uuid7(), current_tenant().tenant_id,
        Access([RoleGrant("branch_admin", permissions, branch)]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def stored(session_factory: Factory, device_id: uuid.UUID) -> DisplayDevice:
    async with session_factory() as session:
        device = await session.scalar(select(DisplayDevice).where(DisplayDevice.id == device_id))
        assert device is not None
        return device


async def test_a_screen_pairs_once_with_a_fresh_code_and_stops_when_revoked(session_factory: Factory) -> None:
    chain = await build_chain(session_factory, patients=0)
    clock = [NOW]
    audit = KeptAudit()
    displays = Displays(session_factory, audit, entitlements=queue_plan(), clock=lambda: clock[0])
    ba = admin(chain.whitefield)

    key = tap()
    screen = await displays.create(ba, chain.whitefield, "Hall A", ["14", "15", "14"], CLIENT, key=key)
    assert (screen.status, screen.rooms) == ("pairing", ("14", "15"))
    assert screen.display_path == f"/queue/display/{screen.device_id}"
    again = await displays.create(ba, chain.whitefield, "Hall A", ["14", "15", "14"], CLIENT, key=key)
    assert again.device_id == screen.device_id, "a retried create answers the first screen"
    assert len(await displays.list(ba, None)) == 1

    first = await displays.issue_code(screen.device_id)
    assert re.fullmatch(r"[0-9]{6}", first.code)
    assert first.expires_at == NOW + timedelta(minutes=10)
    second = await displays.issue_code(screen.device_id)  # the TV asked again: the first code is dead
    row = await stored(session_factory, screen.device_id)
    assert row.device_token_hash == device_token_hash(second.device_token), "only the token's hash is kept"
    assert row.pairing_code_hash is not None
    assert len(row.pairing_code_hash) == 32

    with pytest.raises(ValidationProblem):
        await displays.pair(ba, screen.device_id, f"{(int(second.code) + 1) % 1_000_000:06d}", CLIENT)
    if first.code != second.code:
        with pytest.raises(ValidationProblem):  # the second request replaced it
            await displays.pair(ba, screen.device_id, first.code, CLIENT)

    outsider = admin(chain.koramangala)
    with pytest.raises(NotFound):
        await displays.pair(outsider, screen.device_id, second.code, CLIENT)
    with pytest.raises(NotFound):
        await displays.revoke(outsider, screen.device_id, CLIENT)
    assert await displays.list(outsider, None) == [], "another branch's admin sees none of its screens"
    desk = admin(chain.whitefield, frozenset({"queue.read", "queue.operate"}))
    with pytest.raises(Forbidden):
        await displays.pair(desk, screen.device_id, second.code, CLIENT)
    off = Displays(session_factory, audit, entitlements=queue_plan(on=False), clock=lambda: clock[0])
    with pytest.raises(FeatureNotInPlan):
        await off.pair(ba, screen.device_id, second.code, CLIENT)

    clock[0] = NOW + timedelta(minutes=10)
    with pytest.raises(ValidationProblem):  # expired at exactly 10 minutes
        await displays.pair(ba, screen.device_id, second.code, CLIENT)
    fresh = await displays.issue_code(screen.device_id)
    paired = await displays.pair(ba, screen.device_id, fresh.code, CLIENT)
    assert (paired.status, paired.paired_at) == ("active", clock[0])
    with pytest.raises(ValidationProblem):  # the code works once
        await displays.pair(ba, screen.device_id, fresh.code, CLIENT)
    with pytest.raises(NotFound):  # a paired screen cannot be given a new token by asking again
        await displays.issue_code(screen.device_id)
    row = await stored(session_factory, screen.device_id)
    assert (row.pairing_code_hash, row.device_token_hash) == (None, device_token_hash(fresh.device_token))

    await displays.revoke(ba, screen.device_id, CLIENT)
    await displays.revoke(ba, screen.device_id, CLIENT)  # a repeat writes nothing
    row = await stored(session_factory, screen.device_id)
    assert (row.status, row.device_token_hash) == ("revoked", None)
    assert [each.action for each in audit.entries] == ["display.create", "display.pair", "display.revoke"]
    assert audit.entries[0].args["rooms"] == ["14", "15"]
