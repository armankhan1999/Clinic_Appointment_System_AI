"""The compliance context's staff services, built once per process (backend LLD 6.1)."""

from dataclasses import dataclass
from datetime import timedelta

from clinic.compliance.app.desk_consents import DeskConsents, Notifier
from clinic.compliance.app.legal_holds import LegalHolds
from clinic.compliance.app.notices import Notices
from clinic.compliance.app.privacy_contacts import PrivacyContacts
from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.app.retention import RetentionRuns
from clinic.compliance.app.retention_policies import RetentionPolicies
from clinic.compliance.app.rights import RightsRequests
from clinic.compliance.app.rights_decisions import IdentityCorrector, RightsDecisions
from clinic.compliance.infra.consents import SqlConsents
from clinic.config import Settings
from clinic.shared.db.unit_of_work import SessionSource
from clinic.shared.mail import MailSender
from clinic.shared.ports import AuditWriter


@dataclass(frozen=True, slots=True)
class ComplianceServices:
    notices: Notices
    retention: RetentionPolicies
    contacts: PrivacyContacts
    desk_consents: DeskConsents
    rights: RightsRequests
    decisions: RightsDecisions
    retention_runs: RetentionRuns
    legal_holds: LegalHolds


def staff_compliance(
    settings: Settings,
    sessions: SessionSource,
    audit: AuditWriter,
    mail: MailSender,
    notifier: Notifier,
    identity: IdentityCorrector,
) -> ComplianceServices:
    """`identity` is the patients context's desk correction, which an approved correction request uses."""
    step_up = timedelta(seconds=settings.step_up_max_age_seconds)
    mail_notice = PrivacyMail(mail)
    return ComplianceServices(
        notices=Notices(sessions, audit, mail_notice, step_up_max_age=step_up),
        retention=RetentionPolicies(
            sessions, audit, mail_notice, settings.db_platform_schema, step_up_max_age=step_up
        ),
        contacts=PrivacyContacts(sessions, audit, mail_notice, step_up_max_age=step_up),
        desk_consents=DeskConsents(sessions, SqlConsents(), audit, notifier),
        rights=RightsRequests(sessions, audit),
        decisions=RightsDecisions(sessions, audit, notifier, identity, step_up_max_age=step_up),
        retention_runs=RetentionRuns(sessions, audit, step_up_max_age=step_up),
        legal_holds=LegalHolds(sessions, audit, step_up_max_age=step_up),
    )
