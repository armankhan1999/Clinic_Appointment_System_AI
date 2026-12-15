"""Every ORM query of a unit of work carries `WHERE tenant_id = :tenant` (data LLD 2.8; backend LLD 6.4).

Row-level security is the second lock, not the first. The unit of work puts its tenant in the session's `info`
under `TENANT_FILTER_KEY`; this listener then adds the tenant predicate of every mapped class that has a
`tenant_id` column to each ORM SELECT, UPDATE and DELETE the session runs, including joins, subqueries and
`Session.get`. Phase 1 has no repository layer, so the predicate is added here once instead of at each of its
query sites; it applies to the Phase 1 models from the moment revision 0004's `tenant_id` columns are mapped.

Not rewritten: INSERT (the row carries the column default or the caller's tenant), and the UPDATE or DELETE by
primary key that flush emits for a row this session loaded through the filter. RLS checks both.
"""

from typing import Final
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.orm import LoaderCriteriaOption, ORMExecuteState, Session, registry, with_loader_criteria

TENANT_FILTER_KEY: Final = "clinic.tenant_id"
TENANT_COLUMN: Final = "tenant_id"


def _tenant_criteria(mappers: registry, tenant_id: UUID) -> list[LoaderCriteriaOption]:
    return [
        with_loader_criteria(mapper.class_, mapper.class_.tenant_id == tenant_id, include_aliases=True)
        for mapper in mappers.mappers
        if TENANT_COLUMN in mapper.columns
    ]


@event.listens_for(Session, "do_orm_execute")
def _filter_by_tenant(state: ORMExecuteState) -> None:
    tenant_id = state.session.info.get(TENANT_FILTER_KEY)
    if tenant_id is None or state.is_column_load or state.is_relationship_load:
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return
    mapper = state.bind_mapper
    if mapper is None:  # text() and Core statements on plain tables name no mapped class
        return
    criteria = _tenant_criteria(mapper.registry, tenant_id)
    if criteria:
        state.statement = state.statement.options(*criteria)
