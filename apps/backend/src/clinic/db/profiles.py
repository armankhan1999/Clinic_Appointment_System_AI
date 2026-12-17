"""The standard columns and keys of tenant tables (data LLD 1.2, 1.10), for the models of every context.

A profile M model is `class Role(MutableRow, Base)` with `*mutable_keys()` in its `__table_args__`; a profile
A model is `class ConsentRecord(AppendOnlyRow, Base)` with `UniqueConstraint("tenant_id", "id")`. Constraint
names come from the naming convention of `clinic.db.models`, so a check is named by its purpose only:
`CheckConstraint("version >= 1", name="version")` is `ck_<table>_version`.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    FetchedValue,
    ForeignKeyConstraint,
    Integer,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column


def tenant_id_column() -> Mapped[uuid.UUID]:
    """FetchedValue: the ORM leaves the column out of INSERT; the database fills it from the transaction's
    tenant context (data LLD 2.4)."""
    return mapped_column(server_default=FetchedValue(), sort_order=-1)


class TenantRow:
    """The columns of every tenant table with an id of its own."""

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid7, server_default=text("gen_random_uuid()"), sort_order=-2
    )
    tenant_id: Mapped[uuid.UUID] = tenant_id_column()


class AppendOnlyRow(TenantRow):
    """Profile A: the runtime roles insert and read, never update or delete (template T5)."""

    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), sort_order=1)


class MutableRow(TenantRow):
    """Profile M. `created_by` and `updated_by` have no foreign key: the actor may be an operator or a job
    (data LLD 1.7)."""

    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), sort_order=1)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now(), sort_order=2)
    created_by: Mapped[uuid.UUID | None] = mapped_column(sort_order=3)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(sort_order=4)
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"), sort_order=5)


def mutable_keys() -> tuple[UniqueConstraint, CheckConstraint]:
    return UniqueConstraint("tenant_id", "id"), CheckConstraint("version >= 1", name="version")


def tenant_fk(
    column: str, parent: str, *, ondelete: str = "RESTRICT", name: str | None = None
) -> ForeignKeyConstraint:
    """(tenant_id, column) -> parent (tenant_id, id): a row never points at another tenant's row.

    Give a `name` only to the second key on one column."""
    return ForeignKeyConstraint(
        ["tenant_id", column],
        [f"{parent}.tenant_id", f"{parent}.id"],
        name=name,
        ondelete=ondelete,
    )


def organisation_fk() -> ForeignKeyConstraint:
    """A root table's key to its tenant's organisations row."""
    return ForeignKeyConstraint(["tenant_id"], ["organisations.tenant_id"], ondelete="RESTRICT")
