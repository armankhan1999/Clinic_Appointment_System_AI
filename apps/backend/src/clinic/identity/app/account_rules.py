"""Who may change somebody's account: its password, its second factor, its sessions, its end."""

from clinic.identity.app.access import HOSPITAL, Access, Place
from clinic.identity.domain.grants import is_chain_role
from clinic.identity.domain.permissions import Permission


def manages(mine: Access, theirs: Access) -> bool:
    """Whether `mine` reaches everything the other person holds. Otherwise the change would take away work at
    a branch somebody else runs, or open the account of a person with a higher role.

    An account without any role belongs to the hospital as a whole.
    """
    if not theirs.grants:
        return mine.reaches(Permission.STAFF_MANAGE, HOSPITAL)
    for grant in theirs.grants:
        place = Place(grant.branch_id, grant.department_id)
        if not mine.reaches(Permission.STAFF_MANAGE, place):
            return False
        if is_chain_role(grant.permissions) and not mine.reaches(Permission.STAFF_ROLES_GRANT_ALL, place):
            return False
    return True
