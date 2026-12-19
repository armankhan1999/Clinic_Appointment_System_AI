"""Turns the reach of a permission into the filter of a query (P3-S05-T02, CTL-15).

The filter belongs in the WHERE clause of every query about branch data, also of one that asks for a single
row by id: a row outside the caller's branches is then not found, like a row that does not exist.
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, false, or_, true
from sqlalchemy.orm import InstrumentedAttribute

from clinic.identity.app.access import Reach

# The column that holds the place, or how to ask for it, such as EXISTS over a link table.
type PlaceFilter = ColumnElement[Any] | InstrumentedAttribute[Any] | Callable[[UUID], ColumnElement[bool]]


def within(reach: Reach, *, branch: PlaceFilter, department: PlaceFilter | None) -> ColumnElement[bool]:
    """Rows that lie in a place the permission reaches.

    Both places are keywords without a default, so no query forgets one by accident. `department=None` says
    that these rows have no department: a role limited to a department then reaches none of them. A row
    without a branch is the hospital's and is reached by a role for the whole hospital only.
    """
    reached: list[ColumnElement[bool]] = []
    for grant in reach.grants:
        if grant.department_id is not None and department is None:
            continue
        limits = [
            _matches(place, place_id)
            for place, place_id in ((branch, grant.branch_id), (department, grant.department_id))
            if place is not None and place_id is not None
        ]
        if not limits:
            return true()
        reached.append(and_(*limits))
    return or_(*reached) if reached else false()


def _matches(place: PlaceFilter, place_id: UUID) -> ColumnElement[bool]:
    if isinstance(place, (ColumnElement, InstrumentedAttribute)):
        return place == place_id
    return place(place_id)
