"""Each hospital's unchanged TPA desk role finds patients by mobile number (E20, user decision 26 Dec 2026).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

Platform revision p013 adds patients.search to the TPA desk executive template. A hospital's roles are copies
of the templates, and a copy the hospital changed is its own (version above 1), so only copies still at
version 1 get the permission: one role_permissions row each, one tenant at a time (rule M-13). The permission
is used with the role's branch reach, as the front desk uses it.

Downgrade removes that row from the same unchanged copies. It touches no other role or permission.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from newtables import as_tenant, tenant_ids

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

GRANT = (
    "INSERT INTO role_permissions (tenant_id, role_id, permission_code) "
    "SELECT tenant_id, id, 'patients.search' FROM roles "
    "WHERE template_code = 'tpa_desk_executive' AND version = 1 "
    "ON CONFLICT (role_id, permission_code) DO NOTHING"
)
REVOKE = (
    "DELETE FROM role_permissions WHERE permission_code = 'patients.search' AND role_id IN "
    "(SELECT id FROM roles WHERE template_code = 'tpa_desk_executive' AND version = 1)"
)


def _each_tenant(statement: str) -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    bind = op.get_bind()
    for tenant_id in tenant_ids(bind):
        with as_tenant(bind, tenant_id):
            bind.execute(text(statement))


def upgrade() -> None:
    _each_tenant(GRANT)


def downgrade() -> None:
    _each_tenant(REVOKE)
