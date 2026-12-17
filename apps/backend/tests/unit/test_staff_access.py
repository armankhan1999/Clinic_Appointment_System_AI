"""P3-S05-T02: `Access.authorize` is the one door (AC2 to AC4)."""

from uuid import UUID, uuid7

import pytest
from structlog.testing import capture_logs

from clinic.identity.app.access import HOSPITAL, Access, Place, RoleGrant
from clinic.identity.domain.permissions import Permission
from clinic.shared.errors import Forbidden, NotFound

NORTH, SOUTH, HEART, SKIN = uuid7(), uuid7(), uuid7(), uuid7()
READ, WRITE = Permission.APPOINTMENTS_READ, Permission.SETTINGS_WRITE


def grant(*codes: Permission, branch: UUID | None = None, department: UUID | None = None) -> RoleGrant:
    return RoleGrant("role", frozenset(codes), branch, department)


def test_a_missing_permission_is_403_everywhere_and_logged() -> None:
    access = Access([grant(READ, branch=NORTH)])
    for place in (None, HOSPITAL, Place(NORTH)):
        with capture_logs() as logs, pytest.raises(Forbidden):
            access.authorize(WRITE, place)
        assert [(line["event"], line["permission"]) for line in logs] == [("access_denied", "settings.write")]


def test_another_branch_or_department_is_404_not_403() -> None:
    access = Access([grant(READ, branch=NORTH, department=HEART)])
    assert access.authorize(READ, Place(NORTH, HEART)).everywhere is False
    for place in (Place(SOUTH, HEART), Place(NORTH, SKIN), Place(NORTH)):
        with pytest.raises(NotFound):
            access.authorize(READ, place)


def test_a_branch_role_does_not_reach_what_belongs_to_the_whole_hospital() -> None:
    with pytest.raises(Forbidden):
        Access([grant(WRITE, branch=NORTH)]).authorize(WRITE, HOSPITAL)
    assert Access([grant(WRITE)]).authorize(WRITE, HOSPITAL).everywhere


def test_the_reach_of_a_list_holds_only_the_roles_with_the_permission() -> None:
    """A whole-hospital role without the permission must not widen a branch role that has it."""
    access = Access([grant(WRITE), grant(READ, branch=NORTH), grant(READ, branch=SOUTH)])
    reach = access.authorize(READ)
    assert not reach.everywhere
    assert {each.branch_id for each in reach.grants} == {NORTH, SOUTH}


def test_nobody_without_a_role_may_do_anything() -> None:
    assert Access().permissions == frozenset()
    with pytest.raises(Forbidden):
        Access().authorize(READ)
