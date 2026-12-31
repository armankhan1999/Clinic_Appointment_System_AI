"""Operator sign-in with a password and an emailed code, through its own database role (P3-S08-T03;
data LLD 2.5, 3.3; decisions D-69 and D-71; control CTL-14).

Until the operator Cognito pool comes with the cloud work, operators sign in to the operations console with
their email, a password and a 6-digit code sent to that email, the way staff do (p006). The operators and
operator_sessions tables are p002's; this revision adds the sign-in state and the functions that use it.

- operator_sign_in_locks counts failed passwords and codes per HMAC of the typed email, known or unknown, so
  a lock says nothing about which operators exist. Five failures within 15 minutes lock it for 15.
- operator_sign_in_attempts holds one sign-in between its password and its session: the keyed hash of the
  code, the tries, and when it was used. Both tables are owner-only: no role has a privilege or a policy.
- Only the sign-in role (clinic_ops_signin, D-71) executes begin_operator_sign_in, open_operator_sign_in,
  renew_operator_sign_in_code and complete_operator_sign_in. They are the only way a password hash leaves
  operators (begin, for the API's argon2id check, as p006), a session is inserted or an operator's sign-in
  time changes. The ops role, which decides two-person requests, executes none of them, so one connection
  can never both sign a second operator in and approve its own request.
- complete_operator_sign_in checks the code and opens the session in one transaction: a code works once,
  and the session's MFA time is the moment the code was proven. The session keeps the attempt's id, unique,
  so one attempt opens one session. Its limits come from the API (15 minutes idle, 8 hours absolute) and are
  capped here and by p002's check.
- end_operator_session ends the session of a token hash, for the ops role (logout): the operator of that
  session is the actor of its audit row.
- Races are settled as in p006: every function that touches an attempt locks its lock row first; one live
  attempt per operator is a partial unique index; a try is counted before the password is checked.
- audit_row_change() (p002) now also records every change of an operator and every new or ended operator
  session, with identifiers, states and times only: never a password hash, a token hash, an email or a name.

Downgrade (rule M-12) refuses while a session this revision opened exists, unless run with
-x allow_data_loss=p015. Attempts and locks are 15-minute state and go.

Revision ID: p015
Revises: p014
Create Date: 2027-01-01
"""

import re
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p015"
down_revision: str | None = "p014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

# Dropped in this order: the child before the table it references.
TABLES = ("operator_sign_in_attempts", "operator_sign_in_locks")
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

TABLE_DDL = (
    """
CREATE TABLE operator_sign_in_locks (
    lock_key bytea NOT NULL,
    failures smallint NOT NULL DEFAULT 0,
    window_started_at timestamptz,
    locked_until timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_operator_sign_in_locks PRIMARY KEY (lock_key),
    CONSTRAINT ck_operator_sign_in_locks_lock_key CHECK (octet_length(lock_key) = 32),
    CONSTRAINT ck_operator_sign_in_locks_failures CHECK (failures BETWEEN 0 AND 5),
    CONSTRAINT ck_operator_sign_in_locks_window CHECK ((failures = 0) = (window_started_at IS NULL)),
    CONSTRAINT ck_operator_sign_in_locks_locked_until CHECK (
        (failures = 5) = (locked_until IS NOT NULL) AND locked_until <= updated_at + interval '15 minutes'
    )
)""",
    "CREATE INDEX ix_operator_sign_in_locks_updated_at ON operator_sign_in_locks (updated_at)",
    """
CREATE TABLE operator_sign_in_attempts (
    id uuid NOT NULL,
    operator_id uuid NOT NULL,
    lock_key bytea NOT NULL,
    code_hash bytea NOT NULL,
    tries smallint NOT NULL DEFAULT 0,
    codes_sent smallint NOT NULL DEFAULT 1,
    code_sent_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL,
    consumed_at timestamptz,
    closed_at timestamptz,
    CONSTRAINT pk_operator_sign_in_attempts PRIMARY KEY (id),
    CONSTRAINT ck_operator_sign_in_attempts_hashes CHECK (
        octet_length(lock_key) = 32 AND octet_length(code_hash) = 32
    ),
    CONSTRAINT ck_operator_sign_in_attempts_tries CHECK (tries BETWEEN 0 AND 5),
    CONSTRAINT ck_operator_sign_in_attempts_codes_sent CHECK (codes_sent BETWEEN 1 AND 3),
    -- A code lives 10 minutes from its own sending, whatever the caller passes.
    CONSTRAINT ck_operator_sign_in_attempts_expires_at CHECK (
        code_sent_at >= created_at AND expires_at > code_sent_at
        AND expires_at <= code_sent_at + interval '10 minutes'
    ),
    -- Used while its code was valid; used and closed exclude each other.
    CONSTRAINT ck_operator_sign_in_attempts_consumed_at CHECK (
        consumed_at IS NULL
        OR (closed_at IS NULL AND consumed_at >= code_sent_at AND consumed_at <= expires_at)
    ),
    CONSTRAINT fk_operator_sign_in_attempts_operator_id FOREIGN KEY (operator_id)
        REFERENCES operators (id) ON DELETE CASCADE
)""",
    # One live attempt per operator, whatever two sign-ins at the same moment do.
    "CREATE UNIQUE INDEX ux_operator_sign_in_attempts_live ON operator_sign_in_attempts (operator_id) "
    "WHERE consumed_at IS NULL AND closed_at IS NULL",
    # The codes sent to one operator in the last minutes, and the foreign key.
    "CREATE INDEX ix_operator_sign_in_attempts_operator_id ON operator_sign_in_attempts "
    "(operator_id, created_at)",
    "CREATE INDEX ix_operator_sign_in_attempts_created_at ON operator_sign_in_attempts (created_at)",
)
# operator_sessions has no row a sign-in opened: nobody could sign in before this revision.
SESSION_COLUMN = "ALTER TABLE operator_sessions ADD COLUMN sign_in_attempt_id uuid"
SESSION_INDEX = (
    "CREATE UNIQUE INDEX ux_operator_sessions_sign_in_attempt ON operator_sessions (sign_in_attempt_id)"
)

# Identifiers, states and times only (data LLD 3.3): never password_hash, token_hash, email or display_name.
OPERATOR_AUDIT_COLUMNS = (
    "'operator', 'id', 'cognito_sub', 'role', 'status', 'last_login_at', 'updated_at', 'version'"
)
SESSION_AUDIT_COLUMNS = (
    "'operator_session', 'id', 'operator_id', 'created_at', 'expires_at', 'mfa_at', 'revoked_at', "
    "'sign_in_attempt_id'"
)
TRIGGERS = {
    "operators_audit": (
        "operators",
        "CREATE TRIGGER operators_audit AFTER INSERT OR UPDATE OR DELETE ON operators "
        f"FOR EACH ROW EXECUTE FUNCTION audit_row_change({OPERATOR_AUDIT_COLUMNS})",
    ),
    # Not every touch of last_seen_at: only a new session and its end.
    "operator_sessions_audit": (
        "operator_sessions",
        "CREATE TRIGGER operator_sessions_audit AFTER INSERT OR UPDATE OF revoked_at ON operator_sessions "
        f"FOR EACH ROW EXECUTE FUNCTION audit_row_change({SESSION_AUDIT_COLUMNS})",
    ),
}

# Every function runs as the owner with a pinned search_path and static SQL, and its errors are fixed texts
# that never repeat an argument. Column references carry a table alias because the RETURNS TABLE columns are
# variables inside a PL/pgSQL body. clock_timestamp(), not now(), wherever a lock was waited for.
SIGN_IN_FUNCTIONS = {
    "begin_operator_sign_in(bytea, text)": """
CREATE FUNCTION {s}.begin_operator_sign_in(p_lock_key bytea, p_email text)
RETURNS TABLE (locked_until timestamptz, operator_id uuid, password_hash text)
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
    DELETE FROM {s}.operator_sign_in_locks l WHERE l.lock_key IN (
        SELECT o.lock_key FROM {s}.operator_sign_in_locks o
         WHERE o.updated_at < now() - interval '1 day' AND o.lock_key <> p_lock_key
         ORDER BY o.updated_at LIMIT 100 FOR UPDATE SKIP LOCKED);
    DELETE FROM {s}.operator_sign_in_attempts a WHERE a.id IN (
        SELECT o.id FROM {s}.operator_sign_in_attempts o
         WHERE o.created_at < now() - interval '1 day'
         ORDER BY o.created_at LIMIT 100 FOR UPDATE SKIP LOCKED);
    v_locked_until := {s}.lock_operator_sign_in_key(p_lock_key);
    v_now := clock_timestamp();
    IF v_locked_until > v_now THEN
        RETURN QUERY SELECT v_locked_until, NULL::uuid, NULL::text;
        RETURN;
    END IF;
    -- Counted before the password is checked: parallel guesses each take a try. open_operator_sign_in gives a
    -- right password its try back.
    PERFORM {s}.count_operator_sign_in_failure(p_lock_key, v_now);
    RETURN QUERY
        SELECT NULL::timestamptz, o.id, o.password_hash
          FROM (SELECT 1) AS one
          LEFT JOIN {s}.operators o
            ON lower(o.email) = p_email AND o.status = 'active' AND o.password_hash IS NOT NULL;
END
$$""",
    "open_operator_sign_in(uuid, uuid, bytea, bytea)": """
CREATE FUNCTION {s}.open_operator_sign_in(
    p_attempt_id uuid, p_operator_id uuid, p_lock_key bytea, p_code_hash bytea)
RETURNS TABLE (outcome text, expires_at timestamptz)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_failures smallint;
    v_now timestamptz;
BEGIN
    IF p_attempt_id IS NULL OR p_operator_id IS NULL OR octet_length(p_lock_key) IS DISTINCT FROM 32
       OR octet_length(p_code_hash) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'an attempt, an operator, a lock key and a code hash are required';
    END IF;
    SELECT l.failures INTO v_failures FROM {s}.operator_sign_in_locks l
     WHERE l.lock_key = p_lock_key FOR UPDATE;
    IF coalesce(v_failures, 0) = 0 THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no sign-in was begun';
    END IF;
    v_now := clock_timestamp();
    -- The password was right: its try comes back, and with it a lock that only this try completed.
    UPDATE {s}.operator_sign_in_locks l
       SET failures = l.failures - 1, locked_until = NULL, updated_at = v_now,
           window_started_at = CASE WHEN l.failures > 1 THEN l.window_started_at END
     WHERE l.lock_key = p_lock_key;
    -- FOR SHARE holds back a disabling, which then finds the attempt made here and the session is refused.
    PERFORM 1 FROM {s}.operators o
      WHERE o.id = p_operator_id AND o.status = 'active' AND o.password_hash IS NOT NULL FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no active operator';
    END IF;
    IF (SELECT coalesce(sum(a.codes_sent), 0) FROM {s}.operator_sign_in_attempts a
         WHERE a.operator_id = p_operator_id AND a.created_at > v_now - interval '15 minutes') >= 10 THEN
        RETURN QUERY SELECT 'too_many_codes'::text, NULL::timestamptz;
        RETURN;
    END IF;
    UPDATE {s}.operator_sign_in_attempts a SET closed_at = v_now
     WHERE a.operator_id = p_operator_id AND a.consumed_at IS NULL AND a.closed_at IS NULL;
    INSERT INTO {s}.operator_sign_in_attempts
        (id, operator_id, lock_key, code_hash, code_sent_at, expires_at, created_at)
    VALUES (p_attempt_id, p_operator_id, p_lock_key, p_code_hash, v_now, v_now + interval '10 minutes',
            v_now);
    RETURN QUERY SELECT 'sent'::text, v_now + interval '10 minutes';
END
$$""",
    "renew_operator_sign_in_code(uuid, bytea)": """
CREATE FUNCTION {s}.renew_operator_sign_in_code(p_attempt_id uuid, p_code_hash bytea)
RETURNS TABLE (outcome text, email text, expires_at timestamptz, retry_at timestamptz)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_attempt {s}.operator_sign_in_attempts%ROWTYPE;
    v_locked_until timestamptz;
    v_email text;
    v_now timestamptz;
BEGIN
    IF p_attempt_id IS NULL OR octet_length(p_code_hash) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'an attempt and a code hash are required';
    END IF;
    v_locked_until := {s}.lock_operator_sign_in_attempt(p_attempt_id);
    v_now := clock_timestamp();
    SELECT * INTO v_attempt FROM {s}.operator_sign_in_attempts a WHERE a.id = p_attempt_id FOR UPDATE;
    SELECT lower(o.email) INTO v_email FROM {s}.operators o
     WHERE o.id = v_attempt.operator_id AND o.status = 'active' AND o.password_hash IS NOT NULL;
    -- One answer for an unknown, used, replaced, expired or locked attempt.
    IF v_email IS NULL OR v_attempt.consumed_at IS NOT NULL OR v_attempt.closed_at IS NOT NULL
       OR v_attempt.expires_at <= v_now OR v_locked_until > v_now THEN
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
    UPDATE {s}.operator_sign_in_attempts a
       SET code_hash = p_code_hash, codes_sent = a.codes_sent + 1, code_sent_at = v_now,
           expires_at = v_now + interval '10 minutes'
     WHERE a.id = p_attempt_id;
    RETURN QUERY SELECT 'sent'::text, v_email, v_now + interval '10 minutes', v_now + interval '30 seconds';
END
$$""",
    "complete_operator_sign_in(uuid, bytea, uuid, bytea, interval, interval, inet, text)": """
CREATE FUNCTION {s}.complete_operator_sign_in(
    p_attempt_id uuid, p_code_hash bytea, p_session_id uuid, p_token_hash bytea, p_absolute_timeout interval,
    p_idle_timeout interval, p_created_ip inet, p_user_agent text)
RETURNS TABLE (outcome text, attempts_left integer, locked_until timestamptz, operator_id uuid,
               expires_at timestamptz)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_attempt {s}.operator_sign_in_attempts%ROWTYPE;
    v_locked_until timestamptz;
    v_failures integer;
    v_now timestamptz;
BEGIN
    IF p_attempt_id IS NULL OR octet_length(p_code_hash) IS DISTINCT FROM 32 OR p_session_id IS NULL
       OR octet_length(p_token_hash) IS DISTINCT FROM 32
       OR p_absolute_timeout IS NULL OR p_absolute_timeout <= interval '0'
       OR p_absolute_timeout > interval '8 hours'
       OR p_idle_timeout IS NULL OR p_idle_timeout <= interval '0' OR p_idle_timeout > interval '15 minutes'
       OR char_length(p_user_agent) > 300 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE =
            'an attempt, a code hash, a session, a token hash and limits of at most 8 hours and 15 minutes '
            'are required';
    END IF;
    -- The lock row first, then the attempt: two completions of one code run one after the other, and the
    -- second finds the code used.
    v_locked_until := {s}.lock_operator_sign_in_attempt(p_attempt_id);
    v_now := clock_timestamp();
    SELECT * INTO v_attempt FROM {s}.operator_sign_in_attempts a WHERE a.id = p_attempt_id FOR UPDATE;
    IF v_attempt.id IS NOT NULL AND v_locked_until > v_now THEN
        RETURN QUERY SELECT 'locked'::text, 0, v_locked_until, NULL::uuid, NULL::timestamptz;
        RETURN;
    END IF;
    -- FOR SHARE: a disabling waits for this session, which the disabled operator then cannot use.
    PERFORM 1 FROM {s}.operators o
      WHERE o.id = v_attempt.operator_id AND o.status = 'active' AND o.password_hash IS NOT NULL FOR SHARE;
    IF v_attempt.id IS NULL OR NOT FOUND OR v_attempt.consumed_at IS NOT NULL
       OR v_attempt.closed_at IS NOT NULL OR v_attempt.expires_at <= v_now THEN
        RETURN QUERY SELECT 'gone'::text, 0, NULL::timestamptz, NULL::uuid, NULL::timestamptz;
        RETURN;
    END IF;
    IF v_attempt.code_hash <> p_code_hash THEN
        v_failures := {s}.count_operator_sign_in_failure(v_attempt.lock_key, v_now);
        -- The fifth failure ends the attempt with the lock, so its code is worthless afterwards.
        UPDATE {s}.operator_sign_in_attempts a
           SET tries = a.tries + 1, closed_at = CASE WHEN v_failures = 5 OR a.tries >= 4 THEN v_now END
         WHERE a.id = p_attempt_id;
        RETURN QUERY
            SELECT 'wrong'::text, least(5 - v_failures, 4 - v_attempt.tries), l.locked_until, NULL::uuid,
                   NULL::timestamptz
              FROM {s}.operator_sign_in_locks l WHERE l.lock_key = v_attempt.lock_key;
        RETURN;
    END IF;
    -- The audit rows of the session and of the operator name the operator who signs in.
    PERFORM pg_catalog.set_config('slotsense.acting_operator_id', v_attempt.operator_id::text, true);
    UPDATE {s}.operator_sign_in_attempts a SET consumed_at = v_now WHERE a.id = p_attempt_id;
    -- created_at is now() (guard_operator_session), so both limits and the MFA time count from the same
    -- moment, and resolve_operator_session (mfa_at <= now()) finds the session in this transaction too.
    INSERT INTO {s}.operator_sessions (id, operator_id, token_hash, expires_at, idle_expires_at, mfa_at,
                                       created_ip, user_agent, sign_in_attempt_id)
    VALUES (p_session_id, v_attempt.operator_id, p_token_hash, now() + p_absolute_timeout,
            now() + least(p_idle_timeout, p_absolute_timeout), now(), p_created_ip, p_user_agent,
            p_attempt_id);
    UPDATE {s}.operators o SET last_login_at = now() WHERE o.id = v_attempt.operator_id;
    -- Only a finished sign-in clears the count: a right password alone would let its holder guess codes
    -- for ever.
    UPDATE {s}.operator_sign_in_locks l
       SET failures = 0, window_started_at = NULL, updated_at = v_now
     WHERE l.lock_key = v_attempt.lock_key AND l.locked_until IS NULL;
    RETURN QUERY SELECT 'signed_in'::text, 0, NULL::timestamptz, v_attempt.operator_id,
                        now() + p_absolute_timeout;
END
$$""",
}
OPS_FUNCTIONS = {
    "end_operator_session(bytea)": """
CREATE FUNCTION {s}.end_operator_session(p_token_hash bytea) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_session_id uuid;
    v_operator_id uuid;
BEGIN
    IF octet_length(p_token_hash) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a token hash is required';
    END IF;
    SELECT s.id, s.operator_id INTO v_session_id, v_operator_id FROM {s}.operator_sessions s
     WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL FOR UPDATE;
    IF v_session_id IS NULL THEN
        RETURN false;
    END IF;
    PERFORM pg_catalog.set_config('slotsense.acting_operator_id', v_operator_id::text, true);
    UPDATE {s}.operator_sessions s SET revoked_at = now() WHERE s.id = v_session_id;
    RETURN true;
END
$$""",
}
# Run by the functions above, which the owner also owns; no role executes them.
INTERNAL_FUNCTIONS = {
    "lock_operator_sign_in_key(bytea)": """
CREATE FUNCTION {s}.lock_operator_sign_in_key(p_lock_key bytea) RETURNS timestamptz
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_locked_until timestamptz;
BEGIN
    -- One statement makes or locks the row, so a purge at the same moment cannot take it away in between.
    INSERT INTO {s}.operator_sign_in_locks AS l (lock_key) VALUES (p_lock_key)
        ON CONFLICT (lock_key) DO UPDATE SET updated_at = l.updated_at
    RETURNING l.locked_until INTO v_locked_until;
    RETURN v_locked_until;
END
$$""",
    "lock_operator_sign_in_attempt(uuid)": """
CREATE FUNCTION {s}.lock_operator_sign_in_attempt(p_attempt_id uuid) RETURNS timestamptz
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_lock_key bytea;
BEGIN
    -- The order every function keeps: the lock row, then the attempt. An unknown attempt has neither.
    SELECT a.lock_key INTO v_lock_key FROM {s}.operator_sign_in_attempts a WHERE a.id = p_attempt_id;
    IF v_lock_key IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN {s}.lock_operator_sign_in_key(v_lock_key);
END
$$""",
    "count_operator_sign_in_failure(bytea, timestamptz)": """
CREATE FUNCTION {s}.count_operator_sign_in_failure(p_lock_key bytea, p_now timestamptz) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_failures integer;
BEGIN
    -- The caller holds the row's lock. A window that passed, or a lock that ended, starts a new count.
    UPDATE {s}.operator_sign_in_locks l
       SET failures = w.before + 1,
           window_started_at = CASE WHEN w.before = 0 THEN p_now ELSE l.window_started_at END,
           locked_until = CASE WHEN w.before + 1 = 5 THEN p_now + interval '15 minutes' END,
           updated_at = p_now
      FROM (SELECT CASE WHEN o.locked_until IS NOT NULL
                          OR o.window_started_at <= p_now - interval '15 minutes' THEN 0
                        ELSE o.failures END AS before
              FROM {s}.operator_sign_in_locks o WHERE o.lock_key = p_lock_key) AS w
     WHERE l.lock_key = p_lock_key
    RETURNING l.failures INTO v_failures;
    RETURN v_failures;
END
$$""",
}


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    roles: SchemaSet = config.attributes["schema_set"]
    for name in (schema, roles.platform_ops_role, roles.ops_signin_role):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, roles


def upgrade() -> None:
    schema, roles = _target()
    signin, ops = roles.ops_signin_role, roles.platform_ops_role
    op.execute("SET LOCAL lock_timeout = '3s'")
    for statement in TABLE_DDL:
        op.execute(statement)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(SESSION_COLUMN)
    op.execute(SESSION_INDEX)
    for signature, ddl in INTERNAL_FUNCTIONS.items():
        op.execute(ddl.format(s=schema))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
    for signature, ddl in SIGN_IN_FUNCTIONS.items():
        op.execute(ddl.format(s=schema))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {signin}")
    for signature, ddl in OPS_FUNCTIONS.items():
        op.execute(ddl.format(s=schema))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {ops}")
    for _, statement in TRIGGERS.values():
        op.execute(statement)


def _refuse_data_loss() -> None:
    """Rule M-12: a session this revision opened is evidence of an operator's access."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    opened = (
        op.get_bind()
        .execute(text("SELECT count(*) FROM operator_sessions WHERE sign_in_attempt_id IS NOT NULL"))
        .scalar_one()
    )
    if opened:
        raise RuntimeError(
            f"p015 downgrade refused: {opened} operator sessions came from a sign-in (data LLD 4.1 rule "
            "M-12); with an approved change record run again with -x allow_data_loss=p015."
        )


def downgrade() -> None:
    schema, _ = _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    for trigger, (table, _) in TRIGGERS.items():
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for signature in (*SIGN_IN_FUNCTIONS, *OPS_FUNCTIONS, *INTERNAL_FUNCTIONS):
        op.execute(f"DROP FUNCTION {schema}.{signature}")
    op.execute("DROP INDEX ux_operator_sessions_sign_in_attempt")
    op.execute("ALTER TABLE operator_sessions DROP COLUMN sign_in_attempt_id")
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
