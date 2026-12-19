"""Knowledge: controlled documents and their versions, searchable chunks, acknowledgements, reading
assignments, unanswered questions and answer feedback (data LLD 3.9, 4.1 rules M-11 to M-13; epics E09, E10,
E21).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py). It
needs the vector extension that infrastructure/db/bootstrap_phase2.sql creates in the schema `extensions`, and
only adds: eight tables, born final (rule M-11), and the function create_tenant_partitions().

knowledge_chunks has one partition per tenant, so a search reads one tenant's vector index and nothing else.
create_tenant_partitions(tenant_id) creates it with its three indexes; onboarding calls it for a new tenant
and this revision for the tenants that exist. There is no default partition: a chunk of a tenant without one
fails loudly. Runtime roles reach the rows through knowledge_chunks only; a partition grants them nothing, and
carries the tenant policy too.

knowledge_acknowledgements and answer_feedback are append-only (template T5).

Downgrade: drops the tables and the function while the tables are empty; -x allow_data_loss=0020 overrides it
(rule M-12).

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

from newtables import Target, create_tables, drop_tables, target

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = (
    "knowledge_documents", "knowledge_document_versions", "knowledge_chunks", "knowledge_acknowledgements",
    "knowledge_assignments", "knowledge_gaps", "knowledge_questions", "answer_feedback",
)  # fmt: skip
TABLE_DDL = (
    """
CREATE TABLE knowledge_documents (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    department_id uuid,
    doc_code text NOT NULL,
    title text NOT NULL,
    category text NOT NULL,
    audience text NOT NULL,
    owner_staff_user_id uuid NOT NULL,
    current_version_id uuid,
    requires_acknowledgement boolean NOT NULL DEFAULT false,
    approver_role_id uuid,
    review_cycle_months smallint NOT NULL DEFAULT 12,
    review_due_date date,
    status text NOT NULL DEFAULT 'draft',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_knowledge_documents PRIMARY KEY (id),
    CONSTRAINT uq_knowledge_documents_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_knowledge_documents_tenant_id_doc_code UNIQUE (tenant_id, doc_code),
    CONSTRAINT ck_knowledge_documents_review_cycle CHECK (review_cycle_months BETWEEN 1 AND 36),
    CONSTRAINT ck_knowledge_documents_category CHECK (category IN ('sop', 'policy', 'rule', 'faq',
        'patient_info')),
    CONSTRAINT ck_knowledge_documents_audience CHECK (audience IN ('staff', 'patient', 'both')),
    CONSTRAINT ck_knowledge_documents_status CHECK (status IN ('draft', 'active', 'archived')),
    CONSTRAINT ck_knowledge_documents_version CHECK (version >= 1),
    CONSTRAINT ck_knowledge_documents_text CHECK (char_length(doc_code) BETWEEN 1 AND 40 AND
        char_length(title) BETWEEN 1 AND 200),
    CONSTRAINT fk_knowledge_documents_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_documents_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES
        departments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_documents_owner_staff_user_id FOREIGN KEY (tenant_id, owner_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_documents_approver_role_id FOREIGN KEY (tenant_id, approver_role_id) REFERENCES
        roles (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE knowledge_document_versions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    document_id uuid NOT NULL,
    version_no integer NOT NULL,
    language text NOT NULL DEFAULT 'en',
    source_object_key text NOT NULL,
    content_sha256 bytea NOT NULL,
    author_id uuid NOT NULL,
    approver_id uuid,
    approved_at timestamptz,
    status text NOT NULL DEFAULT 'draft',
    effective_from date,
    change_note text,
    rejection_comment text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_knowledge_document_versions PRIMARY KEY (id),
    CONSTRAINT uq_knowledge_document_versions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_knowledge_document_versions_no UNIQUE (tenant_id, document_id, version_no),
    CONSTRAINT ck_knowledge_document_versions_rejection CHECK (status <> 'rejected' OR rejection_comment IS
        NOT NULL),
    CONSTRAINT ck_knowledge_document_versions_four_eyes CHECK (approver_id IS NULL OR approver_id <>
        author_id),
    CONSTRAINT ck_knowledge_document_versions_approved CHECK (status <> 'approved' OR (approver_id IS NOT
        NULL AND approved_at IS NOT NULL)),
    CONSTRAINT ck_knowledge_document_versions_status CHECK (status IN ('draft', 'pending_approval',
        'approved', 'superseded', 'rejected')),
    CONSTRAINT ck_knowledge_document_versions_content_sha256 CHECK (octet_length(content_sha256) = 32),
    CONSTRAINT ck_knowledge_document_versions_version_no CHECK (version_no >= 1),
    CONSTRAINT ck_knowledge_document_versions_version CHECK (version >= 1),
    CONSTRAINT ck_knowledge_document_versions_text CHECK (char_length(language) BETWEEN 2 AND 35 AND
        char_length(source_object_key) BETWEEN 1 AND 1024 AND char_length(change_note) BETWEEN 1 AND 500 AND
        char_length(rejection_comment) BETWEEN 1 AND 2000),
    CONSTRAINT fk_knowledge_document_versions_document_id FOREIGN KEY (tenant_id, document_id) REFERENCES
        knowledge_documents (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_document_versions_author_id FOREIGN KEY (tenant_id, author_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_document_versions_approver_id FOREIGN KEY (tenant_id, approver_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_knowledge_document_versions_approved ON knowledge_document_versions "
    "(tenant_id, document_id) WHERE status = 'approved'",
    """
CREATE TABLE knowledge_chunks (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    document_version_id uuid NOT NULL,
    chunk_no integer NOT NULL,
    branch_id uuid,
    department_id uuid,
    audience text NOT NULL,
    locale text NOT NULL,
    is_active boolean NOT NULL DEFAULT false,
    content text NOT NULL,
    token_count integer NOT NULL,
    embedding extensions.halfvec(768),
    embedding_model text,
    ts_config text NOT NULL DEFAULT 'simple',
    tsv tsvector NOT NULL GENERATED ALWAYS AS (CASE ts_config WHEN 'english' THEN
        to_tsvector('english'::regconfig, content) ELSE to_tsvector('simple'::regconfig, content) END)
        STORED,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_knowledge_chunks PRIMARY KEY (tenant_id, id),
    CONSTRAINT uq_knowledge_chunks_version_chunk UNIQUE (tenant_id, document_version_id, chunk_no),
    CONSTRAINT ck_knowledge_chunks_embedding CHECK ((embedding IS NULL) = (embedding_model IS NULL)),
    CONSTRAINT ck_knowledge_chunks_audience CHECK (audience IN ('staff', 'patient', 'both')),
    CONSTRAINT ck_knowledge_chunks_ts_config CHECK (ts_config IN ('simple', 'english')),
    CONSTRAINT ck_knowledge_chunks_numbers CHECK (chunk_no >= 0 AND token_count >= 0),
    CONSTRAINT ck_knowledge_chunks_text CHECK (char_length(locale) BETWEEN 2 AND 35 AND char_length(content)
        BETWEEN 1 AND 4000 AND char_length(embedding_model) BETWEEN 1 AND 100),
    CONSTRAINT fk_knowledge_chunks_document_version_id FOREIGN KEY (tenant_id, document_version_id)
        REFERENCES knowledge_document_versions (tenant_id, id) ON DELETE CASCADE
) PARTITION BY LIST (tenant_id)""",
    """
CREATE TABLE knowledge_acknowledgements (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    document_version_id uuid NOT NULL,
    staff_user_id uuid NOT NULL,
    acknowledged_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_knowledge_acknowledgements PRIMARY KEY (id),
    CONSTRAINT uq_knowledge_acknowledgements_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_knowledge_acknowledgements_once UNIQUE (tenant_id, document_version_id, staff_user_id),
    CONSTRAINT fk_knowledge_acknowledgements_document_version_id FOREIGN KEY (tenant_id,
        document_version_id) REFERENCES knowledge_document_versions (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_acknowledgements_staff_user_id FOREIGN KEY (tenant_id, staff_user_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE knowledge_assignments (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    document_id uuid NOT NULL,
    role_id uuid NOT NULL,
    branch_id uuid,
    department_id uuid,
    due_days smallint NOT NULL DEFAULT 14,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_knowledge_assignments PRIMARY KEY (id),
    CONSTRAINT uq_knowledge_assignments_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_knowledge_assignments_scope UNIQUE NULLS NOT DISTINCT (tenant_id, document_id, role_id,
        branch_id, department_id),
    CONSTRAINT ck_knowledge_assignments_due_days CHECK (due_days >= 0),
    CONSTRAINT ck_knowledge_assignments_version CHECK (version >= 1),
    CONSTRAINT fk_knowledge_assignments_document_id FOREIGN KEY (tenant_id, document_id) REFERENCES
        knowledge_documents (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_knowledge_assignments_role_id FOREIGN KEY (tenant_id, role_id) REFERENCES roles
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_assignments_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_assignments_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES
        departments (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE knowledge_gaps (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    question_redacted text NOT NULL,
    locale text NOT NULL,
    channel text NOT NULL,
    occurrences integer NOT NULL DEFAULT 1,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'open',
    resolved_document_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_knowledge_gaps PRIMARY KEY (id),
    CONSTRAINT uq_knowledge_gaps_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_knowledge_gaps_channel CHECK (channel ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_knowledge_gaps_status CHECK (status IN ('open', 'answered', 'dismissed')),
    CONSTRAINT ck_knowledge_gaps_occurrences CHECK (occurrences >= 1),
    CONSTRAINT ck_knowledge_gaps_version CHECK (version >= 1),
    CONSTRAINT ck_knowledge_gaps_text CHECK (char_length(question_redacted) BETWEEN 1 AND 500 AND
        char_length(locale) BETWEEN 2 AND 35),
    CONSTRAINT fk_knowledge_gaps_resolved_document_id FOREIGN KEY (tenant_id, resolved_document_id)
        REFERENCES knowledge_documents (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_knowledge_gaps_open ON knowledge_gaps (tenant_id, occurrences DESC) WHERE status = "
    "'open'",
    """
CREATE TABLE knowledge_questions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    knowledge_gap_id uuid,
    asked_by uuid NOT NULL,
    agent_run_id uuid,
    question_redacted text NOT NULL,
    matched_document_id uuid,
    routed_to uuid NOT NULL,
    respond_by timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'open',
    escalated_at timestamptz,
    answer_redacted text,
    answered_by uuid,
    answered_at timestamptz,
    faq_version_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_knowledge_questions PRIMARY KEY (id),
    CONSTRAINT uq_knowledge_questions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_knowledge_questions_answered CHECK (status <> 'answered' OR (answer_redacted IS NOT NULL
        AND answered_by IS NOT NULL AND answered_at IS NOT NULL)),
    CONSTRAINT ck_knowledge_questions_escalated CHECK ((status = 'escalated') <= (escalated_at IS NOT NULL)),
    CONSTRAINT ck_knowledge_questions_status CHECK (status IN ('open', 'answered', 'escalated', 'closed')),
    CONSTRAINT ck_knowledge_questions_version CHECK (version >= 1),
    CONSTRAINT ck_knowledge_questions_text CHECK (char_length(question_redacted) BETWEEN 1 AND 500 AND
        char_length(answer_redacted) BETWEEN 1 AND 2000),
    CONSTRAINT fk_knowledge_questions_knowledge_gap_id FOREIGN KEY (tenant_id, knowledge_gap_id) REFERENCES
        knowledge_gaps (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_questions_asked_by FOREIGN KEY (tenant_id, asked_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_questions_agent_run_id FOREIGN KEY (tenant_id, agent_run_id) REFERENCES
        agent_runs (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_questions_matched_document_id FOREIGN KEY (tenant_id, matched_document_id)
        REFERENCES knowledge_documents (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_questions_routed_to FOREIGN KEY (tenant_id, routed_to) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_questions_answered_by FOREIGN KEY (tenant_id, answered_by) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_knowledge_questions_faq_version_id FOREIGN KEY (tenant_id, faq_version_id) REFERENCES
        knowledge_document_versions (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_knowledge_questions_inbox ON knowledge_questions (tenant_id, routed_to, status, "
    "respond_by) WHERE status IN ('open', 'escalated')",
    """
CREATE TABLE answer_feedback (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    agent_run_id uuid NOT NULL,
    staff_user_id uuid NOT NULL,
    helpful boolean NOT NULL,
    cited_version_ids uuid[] NOT NULL DEFAULT '{}',
    comment_redacted text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_answer_feedback PRIMARY KEY (id),
    CONSTRAINT uq_answer_feedback_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_answer_feedback_cited_version_ids CHECK (cardinality(cited_version_ids) <= 50),
    CONSTRAINT ck_answer_feedback_text CHECK (char_length(comment_redacted) BETWEEN 1 AND 500),
    CONSTRAINT fk_answer_feedback_agent_run_id FOREIGN KEY (tenant_id, agent_run_id) REFERENCES agent_runs
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_answer_feedback_staff_user_id FOREIGN KEY (tenant_id, staff_user_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_answer_feedback_run ON answer_feedback (tenant_id, agent_run_id)",
)
# A document names its current version and a version its document: this key follows once both exist.
CURRENT_VERSION = (
    "ALTER TABLE knowledge_documents ADD CONSTRAINT fk_knowledge_documents_current_version_id "
    "FOREIGN KEY (tenant_id, current_version_id) REFERENCES knowledge_document_versions (tenant_id, id) "
    "ON DELETE RESTRICT"
)


def _create_partition_function(where: Target) -> None:
    """Template T6. Definer rights: only the owner may create a partition, and onboarding runs as the
    maintenance role. pgvector's types and operators live in the schema `extensions`."""
    op.execute(
        f"""
CREATE FUNCTION {where.schema}.create_tenant_partitions(for_tenant uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET lock_timeout = '3s' AS $$
DECLARE
    part text := 'knowledge_chunks_' || replace(for_tenant::text, '-', '');
BEGIN
    IF NOT EXISTS (SELECT FROM {where.schema}.organisations WHERE tenant_id = for_tenant) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'create_tenant_partitions: unknown tenant';
    END IF;
    -- One caller at a time; searches go on.
    LOCK TABLE {where.schema}.knowledge_chunks IN SHARE UPDATE EXCLUSIVE MODE;
    IF to_regclass('{where.schema}.' || part) IS NOT NULL THEN
        RETURN false;
    END IF;
    EXECUTE format(
        'CREATE TABLE {where.schema}.%I PARTITION OF {where.schema}.knowledge_chunks FOR VALUES IN (%L)',
        part, for_tenant
    );
    EXECUTE format('ALTER TABLE {where.schema}.%I ENABLE ROW LEVEL SECURITY', part);
    EXECUTE format('ALTER TABLE {where.schema}.%I FORCE ROW LEVEL SECURITY', part);
    EXECUTE format(
        'CREATE POLICY tenant_isolation ON {where.schema}.%I AS PERMISSIVE FOR ALL TO {where.policy_roles} '
        'USING (tenant_id = (SELECT {where.schema}.current_tenant_id())) '
        'WITH CHECK (tenant_id = (SELECT {where.schema}.current_tenant_id()))', part
    );
    EXECUTE format('REVOKE ALL ON {where.schema}.%I FROM {where.writers}', part);
    EXECUTE format(
        'CREATE INDEX %I ON {where.schema}.%I USING hnsw (embedding extensions.halfvec_cosine_ops) '
        'WHERE embedding IS NOT NULL', part || '_embedding', part
    );
    EXECUTE format('CREATE INDEX %I ON {where.schema}.%I USING gin (tsv)', part || '_tsv', part);
    EXECUTE format(
        'CREATE INDEX %I ON {where.schema}.%I (tenant_id, audience, locale, branch_id, department_id) '
        'WHERE is_active', part || '_filter', part
    );
    RETURN true;
END $$"""  # noqa: S608  # names checked in target(); values are quoted by format()
    )
    op.execute(f"REVOKE ALL ON FUNCTION {where.schema}.create_tenant_partitions(uuid) FROM PUBLIC")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION {where.schema}.create_tenant_partitions(uuid) "
        f"TO {where.roles.maintenance_role}"
    )


def upgrade() -> None:
    where = target()
    create_tables(
        where,
        (*TABLE_DDL, CURRENT_VERSION),
        TABLES,
        append_only=("knowledge_acknowledgements", "answer_feedback"),
    )
    _create_partition_function(where)
    op.execute("SELECT create_tenant_partitions(tenant_id) FROM organisations")


def downgrade() -> None:
    target()
    drop_tables(revision, TABLES)  # the partitions go with knowledge_chunks
    op.execute("DROP FUNCTION create_tenant_partitions(uuid)")
