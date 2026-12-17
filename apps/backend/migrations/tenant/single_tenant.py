"""Tenant revisions 0008 and 0009 downgrade only while tenant 1 is the one tenant (data LLD 4.1 M-12, 4.5).

Each downgrade takes away a part of the isolation between tenants, so with a second tenant no flag allows it.
Importable as `single_tenant`, like `fingerprint`: alembic.ini prepends this folder for the tenant history.
"""

import uuid

from sqlalchemy import Connection, text

# As in 0004_tenant_foundation.py: the fixed ID of the Phase 1 clinic.
TENANT_1_ID = str(uuid.UUID("00000000-0000-7000-8000-000000000001"))


def refuse_other_tenants(conn: Connection, revision: str) -> None:
    """Raise if the cluster holds another tenant. The lock keeps onboarding from adding one until the
    downgrade commits; the caller has set lock_timeout. Every tenant has an organisations row, and the owner
    reads them all through the policy tenant_directory (revision 0006)."""
    conn.execute(text("LOCK TABLE organisations IN SHARE MODE"))
    others = conn.execute(
        text("SELECT count(*) FROM organisations WHERE tenant_id <> :tenant_1"), {"tenant_1": TENANT_1_ID}
    ).scalar_one()
    if others:
        raise RuntimeError(
            f"{revision} downgrade refused: the cluster holds {others} tenant(s) besides tenant 1, and this "
            "downgrade would remove the isolation between them."
        )
