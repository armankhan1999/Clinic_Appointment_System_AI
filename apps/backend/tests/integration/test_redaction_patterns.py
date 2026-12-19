"""P6-S03-AC4 (part): a tenant's approved identifier pattern reaches the redactor within 60 s, without a
deploy, and never another tenant's. Postgres with forced row-level security, as the app role.
"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from clinic.assistant.guards.redaction import IdentifierPattern
from clinic.assistant.infra.presidio import TenantPatterns
from clinic.compliance.infra.models import TenantIdentifierPattern
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.tenancy import TENANT_1_ID, Actor, TenantContext

TENANT_B = UUID("00000000-0000-7000-8000-0000000000b2")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def context(tenant_id: UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="system", audit_id="tests.redaction"),
        source="job",
        request_id="req-redaction-patterns",
    )


async def add_pattern(router: DbRouter, tenant_id: UUID, label: str, regex: str, status: str) -> None:
    async with UnitOfWork(router, context(tenant_id)) as uow:
        uow.session.add(
            TenantIdentifierPattern(
                name=f"{label} format",
                entity_label=label,
                regex=regex,
                context_words=[label.lower()],
                status=status,
                tested_at=datetime.now(UTC) if status == "active" else None,
            )
        )


async def active(
    router: DbRouter, patterns: TenantPatterns, tenant_id: UUID
) -> tuple[IdentifierPattern, ...]:
    async with UnitOfWork(router, context(tenant_id)) as uow:
        return await patterns.active(uow)


async def test_an_approved_pattern_applies_within_60_seconds_for_its_tenant_only(
    test_engine: AsyncEngine, clean_db: None
) -> None:
    router = DbRouter(test_engine)
    clock = Clock()
    patterns = TenantPatterns(clock=clock)
    await add_pattern(router, TENANT_1_ID, "UHID", r"\bAPL\d{8}\b", "active")
    await add_pattern(router, TENANT_1_ID, "MRN", r"\bMRN\d{6}\b", "tested")
    await add_pattern(router, TENANT_B, "IPNO", r"\bIP\d{7}\b", "active")

    first = await active(router, patterns, TENANT_1_ID)
    await add_pattern(router, TENANT_1_ID, "OPNO", r"\bOP\d{7}\b", "active")
    cached = await active(router, patterns, TENANT_1_ID)
    clock.now += TenantPatterns.TTL_S
    later = await active(router, patterns, TENANT_1_ID)
    other = await active(router, patterns, TENANT_B)

    assert first == (IdentifierPattern("UHID", r"\bAPL\d{8}\b", ("uhid",)),)
    assert cached == first
    assert [each.label for each in later] == ["OPNO", "UHID"]
    assert [each.label for each in other] == ["IPNO"]


async def test_an_evil_pattern_that_bypassed_the_save_check_is_caught_at_load(
    test_engine: AsyncEngine, clean_db: None
) -> None:
    """Security review, 20 Dec: a row written straight to the table (or saved before the check existed)
    never runs on a patient's message; its id, never its text, is logged."""
    router = DbRouter(test_engine)
    patterns = TenantPatterns()
    await add_pattern(router, TENANT_1_ID, "UHID", r"\bAPL\d{8}\b", "active")
    await add_pattern(router, TENANT_1_ID, "EVIL", r"(a|aa)+$", "active")

    with capture_logs() as logs:
        loaded = await active(router, patterns, TENANT_1_ID)

    assert [each.label for each in loaded] == ["UHID"]
    assert loaded[0].pattern_id is not None
    refused = next(each for each in logs if each["event"] == "redaction.pattern_refused")
    assert refused["tenant_id"] == str(TENANT_1_ID)
    assert len(refused["pattern_ids"]) == 1
    assert "(a|aa)" not in str(logs)
