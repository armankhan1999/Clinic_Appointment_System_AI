"""The TPA desk executive template finds patients by mobile number (E20, user decision 26 Dec 2026).

Platform history, shared cluster only; search_path is the platform schema (env.py).

Without patients.search the default TPA desk role could open a cashless case but not find the patient, so with
the default roles nobody could do both. The permission is used with the role's branch reach, as the front desk
uses it. The template's permissions stay sorted and its version goes up by one. Hospitals copied their roles
from the templates earlier; tenant revision 0056 gives their unchanged copies the same permission.

Downgrade takes the permission back off the template and its version back down.

Revision ID: p013
Revises: p012
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "p013"
down_revision: str | None = "p012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

ADD = (
    "UPDATE role_templates SET permissions = ARRAY(SELECT DISTINCT p FROM unnest(permissions || "
    "ARRAY['patients.search']) AS p ORDER BY p), version = version + 1, updated_at = now() "
    "WHERE code = 'tpa_desk_executive' AND NOT ('patients.search' = ANY (permissions))"
)
REMOVE = (
    "UPDATE role_templates SET permissions = array_remove(permissions, 'patients.search'), "
    "version = greatest(version - 1, 1), updated_at = now() "
    "WHERE code = 'tpa_desk_executive' AND 'patients.search' = ANY (permissions)"
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(ADD)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(REMOVE)
