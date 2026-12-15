"""Reads a tenant's entitlements from the platform schema (P2-S07-T02; data LLD 2.5, 3.2)."""

from collections import defaultdict
from dataclasses import replace
from typing import Any, Final
from uuid import UUID

from sqlalchemy import Select, TableClause, and_, column, false, func, or_, select, table

from clinic.platform.domain.entitlements import EntitlementSnapshot, Feature, Grant
from clinic.shared.db.router import POOLED_ROUTE
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.tenancy import TenantContext

# Meters count usage and are never checked as a gate (backend LLD 11.3).
GATED_KINDS: Final = ("switch", "limit")


class FeatureCatalogueEmptyError(RuntimeError):
    """platform.features has no switch or limit; platform revision p003 seeds them."""


def entitlements_query(schema: str, tenant_id: UUID) -> Select[Any]:
    """One row per switch or limit and per current or coming entitlement of the tenant; the entitlement's
    columns are null for a feature the tenant has no row for.

    A retired plan still counts as a plan, because tenants stay on their contracted one until they renew.
    A draft does not: nobody is on it.
    """

    def named(name: str, *columns: str) -> TableClause:
        return table(name, *(column(each) for each in columns), schema=schema)

    features = named("features", "id", "code", "name", "kind")
    plans = named("plans", "id", "status")
    plan_features = named("plan_features", "plan_id", "feature_id", "enabled", "limit_value")
    entitlements = named(
        "tenant_entitlements", "tenant_id", "feature_id", "source", "enabled", "limit_value",
        "effective_from", "effective_to", "approved_by_operator_id",
    )  # fmt: skip
    in_use = plans.c.status != "draft"
    included = (
        select(
            plan_features.c.feature_id,
            func.count().label("plans"),
            func.min(func.coalesce(plan_features.c.limit_value, 0)).label("lowest_limit"),
        )
        .join(plans, plans.c.id == plan_features.c.plan_id)
        .where(in_use, plan_features.c.enabled)
        .group_by(plan_features.c.feature_id)
        .subquery("included")
    )
    all_plans = select(func.count()).select_from(plans).where(in_use).scalar_subquery()
    approved = or_(entitlements.c.source != "override", entitlements.c.approved_by_operator_id.is_not(None))
    not_over = or_(entitlements.c.effective_to.is_(None), entitlements.c.effective_to > func.now())
    return (
        select(
            func.now().label("as_of"),
            features.c.code,
            features.c.name,
            features.c.kind,
            func.coalesce(included.c.plans == all_plans, false()).label("in_every_plan"),
            func.coalesce(included.c.lowest_limit, 0).label("lowest_limit"),
            entitlements.c.source,
            entitlements.c.enabled,
            entitlements.c.limit_value,
            entitlements.c.effective_from,
            entitlements.c.effective_to,
        )
        .select_from(features)
        .outerjoin(included, included.c.feature_id == features.c.id)
        .outerjoin(
            entitlements,
            and_(
                entitlements.c.feature_id == features.c.id,
                entitlements.c.tenant_id == tenant_id,
                approved,
                not_over,
            ),
        )
        .where(features.c.kind.in_(GATED_KINDS))
    )


class SqlEntitlementStore:
    """Implements `clinic.platform.app.entitlements.EntitlementStore` with one statement."""

    def __init__(self, sessions: SessionSource, platform_schema: str) -> None:
        self._sessions = sessions
        self._schema = platform_schema

    async def load(self, ctx: TenantContext) -> EntitlementSnapshot:
        # The platform schema exists on the shared cluster only, also for a tenant with its own database
        # (data LLD 2.2). Row-level security limits the rows to the tenant as well.
        shared = replace(ctx, db_route=POOLED_ROUTE)
        async with UnitOfWork(self._sessions, shared) as uow:
            query = entitlements_query(self._schema, ctx.tenant_id)
            rows = (await uow.session.execute(query)).all()
        if not rows:
            raise FeatureCatalogueEmptyError("platform.features holds no switch or limit")
        features: dict[str, Feature] = {}
        grants: defaultdict[str, list[Grant]] = defaultdict(list)
        for row in rows:
            features[row.code] = Feature(
                name=row.name,
                kind=row.kind,
                in_every_plan=row.in_every_plan,
                lowest_limit=row.lowest_limit,
            )
            if row.source is not None:
                grants[row.code].append(
                    Grant(
                        source=row.source,
                        enabled=row.enabled,
                        limit=row.limit_value,
                        effective_from=row.effective_from,
                        effective_to=row.effective_to,
                    )
                )
        return EntitlementSnapshot(
            as_of=rows[0].as_of,
            features=features,
            grants={code: tuple(held) for code, held in grants.items()},
        )
