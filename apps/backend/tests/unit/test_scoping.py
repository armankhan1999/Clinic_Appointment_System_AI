"""P3-S05-T02: the reach of a permission as the filter of a query."""

import uuid

from sqlalchemy import Column, ColumnElement, MetaData, Table, Uuid, exists, select

from clinic.identity.contracts import Reach, RoleGrant, within

NORTH, SOUTH, HEART = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
VISITS = Table("visits", MetaData(), Column("branch_id", Uuid), Column("department_id", Uuid))
LINKS = Table("links", MetaData(), Column("department_id", Uuid))


def sql(*grants: tuple[uuid.UUID | None, uuid.UUID | None], department: bool = True) -> str:
    reach = Reach(tuple(RoleGrant("role", frozenset(), *grant) for grant in grants))
    condition: ColumnElement[bool] = within(
        reach, branch=VISITS.c.branch_id, department=VISITS.c.department_id if department else None
    )
    text = str(condition.compile(compile_kwargs={"literal_binds": True})).replace("visits.", "")
    for place, name in ((NORTH, "north"), (SOUTH, "south"), (HEART, "heart")):
        text = text.replace(f"'{place.hex}'", name)
    return text


def test_a_role_for_the_whole_hospital_reaches_every_row() -> None:
    assert sql((None, None)) == "true"
    assert sql((NORTH, None), (None, None)) == "true"


def test_no_role_reaches_no_row() -> None:
    assert sql() == "false"


def test_each_role_reaches_its_own_places_only() -> None:
    assert sql((NORTH, None)) == "branch_id = north"
    assert sql((NORTH, None), (SOUTH, HEART)) == (
        "branch_id = north OR branch_id = south AND department_id = heart"
    )
    assert sql((None, HEART)) == "department_id = heart"


def test_rows_without_a_department_are_out_of_reach_of_a_department_role() -> None:
    assert sql((NORTH, HEART), department=False) == "false"
    assert sql((NORTH, HEART), (SOUTH, None), department=False) == "branch_id = south"


def test_a_place_may_be_a_question_to_a_link_table() -> None:
    reach = Reach((RoleGrant("role", frozenset(), NORTH, HEART),))
    condition = within(
        reach,
        branch=VISITS.c.branch_id,
        department=lambda place: exists(select(LINKS.c.department_id).where(LINKS.c.department_id == place)),
    )
    assert "EXISTS (SELECT links.department_id" in str(condition)
