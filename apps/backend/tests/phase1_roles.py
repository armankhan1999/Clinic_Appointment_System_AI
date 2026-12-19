"""What a Phase 1 account may do, for tests that build a principal without a database."""

from clinic.identity.contracts import Access, RoleGrant
from clinic.identity.domain.permissions import PHASE1_ROLE_TEMPLATES

from .revisions import platform_revision


def phase1_access(role: str) -> Access:
    """The permissions revision p006 seeds for the role's template, for the whole hospital."""
    code = PHASE1_ROLE_TEMPLATES[role]
    [template] = [
        row for row in platform_revision("p006_local_identity").role_templates() if row["code"] == code
    ]
    return Access([RoleGrant(code, frozenset(template["permissions"]))])
