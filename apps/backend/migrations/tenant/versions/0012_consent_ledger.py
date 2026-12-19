"""The consent ledger, and the Phase 1 consents as its first rows (E02-S01-T01, E02-S02-T01, E02-S02-T02;
data LLD 3.15, 4.1 rules M-9, M-11 to M-13, 4.4).

Expand revision with a backfill for release R1, run as clinic_migrator with search_path set to the tenant
schema (env.py).

1. notice_versions and consent_records, born final (rule M-11). consent_records is append-only (template T5).
   consent_records.account_holder_id gets its foreign key in 0013, which creates account_holders (rule M-15).
   Two guards keep the evidence honest: only clinic_migrator may write source = 'phase1_migration', and a
   notice version that has been published never changes and is never deleted.
2. For each tenant that holds Phase 1 consents (tenant 1 where the Phase 1 data lives): the notice version the
   backlog calls phase1-v1 (consent_text, en, version_no 0), with the wording of the Phase 1 registration
   message, then one `given` row per patient with a consent_at, in batches (batching.py). The row's ID is the
   patient's, so a re-run inserts nothing twice. Verbal consent names the staff user from the patient's
   patient.create audit row; where Phase 1 recorded none, the row says phase1:actor-unknown. Each batch writes
   one audit_log row with its count.

The tables commit before the first batch, under the mark of clinic.db.unfinished, and a run that finds them
goes on with the batches. The revision refuses, before it changes anything, if a patient has a consent_at
without a consent_source: it would have to invent how the consent was given.

Downgrade: drops both tables while they hold migrated rows only. A notice or consent written since is evidence
(E02-S02-AC4), so the downgrade stops with the counts; -x allow_data_loss=0012 overrides it (rule M-12).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-17
"""

import json
from collections.abc import Sequence

from alembic import op
from sqlalchemy import Connection, text

from batching import Backfill, run_backfill
from clinic.db.unfinished import step_by_step
from newtables import as_tenant, create_tables, drop_tables, target, tenant_ids

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = ("notice_versions", "consent_records")

# clinic/conversation/registration.py, welcome_and_consent(), as Phase 1 sent it; {clinic_name} is the
# clinic's own name.
PHASE1_WORDING = (
    "Welcome to {clinic_name}! I can help you book, change or cancel appointments and answer questions about "
    "the clinic. I can't give medical advice, and please don't share health details here.\n\n"
    "Before we start: to manage your bookings we store your name, your phone number and your appointments. "
    "We use them only for your appointments and reminders. You can delete your data at any time with "
    "/deletemydata. Do you agree?"
)

DDL = (
    """
CREATE TABLE notice_versions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL,
    locale text NOT NULL,
    version_no integer NOT NULL,
    body_text text NOT NULL,
    body_sha256 bytea NOT NULL,
    status text NOT NULL DEFAULT 'draft',
    approved_by uuid,
    published_at timestamptz,
    source text NOT NULL DEFAULT 'tenant',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_notice_versions PRIMARY KEY (id),
    CONSTRAINT uq_notice_versions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_notice_versions_version UNIQUE (tenant_id, kind, locale, version_no),
    CONSTRAINT ck_notice_versions_kind CHECK (kind IN (
        'privacy_notice', 'consent_text', 'recording_notice', 'teleconsult_consent', 'guardian_consent'
    )),
    CONSTRAINT ck_notice_versions_version_no CHECK (version_no >= 1 OR source = 'phase1_migration'),
    CONSTRAINT ck_notice_versions_body_sha256 CHECK (octet_length(body_sha256) = 32),
    CONSTRAINT ck_notice_versions_status CHECK (status IN ('draft', 'published', 'retired')),
    CONSTRAINT ck_notice_versions_source CHECK (source IN ('tenant', 'phase1_migration')),
    CONSTRAINT ck_notice_versions_published CHECK (
        status = 'draft'
        OR (published_at IS NOT NULL AND (approved_by IS NOT NULL OR source = 'phase1_migration'))
    ),
    CONSTRAINT ck_notice_versions_migrated CHECK (
        source = 'tenant' OR (source = 'phase1_migration' AND kind = 'consent_text' AND version_no = 0)
    ),
    CONSTRAINT ck_notice_versions_text CHECK (
        char_length(locale) BETWEEN 2 AND 35 AND char_length(body_text) BETWEEN 1 AND 20000
    ),
    CONSTRAINT ck_notice_versions_version CHECK (version >= 1),
    CONSTRAINT fk_notice_versions_approved_by FOREIGN KEY (tenant_id, approved_by)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_notice_versions_published ON notice_versions (tenant_id, kind, locale) "
    "WHERE status = 'published'",
    """
CREATE TABLE consent_records (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_id uuid,
    account_holder_id uuid,
    purpose text NOT NULL,
    action text NOT NULL,
    notice_version_id uuid NOT NULL,
    locale text NOT NULL,
    channel text NOT NULL,
    actor_kind text NOT NULL,
    actor_id uuid,
    on_behalf_of_minor boolean NOT NULL DEFAULT false,
    evidence_ref text,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    source text NOT NULL DEFAULT 'live',
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_consent_records PRIMARY KEY (id),
    CONSTRAINT uq_consent_records_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_consent_records_subject CHECK (patient_id IS NOT NULL OR account_holder_id IS NOT NULL),
    CONSTRAINT ck_consent_records_purpose CHECK (purpose IN (
        'booking_and_reminders', 'abdm_linking', 'teleconsult', 'call_recording', 'video_recording',
        'family_document_access', 'pharmacy_share', 'journey', 'survey', 'referrer_update', 'waitlist_offers',
        'marketing'
    )),
    CONSTRAINT ck_consent_records_action CHECK (action IN ('given', 'withdrawn')),
    CONSTRAINT ck_consent_records_channel CHECK (
        channel IN ('whatsapp', 'telegram', 'web', 'voice', 'desk', 'sms')
    ),
    CONSTRAINT ck_consent_records_actor_kind CHECK (
        actor_kind IN ('patient', 'account_holder', 'guardian', 'staff_verbal')
    ),
    CONSTRAINT ck_consent_records_staff CHECK (
        actor_kind <> 'staff_verbal' OR actor_id IS NOT NULL
        OR (source = 'phase1_migration' AND evidence_ref = 'phase1:actor-unknown')
    ),
    CONSTRAINT ck_consent_records_guardian CHECK (NOT on_behalf_of_minor OR actor_kind = 'guardian'),
    CONSTRAINT ck_consent_records_source CHECK (source IN ('live', 'phase1_migration')),
    CONSTRAINT ck_consent_records_text CHECK (
        char_length(locale) BETWEEN 2 AND 35 AND char_length(evidence_ref) BETWEEN 1 AND 255
    ),
    CONSTRAINT fk_consent_records_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_consent_records_notice_version_id FOREIGN KEY (tenant_id, notice_version_id)
        REFERENCES notice_versions (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_consent_records_actor_id FOREIGN KEY (tenant_id, actor_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_consent_records_current ON consent_records "
    "(tenant_id, patient_id, purpose, recorded_at DESC)",
    "CREATE INDEX ix_consent_records_holder ON consent_records "
    "(tenant_id, account_holder_id, purpose, recorded_at DESC)",
    # UPDATE too: otherwise a draft could be turned into migrated evidence after its INSERT.
    """
CREATE FUNCTION reject_migrated_evidence() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    IF NEW.source = 'phase1_migration' AND current_user <> 'clinic_migrator' THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = TG_TABLE_NAME || ': only revision 0012 writes phase1_migration rows';
    END IF;
    RETURN NEW;
END $$""",
    "CREATE TRIGGER notice_versions_source_guard BEFORE INSERT OR UPDATE OF source ON notice_versions "
    "FOR EACH ROW EXECUTE FUNCTION reject_migrated_evidence()",
    "CREATE TRIGGER consent_records_source_guard BEFORE INSERT ON consent_records "
    "FOR EACH ROW EXECUTE FUNCTION reject_migrated_evidence()",
    # Retiring a version, and who last touched the row, are all that may change once patients have seen it.
    """
CREATE FUNCTION freeze_published_notice() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    IF TG_OP = 'DELETE' AND OLD.status = 'draft' THEN
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status = 'draft' THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.status <> 'draft'
        AND (NEW.id, NEW.tenant_id, NEW.kind, NEW.locale, NEW.version_no, NEW.body_text, NEW.body_sha256,
             NEW.source, NEW.approved_by, NEW.published_at, NEW.created_at)
        IS NOT DISTINCT FROM
            (OLD.id, OLD.tenant_id, OLD.kind, OLD.locale, OLD.version_no, OLD.body_text, OLD.body_sha256,
             OLD.source, OLD.approved_by, OLD.published_at, OLD.created_at)
    THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a published notice version never changes';
END $$""",
    "CREATE TRIGGER notice_versions_frozen BEFORE UPDATE OR DELETE ON notice_versions "
    "FOR EACH ROW EXECUTE FUNCTION freeze_published_notice()",
    "REVOKE ALL ON FUNCTION reject_migrated_evidence(), freeze_published_notice() FROM PUBLIC",
)

# approved_by stays NULL: Phase 1 recorded no approver (ck_notice_versions_published, the one exception).
INSERT_PHASE1_NOTICE = text("""
INSERT INTO notice_versions (kind, locale, version_no, body_text, body_sha256, status, published_at, source)
SELECT 'consent_text', 'en', 0, CAST(:wording AS text),
       sha256(convert_to(CAST(:wording AS text), 'UTF8')), 'published', min(consent_at), 'phase1_migration'
  FROM patients WHERE tenant_id = CAST(:tenant_id AS uuid) AND consent_at IS NOT NULL
ON CONFLICT (tenant_id, kind, locale, version_no) DO NOTHING""")
PHASE1_NOTICE = text(
    "SELECT id FROM notice_versions WHERE tenant_id = CAST(:tenant_id AS uuid) AND kind = 'consent_text' "
    "AND locale = 'en' AND version_no = 0"
)
LEDGER = Backfill(
    name="phase1_consents",
    table="patients",
    key="id",
    statement="""
WITH phase1 AS (
    SELECT p.id, p.consent_at, p.consent_source,
           CASE WHEN p.consent_source = 'staff_verbal' THEN (
               SELECT s.id FROM audit_log a
                 JOIN staff_users s ON s.tenant_id = a.tenant_id AND s.id::text = a.actor_id
                WHERE a.patient_id = p.id AND a.tenant_id = p.tenant_id AND a.action = 'patient.create'
                  AND a.actor_type = 'staff'
                ORDER BY a.id LIMIT 1
           ) END AS staff_user_id
      FROM patients p
     WHERE p.id = ANY(:keys) AND p.tenant_id = CAST(:tenant_id AS uuid) AND p.consent_at IS NOT NULL
), written AS (
    INSERT INTO consent_records (id, patient_id, purpose, action, notice_version_id, locale, channel,
                                 actor_kind, actor_id, evidence_ref, recorded_at, source)
    SELECT c.id, c.id, 'booking_and_reminders', 'given', CAST(:notice_version_id AS uuid), 'en',
           CASE c.consent_source WHEN 'telegram' THEN 'telegram' ELSE 'desk' END,
           CASE c.consent_source WHEN 'telegram' THEN 'patient' ELSE 'staff_verbal' END,
           c.staff_user_id,
           CASE WHEN c.consent_source = 'staff_verbal' AND c.staff_user_id IS NULL
                THEN 'phase1:actor-unknown' END,
           c.consent_at, 'phase1_migration'
      FROM phase1 c
    ON CONFLICT (id) DO NOTHING
    RETURNING 1
), audited AS (
    INSERT INTO audit_log (actor_type, actor_id, action, args_json, result)
    SELECT 'system', 'migration_0012', 'consent.migrated', jsonb_build_object('rows', count(*)), 'OK'
      FROM written HAVING count(*) > 0
)
SELECT 1 FROM written""",
    remaining="""
SELECT count(*) FROM patients p
 WHERE p.tenant_id = CAST(:tenant_id AS uuid) AND p.consent_at IS NOT NULL
   AND NOT EXISTS (
       SELECT 1 FROM consent_records c
        WHERE c.tenant_id = p.tenant_id AND c.id = p.id
          AND c.notice_version_id = CAST(:notice_version_id AS uuid)
   )""",
)
COUNT_CONSENTS = text("""
SELECT count(*) AS consents, count(*) FILTER (WHERE consent_source IS NULL) AS without_source
  FROM patients WHERE tenant_id = CAST(:tenant_id AS uuid) AND consent_at IS NOT NULL""")


def _phase1_consents(bind: Connection) -> dict[str, int]:
    """Consents per tenant that has any; refuses if one does not say how it was given."""
    consents: dict[str, int] = {}
    without_source = 0
    for tenant_id in tenant_ids(bind):
        with as_tenant(bind, tenant_id):
            row = bind.execute(COUNT_CONSENTS, {"tenant_id": tenant_id}).one()
        without_source += row.without_source
        if row.consents:
            consents[tenant_id] = row.consents
    if without_source:
        raise RuntimeError(
            f"0012 upgrade refused: {without_source} patients have a consent_at without a consent_source, so "
            "how they consented is not known. Nothing was changed. Correct those rows, then upgrade again."
        )
    return consents


def _phase1_notice(bind: Connection, tenant_id: str) -> str:
    """The ID of the tenant's phase1-v1, inserted if it is not there. One transaction on the autocommit
    connection, so that the tenant context covers both statements."""
    bind.execute(text("BEGIN"))
    try:
        with as_tenant(bind, tenant_id):
            bind.execute(INSERT_PHASE1_NOTICE, {"tenant_id": tenant_id, "wording": PHASE1_WORDING})
            notice_version_id = str(bind.execute(PHASE1_NOTICE, {"tenant_id": tenant_id}).scalar_one())
    except BaseException:
        bind.execute(text("ROLLBACK"))
        raise
    bind.execute(text("COMMIT"))
    return notice_version_id


def upgrade() -> None:
    where = target()
    bind = op.get_bind()
    consents = _phase1_consents(bind)  # before the steps: a refused run leaves no mark
    if bind.execute(text("SELECT to_regclass('consent_records')")).scalar_one() is None:
        create_tables(where, DDL, TABLES, append_only=("consent_records",))
    with step_by_step(op.get_context(), where.schema, "upgrade", "0011", revision):
        for tenant_id in consents:
            notice_version_id = _phase1_notice(bind, tenant_id)
            run_backfill(
                bind,
                LEDGER,
                tenant_id=tenant_id,
                parameters={"tenant_id": tenant_id, "notice_version_id": notice_version_id},
            )
    report = {
        "report": "consent_ledger", "revision": revision, "schema": where.schema, "tenants": len(consents),
        "consents": sum(consents.values()),
    }  # fmt: skip
    print(json.dumps(report), flush=True)


def downgrade() -> None:
    target()
    drop_tables(revision, TABLES, in_use=dict.fromkeys(TABLES, "source <> 'phase1_migration'"))
    op.execute("DROP FUNCTION freeze_published_notice()")
    op.execute("DROP FUNCTION reject_migrated_evidence()")
