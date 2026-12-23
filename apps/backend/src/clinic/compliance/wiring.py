"""The compliance context's staff services, built once per process (backend LLD 6.1)."""

from dataclasses import dataclass
from datetime import timedelta

from clinic.compliance.app.notices import Notices
from clinic.compliance.app.privacy_contacts import PrivacyContacts
from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.app.retention_policies import RetentionPolicies
from clinic.config import Settings
from clinic.shared.db.unit_of_work import SessionSource
from clinic.shared.mail import MailSender
from clinic.shared.ports import AuditWriter


@dataclass(frozen=True, slots=True)
class ComplianceServices:
    notices: Notices
    retention: RetentionPolicies
    contacts: PrivacyContacts


def staff_compliance(
    settings: Settings, sessions: SessionSource, audit: AuditWriter, mail: MailSender
) -> ComplianceServices:
    step_up = timedelta(seconds=settings.step_up_max_age_seconds)
    mail_notice = PrivacyMail(mail)
    return ComplianceServices(
        notices=Notices(sessions, audit, mail_notice, step_up_max_age=step_up),
        retention=RetentionPolicies(
            sessions, audit, mail_notice, settings.db_platform_schema, step_up_max_age=step_up
        ),
        contacts=PrivacyContacts(sessions, audit, mail_notice, step_up_max_age=step_up),
    )
