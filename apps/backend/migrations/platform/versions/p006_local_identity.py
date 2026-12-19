"""Local staff identities, sign-in with an email code, and the 15 role templates (P3-S01-T04, P3-S02-T03,
P3-S05-T01, P3-S06-T01; data LLD 2.5, 3.2, 3.3; decisions D-69 and D-77).

Until Cognito comes with the cloud work, staff sign in with a work email, a password and a 6-digit code sent
to that email. p002 already holds the sessions; this revision adds the user pool that Cognito will replace.

- staff_identities is one person's sign-in across hospitals: email and argon2id hash. Its subject
  ('local:<id>') goes where a Cognito subject goes, in staff_identity_index and staff_users, so callers do
  not change when Cognito takes over.
- staff_sign_in_locks counts failed passwords and codes per HMAC of the typed email, known or unknown, so a
  lock says nothing about which accounts exist. Five failures within 15 minutes lock it for 15 (P3-S02-AC2).
- staff_sign_in_attempts holds one sign-in between its password and its session: the keyed hash of the code,
  the tries, and when it was verified and used.
- All three are owner-only (template T6 without ops_all): no role has a privilege or a policy on them. The
  app role calls the functions below; the gateway, maintenance, ops and Phase 2 roles call none of them.
- Races and replay are settled here, not in Python. Every function that touches an attempt locks its
  staff_sign_in_locks row first, so two requests for one email run one after the other. One live attempt per
  identity is a partial unique index. A code works once because verified_at and consumed_at are each set once
  under that lock. A try is counted before the password is checked, so parallel guesses cannot outrun the
  counter. A password_otp session needs the id of a finished attempt: a check requires it and a unique index
  allows it once.
- A password hash leaves staff_identities through begin_staff_sign_in only, because PostgreSQL has no
  argon2id: the API's verifier needs the hash to check the password, and compares a dummy hash when the
  function returns none. No other function returns one.
- create_staff_session no longer opens password_otp sessions: finish_staff_sign_in does, from an attempt.
- switch_staff_session moves a session to another hospital of the same person (P2-S02-AC4). The new session
  keeps the old one's expiry, so switching never lengthens a sign-in.
- role_templates gets its 15 rows (P3-S05-AC1). ROLE_PERMISSIONS is the one list of permission codes; the
  backend's Permission enum is tested against it (tests/unit/test_permissions.py).

Downgrade (rule M-12) refuses while an identity or a session it made possible exists, or a template was
changed or added, unless run with -x allow_data_loss=p006. Attempts and locks are 15-minute state and go.

Revision ID: p006
Revises: p005
Create Date: 2026-12-17
"""

import re
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p006"
down_revision: str | None = "p005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

# Dropped in this order: the child before the table it references.
TABLES = ("staff_sign_in_attempts", "staff_sign_in_locks", "staff_identities")
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
# argon2id in the PHC string format of argon2-cffi, as ck_operators_password_hash (p002).
_ARGON2ID = (
    "^[$]argon2id[$]v=19[$]m=[0-9]{1,7},t=[0-9]{1,3},p=[0-9]{1,3}[$][A-Za-z0-9+/]{11,64}[$]"
    "[A-Za-z0-9+/]{22,128}$"
)

# --- role templates ---

# Persona key of the backlog, role code, name, description (P3-S05-AC1).
ROLES = (
    ("FD", "front_desk_executive", "Front-desk executive", "Books, arrives and bills patients at the desk."),
    ("REG", "registration_desk", "Registration desk", "Registers patients and keeps their identity records."),
    ("CCA", "call_centre_agent", "Call-centre agent", "Answers calls and messages and books for callers."),
    ("CCS", "call_centre_supervisor", "Call-centre supervisor", "Runs the contact centre and its queues."),
    ("DOC", "doctor", "Doctor", "Sees patients, prescribes and releases results."),
    ("NUR", "nurse", "Nurse", "Runs the OPD queue and follows patients up."),
    ("LAB", "lab_radiology_staff", "Lab and radiology staff", "Uploads and releases reports."),
    ("CSH", "cashier", "Cashier", "Collects payments and asks for refunds."),
    ("FIN", "finance_manager", "Finance manager", "Approves refunds, reconciles and sets prices."),
    ("TPA", "tpa_desk_executive", "TPA desk executive", "Prepares estimates and insurance cases."),
    ("QA", "quality_nabh_coordinator", "Quality and NABH coordinator", "Runs feedback, complaints and SOPs."),
    ("DPO", "data_protection_officer", "Data protection officer", "Runs consent, rights requests and audit."),
    ("BA", "branch_admin", "Branch admin", "Runs a branch: its staff, doctors, hours and settings."),
    ("CA", "chain_admin", "Chain admin", "Runs the whole hospital or chain and grants any role."),
    ("IT", "hospital_it_admin", "Hospital IT and integration admin", "Runs connectors, channels, domains."),
)  # fmt: skip
ROLE_CODES = [code for _, code, _, _ in ROLES]
EVERYONE = " ".join(key for key, _, _, _ in ROLES)
# Everyone who works with appointments; the finance, data protection and IT roles see no patient list.
_CARE = "FD REG CCA CCS DOC NUR LAB CSH TPA QA BA CA"

# Permission code and the roles that hold it, from the Caller column of backend LLD 7.3 and section 11.4. A
# code no template holds (integration.payload.read) is granted through a role the hospital makes itself.
ROLE_PERMISSIONS = {
    # The hospital and its settings
    "tenant.read": EVERYONE,
    "settings.read": "BA CA",
    "settings.write": "BA CA",
    "tenant.branding.manage": "CA",
    "tenant.domains.manage": "CA IT",
    "tenant.features.manage": "CA",
    "tenant.onboarding.manage": "BA CA IT",
    "tenant.support.manage": "BA CA IT",
    "tenant.texts.read": "BA CA QA",
    "tenant.texts.write": "BA CA",
    "tenant.texts.approve": "CA QA",
    "tenant.usage.read": "CA FIN",
    "tenant.billing.manage": "CA FIN",
    # Organisation
    "organisation.read": EVERYONE,
    "organisation.manage": "CA",
    "branches.manage": "BA CA",
    "departments.manage": "BA CA",
    "doctors.read": EVERYONE,
    "doctors.manage": "BA CA",
    "doctors.schedule.manage": "BA",
    "profile.publish": "BA CA",
    "fees.manage": "BA FIN",
    # Staff and access
    "staff.read": "BA CA",
    "staff.manage": "BA CA",
    "staff.reactivate": "CA",
    "staff.roles.grant": "BA CA",
    "staff.roles.grant_all": "CA",
    "access_reviews.read": "BA CA DPO",
    "access_reviews.decide": "BA CA",
    "identity_providers.read": "CA IT",
    "identity_providers.manage": "CA",
    # Patients
    "patients.read": _CARE + " DPO",
    "patients.search": "FD REG CCA DOC NUR BA",
    "patients.write": "FD REG CCA BA",
    "patients.identifiers.manage": "REG",
    "patients.family.manage": "REG BA",
    "patients.identity.decide": "REG FD",
    "identity.merge.review": "REG QA",
    "identity.merge": "QA",
    "identity.matching.tune": "QA BA",
    "abdm.register": "REG FD",
    "abdm.counters.manage": "BA IT",
    # Appointments and the queue
    "appointments.read": _CARE,
    "appointments.book": "FD REG CCA BA",
    "appointments.cancel": "FD CCA BA",
    "appointments.reschedule": "FD CCA BA",
    "appointments.attendance": "FD DOC NUR BA",
    "appointments.attendance.correct": "BA",
    "appointments.arrive": "FD REG BA",
    "appointments.attention.clear": "FD BA",
    "appointments.overbook": "BA FD",
    "queue.read": "FD REG DOC NUR BA",
    "queue.operate": "FD REG DOC NUR",
    "queue.prioritise": "FD BA",
    "queue.correct": "QA",
    "queue.accuracy.read": "QA BA",
    "queue.displays.manage": "BA",
    "waitlist.manage": "FD CCA",
    "outreach.call": "FD CCA",
    # Conversations, calls and channels
    "conversations.read": "FD CCA CCS",
    "conversations.reply": "FD CCA",
    "conversations.assign": "FD CCS",
    "tickets.resolve": "FD CCA BA",
    "alerts.acknowledge": _CARE,
    "work_queues.read": "CCS BA CA",
    "work_queues.manage": "CCS CA",
    "channels.read": "BA CA IT",
    "channels.manage": "CA IT",
    "message_templates.read": "BA CA QA",
    "message_templates.manage": "CA QA",
    "calls.read": "CCA CCS",
    "calls.handle": "CCA",
    "calls.monitor": "CCS",
    "calls.recording.play": "CCS",
    "callbacks.manage": "CCA CCS",
    "contact_centre.supervise": "CCS",
    "voice_numbers.read": "CA CCS",
    "voice_numbers.manage": "CA",
    "web_chat.manage": "CA",
    # The assistant
    "assistant.interrupts.resolve": "FD REG CCA CCS DOC NUR CSH TPA BA",
    "assistant.settings.read": "BA CA",
    "assistant.settings.manage": "CA",
    "assistant.usage.read": "CA FIN",
    "assistant.evals.manage": "QA",
    "models.read": "QA BA CA",
    "models.activate": "CA QA",
    # Answers and documents
    "answers.manage": "BA CA",
    "knowledge.read": EVERYONE,
    "knowledge.write": "QA BA",
    "knowledge.publish": "QA",
    "knowledge.coverage.read": "QA BA",
    "knowledge.settings.manage": "QA CA",
    # Care
    "prescriptions.read": "DOC NUR",
    "prescriptions.write": "DOC",
    "prescriptions.sign": "DOC",
    "prescriptions.deliver": "DOC FD",
    "reports.read": "DOC LAB FD",
    "reports.upload": "LAB",
    "reports.release": "DOC LAB",
    "reports.hold": "DOC",
    "result_rules.read": "BA CA DOC",
    "result_rules.manage": "BA CA",
    "pharmacies.manage": "BA CA",
    "patient_documents.read": "FD REG DOC NUR",
    "teleconsults.read": "DOC FD",
    "teleconsults.manage": "DOC FD",
    "teleconsults.conduct": "DOC",
    "journeys.manage": "NUR DOC",
    "journeys.rules.manage": "QA NUR",
    "journeys.approve": "DOC",
    # Reminders, feedback and enquiries
    "reminders.manage": "BA CA",
    "surveys.read": "QA BA",
    "surveys.manage": "QA",
    "feedback.settings.manage": "QA CA",
    "feedback.comment_view": "QA",
    "feedback.reports.read": "QA CA BA",
    "scorecards.read": "QA BA CA DOC",
    "complaints.read": "QA BA FD",
    "complaints.create": "FD CCA QA",
    "complaints.escalate": "QA BA",
    "complaints.manage": "QA",
    "capa.read": "QA BA",
    "capa.manage": "QA",
    "enquiries.manage": "CCA CCS",
    "referrals.read": "CCA CCS BA",
    "referrals.manage": "CCA CCS",
    "referral_partners.manage": "CCS CA",
    # Money
    "payments.gateways.manage": "FIN CA",
    "payments.rules.read": "FIN BA CA",
    "payments.rules.manage": "FIN CA",
    "payments.read": "CSH FIN FD",
    "payments.collect": "FD CSH CCA",
    "payments.counter": "CSH",
    "refunds.read": "CSH FIN",
    "refunds.request": "CSH FD",
    "refunds.approve": "FIN",
    "reconciliation.manage": "FIN",
    "tariffs.read": "TPA CSH FIN",
    "tariffs.manage": "FIN",
    "estimates.create": "TPA CSH FD",
    "estimates.issue": "TPA",
    "insurance.manage": "TPA",
    "insurance.accuracy.read": "TPA QA",
    "payers.read": "FIN TPA",
    "payers.manage": "FIN",
    # Integration
    "integration.read": "IT CA",
    "integration.manage": "IT",
    "integration.payload.read": "",
    "webhooks.manage": "IT",
    "webhooks.fields.approve": "DPO",
    "imports.manage": "IT BA",
    # Compliance
    "audit.read": "BA CA DPO QA",
    "audit.export": "DPO CA",
    "operator_access.read": "DPO CA",
    "operator_access.approve": "CA",
    "consents.read": "DPO REG FD",
    "consents.record": "DPO REG FD",
    "consent_notices.manage": "DPO",
    "rights_requests.create": "DPO FD",
    "rights_requests.manage": "DPO",
    "retention.manage": "DPO",
    "breaches.read": "DPO CA",
    "breaches.report": "DPO CA IT",
    "breaches.manage": "DPO",
    "sub_processors.read": "DPO CA",
    "dpa.accept": "CA",
    "privacy.manage": "DPO",
    "privacy_contacts.manage": "DPO CA",
    # Analytics
    "analytics.read": "BA CA QA",
    "analytics.league.read": "CA",
    "analytics.settings.manage": "CA",
    "analytics.export": "BA CA",
}
SEED_TEMPLATE = text(
    "INSERT INTO role_templates (code, name, description, permissions) "
    "VALUES (:code, :name, :description, CAST(:permissions AS text[]))"
)


def role_templates() -> list[dict[str, object]]:
    """The 15 rows of role_templates, each with its permission codes in order."""
    return [
        {
            "code": code,
            "name": name,
            "description": description,
            "permissions": sorted(
                permission for permission, holders in ROLE_PERMISSIONS.items() if key in holders.split()
            ),
        }
        for key, code, name, description in ROLES
    ]


# --- tables ---

TABLE_DDL = (
    f"""
CREATE TABLE staff_identities (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    email text NOT NULL,
    password_hash text,
    password_set_at timestamptz,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_staff_identities PRIMARY KEY (id),
    CONSTRAINT ck_staff_identities_email CHECK (
        email = lower(email) AND char_length(email) BETWEEN 3 AND 254 AND position('@' IN email) > 1
    ),
    CONSTRAINT ck_staff_identities_password_hash CHECK (
        char_length(password_hash) <= 255 AND password_hash ~ '{_ARGON2ID}'
    ),
    -- Invited people have no password yet, and a disabled identity keeps none.
    CONSTRAINT ck_staff_identities_password CHECK (
        (password_hash IS NULL) = (password_set_at IS NULL) AND (status = 'active' OR password_hash IS NULL)
    ),
    CONSTRAINT ck_staff_identities_status CHECK (status IN ('active', 'disabled'))
)""",
    # A person who returns after leaving gets a new identity, so only active ones are unique.
    "CREATE UNIQUE INDEX ux_staff_identities_email ON staff_identities (email) WHERE status = 'active'",
    """
CREATE TABLE staff_sign_in_locks (
    lock_key bytea NOT NULL,
    failures smallint NOT NULL DEFAULT 0,
    window_started_at timestamptz,
    locked_until timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_staff_sign_in_locks PRIMARY KEY (lock_key),
    CONSTRAINT ck_staff_sign_in_locks_lock_key CHECK (octet_length(lock_key) = 32),
    CONSTRAINT ck_staff_sign_in_locks_failures CHECK (failures BETWEEN 0 AND 5),
    CONSTRAINT ck_staff_sign_in_locks_window CHECK ((failures = 0) = (window_started_at IS NULL)),
    -- The fifth failure and the lock are one fact: neither exists without the other.
    CONSTRAINT ck_staff_sign_in_locks_locked_until CHECK (
        (failures = 5) = (locked_until IS NOT NULL) AND locked_until <= updated_at + interval '15 minutes'
    )
)""",
    "CREATE INDEX ix_staff_sign_in_locks_updated_at ON staff_sign_in_locks (updated_at)",
    """
CREATE TABLE staff_sign_in_attempts (
    id uuid NOT NULL,
    identity_id uuid NOT NULL,
    lock_key bytea NOT NULL,
    code_hash bytea NOT NULL,
    tries smallint NOT NULL DEFAULT 0,
    codes_sent smallint NOT NULL DEFAULT 1,
    code_sent_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL,
    verified_at timestamptz,
    consumed_at timestamptz,
    closed_at timestamptz,
    CONSTRAINT pk_staff_sign_in_attempts PRIMARY KEY (id),
    CONSTRAINT ck_staff_sign_in_attempts_hashes CHECK (
        octet_length(lock_key) = 32 AND octet_length(code_hash) = 32
    ),
    CONSTRAINT ck_staff_sign_in_attempts_tries CHECK (tries BETWEEN 0 AND 5),
    CONSTRAINT ck_staff_sign_in_attempts_codes_sent CHECK (codes_sent BETWEEN 1 AND 3),
    -- A code lives 10 minutes from its own sending, whatever the caller passes.
    CONSTRAINT ck_staff_sign_in_attempts_expires_at CHECK (
        code_sent_at >= created_at AND expires_at > code_sent_at
        AND expires_at <= code_sent_at + interval '10 minutes'
    ),
    CONSTRAINT ck_staff_sign_in_attempts_verified_at CHECK (
        verified_at >= code_sent_at AND verified_at <= expires_at
    ),
    -- Used only after it was verified, within two minutes; used and closed exclude each other.
    CONSTRAINT ck_staff_sign_in_attempts_consumed_at CHECK (
        consumed_at IS NULL OR (
            verified_at IS NOT NULL AND closed_at IS NULL
            AND consumed_at >= verified_at AND consumed_at <= verified_at + interval '2 minutes'
        )
    ),
    CONSTRAINT fk_staff_sign_in_attempts_identity_id FOREIGN KEY (identity_id)
        REFERENCES staff_identities (id) ON DELETE CASCADE
)""",
    # One live attempt per identity, whatever two sign-ins at the same moment do.
    "CREATE UNIQUE INDEX ux_staff_sign_in_attempts_live ON staff_sign_in_attempts (identity_id) "
    "WHERE consumed_at IS NULL AND closed_at IS NULL",
    # The codes sent to one identity in the last minutes, and the foreign key.
    "CREATE INDEX ix_staff_sign_in_attempts_identity_id ON staff_sign_in_attempts (identity_id, created_at)",
    "CREATE INDEX ix_staff_sign_in_attempts_created_at ON staff_sign_in_attempts (created_at)",
    # One active identity per staff account, so a session leads to exactly one person (switch, disable).
    "CREATE UNIQUE INDEX ux_staff_identity_index_active_user ON staff_identity_index "
    "(tenant_id, staff_user_id) WHERE status = 'active'",
)

# Added in one step: staff_sessions is empty, because no process opened a platform session before p006.
SESSION_CHECKS = {
    "ck_staff_sessions_revoked": (
        "CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL) AND revoke_reason IN ('logout', 'idle', "
        "'admin', 'mfa_reset', 'offboarded', 'tenant_suspended', 'role_changed', 'tenant_switched', "
        "'password_changed'))"
    ),
    "ck_staff_sessions_sign_in_attempt": (
        "CHECK ((auth_method = 'password_otp') = (sign_in_attempt_id IS NOT NULL))"
    ),
}
P002_REVOKED_CHECK = (
    "CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL) AND revoke_reason IN ('logout', 'idle', 'admin', "
    "'mfa_reset', 'offboarded', 'tenant_suspended'))"
)
SESSION_INDEXES = (
    # One session per finished attempt; sessions that a switch makes from it have switched_from_id instead.
    "CREATE UNIQUE INDEX ux_staff_sessions_sign_in_attempt ON staff_sessions (sign_in_attempt_id) "
    "WHERE switched_from_id IS NULL",
    # Two switches of one session at the same moment: the second fails.
    "CREATE UNIQUE INDEX ux_staff_sessions_switched_from ON staff_sessions (switched_from_id)",
)

# --- functions ---

# Every function runs as the owner with a pinned search_path and static SQL, and its errors are fixed texts
# that never repeat an argument. Column references carry a table alias because the RETURNS TABLE columns are
# variables inside a PL/pgSQL body. clock_timestamp(), not now(), wherever a lock was waited for: now() is
# when the transaction began.
FUNCTIONS = {
    # Before the tenant is known.
    "begin_staff_sign_in(bytea, text)": """
CREATE FUNCTION {s}.begin_staff_sign_in(p_lock_key bytea, p_email text)
RETURNS TABLE (locked_until timestamptz, identity_id uuid, password_hash text)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_locked_until timestamptz;
    v_now timestamptz;
BEGIN
    IF octet_length(p_lock_key) IS DISTINCT FROM 32 OR p_email IS NULL OR char_length(p_email) > 254 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a lock key and an email are required';
    END IF;
    -- Yesterday's state, a bounded batch for every caller alike, so the work never tells which email exists.
    DELETE FROM {s}.staff_sign_in_locks l WHERE l.lock_key IN (
        SELECT o.lock_key FROM {s}.staff_sign_in_locks o
         WHERE o.updated_at < now() - interval '1 day' AND o.lock_key <> p_lock_key
         ORDER BY o.updated_at LIMIT 100 FOR UPDATE SKIP LOCKED);
    DELETE FROM {s}.staff_sign_in_attempts a WHERE a.id IN (
        SELECT o.id FROM {s}.staff_sign_in_attempts o
         WHERE o.created_at < now() - interval '1 day'
         ORDER BY o.created_at LIMIT 100 FOR UPDATE SKIP LOCKED);
    v_locked_until := {s}.lock_staff_sign_in_key(p_lock_key);
    v_now := clock_timestamp();
    IF v_locked_until > v_now THEN
        RETURN QUERY SELECT v_locked_until, NULL::uuid, NULL::text;
        RETURN;
    END IF;
    -- Counted before the password is checked: parallel guesses each take a try. open_staff_sign_in gives a
    -- right password its try back.
    PERFORM {s}.count_staff_sign_in_failure(p_lock_key, v_now);
    RETURN QUERY
        SELECT NULL::timestamptz, i.id, i.password_hash
          FROM (SELECT 1) AS one
          LEFT JOIN {s}.staff_identities i
            ON i.email = p_email AND i.status = 'active' AND i.password_hash IS NOT NULL;
END
$$""",
    "open_staff_sign_in(uuid, uuid, bytea, bytea)": """
CREATE FUNCTION {s}.open_staff_sign_in(
    p_attempt_id uuid, p_identity_id uuid, p_lock_key bytea, p_code_hash bytea)
RETURNS TABLE (outcome text, expires_at timestamptz)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_failures smallint;
    v_now timestamptz;
BEGIN
    IF p_attempt_id IS NULL OR p_identity_id IS NULL OR octet_length(p_lock_key) IS DISTINCT FROM 32
       OR octet_length(p_code_hash) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'an attempt, an identity, a lock key and a code hash are required';
    END IF;
    SELECT l.failures INTO v_failures FROM {s}.staff_sign_in_locks l
     WHERE l.lock_key = p_lock_key FOR UPDATE;
    IF coalesce(v_failures, 0) = 0 THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no sign-in was begun';
    END IF;
    v_now := clock_timestamp();
    -- The password was right: its try comes back, and with it a lock that only this try completed.
    UPDATE {s}.staff_sign_in_locks l
       SET failures = l.failures - 1, locked_until = NULL, updated_at = v_now,
           window_started_at = CASE WHEN l.failures > 1 THEN l.window_started_at END
     WHERE l.lock_key = p_lock_key;
    -- FOR SHARE holds back a disabling, which then closes the attempt made here.
    PERFORM 1 FROM {s}.staff_identities i WHERE i.id = p_identity_id AND i.status = 'active' FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no active staff identity';
    END IF;
    IF (SELECT coalesce(sum(a.codes_sent), 0) FROM {s}.staff_sign_in_attempts a
         WHERE a.identity_id = p_identity_id AND a.created_at > v_now - interval '15 minutes') >= 10 THEN
        RETURN QUERY SELECT 'too_many_codes'::text, NULL::timestamptz;
        RETURN;
    END IF;
    UPDATE {s}.staff_sign_in_attempts a SET closed_at = v_now
     WHERE a.identity_id = p_identity_id AND a.consumed_at IS NULL AND a.closed_at IS NULL;
    INSERT INTO {s}.staff_sign_in_attempts
        (id, identity_id, lock_key, code_hash, code_sent_at, expires_at, created_at)
    VALUES (p_attempt_id, p_identity_id, p_lock_key, p_code_hash, v_now, v_now + interval '10 minutes',
            v_now);
    RETURN QUERY SELECT 'sent'::text, v_now + interval '10 minutes';
END
$$""",
    "renew_staff_sign_in_code(uuid, bytea)": """
CREATE FUNCTION {s}.renew_staff_sign_in_code(p_attempt_id uuid, p_code_hash bytea)
RETURNS TABLE (outcome text, email text, expires_at timestamptz, retry_at timestamptz)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_attempt {s}.staff_sign_in_attempts%ROWTYPE;
    v_locked_until timestamptz;
    v_email text;
    v_now timestamptz;
BEGIN
    IF p_attempt_id IS NULL OR octet_length(p_code_hash) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'an attempt and a code hash are required';
    END IF;
    v_locked_until := {s}.lock_staff_sign_in_attempt(p_attempt_id);
    v_now := clock_timestamp();
    SELECT * INTO v_attempt FROM {s}.staff_sign_in_attempts a WHERE a.id = p_attempt_id FOR UPDATE;
    SELECT i.email INTO v_email FROM {s}.staff_identities i
     WHERE i.id = v_attempt.identity_id AND i.status = 'active';
    -- One answer for an unknown, used, verified, replaced, expired or locked attempt.
    IF v_email IS NULL OR v_attempt.verified_at IS NOT NULL OR v_attempt.consumed_at IS NOT NULL
       OR v_attempt.closed_at IS NOT NULL OR v_attempt.expires_at <= v_now OR v_locked_until > v_now THEN
        RETURN QUERY SELECT 'gone'::text, NULL::text, NULL::timestamptz, NULL::timestamptz;
        RETURN;
    END IF;
    IF v_attempt.codes_sent >= 3 THEN
        RETURN QUERY SELECT 'too_many_codes'::text, NULL::text, v_attempt.expires_at, NULL::timestamptz;
        RETURN;
    END IF;
    IF v_attempt.code_sent_at > v_now - interval '30 seconds' THEN
        RETURN QUERY SELECT 'too_soon'::text, NULL::text, v_attempt.expires_at,
                            v_attempt.code_sent_at + interval '30 seconds';
        RETURN;
    END IF;
    -- The old code stops working. The tries stay, so a new code never buys more guesses.
    UPDATE {s}.staff_sign_in_attempts a
       SET code_hash = p_code_hash, codes_sent = a.codes_sent + 1, code_sent_at = v_now,
           expires_at = v_now + interval '10 minutes'
     WHERE a.id = p_attempt_id;
    RETURN QUERY SELECT 'sent'::text, v_email, v_now + interval '10 minutes', v_now + interval '30 seconds';
END
$$""",
    "verify_staff_sign_in_code(uuid, bytea)": """
CREATE FUNCTION {s}.verify_staff_sign_in_code(p_attempt_id uuid, p_code_hash bytea)
RETURNS TABLE (outcome text, subject text, attempts_left integer, locked_until timestamptz)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_attempt {s}.staff_sign_in_attempts%ROWTYPE;
    v_locked_until timestamptz;
    v_failures integer;
    v_now timestamptz;
BEGIN
    IF p_attempt_id IS NULL OR octet_length(p_code_hash) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'an attempt and a code hash are required';
    END IF;
    -- The lock row first, then the attempt: two verifications of one code run one after the other, and the
    -- second finds the code used.
    v_locked_until := {s}.lock_staff_sign_in_attempt(p_attempt_id);
    v_now := clock_timestamp();
    SELECT * INTO v_attempt FROM {s}.staff_sign_in_attempts a WHERE a.id = p_attempt_id FOR UPDATE;
    IF v_attempt.id IS NOT NULL AND v_locked_until > v_now THEN
        RETURN QUERY SELECT 'locked'::text, NULL::text, 0, v_locked_until;
        RETURN;
    END IF;
    IF v_attempt.id IS NULL OR v_attempt.verified_at IS NOT NULL OR v_attempt.consumed_at IS NOT NULL
       OR v_attempt.closed_at IS NOT NULL OR v_attempt.expires_at <= v_now
       OR NOT EXISTS (SELECT 1 FROM {s}.staff_identities i
                       WHERE i.id = v_attempt.identity_id AND i.status = 'active') THEN
        RETURN QUERY SELECT 'gone'::text, NULL::text, 0, NULL::timestamptz;
        RETURN;
    END IF;
    IF v_attempt.code_hash = p_code_hash THEN
        UPDATE {s}.staff_sign_in_attempts a SET verified_at = v_now WHERE a.id = p_attempt_id;
        RETURN QUERY SELECT 'verified'::text, 'local:' || v_attempt.identity_id, 0, NULL::timestamptz;
        RETURN;
    END IF;
    v_failures := {s}.count_staff_sign_in_failure(v_attempt.lock_key, v_now);
    -- The fifth failure ends the attempt with the lock, so its code is worthless afterwards.
    UPDATE {s}.staff_sign_in_attempts a
       SET tries = a.tries + 1, closed_at = CASE WHEN v_failures = 5 OR a.tries >= 4 THEN v_now END
     WHERE a.id = p_attempt_id;
    RETURN QUERY
        SELECT 'wrong'::text, NULL::text, least(5 - v_failures, 4 - v_attempt.tries), l.locked_until
          FROM {s}.staff_sign_in_locks l WHERE l.lock_key = v_attempt.lock_key;
END
$$""",
    # In the tenant's transaction: the tenant comes from the context only.
    "finish_staff_sign_in(uuid, uuid, uuid, bytea, uuid, interval, inet, text)": """
CREATE FUNCTION {s}.finish_staff_sign_in(
    p_attempt_id uuid, p_session_id uuid, p_staff_user_id uuid, p_token_hash bytea, p_active_branch_id uuid,
    p_absolute_timeout interval, p_created_ip inet, p_user_agent text)
RETURNS timestamptz
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_id uuid := {s}.current_tenant_id();
    v_attempt {s}.staff_sign_in_attempts%ROWTYPE;
    v_now timestamptz;
BEGIN
    IF p_attempt_id IS NULL OR p_session_id IS NULL OR p_staff_user_id IS NULL
       OR octet_length(p_token_hash) IS DISTINCT FROM 32 OR p_absolute_timeout IS NULL
       OR p_absolute_timeout <= interval '0' OR p_absolute_timeout > interval '12 hours' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'an attempt, a session, a staff user, a token hash and a timeout are required';
    END IF;
    -- As create_staff_session (p002): staff also sign in while onboarding, suspended and offboarding.
    IF NOT EXISTS (SELECT 1 FROM {s}.tenants t WHERE t.id = v_tenant_id AND t.status <> 'closed') THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'the tenant is closed or unknown';
    END IF;
    PERFORM {s}.lock_staff_sign_in_attempt(p_attempt_id);
    v_now := clock_timestamp();
    UPDATE {s}.staff_sign_in_attempts a SET consumed_at = v_now
     WHERE a.id = p_attempt_id AND a.verified_at > v_now - interval '2 minutes' AND a.consumed_at IS NULL
       AND a.closed_at IS NULL
    RETURNING a.* INTO v_attempt;
    IF v_attempt.id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no finished sign-in attempt';
    END IF;
    -- FOR SHARE: an offboarding waits for this session and then revokes it.
    PERFORM 1 FROM {s}.staff_identity_index i
      WHERE i.cognito_sub = 'local:' || v_attempt.identity_id AND i.tenant_id = v_tenant_id
        AND i.staff_user_id = p_staff_user_id AND i.status = 'active'
        FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no active staff identity in this tenant';
    END IF;
    INSERT INTO {s}.staff_sessions (id, tenant_id, staff_user_id, token_hash, auth_method, mfa_at,
                                    active_branch_id, created_at, last_seen_at, expires_at, created_ip,
                                    user_agent, sign_in_attempt_id)
    VALUES (p_session_id, v_tenant_id, p_staff_user_id, p_token_hash, 'password_otp', v_attempt.verified_at,
            p_active_branch_id, v_now, v_now, v_now + p_absolute_timeout, p_created_ip,
            left(p_user_agent, 300), p_attempt_id);
    -- Only a finished sign-in clears the count: a right password alone would let its holder guess codes
    -- for ever.
    UPDATE {s}.staff_sign_in_locks l
       SET failures = 0, window_started_at = NULL, updated_at = v_now
     WHERE l.lock_key = v_attempt.lock_key AND l.locked_until IS NULL;
    RETURN v_now + p_absolute_timeout;
END
$$""",
    "switch_staff_session(bytea, uuid, uuid, bytea)": """
CREATE FUNCTION {s}.switch_staff_session(
    p_token_hash bytea, p_session_id uuid, p_staff_user_id uuid, p_new_token_hash bytea)
RETURNS timestamptz
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    -- The hospital to switch to, from the caller's transaction context only.
    v_tenant_id uuid := {s}.current_tenant_id();
    v_session {s}.staff_sessions%ROWTYPE;
    v_now timestamptz;
BEGIN
    IF octet_length(p_token_hash) IS DISTINCT FROM 32 OR octet_length(p_new_token_hash) IS DISTINCT FROM 32
       OR p_token_hash = p_new_token_hash OR p_session_id IS NULL OR p_staff_user_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'two different token hashes, a session and a staff user are required';
    END IF;
    SELECT * INTO v_session FROM {s}.staff_sessions s WHERE s.token_hash = p_token_hash FOR UPDATE;
    v_now := clock_timestamp();
    IF v_session.id IS NULL OR v_session.revoked_at IS NOT NULL OR v_session.expires_at <= v_now
       OR v_session.last_seen_at <= v_now - interval '60 minutes' THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no live staff session';
    END IF;
    IF v_session.tenant_id = v_tenant_id THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'the session is already in this tenant';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM {s}.tenants t WHERE t.id = v_tenant_id AND t.status <> 'closed') THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'the tenant is closed or unknown';
    END IF;
    -- The same person: one subject with an active link to both accounts. FOR SHARE as in finish.
    PERFORM 1
       FROM {s}.staff_identity_index old_link
       JOIN {s}.staff_identity_index new_link ON new_link.cognito_sub = old_link.cognito_sub
      WHERE old_link.tenant_id = v_session.tenant_id AND old_link.staff_user_id = v_session.staff_user_id
        AND old_link.status = 'active' AND new_link.tenant_id = v_tenant_id
        AND new_link.staff_user_id = p_staff_user_id AND new_link.status = 'active'
        FOR SHARE OF old_link, new_link;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no active staff identity in this tenant';
    END IF;
    UPDATE {s}.staff_sessions s SET revoked_at = v_now, revoke_reason = 'tenant_switched'
     WHERE s.id = v_session.id;
    INSERT INTO {s}.staff_sessions (id, tenant_id, staff_user_id, cognito_sub, token_hash, auth_method,
                                    mfa_at, reauth_at, created_at, last_seen_at, expires_at, created_ip,
                                    user_agent, sign_in_attempt_id, switched_from_id)
    VALUES (p_session_id, v_tenant_id, p_staff_user_id, v_session.cognito_sub, p_new_token_hash,
            v_session.auth_method, v_session.mfa_at, v_session.reauth_at, v_now, v_now, v_session.expires_at,
            v_session.created_ip, v_session.user_agent, v_session.sign_in_attempt_id, v_session.id);
    RETURN v_session.expires_at;
END
$$""",
    "list_staff_sessions(uuid)": """
CREATE FUNCTION {s}.list_staff_sessions(p_staff_user_id uuid)
RETURNS TABLE (session_id uuid, auth_method text, created_at timestamptz, last_seen_at timestamptz,
               expires_at timestamptz, created_ip inet, user_agent text)
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_id uuid := {s}.current_tenant_id();
BEGIN
    -- Live sessions only, never a token hash; 60 minutes is the longest idle limit (resolve_staff_session).
    RETURN QUERY
        SELECT s.id, s.auth_method, s.created_at, s.last_seen_at, s.expires_at, s.created_ip, s.user_agent
          FROM {s}.staff_sessions s
         WHERE s.tenant_id = v_tenant_id AND s.staff_user_id = p_staff_user_id AND s.revoked_at IS NULL
           AND s.expires_at > now() AND s.last_seen_at > now() - interval '60 minutes'
         ORDER BY s.last_seen_at DESC, s.id
         LIMIT 100;
END
$$""",
    "list_staff_tenants(uuid)": """
CREATE FUNCTION {s}.list_staff_tenants(p_staff_user_id uuid)
RETURNS TABLE (tenant_id uuid, staff_user_id uuid, display_name text, tenant_status text)
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_id uuid := {s}.current_tenant_id();
BEGIN
    -- Every hospital of the person behind this account, the caller's own included (P2-S02-T05, T07).
    RETURN QUERY
        SELECT t.id, other.staff_user_id, t.display_name, t.status
          FROM {s}.staff_identity_index own
          JOIN {s}.staff_identity_index other
            ON other.cognito_sub = own.cognito_sub AND other.status = 'active'
          JOIN {s}.tenants t ON t.id = other.tenant_id AND t.status <> 'closed'
         WHERE own.tenant_id = v_tenant_id AND own.staff_user_id = p_staff_user_id AND own.status = 'active'
         ORDER BY t.display_name, t.id
         LIMIT 100;
END
$$""",
    "link_staff_identity(uuid, text)": """
CREATE FUNCTION {s}.link_staff_identity(p_staff_user_id uuid, p_email text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_id uuid := {s}.current_tenant_id();
    v_subject text;
    v_linked text;
BEGIN
    IF p_staff_user_id IS NULL OR p_email IS NULL OR p_email <> lower(p_email)
       OR char_length(p_email) NOT BETWEEN 3 AND 254 OR position('@' IN p_email) < 2 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a staff user and a lower-case email are required';
    END IF;
    INSERT INTO {s}.staff_identities (email) VALUES (p_email)
        ON CONFLICT (email) WHERE status = 'active' DO NOTHING;
    SELECT 'local:' || i.id INTO STRICT v_subject FROM {s}.staff_identities i
     WHERE i.email = p_email AND i.status = 'active' FOR SHARE;
    INSERT INTO {s}.staff_identity_index (cognito_sub, tenant_id, staff_user_id)
    VALUES (v_subject, v_tenant_id, p_staff_user_id) ON CONFLICT DO NOTHING;
    -- A conflict is this very link, made before, or another account's: only the first is an answer.
    SELECT i.cognito_sub INTO v_linked FROM {s}.staff_identity_index i
     WHERE i.tenant_id = v_tenant_id AND i.staff_user_id = p_staff_user_id AND i.status = 'active';
    IF v_linked IS DISTINCT FROM v_subject THEN
        RAISE EXCEPTION USING ERRCODE = '23505',
            MESSAGE = 'the account or the email already has another identity link in this tenant';
    END IF;
    RETURN v_subject;
END
$$""",
    "set_staff_identity_password(uuid, text)": """
CREATE FUNCTION {s}.set_staff_identity_password(p_staff_user_id uuid, p_password_hash text) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_id uuid := {s}.current_tenant_id();
    v_identity_id uuid;
    v_count integer;
BEGIN
    -- The table's own check, repeated so that a refusal never prints the row with its email.
    IF p_staff_user_id IS NULL OR p_password_hash IS NULL OR char_length(p_password_hash) > 255
       OR p_password_hash !~ '{argon2id}' THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a staff user and an argon2id hash are required';
    END IF;
    v_identity_id := {s}.staff_identity_of(v_tenant_id, p_staff_user_id);
    UPDATE {s}.staff_identities i
       SET password_hash = p_password_hash, password_set_at = now(), updated_at = now()
     WHERE i.id = v_identity_id AND i.status = 'active';
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no active staff identity in this tenant';
    END IF;
    UPDATE {s}.staff_sign_in_attempts a SET closed_at = clock_timestamp()
     WHERE a.identity_id = v_identity_id AND a.consumed_at IS NULL AND a.closed_at IS NULL;
    -- Whoever holds a session from the old password loses it, in every hospital of this person.
    UPDATE {s}.staff_sessions s SET revoked_at = now(), revoke_reason = 'password_changed'
      FROM {s}.staff_identity_index i
     WHERE i.cognito_sub = 'local:' || v_identity_id AND s.tenant_id = i.tenant_id
       AND s.staff_user_id = i.staff_user_id AND s.revoked_at IS NULL;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END
$$""",
    "disable_staff_identity(uuid)": """
CREATE FUNCTION {s}.disable_staff_identity(p_staff_user_id uuid) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_id uuid := {s}.current_tenant_id();
    v_identity_id uuid := {s}.staff_identity_of(v_tenant_id, p_staff_user_id);
BEGIN
    IF v_identity_id IS NULL THEN
        RETURN false;
    END IF;
    -- Two hospitals that offboard the same person at once take turns here, so the second sees no link left.
    PERFORM 1 FROM {s}.staff_identities i WHERE i.id = v_identity_id FOR UPDATE;
    UPDATE {s}.staff_identity_index i SET status = 'disabled', updated_at = now()
     WHERE i.tenant_id = v_tenant_id AND i.staff_user_id = p_staff_user_id AND i.status = 'active';
    UPDATE {s}.staff_sign_in_attempts a SET closed_at = clock_timestamp()
     WHERE a.identity_id = v_identity_id AND a.consumed_at IS NULL AND a.closed_at IS NULL;
    UPDATE {s}.staff_identities i
       SET status = 'disabled', password_hash = NULL, password_set_at = NULL, updated_at = now()
     WHERE i.id = v_identity_id AND i.status = 'active'
       AND NOT EXISTS (SELECT 1 FROM {s}.staff_identity_index o
                        WHERE o.cognito_sub = 'local:' || v_identity_id AND o.status = 'active');
    RETURN FOUND;
END
$$""",
}
# Run by the functions above, which the owner also owns; no role executes them.
INTERNAL_FUNCTIONS = {
    "lock_staff_sign_in_key(bytea)": """
CREATE FUNCTION {s}.lock_staff_sign_in_key(p_lock_key bytea) RETURNS timestamptz
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_locked_until timestamptz;
BEGIN
    -- One statement makes or locks the row, so a purge at the same moment cannot take it away in between.
    INSERT INTO {s}.staff_sign_in_locks AS l (lock_key) VALUES (p_lock_key)
        ON CONFLICT (lock_key) DO UPDATE SET updated_at = l.updated_at
    RETURNING l.locked_until INTO v_locked_until;
    RETURN v_locked_until;
END
$$""",
    "lock_staff_sign_in_attempt(uuid)": """
CREATE FUNCTION {s}.lock_staff_sign_in_attempt(p_attempt_id uuid) RETURNS timestamptz
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_lock_key bytea;
BEGIN
    -- The order every function keeps: the lock row, then the attempt. An unknown attempt has neither.
    SELECT a.lock_key INTO v_lock_key FROM {s}.staff_sign_in_attempts a WHERE a.id = p_attempt_id;
    IF v_lock_key IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN {s}.lock_staff_sign_in_key(v_lock_key);
END
$$""",
    "count_staff_sign_in_failure(bytea, timestamptz)": """
CREATE FUNCTION {s}.count_staff_sign_in_failure(p_lock_key bytea, p_now timestamptz) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_failures integer;
BEGIN
    -- The caller holds the row's lock. A window that passed, or a lock that ended, starts a new count.
    UPDATE {s}.staff_sign_in_locks l
       SET failures = w.before + 1,
           window_started_at = CASE WHEN w.before = 0 THEN p_now ELSE l.window_started_at END,
           locked_until = CASE WHEN w.before + 1 = 5 THEN p_now + interval '15 minutes' END,
           updated_at = p_now
      FROM (SELECT CASE WHEN o.locked_until IS NOT NULL
                          OR o.window_started_at <= p_now - interval '15 minutes' THEN 0
                        ELSE o.failures END AS before
              FROM {s}.staff_sign_in_locks o WHERE o.lock_key = p_lock_key) AS w
     WHERE l.lock_key = p_lock_key
    RETURNING l.failures INTO v_failures;
    RETURN v_failures;
END
$$""",
    "staff_identity_of(uuid, uuid)": """
CREATE FUNCTION {s}.staff_identity_of(p_tenant_id uuid, p_staff_user_id uuid) RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    -- The identity behind an active local link; a Cognito subject has none here.
    SELECT i.id
      FROM {s}.staff_identity_index x
      JOIN {s}.staff_identities i ON x.cognito_sub = 'local:' || i.id
     WHERE x.tenant_id = p_tenant_id AND x.staff_user_id = p_staff_user_id AND x.status = 'active'
$$""",
}

# p002's functions, changed in place: CREATE OR REPLACE keeps their owner and grants. An empty {otp_refusal},
# {close_attempts} and p002's reasons give p002's own text back on the way down.
CREATE_SESSION = """
CREATE OR REPLACE FUNCTION {s}.create_staff_session(
    p_session_id uuid, p_tenant_id uuid, p_staff_user_id uuid, p_cognito_sub text, p_auth_method text,
    p_token_hash bytea, p_mfa_at timestamptz, p_active_branch_id uuid, p_absolute_timeout interval,
    p_created_ip inet, p_user_agent text)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_status text;
BEGIN
    IF p_session_id IS NULL OR p_tenant_id IS NULL OR p_staff_user_id IS NULL OR p_auth_method IS NULL
       OR p_token_hash IS NULL OR p_absolute_timeout IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'session, tenant, staff user, method, hash and timeout are required';
    END IF;
    IF p_auth_method NOT IN ('cognito', 'cognito_federated', 'password_otp', 'password_legacy') THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'unknown sign-in method';
    END IF;
    IF octet_length(p_token_hash) <> 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'the token hash must be a SHA-256 digest';
    END IF;
    IF (p_auth_method IN ('cognito', 'cognito_federated')) <> (p_cognito_sub IS NOT NULL)
       OR char_length(p_cognito_sub) NOT BETWEEN 1 AND 128 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'a Cognito sign-in has a subject; a password sign-in has none';
    END IF;
    IF p_mfa_at > clock_timestamp() THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'the second factor cannot be in the future';
    END IF;
    IF p_auth_method = 'password_otp' AND p_mfa_at IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a password sign-in needs its email OTP time';
    END IF;
    IF p_absolute_timeout <= interval '0' OR p_absolute_timeout > interval '12 hours' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'absolute timeout must be over 0 and at most 12 hours';
    END IF;{otp_refusal}
    SELECT t.status INTO v_tenant_status FROM {s}.tenants t WHERE t.id = p_tenant_id;
    -- Staff also sign in while their tenant is onboarding (the chain admin accepts the DPA before activation,
    -- E05-S01), suspended (compliance features keep working) and offboarding (data export, both E05-S05).
    IF v_tenant_status IS NULL OR v_tenant_status = 'closed' THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'the tenant is closed or unknown';
    END IF;
    -- A Phase 1 password signs in to the Phase 1 tenant (p001's tenant 1) only.
    IF p_auth_method = 'password_legacy' AND p_tenant_id <> '00000000-0000-7000-8000-000000000001' THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a Phase 1 password signs in to the Phase 1 tenant only';
    END IF;
    -- A Cognito sign-in opens a session only where that subject has an active staff account.
    IF p_auth_method IN ('cognito', 'cognito_federated') AND NOT EXISTS (
        SELECT 1 FROM {s}.staff_identity_index i
         WHERE i.cognito_sub = p_cognito_sub AND i.tenant_id = p_tenant_id
           AND i.staff_user_id = p_staff_user_id AND i.status = 'active'
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no active staff identity in this tenant';
    END IF;
    INSERT INTO {s}.staff_sessions (id, tenant_id, staff_user_id, cognito_sub, token_hash, auth_method,
                                    mfa_at, active_branch_id, expires_at, created_ip, user_agent)
    VALUES (p_session_id, p_tenant_id, p_staff_user_id, p_cognito_sub, p_token_hash, p_auth_method,
            p_mfa_at, p_active_branch_id, now() + p_absolute_timeout, p_created_ip, left(p_user_agent, 300));
    RETURN p_session_id;
END
$$"""
OTP_REFUSAL = """
    IF p_auth_method = 'password_otp' THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'an email-code session comes from a finished sign-in attempt';
    END IF;"""

REVOKE_SESSION = """
CREATE OR REPLACE FUNCTION {s}.revoke_staff_session(p_staff_user_id uuid, p_session_id uuid, p_reason text)
RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    -- The tenant comes from the caller's transaction context only; without one this raises 42501.
    v_tenant_id uuid := {s}.current_tenant_id();
    v_count integer;
BEGIN
    IF p_staff_user_id IS NULL OR p_reason IS NULL
       OR p_reason NOT IN ({reasons}) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'staff user and a known reason are required';
    END IF;{close_attempts}
    UPDATE {s}.staff_sessions s SET revoked_at = now(), revoke_reason = p_reason
     WHERE s.tenant_id = v_tenant_id AND s.staff_user_id = p_staff_user_id AND s.revoked_at IS NULL
       AND (p_session_id IS NULL OR s.id = p_session_id);
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END
$$"""
P002_REASONS = "'logout', 'idle', 'admin', 'mfa_reset', 'offboarded', 'tenant_suspended'"
REVOKE_REASONS = P002_REASONS + ", 'role_changed'"
# First the attempts, then the sessions: a sign-in that finishes meanwhile is closed here or revoked below.
CLOSE_ATTEMPTS = """
    IF p_session_id IS NULL THEN
        UPDATE {s}.staff_sign_in_attempts a SET closed_at = clock_timestamp()
         WHERE a.identity_id = {s}.staff_identity_of(v_tenant_id, p_staff_user_id)
           AND a.consumed_at IS NULL AND a.closed_at IS NULL;
    END IF;"""


def _target() -> tuple[str, str]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    schema_set: SchemaSet = config.attributes["schema_set"]
    for name in (schema, schema_set.app_role):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set.app_role


def upgrade() -> None:
    schema, app = _target()
    op.execute("SET LOCAL lock_timeout = '3s'")
    for statement in TABLE_DDL:
        op.execute(statement)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE staff_sessions DROP CONSTRAINT ck_staff_sessions_revoked")
    op.execute(
        "ALTER TABLE staff_sessions ADD COLUMN sign_in_attempt_id uuid, ADD COLUMN switched_from_id uuid"
    )
    for name, check in SESSION_CHECKS.items():
        op.execute(f"ALTER TABLE staff_sessions ADD CONSTRAINT {name} {check}")
    for statement in SESSION_INDEXES:
        op.execute(statement)
    for signature, ddl in INTERNAL_FUNCTIONS.items():
        op.execute(ddl.format(s=schema))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
    for signature, ddl in FUNCTIONS.items():
        op.execute(ddl.format(s=schema, argon2id=_ARGON2ID))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {app}")
    op.execute(CREATE_SESSION.format(s=schema, otp_refusal=OTP_REFUSAL))
    close_attempts = CLOSE_ATTEMPTS.format(s=schema)
    op.execute(REVOKE_SESSION.format(s=schema, reasons=REVOKE_REASONS, close_attempts=close_attempts))
    op.get_bind().execute(SEED_TEMPLATE, role_templates())


def _refuse_data_loss() -> None:
    """Rule M-12: identities are accounts and sessions are evidence; a changed template is somebody's work."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    counts = (
        op.get_bind()
        .execute(
            text(
                "SELECT (SELECT count(*) FROM staff_identities) AS staff_identities,"
                " (SELECT count(*) FROM staff_sessions WHERE sign_in_attempt_id IS NOT NULL"
                " OR revoke_reason IN ('role_changed', 'tenant_switched', 'password_changed'))"
                " AS staff_sessions,"
                " (SELECT count(*) FROM role_templates WHERE version > 1 OR code <> ALL (:codes))"
                " AS role_templates"
            ),
            {"codes": ROLE_CODES},
        )
        .one()
    )
    found = {name: value for name, value in counts._mapping.items() if value}
    if found:
        raise RuntimeError(
            f"p006 downgrade refused: rows this revision did not create exist {found} (data LLD 4.1 rule "
            "M-12); with an approved change record run again with -x allow_data_loss=p006."
        )


def downgrade() -> None:
    schema, _ = _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.get_bind().execute(text("DELETE FROM role_templates WHERE code = ANY (:codes)"), {"codes": ROLE_CODES})
    op.execute(REVOKE_SESSION.format(s=schema, reasons=P002_REASONS, close_attempts=""))
    op.execute(CREATE_SESSION.format(s=schema, otp_refusal=""))
    for signature in (*FUNCTIONS, *INTERNAL_FUNCTIONS):
        op.execute(f"DROP FUNCTION {schema}.{signature}")
    # Reached with such rows only under an approved change record: p002 has no place for these sessions.
    op.execute(
        "DELETE FROM staff_sessions WHERE sign_in_attempt_id IS NOT NULL "
        "OR revoke_reason IN ('role_changed', 'tenant_switched', 'password_changed')"
    )
    for name in SESSION_CHECKS:
        op.execute(f"ALTER TABLE staff_sessions DROP CONSTRAINT {name}")
    op.execute("ALTER TABLE staff_sessions DROP COLUMN sign_in_attempt_id, DROP COLUMN switched_from_id")
    op.execute(f"ALTER TABLE staff_sessions ADD CONSTRAINT ck_staff_sessions_revoked {P002_REVOKED_CHECK}")
    op.execute("DROP INDEX ux_staff_identity_index_active_user")
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
