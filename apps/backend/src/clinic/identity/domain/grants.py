"""Who may give or take which role (P3-S05-AC4). Pure rules; `app/staff_directory.py` applies them."""

from collections.abc import Collection
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from clinic.identity.domain.permissions import Permission


@dataclass(frozen=True, slots=True)
class Assignment:
    """One role for the whole hospital, a branch, or a department (of one branch or of all)."""

    role: str
    branch_id: UUID | None = None
    department_id: UUID | None = None


# A role with one of these works for the whole hospital, so only a chain admin gives it: the codes that no
# branch role of the 15 templates holds. tests/unit/test_permissions.py compares the list with revision p006.
CHAIN_PERMISSIONS: Final = frozenset(
    {
        Permission.TENANT_BRANDING_MANAGE,
        Permission.TENANT_DOMAINS_MANAGE,
        Permission.TENANT_FEATURES_MANAGE,
        Permission.TENANT_USAGE_READ,
        Permission.TENANT_BILLING_MANAGE,
        Permission.ORGANISATION_MANAGE,
        Permission.STAFF_REACTIVATE,
        Permission.STAFF_ROLES_GRANT_ALL,
        Permission.IDENTITY_PROVIDERS_READ,
        Permission.IDENTITY_PROVIDERS_MANAGE,
        Permission.CHANNELS_MANAGE,
        Permission.VOICE_NUMBERS_MANAGE,
        Permission.WEB_CHAT_MANAGE,
        Permission.ASSISTANT_SETTINGS_MANAGE,
        Permission.ASSISTANT_USAGE_READ,
        Permission.PAYMENTS_GATEWAYS_MANAGE,
        Permission.PAYMENTS_RULES_MANAGE,
        Permission.REFUNDS_APPROVE,
        Permission.RECONCILIATION_MANAGE,
        Permission.TARIFFS_MANAGE,
        Permission.PAYERS_MANAGE,
        Permission.INTEGRATION_READ,
        Permission.INTEGRATION_MANAGE,
        Permission.INTEGRATION_PAYLOAD_READ,
        Permission.WEBHOOKS_MANAGE,
        Permission.WEBHOOKS_FIELDS_APPROVE,
        Permission.AUDIT_EXPORT,
        Permission.OPERATOR_ACCESS_READ,
        Permission.OPERATOR_ACCESS_APPROVE,
        Permission.CONSENT_NOTICES_MANAGE,
        Permission.RIGHTS_REQUESTS_MANAGE,
        Permission.RETENTION_MANAGE,
        Permission.BREACHES_READ,
        Permission.BREACHES_REPORT,
        Permission.BREACHES_MANAGE,
        Permission.SUB_PROCESSORS_READ,
        Permission.DPA_ACCEPT,
        Permission.PRIVACY_MANAGE,
        Permission.PRIVACY_CONTACTS_MANAGE,
        Permission.ANALYTICS_LEAGUE_READ,
        Permission.ANALYTICS_SETTINGS_MANAGE,
    }
)


def is_chain_role(permissions: Collection[str]) -> bool:
    return not CHAIN_PERMISSIONS.isdisjoint(permissions)


# A role with one of these administers people or settings: giving it needs a fresh sign-in.
ADMIN_PERMISSIONS: Final = frozenset(
    {Permission.STAFF_MANAGE, Permission.STAFF_ROLES_GRANT, Permission.SETTINGS_WRITE}
)


def is_admin_role(permissions: Collection[str]) -> bool:
    return is_chain_role(permissions) or not ADMIN_PERMISSIONS.isdisjoint(permissions)
