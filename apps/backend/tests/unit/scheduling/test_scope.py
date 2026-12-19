"""E01-S08-AC5: an agent scoped to some branches searches only those, unless one role is chain-wide."""

import uuid

from clinic.identity.app.access import Reach, RoleGrant
from clinic.scheduling.api.staff import branches_reached

ORTHO, CARDIO = uuid.UUID(int=21), uuid.UUID(int=22)
WHITEFIELD, KORAMANGALA, HEBBAL = uuid.UUID(int=11), uuid.UUID(int=12), uuid.UUID(int=13)
BOOK = frozenset({"appointments.book"})


def grant(branch: uuid.UUID | None = None, department: uuid.UUID | None = None) -> RoleGrant:
    return RoleGrant("call_centre_agent", BOOK, branch, department)


def test_two_branch_roles_reach_those_two_branches() -> None:
    reach = Reach((grant(WHITEFIELD), grant(KORAMANGALA)))
    assert branches_reached(reach, ORTHO) == frozenset({WHITEFIELD, KORAMANGALA})


def test_a_chain_wide_role_reaches_every_branch() -> None:
    assert branches_reached(Reach((grant(WHITEFIELD), grant())), ORTHO) is None
    assert branches_reached(Reach((grant(department=ORTHO),)), ORTHO) is None


def test_a_role_for_another_department_reaches_none_of_its_branches() -> None:
    reach = Reach((grant(HEBBAL, CARDIO), grant(WHITEFIELD, ORTHO)))
    assert branches_reached(reach, ORTHO) == frozenset({WHITEFIELD})
    assert branches_reached(Reach((grant(department=CARDIO),)), ORTHO) == frozenset()
