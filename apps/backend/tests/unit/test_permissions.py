"""P3-S05-T01: the permission codes of the backend and of `platform.role_templates` are one list."""

import re

from clinic.identity.domain.grants import CHAIN_PERMISSIONS
from clinic.identity.domain.permissions import PHASE1_ROLE_TEMPLATES, Permission

from ..revisions import platform_revision

P006 = platform_revision("p006_local_identity")
TEMPLATES = {str(row["code"]): set(row["permissions"]) for row in P006.role_templates()}
# ck_role_templates_permissions and ck_role_permissions_permission_code.
CODE = re.compile(r"[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+")


def test_the_enum_and_the_seeded_roles_hold_the_same_codes() -> None:
    assert {str(code) for code in Permission} == set(P006.ROLE_PERMISSIONS)
    assert all(CODE.fullmatch(code) and len(code) <= 100 for code in Permission)


def test_there_are_the_fifteen_roles_of_the_story_and_every_holder_is_one() -> None:
    """P3-S05-AC1."""
    assert len(P006.ROLES) == len(TEMPLATES) == 15
    personas = {key for key, _, _, _ in P006.ROLES}
    assert {key for holders in P006.ROLE_PERMISSIONS.values() for key in holders.split()} == personas
    unheld = {code for code, holders in P006.ROLE_PERMISSIONS.items() if not holders.split()}
    assert unheld == {"integration.payload.read"}  # only a role the hospital makes itself


def test_only_the_chain_admin_grants_every_role() -> None:
    """P3-S05-AC4: a branch admin grants roles, but not the ones for the whole chain."""
    assert {code for code, held in TEMPLATES.items() if "staff.roles.grant_all" in held} == {"chain_admin"}
    assert {code for code, held in TEMPLATES.items() if "staff.roles.grant" in held} == {
        "chain_admin",
        "branch_admin",
    }


def test_a_role_for_the_whole_chain_is_known_by_the_codes_no_branch_role_holds() -> None:
    """P3-S05-AC4: the list that stops a branch admin from giving a chain role follows the seeded roles."""
    chain_personas = {"CA", "DPO", "IT", "FIN"}
    expected = {
        code for code, holders in P006.ROLE_PERMISSIONS.items() if set(holders.split()) <= chain_personas
    }
    assert expected == CHAIN_PERMISSIONS
    codes = {persona: code for persona, code, _, _ in P006.ROLES}
    assert {code for code, held in TEMPLATES.items() if held & CHAIN_PERMISSIONS} == {
        codes[persona] for persona in chain_personas
    }


def test_phase1_roles_keep_what_they_could_do() -> None:
    """P3-S05-AC6: what each Phase 1 route needs, by the role that could call it."""
    desk, admin = (TEMPLATES[PHASE1_ROLE_TEMPLATES[role]] for role in ("receptionist", "admin"))
    daily = {
        "appointments.read", "appointments.book", "appointments.cancel", "appointments.reschedule",
        "appointments.attendance", "patients.search", "tickets.resolve", "doctors.read",
    }  # fmt: skip
    assert daily <= desk
    assert (
        daily | {"doctors.manage", "settings.write", "staff.manage", "audit.read", "answers.manage"} <= admin
    )
    assert not {"settings.write", "staff.manage", "audit.read"} & desk
