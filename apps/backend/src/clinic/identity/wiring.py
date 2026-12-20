"""Builds the staff account services once for the api and once for a script."""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.identity.app.invitations import Invitations
from clinic.identity.app.staff_directory import StaffDirectory
from clinic.identity.app.staff_lifecycle import StaffLifecycle
from clinic.identity.infra.local_identity import LocalIdentityAccounts
from clinic.identity.infra.staff_accounts import SqlStaffAccounts
from clinic.identity.infra.staff_sessions import SqlStaffSessions
from clinic.identity.infra.tenant_roles import SqlTenantRoles
from clinic.shared.mail import MailSender


@dataclass(frozen=True, slots=True)
class AccountServices:
    accounts: SqlStaffAccounts
    store: SqlStaffSessions
    directory: StaffDirectory
    invitations: Invitations
    lifecycle: StaffLifecycle


def account_services(
    settings: Settings, sessions: async_sessionmaker[AsyncSession], mail: MailSender
) -> AccountServices:
    platform = settings.db_platform_schema
    accounts, store = SqlStaffAccounts(platform), SqlStaffSessions(sessions, platform)
    identities = LocalIdentityAccounts(platform)
    directory = StaffDirectory(sessions, accounts, SqlTenantRoles(platform), store)
    invitations = Invitations(
        sessions,
        identities,
        store,
        secret=settings.auth_secret.get_secret_value().encode(),
        mail=mail,
        staff_app_origin=settings.staff_app_origin,
    )
    lifecycle = StaffLifecycle(
        sessions,
        directory,
        store,
        identities,
        invitations,
        step_up_max_age=timedelta(seconds=settings.step_up_max_age_seconds),
    )
    return AccountServices(accounts, store, directory, invitations, lifecycle)
