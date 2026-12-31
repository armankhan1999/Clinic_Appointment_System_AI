"""P1-S08-T05 and P7-S10-T04 (P1-S08-AC4, P7-S10-AC4; data LLD 4.1 rule M-14): SQL text is never built by
string formatting, anywhere in the backend.

Values reach the database only as bound parameters. The scan covers every module under `src` (every package
of `clinic`), `scripts` and `migrations`; CI runs it with the unit tests, so a finding fails the build. It
fails on:

- SQL text built with an f-string, `%`, `.format()` (including a SQL template with `{name}` fields formatted
  elsewhere) or `+`, wherever the text goes;
- any text built with an f-string, `%`, `.format()`, `+` or `str.join` in the SQL argument of a call that runs
  SQL (SQL_SINKS: `text()`, `exec_driver_sql()`, `execute()` and `executemany()` of SQLAlchemy, alembic's
  `op.execute` and asyncpg, and asyncpg's `fetch()`, `fetchrow()`, `fetchval()` and `fetchmany()`), even a
  fragment with no statement keyword. Text the first rule already counted is not counted twice.

The allow-list, CHECKED_IDENTIFIERS, holds identifiers only, never values: names from a module constant, names
from configuration that the code checks against a fixed pattern before any statement, and SQL fragments built
only from those. Each entry names the file (relative to apps/backend), the expression as written, how many
times the file formats it into SQL and the check that makes it safe. The count makes a new use of the same
expression in that file fail until someone reads it and raises the count; an entry no file uses any more fails
`test_every_checked_identifier_entry_is_still_used`. An entry allows the expression in its own file only.

ruff's S608 (enabled through the `S` rule set) catches DML built this way but not DDL, GRANT or SET
(probed with ruff 0.17.3 on 15 Dec 2026), which is where migrations format identifiers; this guard covers
both. Not detected: SQL text assembled into a variable away from the call that runs it from pieces that carry
no statement keyword (`sql = verb; sql += name; text(sql)`), and `str.join` of such pieces outside that call.
"""

import ast
import re
import subprocess
import sys
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from string import Formatter

import pytest

BACKEND = Path(__file__).resolve().parents[2]
SCANNED_ROOTS = (BACKEND / "src", BACKEND / "scripts", BACKEND / "migrations")
# Calls whose first argument (or the keyword argument named in SQL_ARGUMENT_NAMES) is SQL text.
SQL_SINKS = frozenset(
    {"text", "exec_driver_sql", "execute", "executemany", "fetch", "fetchrow", "fetchval", "fetchmany"}
)
SQL_ARGUMENT_NAMES = frozenset({"text", "statement", "sqltext", "query"})


@dataclass(frozen=True)
class Checked:
    """An expression a file may format into SQL text: how often it does, and the check that makes it safe."""

    count: int
    reason: str


_CHECKED_SCHEMA_SET = "_target() checks every SchemaSet name against _IDENTIFIER before any statement"
_CHECKED_BASELINE = _CHECKED_SCHEMA_SET.replace("every SchemaSet name", "the schema and app role")
_FULLMATCH_SCHEMA_SET = (
    "_target() checks every SchemaSet name with _IDENTIFIER.fullmatch before any statement"
)
_FULLMATCH_ROLE = "{} from the SchemaSet, checked with _IDENTIFIER.fullmatch in _target()"
_CHECKED_BACKFILL = "run_backfill() checks it against _IDENTIFIER before any statement"
_CHECKED_0005 = "_check_names(), which _schema() calls before any statement, checks it against _IDENTIFIER"
_CHECKED_0006 = "_schema() checks it against _IDENTIFIER before any statement"
_CHECKED_NEWTABLES = "target() checks every name of the SchemaSet with _IDENTIFIER.fullmatch"
_UUID_REGEX = "not a field: a group of the UUID in the regex of ck_insurance_case_events_actor"
_CHECKED_STEPS = "checked with newtables.checked() (_IDENTIFIER.fullmatch) in the same method"
_SET_ROLES = "the app, gateway and maintenance roles, each checked in _target(), joined with ', '"
# Expressions that may be formatted into SQL text, per file (relative to apps/backend), with the number of
# times the file formats each and the check that makes it a safe identifier. A new expression, an old one in
# a new file, or one more use of an old one needs its entry added or its count raised.
CHECKED_IDENTIFIERS: dict[str, dict[str, Checked]] = {
    "migrations/env.py": {
        "schema": Checked(
            1,
            "a configured schema name from SchemaSet; Settings checks it with _SQL_IDENTIFIER.fullmatch;"
            " quoted",
        ),
        "STATEMENT_TIMEOUT": Checked(1, "module constant '15min'"),
    },
    "migrations/platform/versions/p001_tenant_catalog.py": {
        "table": Checked(
            7, "loop over the constant tuples T6_TABLES, FORCED_TABLES, OPS_DML_TABLES and TABLES"
        ),
        "roles.platform_ops_role": Checked(5, _CHECKED_SCHEMA_SET),
        "roles.maintenance_role": Checked(2, _CHECKED_SCHEMA_SET),
        "schema": Checked(
            4, _CHECKED_SCHEMA_SET + "; once of the 4 into the FUNCTIONS templates (ddl.format)"
        ),
        "signature": Checked(3, "keys of the constant FUNCTIONS mapping"),
        "grantees": Checked(1, "joined role names from _function_grants(roles), each checked in _target()"),
        "settings_table": Checked(2, "built from schema_set.tenant_schema, checked in _target(), and quoted"),
        "{s}": Checked(4, "FUNCTIONS templates, formatted with s=schema, which _target() checks"),
    },
    "migrations/platform/versions/p002_identity.py": {
        "_PERMISSION": Checked(
            2, "module constant: the permission-code regex of ck_role_templates_permissions"
        ),
        "{s}": Checked(
            18,
            "TENANT_HELPER, FUNCTIONS and TRIGGER_FUNCTIONS templates, formatted with s=schema, which"
            " _target() checks",
        ),
        "{t}": Checked(
            1, "TENANT_HELPER template, formatted with t=roles.tenant_schema, which _target() checks"
        ),
        "schema": Checked(13, _FULLMATCH_SCHEMA_SET + "; 3 of the 13 into the function templates (.format)"),
        "roles.tenant_schema": Checked(1, _FULLMATCH_SCHEMA_SET + "; into the TENANT_HELPER template"),
        "app": Checked(4, _FULLMATCH_ROLE.format("roles.app_role")),
        "ops": Checked(13, _FULLMATCH_ROLE.format("roles.platform_ops_role")),
        "runtime[grantee]": Checked(
            1,
            "the app or ops role, each checked in _target(), picked by a constant FUNCTIONS grantee name",
        ),
        "readers": Checked(2, _SET_ROLES),
        "table": Checked(
            11,
            "loop over the constant tuples T6_TABLES, OWNER_ONLY_TABLES, FORCED_TABLES, TENANT_READ_TABLES,"
            " RUNTIME_READ_TABLES and TABLES",
        ),
        "signature": Checked(4, "keys of the constant FUNCTIONS mapping"),
        "lookup": Checked(2, "loop over the constant tuple P001_LOOKUPS"),
        "columns": Checked(1, "count subqueries built in the line above from the constant tuple TABLES"),
        "IDP_TENANT_COLUMNS": Checked(1, "module constant: the idp_connections columns the app role reads"),
        "OPERATOR_READ_COLUMNS": Checked(
            1, "module constant: the operator columns the ops role reads, all but the password hash"
        ),
        "OPERATOR_SESSION_READ_COLUMNS": Checked(
            1, "module constant: the operator-session columns the ops role reads, all but the token hash"
        ),
        "GRANT_AUDIT_COLUMNS": Checked(
            1, "module constant: the literal trigger arguments naming the audited grant columns"
        ),
        "AUDIT_IMAGE_COLUMNS": Checked(
            1, "module constant: the two ADD COLUMN clauses of platform_audit_log"
        ),
    },
    "migrations/platform/versions/p003_entitlements.py": {
        "_WORD": Checked(3, "module constant: the lower-case word regex of ck_features_code"),
        "table": Checked(6, "loop over the constant tuples TABLES and RUNTIME_READ_TABLES"),
        "schema": Checked(7, _FULLMATCH_SCHEMA_SET + "; 2 of the 7 into the function templates (.format)"),
        "app": Checked(2, _FULLMATCH_ROLE.format("roles.app_role")),
        "ops": Checked(4, _FULLMATCH_ROLE.format("roles.platform_ops_role")),
        "signature": Checked(3, "keys of the constant FUNCTIONS mapping"),
        "{s}": Checked(
            4, "GUARD_FUNCTION and FUNCTIONS templates, formatted with s=schema, which _target() checks"
        ),
        "APPROVED": Checked(2, "module constant: the request-or-approved condition of overrides"),
        "readers": Checked(2, _SET_ROLES),
        "OVERRIDE_AUDIT": Checked(
            3, "module constant: the literal trigger arguments naming the audited override columns"
        ),
    },
    "migrations/platform/versions/p010_ai_kill_switch.py": {
        "{s}": Checked(1, "FUNCTION template, formatted with s=schema, which _target() checks"),
        "schema": Checked(4, _FULLMATCH_ROLE.format("the schema") + "; 1 of the 4 into FUNCTION"),
        "SIGNATURE": Checked(3, "module constant: the signature of set_tenant_ai_enabled"),
        "roles.app_role": Checked(1, _FULLMATCH_ROLE.format("roles.app_role")),
    },
    "migrations/platform/versions/p011_job_runs_purge.py": {
        "maintenance": Checked(
            2, "the maintenance role, checked with _IDENTIFIER.fullmatch in _maintenance_role"
        ),
    },
    "migrations/platform/versions/p012_retention_classes.py": {
        "ops": Checked(2, _FULLMATCH_ROLE.format("roles.platform_ops_role")),
        "readers": Checked(2, _SET_ROLES),
    },
    "migrations/platform/versions/p009_plans_and_specialties.py": {
        "ops": Checked(2, _FULLMATCH_ROLE.format("roles.platform_ops_role")),
        "readers": Checked(2, _SET_ROLES),
    },
    "migrations/platform/versions/p004_channel_route_approval.py": {
        "', '.join(ROUTE_COLUMNS)": Checked(1, "the clauses of the constant tuple ROUTE_COLUMNS"),
        "name": Checked(2, "keys of the constant ROUTE_CONSTRAINTS mapping"),
        "definition": Checked(1, "values of the constant ROUTE_CONSTRAINTS mapping"),
        "roles.platform_ops_role": Checked(1, _FULLMATCH_SCHEMA_SET),
        "ops": Checked(4, _FULLMATCH_ROLE.format("roles.platform_ops_role")),
        "roles.gateway_role": Checked(2, _FULLMATCH_SCHEMA_SET),
        "schema": Checked(6, _FULLMATCH_SCHEMA_SET + "; 2 of the 6 into the function templates (.format)"),
        "signature": Checked(3, "keys of the constant FUNCTIONS mapping"),
        "{s}": Checked(
            3, "GUARD_FUNCTION and FUNCTIONS templates, formatted with s=schema, which _target() checks"
        ),
        "ROUTE_AUDIT_COLUMNS": Checked(
            1, "module constant: the literal trigger arguments naming the audited route columns"
        ),
        "', '.join(drops)": Checked(
            1,
            "DROP CONSTRAINT and DROP COLUMN clauses built from the constant ROUTE_CONSTRAINTS keys and"
            " ROUTE_COLUMNS names",
        ),
    },
    "migrations/platform/versions/p008_tenant_key_access.py": {
        "{s}": Checked(2, "FUNCTIONS templates, formatted with s=schema"),
        "{max_wrapped}": Checked(1, "add_first_tenant_data_key template, formatted with MAX_WRAPPED_BYTES"),
        "runtime": Checked(5, "_runtime_roles(): three SchemaSet roles _target() checked with _IDENTIFIER"),
        "schema": Checked(10, _FULLMATCH_SCHEMA_SET + "; 2 of the 10 into the function templates (.format)"),
        "READ_COLUMNS": Checked(1, "module constant: column names of tenant_data_keys"),
        "MAX_WRAPPED_BYTES": Checked(1, "module constant: the integer 4096"),
        "signature": Checked(3, "keys of the constant FUNCTIONS mapping"),
        "KEY_AUDIT_COLUMNS": Checked(1, "module constant: the audit target type and column names"),
        "roles.gateway_role": Checked(1, _FULLMATCH_ROLE.format("roles.gateway_role")),
        "roles.maintenance_role": Checked(1, _FULLMATCH_ROLE.format("roles.maintenance_role")),
    },
    "migrations/platform/versions/p005_prompt_registry.py": {
        "table": Checked(5, "loop over the constant tuple TABLES"),
        "ops": Checked(5, _FULLMATCH_ROLE.format("roles.platform_ops_role")),
        "app": Checked(2, _FULLMATCH_ROLE.format("roles.app_role")),
        "readers": Checked(2, _SET_ROLES),
        "schema": Checked(7, _FULLMATCH_SCHEMA_SET + "; 2 of the 7 into the function templates (.format)"),
        "signature": Checked(1, "keys of the constant GUARD_FUNCTIONS mapping"),
        "APPROVE_SIGNATURE": Checked(3, "module constant: the signature of approve_prompt_version"),
        "{s}": Checked(
            3,
            "GUARD_FUNCTIONS and APPROVE_FUNCTION templates, formatted with s=schema, which _target() checks",
        ),
        "VERSION_AUDIT": Checked(
            1, "module constant: the literal trigger arguments naming the audited version columns"
        ),
        "ROLLOUT_AUDIT": Checked(
            1, "module constant: the literal trigger arguments naming the audited rollout columns"
        ),
    },
    "migrations/platform/versions/p006_local_identity.py": {
        "_ARGON2ID": Checked(2, "module constant: the argon2id PHC pattern, in the table and one function"),
        "{s}": Checked(
            17,
            "FUNCTIONS, INTERNAL_FUNCTIONS, CREATE_SESSION, REVOKE_SESSION and CLOSE_ATTEMPTS templates,"
            " formatted with s=schema, which _target() checks",
        ),
        "{argon2id}": Checked(1, "FUNCTIONS template, formatted with the module constant _ARGON2ID"),
        "{otp_refusal}": Checked(1, "CREATE_SESSION template: the constant OTP_REFUSAL or nothing"),
        "{reasons}": Checked(1, "REVOKE_SESSION template: the constants REVOKE_REASONS or P002_REASONS"),
        "{close_attempts}": Checked(1, "REVOKE_SESSION template: the constant CLOSE_ATTEMPTS or nothing"),
        "OTP_REFUSAL": Checked(1, "module constant: the refusal of password_otp"),
        "REVOKE_REASONS": Checked(1, "module constant: the revoke reasons"),
        "P002_REASONS": Checked(1, "module constant: p002's revoke reasons"),
        "close_attempts": Checked(1, "CLOSE_ATTEMPTS formatted with the checked schema, in the line above"),
        "''": Checked(2, "empty text: restores p002's functions on the way down"),
        "table": Checked(2, "loop over the constant tuple TABLES"),
        "name": Checked(2, "keys of the constant SESSION_CHECKS mapping"),
        "check": Checked(1, "values of the constant SESSION_CHECKS mapping"),
        "schema": Checked(10, _FULLMATCH_SCHEMA_SET + "; 7 of the 10 into the function templates (.format)"),
        "app": Checked(1, _FULLMATCH_ROLE.format("schema_set.app_role")),
        "signature": Checked(4, "keys of the constant FUNCTIONS and INTERNAL_FUNCTIONS mappings"),
        "P002_REVOKED_CHECK": Checked(1, "module constant: p002's ck_staff_sessions_revoked"),
    },
    "migrations/platform/versions/p007_job_runs.py": {
        "schema": Checked(8, _FULLMATCH_SCHEMA_SET + "; 1 of them into the function templates (.format)"),
        "app": Checked(3, _FULLMATCH_ROLE.format("roles.app_role")),
        "ops": Checked(2, _FULLMATCH_ROLE.format("roles.platform_ops_role")),
        "maintenance": Checked(4, _FULLMATCH_ROLE.format("roles.maintenance_role")),
        "roles.app_role": Checked(1, _FULLMATCH_ROLE.format("roles.app_role")),
        "roles.maintenance_role": Checked(2, _FULLMATCH_ROLE.format("roles.maintenance_role")),
        "SIGNATURE": Checked(3, "module constant: the signature of list_active_tenants"),
        "{s}": Checked(
            2, "NEW_FUNCTION and OLD_FUNCTION templates, formatted with s=schema, which _target() checks"
        ),
        "READ_COLUMNS": Checked(2, "module constant: the column names a runtime role reads"),
        "START_COLUMNS": Checked(1, "module constant: the column names the scheduler writes"),
        "END_COLUMNS": Checked(1, "module constant: the column names the worker writes"),
    },
    "migrations/tenant/batching.py": {
        "backfill.key": Checked(3, _CHECKED_BACKFILL),
        "backfill.table": Checked(2, _CHECKED_BACKFILL),
        "order": Checked(2, "ORDER BY the checked backfill.key; the limit is a bind parameter"),
    },
    "migrations/tenant/fingerprint.py": {
        "row": Checked(
            2, "column names from the constant TABLES specs, each checked and quoted by _quoted()"
        ),
        "key": Checked(3, "key column from the constant TABLES specs, checked and quoted by _quoted()"),
        "source": Checked(3, "schema and table names checked and quoted by _quoted()"),
        "numbered": Checked(
            1, "subquery text built in the same function from the checked row, key and source"
        ),
        "ranges": Checked(1, "subquery text built in the same function from the checked numbered query"),
        "calls": Checked(2, "set_config/current_setting calls whose names and values are bind parameters"),
        "i": Checked(2, "integer loop index that numbers bind-parameter names (:n0, :v0, ...)"),
        "_quoted(schema)": Checked(
            1, "_quoted() checks the name with _IDENTIFIER.fullmatch and double-quotes it"
        ),
        "_quoted(table)": Checked(
            1, "_quoted() checks the name with _IDENTIFIER.fullmatch and double-quotes it"
        ),
    },
    "migrations/tenant/versions/0001_baseline.py": {
        "schema": Checked(4, _CHECKED_BASELINE),
        "app_role": Checked(6, _CHECKED_BASELINE),
        "table": Checked(3, "loop over the constant tuple TABLES"),
    },
    "migrations/tenant/versions/0003_login_failures.py": {
        "_app_role()": Checked(1, "_app_role() returns the role only after the _IDENTIFIER check"),
    },
    "migrations/tenant/versions/0004_tenant_foundation.py": {
        "{s}": Checked(8, "HELPER and TABLE_DDL templates, formatted with s=schema, which _target() checks"),
        "schema": Checked(
            7, _CHECKED_SCHEMA_SET + "; twice of the 7 into the HELPER and TABLE_DDL templates"
        ),
        "roles.app_role": Checked(1, _CHECKED_SCHEMA_SET),
        "roles.gateway_role": Checked(2, _CHECKED_SCHEMA_SET),
        "roles.maintenance_role": Checked(1, _CHECKED_SCHEMA_SET),
        "policy_roles": Checked(
            1, "the three roles checked in _target(), joined with the constant clinic_migrator"
        ),
        "table": Checked(
            10,
            "loop over the constant tuples PHASE1_TABLES and NEW_TABLES (both checked in _target()),"
            " VERSIONED_TABLES and KERNEL_TABLES",
        ),
        "', '.join(PHASE1_TABLES)": Checked(
            1, "keys of the constant PHASE1_TABLES, each checked in _target()"
        ),
        "LOCK_TIMEOUT": Checked(2, "module constant '3s'"),
        "TENANT_1_ID": Checked(1, "str() of a constant uuid.UUID: hex digits and hyphens only"),
        "merged": Checked(1, "not SQL: counts by table name in the text of a refusal"),
        "also": Checked(1, "not SQL: counts by table name in the text of a refusal"),
    },
    "migrations/tenant/versions/0005_tenant_keys.py": {
        "{s}": Checked(1, "DUE_TENANTS template, formatted with s=run.schema"),
        "{limit}": Checked(1, "DUE_TENANTS template, formatted with the integer constant LOOKUP_LIMIT"),
        "{no_tenant}": Checked(1, "DUE_TENANTS template, formatted with the constant NO_TENANT"),
        "run.schema": Checked(2, _CHECKED_0005),
        "NO_TENANT": Checked(1, "module constant: the nil UUID"),
        "LOOKUP_LIMIT": Checked(1, "module constant: an integer"),
        "LOOKUP_POLICY": Checked(2, "module constant; " + _CHECKED_0005),
        "DUE_TENANTS_SIGNATURE": Checked(1, "module constant: the function's name and argument types"),
        "function": Checked(2, "run.schema, checked, and the constant DUE_TENANTS_SIGNATURE"),
        "app_role": Checked(1, "_app_role() returns the role only after the _IDENTIFIER check"),
        "value": Checked(1, "the module constants LOCK_TIMEOUT and INDEX_LOCK_TIMEOUT"),
        "name": Checked(
            9,
            "names from the module's constant tuples, or uq_<checked table>_tenant_id_id",
        ),
        "table": Checked(13, "a key of the constant PHASE1_TABLES; " + _CHECKED_0005),
        "kind": Checked(1, "one of the literals 'UNIQUE INDEX' and 'INDEX'"),
        "key": Checked(1, "column lists and predicates from the module's constant tuples"),
        "key.table": Checked(1, "table of the constant SWAPPED_KEYS, a key of PHASE1_TABLES"),
        "key.name": Checked(4, "name of the constant SWAPPED_KEYS; " + _CHECKED_0005),
        "stand_in": Checked(2, "a SWAPPED_KEYS name and a constant suffix; " + _CHECKED_0005),
        "replaced": Checked(1, "a SWAPPED_KEYS name and a constant suffix; " + _CHECKED_0005),
        "rename_current": Checked(1, "empty, or a statement built just above from the checked names"),
        "checks[table]": Checked(3, "ck_<checked table>_tenant_id_not_null"),
        "holders": Checked(1, "UNION of SELECT tenant_id FROM each checked PHASE1_TABLES key"),
        "query": Checked(1, "values of the constant SHARED_VALUES"),
    },
    "migrations/tenant/versions/0006_tenant_fks.py": {
        "key.table": Checked(6, "table of the constant PHASE1_FOREIGN_KEYS; " + _CHECKED_0006),
        "key.name": Checked(3, "name of the constant PHASE1_FOREIGN_KEYS; " + _CHECKED_0006),
        "key.column": Checked(1, "column of the constant PHASE1_FOREIGN_KEYS; " + _CHECKED_0006),
        "key.parent": Checked(2, "parent of the constant PHASE1_FOREIGN_KEYS; " + _CHECKED_0006),
        "key.on_delete": Checked(1, "ON DELETE action of the constant PHASE1_FOREIGN_KEYS"),
        "stand_in": Checked(3, "a PHASE1_FOREIGN_KEYS name and a constant suffix; " + _CHECKED_0006),
        "leftover": Checked(1, "a PHASE1_FOREIGN_KEYS name and a constant suffix; " + _CHECKED_0006),
        "', '.join(columns)": Checked(1, "the literal tenant_id and the checked key.column"),
        "parent_columns": Checked(1, "one of the literals 'tenant_id, id' and 'id'"),
        "table": Checked(5, "loop over the constant tuple ROOT_TABLES; " + _CHECKED_0006),
        "name": Checked(3, "fk_<checked root table>_tenant_id"),
        "counts": Checked(1, "SELECTs built just above from the checked PHASE1_FOREIGN_KEYS names"),
        "LOCK_TIMEOUT": Checked(2, "module constant '3s'"),
        "DIRECTORY_POLICY": Checked(2, "module constant; " + _CHECKED_0006),
    },
    "migrations/tenant/versions/0007_tenant_policies.py": {
        "schema": Checked(6, _FULLMATCH_SCHEMA_SET),
        "app": Checked(2, _FULLMATCH_ROLE.format("roles.app_role")),
        "maintenance": Checked(6, _FULLMATCH_ROLE.format("roles.maintenance_role")),
        "roles.agent_state_role": Checked(2, _FULLMATCH_SCHEMA_SET),
        "roles.analytics_ro_role": Checked(2, _FULLMATCH_SCHEMA_SET),
        "policy_roles": Checked(
            3, "role names, each checked in _target(), joined with the constant clinic_migrator"
        ),
        "table": Checked(
            4,
            "loop over the constant PHASE1_TABLES, TENANT_ROOT_TABLES and KERNEL_TABLES, each checked in"
            " _target()",
        ),
        "', '.join(DML_TABLES)": Checked(1, "constant tuple of names checked in _target()"),
        "', '.join(APPEND_ONLY_TABLES)": Checked(1, "constant tuple of names checked in _target()"),
        "', '.join(TENANT_ROOT_TABLES)": Checked(3, "constant tuple of names checked in _target()"),
        "', '.join(maintained)": Checked(1, "the three constant tuples above, joined"),
        "'; '.join(statements)": Checked(
            1, "policy statements built in the same function from the checked names above"
        ),
        "LOCK_TIMEOUT": Checked(2, "module constant '3s'"),
    },
    "migrations/tenant/versions/0008_drop_app_access.py": {
        "app": Checked(1, _FULLMATCH_ROLE.format("roles.app_role")),
        "table": Checked(2, "loop over the constant PHASE1_TABLES, each checked in _target()"),
        "'; '.join(statements)": Checked(
            2, "policy statements built in the same function from checked names"
        ),
        "LOCK_TIMEOUT": Checked(2, "module constant '3s'"),
    },
    "migrations/tenant/versions/0009_force_tenant_rls.py": {
        "schema": Checked(1, _FULLMATCH_SCHEMA_SET),
        "table": Checked(2, "loop over the constant PHASE1_TABLES, each checked in _target()"),
        "TENANT_1_ID": Checked(1, "str() of a constant uuid.UUID: hex digits and hyphens only"),
        "'; '.join(statements)": Checked(
            2, "ALTER TABLE statements built in the same function from checked names"
        ),
        "LOCK_TIMEOUT": Checked(2, "module constant '3s'"),
    },
    "migrations/tenant/newtables.py": {
        "body": Checked(1, "statements a revision or this module built, frozen text and checked names"),
        "where.schema": Checked(6, _CHECKED_NEWTABLES),
        "where.policy_roles": Checked(1, _CHECKED_NEWTABLES + "; joined with the constant OWNER"),
        "where.writers": Checked(3, _CHECKED_NEWTABLES + "; the app and maintenance roles, joined"),
        "APPEND_ONLY_FUNCTION": Checked(4, "module constant"),
        "LOCK_TIMEOUT": Checked(2, "module constant '3s'"),
        "table": Checked(10, "a name create_tables() or count_rows() passed to checked() first"),
        "conditions[table]": Checked(1, "a revision's own condition text, without values from outside"),
        "', '.join(tables)": Checked(1, "lock_tables() passes the names to checked() first"),
        "', '.join(dropped)": Checked(1, "names lock_tables() passed to checked() just above"),
    },
    "migrations/tenant/steps.py": {
        "value": Checked(1, "one of the constants LOCK_TIMEOUT and INDEX_LOCK_TIMEOUT"),
        "name": Checked(10, _CHECKED_STEPS),
        "table": Checked(8, _CHECKED_STEPS),
        "stand_in": Checked(1, "a checked name with the suffix _next"),
        "check": Checked(1, "a revision's own CHECK text, without values from outside"),
        "column": Checked(1, _CHECKED_STEPS),
        "key.table": Checked(1, _CHECKED_STEPS),
        "key.name": Checked(1, _CHECKED_STEPS),
        "key.parent": Checked(1, _CHECKED_STEPS),
        "', '.join(key.columns)": Checked(1, _CHECKED_STEPS),
        "', '.join(key.parent_columns)": Checked(1, _CHECKED_STEPS),
        "key.on_delete": Checked(1, "RESTRICT or CASCADE, checked in the same method"),
        "VALIDATION_POLICY": Checked(2, "module constant"),
        "OWNER": Checked(1, "constant of newtables: clinic_migrator"),
    },
    "migrations/tenant/versions/0010_identity.py": {
        "', '.join(STAFF_CHANGES)": Checked(1, "module constant: the column clauses of staff_users"),
        "', '.join(STAFF_REVERSAL)": Checked(1, "module constant: the DROP COLUMN clauses of staff_users"),
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "{4}": Checked(1, "not a field: the digit count in the regex of ck_otp_challenges_destination_last4"),
    },
    "migrations/tenant/versions/0036_registration_enterers.py": {
        "column": Checked(2, "loops over the module constant ENTERERS (and the literal profile_editors)"),
    },
    "migrations/tenant/versions/0037_checkpoint_prune.py": {
        "schema": Checked(3, _CHECKED_NEWTABLES + "; schema is where.schema, passed to _functions()"),
        "state": Checked(
            9, "roles.agent_state_schema, checked with newtables.checked() before any statement"
        ),
        "INDEX": Checked(3, "module constant: checkpoints_thread_ts_idx"),
        "where.schema": Checked(3, _CHECKED_NEWTABLES),
        "each": Checked(3, "loops over the module constant SIGNATURES"),
        "INDEX_LOCK_TIMEOUT": Checked(2, "constant of steps: '10min'"),
        "roles.maintenance_role": Checked(1, _CHECKED_NEWTABLES),
    },
    "migrations/tenant/versions/0040_booking_holds.py": {
        "{s}": Checked(2, _CHECKED_NEWTABLES + "; the schema, in APPOINTMENT_GUARD and HOLD_GUARD"),
        "{lock}": Checked(2, "module constant DOCTOR_LOCK"),
        "{held}": Checked(1, "the module constants NEW_GUARD and OLD_GUARD"),
        "{message}": Checked(1, "the module constants NEW_GUARD and OLD_GUARD"),
        "{skip}": Checked(1, "the module constants NEW_GUARD and OLD_GUARD"),
    },
    "migrations/tenant/versions/0039_record_group_for_app_only.py": {
        "s": Checked(2, _CHECKED_NEWTABLES + "; s is where.schema"),
        "SIGNATURE": Checked(2, "module constant: the signature of record_group_for"),
        "where.roles.maintenance_role": Checked(2, _CHECKED_NEWTABLES),
    },
    "migrations/tenant/versions/0034_record_group_for.py": {
        "{s}": Checked(1, _CHECKED_NEWTABLES + "; the schema, formatted into the constant FUNCTION"),
        "s": Checked(2, _CHECKED_NEWTABLES + "; s is where.schema"),
        "SIGNATURE": Checked(3, "module constant: the signature of record_group_for"),
        "where.writers": Checked(1, _CHECKED_NEWTABLES + "; the app and maintenance roles, joined"),
        "where.schema": Checked(1, _CHECKED_NEWTABLES),
    },
    "migrations/tenant/versions/0011_org.py": {
        "MAIN_BRANCH_ID": Checked(1, "module constant: a UUID"),
        "NO_UUID": Checked(3, "module constant: the zero UUID"),
        "{6}": Checked(1, "not a field: the digit count in the colour regex of tenant_branding"),
        "{s}": Checked(5, _CHECKED_NEWTABLES + "; the schema, formatted into the constant GUARD_DDL"),
        "table": Checked(7, "loops over the constants BRANCH_TABLES, ADD_COLUMNS and DROP_COLUMNS"),
        "column": Checked(1, "'*' or 'branch_id', from _create_org()"),
        "columns": Checked(2, "ADD_COLUMNS and DROP_COLUMNS, built from the constant COLUMNS"),
        "default": Checked(1, "DEFAULT with the constant MAIN_BRANCH_ID, or nothing"),
        "key.table": Checked(1, "the constant IDENTITY_KEYS"),
        "key.name": Checked(1, "the constant IDENTITY_KEYS"),
        "where.schema": Checked(1, _CHECKED_NEWTABLES),
        "guard": Checked(1, "loop over the constant GUARDS"),
    },
    "migrations/tenant/versions/0013_patients_context.py": {
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "key.table": Checked(1, "a key of the module constant FOREIGN_KEYS"),
        "key.name": Checked(1, "a key of the module constant FOREIGN_KEYS"),
        "{4}": Checked(1, "not a field: the digit count in the regex of the last four digits"),
    },
    "migrations/tenant/versions/0014_channels.py": {
        "where.schema": Checked(5, _CHECKED_NEWTABLES),
        "where.policy_roles": Checked(1, _CHECKED_NEWTABLES + "; joined with the constant OWNER"),
        "where.writers": Checked(1, _CHECKED_NEWTABLES + "; the app and maintenance roles, joined"),
        "where.roles.maintenance_role": Checked(1, _CHECKED_NEWTABLES),
        "tenant": Checked(2, "the policy expression, built in the same function from a checked schema name"),
        "{10}": Checked(1, "not a field: the digit count in the regex of ck_channel_accounts_failover"),
    },
    "migrations/tenant/versions/0016_phase1_channel_tables.py": {
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "where.writers": Checked(2, _CHECKED_NEWTABLES + "; the app and maintenance roles, joined"),
        "ONE_PER_APPOINTMENT": Checked(2, "module constant: the name of the Phase 1 unique key"),
    },
    "migrations/tenant/versions/0017_scheduling.py": {
        "where.schema": Checked(8, _CHECKED_NEWTABLES),
        "doctor_lock": Checked(2, "constant text in the same function: both guards open with it"),
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "', '.join(APPOINTMENT_COLUMNS)": Checked(1, "module constant: the column clauses of appointments"),
        "', '.join((f'DROP COLUMN IF EXISTS {column}' for column in NEW_COLUMNS))": Checked(
            1, "names taken from the module constant APPOINTMENT_COLUMNS"
        ),
    },
    "migrations/tenant/versions/0018_double_booking_guard.py": {
        "name": Checked(1, "a constraint name the revision passes to _add_exclusion() as a literal"),
        "definition": Checked(1, "one of the module constants NO_OVERLAP and OLD_NO_OVERLAP"),
    },
    "migrations/tenant/versions/0020_knowledge.py": {
        "where.schema": Checked(17, _CHECKED_NEWTABLES),
        "where.policy_roles": Checked(1, _CHECKED_NEWTABLES + "; joined with the constant OWNER"),
        "where.writers": Checked(1, _CHECKED_NEWTABLES + "; the app and maintenance roles, joined"),
        "where.roles.maintenance_role": Checked(1, _CHECKED_NEWTABLES),
    },
    "migrations/tenant/versions/0021_clinic_info_branches.py": {
        "KEY": Checked(2, "module constant 'uq_clinic_info_topic'"),
        "STAND_IN": Checked(1, "module constant 'uq_clinic_info_topic_t'"),
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
    },
    "migrations/tenant/versions/0022_compliance.py": {
        "where.roles.app_role": Checked(1, _CHECKED_NEWTABLES),
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "', '.join(AUDIT_COLUMNS)": Checked(1, "module constant: the column clauses of audit_log"),
        "', '.join((f'DROP COLUMN IF EXISTS {column}' for column in NEW_AUDIT_COLUMNS))": Checked(
            1, "names taken from the module constant AUDIT_COLUMNS"
        ),
    },
    "migrations/tenant/versions/0047_audit_log_ts_by_database.py": {
        "where.writers": Checked(4, _CHECKED_NEWTABLES + "; the app and maintenance roles, joined"),
        "', '.join(WRITABLE)": Checked(1, "module constant: the audit_log column names writers may set"),
    },
    "migrations/tenant/versions/0023_engagement.py": {
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "', '.join(REMINDER_COLUMNS)": Checked(1, "module constant: the column clauses of reminders"),
        "', '.join((f'DROP COLUMN IF EXISTS {column}' for column in NEW_REMINDER_COLUMNS))": Checked(
            1, "names taken from the module constant REMINDER_COLUMNS"
        ),
    },
    "migrations/tenant/versions/0024_care.py": {
        "{s}": Checked(5, _CHECKED_NEWTABLES + "; the schema, formatted into the constant GUARD_DDL"),
        "where.schema": Checked(1, _CHECKED_NEWTABLES),
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "OWNER": Checked(1, "constant of newtables: 'clinic_migrator'"),
        "VALIDATION_POLICY": Checked(2, "constant of steps: 'migration_check'"),
        "table": Checked(
            2, "messages, documents and the catalog's partitions of messages, checked in the loop"
        ),
        "key.table": Checked(2, "the constants DOCUMENT_KEYS and MESSAGE_KEY"),
        "key.name": Checked(2, "the constants DOCUMENT_KEYS and MESSAGE_KEY"),
        "key.parent": Checked(1, "the constant MESSAGE_KEY"),
        "', '.join(key.columns)": Checked(1, "the constant MESSAGE_KEY"),
        "', '.join(key.parent_columns)": Checked(1, "the constant MESSAGE_KEY"),
        "key.on_delete": Checked(1, "the constant MESSAGE_KEY: RESTRICT"),
        "name": Checked(1, "loop over the constant GUARD_FUNCTIONS"),
    },
    "migrations/tenant/versions/0025_payments_estimates.py": {
        "{s}": Checked(9, _CHECKED_NEWTABLES + "; the schema, formatted into the constant GUARD_DDL"),
        "where.schema": Checked(1, _CHECKED_NEWTABLES),
        "function": Checked(1, "loop over the constant GUARD_FUNCTIONS"),
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "LEGAL_HOLD_KEY.table": Checked(1, "the constant LEGAL_HOLD_KEY"),
        "LEGAL_HOLD_KEY.name": Checked(1, "the constant LEGAL_HOLD_KEY"),
        "{8}": Checked(1, _UUID_REGEX),
        "{4}": Checked(2, _UUID_REGEX),
        "{12}": Checked(1, _UUID_REGEX),
    },
    "migrations/tenant/versions/0026_integration_analytics.py": {
        "{a}": Checked(10, "the analytics schema, checked in analytics_first(), formatted into ROLLUP_DDL"),
        "{s}": Checked(5, _CHECKED_NEWTABLES + "; the schema, formatted into the constant ROLLUP_DDL"),
        "analytics": Checked(1, "SchemaSet.analytics_schema, checked with newtables.checked() just before"),
        "where.schema": Checked(2, _CHECKED_NEWTABLES),
        "table": Checked(3, "loop over the constant ROLLUPS"),
        "roles.app_role": Checked(1, _CHECKED_NEWTABLES),
        "roles.analytics_ro_role": Checked(2, _CHECKED_NEWTABLES),
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "key.table": Checked(1, "the constant EARLIER_KEYS"),
        "key.name": Checked(1, "the constant EARLIER_KEYS"),
    },
    "migrations/tenant/versions/0042_payment_webhook_binding.py": {
        "COLUMNS": Checked(1, "module constant: the column list of the gateway role's grant"),
        "gateway": Checked(2, _CHECKED_NEWTABLES + "; the SchemaSet's gateway role"),
    },
    "migrations/tenant/versions/0050_gateway_webhook_columns.py": {
        "UNUSED": Checked(2, "module constant: the two column names taken from the gateway role"),
        "gateway": Checked(2, _CHECKED_NEWTABLES + "; the SchemaSet's gateway role"),
    },
    "migrations/tenant/versions/0055_retention_functions.py": {
        "s": Checked(
            20,
            _CHECKED_NEWTABLES + "; s is where.schema, passed to _functions(), _past(), _preview_branches(),"
            " _picked() and _batch_branches()",
        ),
        "where.schema": Checked(4, _CHECKED_NEWTABLES),
        "roles.app_role": Checked(1, _CHECKED_NEWTABLES),
        "roles.maintenance_role": Checked(2, _CHECKED_NEWTABLES),
        "definer": Checked(4, "local constant: SECURITY DEFINER SET search_path = pg_catalog, pg_temp"),
        "floors": Checked(1, "WHEN lines from the module constant FLOORS: fixed names, integer days"),
        "category": Checked(1, "a key of _past(), whose keys are fixed literals"),
        "rows": Checked(3, "a fragment of _past(): literals and the checked schema s"),
        "at": Checked(5, "a fragment of _past(): literals only"),
        "past": Checked(3, "a fragment of _past(): literals and the checked schema s"),
        "covered": Checked(2, "a fragment of _past(): literals only"),
        "alias": Checked(3, "the literal 'm' or 'k' that _batch_branches() passes to _picked()"),
        "ref": Checked(1, "a literal column list that _batch_branches() passes to _picked()"),
        "cover": Checked(2, "a literal CTE around the checked schema s"),
        "messages": Checked(1, "_picked(): literals, _past() fragments and the checked schema s"),
        "calls": Checked(1, "_picked(): literals, _past() fragments and the checked schema s"),
        "RESULT": Checked(3, "module constant: the batch's final SELECT"),
        "_preview_branches(s)": Checked(1, "built only from literals, _past() and the checked schema"),
        "_batch_branches(s)": Checked(1, "built only from literals, _picked() and the checked schema"),
        "each": Checked(2, "loops over the module constant SIGNATURES"),
        "PREVIEW": Checked(1, "module constant: retention_preview's signature"),
        "BATCH": Checked(1, "module constant: retention_batch's signature"),
    },
    "migrations/tenant/versions/0058_erase_append_only.py": {
        "where.schema": Checked(5, _CHECKED_NEWTABLES),
        "where.roles.maintenance_role": Checked(1, _CHECKED_NEWTABLES),
        "{s}": Checked(1, "ERASE_BODY template, formatted with s=where.schema only"),
        "ERASE": Checked(3, "module constant: erase_append_only's signature"),
        "APPEND_ONLY_FUNCTION": Checked(2, "constant of newtables: reject_append_only_change"),
        "OVERRIDE": Checked(1, "module constant: the trigger body with the erasure allow-list"),
        "EARLIER": Checked(1, "module constant: the trigger body revision 0010 created"),
    },
    "migrations/platform/versions/p015_operator_sign_in.py": {
        "{s}": Checked(
            8,
            "SIGN_IN_FUNCTIONS, OPS_FUNCTIONS and INTERNAL_FUNCTIONS templates, formatted with s=schema,"
            " which _target() checks",
        ),
        "schema": Checked(
            9,
            "_target() checks it with _IDENTIFIER.fullmatch before any statement; 3 of the 9 into the"
            " function templates (.format)",
        ),
        "signature": Checked(
            6, "keys of the constant SIGN_IN_FUNCTIONS, OPS_FUNCTIONS and INTERNAL_FUNCTIONS mappings"
        ),
        "table": Checked(3, "the constant tuple TABLES and the table names of the constant TRIGGERS"),
        "trigger": Checked(1, "keys of the constant TRIGGERS mapping"),
        "signin": Checked(1, _FULLMATCH_ROLE.format("roles.ops_signin_role")),
        "ops": Checked(1, _FULLMATCH_ROLE.format("roles.platform_ops_role")),
        "OPERATOR_AUDIT_COLUMNS": Checked(
            1, "module constant: the literal trigger arguments naming the audited operator columns"
        ),
        "SESSION_AUDIT_COLUMNS": Checked(
            1, "module constant: the literal trigger arguments naming the audited session columns"
        ),
    },
    "migrations/tenant/versions/0057_display_lookups.py": {
        "{s}": Checked(1, "_BODY template, formatted with s=where.schema, which target() checks"),
        "{name}": Checked(1, "_BODY template, formatted with a key of the module constant FUNCTIONS"),
        "{param}": Checked(1, "_BODY template, formatted with a parameter declaration from FUNCTIONS"),
        "{arg}": Checked(1, "_BODY template, formatted with a parameter name from FUNCTIONS"),
        "{no_tenant}": Checked(1, "_BODY template, formatted with the constant NO_TENANT"),
        "{where}": Checked(1, "_BODY template, formatted with a literal condition from FUNCTIONS"),
        "POLICY": Checked(3, "module constant: the policy name"),
        "OWNER": Checked(1, "constant of newtables: clinic_migrator"),
        "s": Checked(3, _CHECKED_NEWTABLES + "; s is where.schema"),
        "name": Checked(3, "a key of the module constant FUNCTIONS"),
        "kind": Checked(3, "argument types from the module constant FUNCTIONS"),
        "where.roles.app_role": Checked(1, _CHECKED_NEWTABLES),
    },
    "migrations/tenant/versions/0029_inbox_lookups.py": {
        "{s}": Checked(3, "_BODY and query templates, formatted with s=where.schema"),
        "{name}": Checked(1, "_BODY template, formatted with a key of the module constant FUNCTIONS"),
        "{params}": Checked(1, "_BODY template, formatted with parameter lists from FUNCTIONS"),
        "{missing}": Checked(1, "_BODY template, formatted with the null checks in FUNCTIONS"),
        "{limit}": Checked(1, "_BODY template, formatted with the integer constant LIMIT"),
        "{no_tenant}": Checked(1, "_BODY template, formatted with the constant NO_TENANT"),
        "{query}": Checked(1, "_BODY template, formatted with a query from FUNCTIONS"),
        "LOCK_TIMEOUT": Checked(2, "constant of newtables: '3s'"),
        "POLICY": Checked(3, "module constant: the policy name"),
        "OWNER": Checked(1, "constant of newtables: clinic_migrator"),
        "where.schema": Checked(4, "target() checks it with newtables.checked before any statement"),
        "name": Checked(4, "a key of the module constant FUNCTIONS"),
        "params": Checked(1, "parameter list from the module constant FUNCTIONS"),
        "missing": Checked(1, "null checks from the module constant FUNCTIONS"),
        "LIMIT": Checked(1, "module constant: the integer 1000"),
        "NO_TENANT": Checked(1, "module constant: the nil UUID"),
        "query.format(s=where.schema)": Checked(1, "a query from FUNCTIONS with the checked schema"),
        "types": Checked(3, "argument types from the module constant FUNCTIONS"),
        "app_role": Checked(1, "target() checks every SchemaSet name with newtables.checked"),
    },
    "migrations/tenant/versions/0028_agent_state_checkpoints.py": {
        "LOCK_TIMEOUT": Checked(1, "constant of newtables: '3s'"),
        "state": Checked(2, "the SchemaSet's agent_state schema, checked with newtables.checked() first"),
        "where.schema": Checked(4, _CHECKED_NEWTABLES),
        "table": Checked(6, "names from the module constants STATE_TABLES and TABLES"),
        "roles.agent_state_role": Checked(5, _CHECKED_NEWTABLES),
        "roles.maintenance_role": Checked(2, _CHECKED_NEWTABLES),
        "TENANT_OF_THREAD": Checked(2, "module constant: template T4's condition on the thread id prefix"),
    },
    "scripts/db_move.py": {
        "schema": Checked(
            2, "take_fingerprint() checks it with _IDENTIFIER.fullmatch before connecting; quoted"
        ),
    },
    "src/clinic/db/unfinished.py": {
        "schema": Checked(2, "step_by_step() checks it with _IDENTIFIER.fullmatch first; quoted"),
        "comment": Checked(
            1,
            "PREFIX, a Direction literal and two revisions, which step_by_step() checks with"
            " _REVISION.fullmatch first: letters, digits and underscores only",
        ),
        "LOCK_TIMEOUT": Checked(2, "module constant '3s'"),
    },
}

# DML anywhere in the text; DDL, DCL and session commands only where a statement starts, so prose such as
# "section [x] must set history = tenant" is not SQL.
_STATEMENT_START = r"(?:\A|;)\s*"
_SQL = re.compile(
    r"\bselect\b.+?\bfrom\b"
    r"|\binsert\s+into\b"
    r"|\bupdate\s+[\w\"?.]+\s+set\b"
    r"|\bdelete\s+from\b"
    r"|\bmerge\s+into\b"
    r"|\bselect\s+[\w\"?.]+\s*\("
    r"|\bset_config\s*\("
    rf"|{_STATEMENT_START}select\s+\?"
    rf"|{_STATEMENT_START}(?:create|alter|drop)\s+(?:or\s+replace\s+)?(?:unique\s+)?(?:temp(?:orary)?\s+)?"
    r"(?:table|index|schema|role|user|policy|function|procedure|view|materialized\s+view|trigger|sequence"
    r"|extension|type|domain|database|default\s+privileges|publication|subscription|rule|aggregate)\b"
    rf"|{_STATEMENT_START}(?:grant|revoke|truncate|vacuum|analyze|reindex|explain|refresh\s+materialized"
    r"|comment\s+on|lock\s+table|copy\s+[\w\"?.]+\s+(?:from|to))\b"
    rf"|{_STATEMENT_START}(?:call\s+[\w\"?.]+\s*\(|do\s+\$)"
    rf"|{_STATEMENT_START}(?:set|reset)\s+(?:local\s+|session\s+)?[\w\"?.]+\s*(?:=|\bto\b|\Z|;)"
    rf"|{_STATEMENT_START}with\s+(?:recursive\s+)?[\w\"?]+\s+as\s*\(",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class Finding:
    line: int
    form: str
    expressions: tuple[str, ...]


def looks_like_sql(text: str) -> bool:
    return _SQL.search(text) is not None


def _literal_text(node: ast.expr) -> str | None:
    """The text of a string literal; f-string fields become '?'. None for anything that is not a literal."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "?"
            for part in node.values
        )
    return None


def _fields(node: ast.JoinedStr) -> list[str]:
    return [ast.unparse(part.value) for part in node.values if isinstance(part, ast.FormattedValue)]


def _formatted_in(part: ast.expr) -> list[str]:
    """The expressions one operand of a `+` chain adds to the text: none for a plain literal."""
    if isinstance(part, ast.JoinedStr):
        return _fields(part)
    return [] if _literal_text(part) is not None else [ast.unparse(part)]


def _concatenated(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _concatenated(node.left) + _concatenated(node.right)
    return [node]


def _template_fields(text: str) -> list[str]:
    """`str.format` replacement fields such as {s} or {0}; `{}` is skipped because SQL writes '{}'::jsonb."""
    try:
        parsed = list(Formatter().parse(text))
    except ValueError:
        return []
    return [f"{{{name}}}" for _, name, _, _ in parsed if name and (name.isidentifier() or name.isdigit())]


def _runs_sql(node: ast.Call) -> str | None:
    """The name of the call when it runs SQL text: `text()`, `exec_driver_sql()`, any `execute()` or
    `executemany()` (SQLAlchemy sessions and connections, alembic's `op.execute`, asyncpg) and asyncpg's
    `fetch*()`."""
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
    return name if name in SQL_SINKS else None


def _sql_argument(node: ast.Call) -> ast.expr | None:
    if node.args:
        return node.args[0]
    return next((keyword.value for keyword in node.keywords if keyword.arg in SQL_ARGUMENT_NAMES), None)


def _built(node: ast.expr) -> tuple[str, list[str]] | None:
    """How `node` builds text, and the expressions it puts in; None for a literal, a name or another call."""
    if isinstance(node, ast.JoinedStr):
        return ("f-string", _fields(node)) if _fields(node) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        operands = node.right.elts if isinstance(node.right, ast.Tuple) else [node.right]
        return "%", [ast.unparse(item) for item in operands]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        formatted = [expression for part in _concatenated(node) for expression in _formatted_in(part)]
        return ("+", formatted) if formatted else None
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"format", "join"}
    ):
        form = ".format()" if node.func.attr == "format" else "str.join"
        return form, [
            ast.unparse(item) for item in (*node.args, *(keyword.value for keyword in node.keywords))
        ]
    return None


def _docstrings(tree: ast.Module) -> set[int]:
    nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                nodes.add(id(first.value))
    return nodes


def sql_built_by_formatting(source: str) -> list[Finding]:
    """Every place in `source` where SQL text is built by formatting, with the expressions formatted in."""
    tree = ast.parse(source)
    docstrings = _docstrings(tree)
    nested_additions = {
        id(child)
        for node in ast.walk(tree)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)
        for child in (node.left, node.right)
    }
    in_fstrings = {
        id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values
    }
    findings: set[Finding] = set()
    flagged: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr) and _fields(node):
            text = _literal_text(node)
            if text is not None and looks_like_sql(text):
                findings.add(Finding(node.lineno, "f-string", tuple(_fields(node))))
                flagged.add(id(node))
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            text = _literal_text(node.left)
            if text is not None and looks_like_sql(text):
                operands = node.right.elts if isinstance(node.right, ast.Tuple) else [node.right]
                findings.add(Finding(node.lineno, "%", tuple(ast.unparse(item) for item in operands)))
                flagged.add(id(node))
        elif (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format"
        ):
            text = _literal_text(node.func.value)
            if text is not None and looks_like_sql(text):
                arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
                findings.add(
                    Finding(node.lineno, ".format()", tuple(ast.unparse(item) for item in arguments))
                )
                flagged.add(id(node))
        elif (
            isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and id(node) not in nested_additions
        ):
            parts = _concatenated(node)
            joined = " ".join(_literal_text(part) or "?" for part in parts)
            formatted = [expression for part in parts for expression in _formatted_in(part)]
            if formatted and looks_like_sql(joined):
                findings.add(Finding(node.lineno, "+", tuple(formatted)))
                flagged.add(id(node))
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and id(node) not in in_fstrings
            and (fields := _template_fields(node.value))
            and looks_like_sql(node.value)
        ):
            findings.add(Finding(node.lineno, "format template", tuple(dict.fromkeys(fields))))
    # Text built inside the call that runs it, unless the rule above already counted that text.
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and (sink := _runs_sql(node))
            and (argument := _sql_argument(node)) is not None
            and id(argument) not in flagged
            and (built := _built(argument))
        ):
            form, expressions = built
            findings.add(Finding(argument.lineno, f"{form} passed to {sink}()", tuple(expressions)))
    return sorted(findings, key=lambda finding: (finding.line, finding.form))


def violations(
    path: Path, relative: str, allow_list: dict[str, dict[str, Checked]] = CHECKED_IDENTIFIERS
) -> list[str]:
    allowed = allow_list.get(relative, {})
    findings = sql_built_by_formatting(path.read_text(encoding="utf-8"))
    problems = [
        f"{relative}:{finding.line} SQL built with {finding.form} from {list(unchecked)}"
        for finding in findings
        if (unchecked := [expression for expression in finding.expressions if expression not in allowed])
    ]
    uses = Counter(expression for finding in findings for expression in finding.expressions)
    problems += [
        f"{relative}: {expression!r} is formatted into SQL {uses[expression]} times; "
        f"CHECKED_IDENTIFIERS allows {checked.count}"
        for expression, checked in allowed.items()
        if uses[expression] and uses[expression] != checked.count
    ]
    return problems


def scan(
    roots: tuple[Path, ...], base: Path, allow_list: dict[str, dict[str, Checked]] = CHECKED_IDENTIFIERS
) -> dict[str, list[str]]:
    files = sorted(path for root in roots for path in root.rglob("*.py"))
    found: dict[str, list[str]] = {}
    for path in files:
        relative = path.relative_to(base).as_posix()
        if problems := violations(path, relative, allow_list):
            found[relative] = problems
    return found


UNSAFE = {
    "f-string query": "phone = input()\nQUERY = f\"SELECT * FROM appointments WHERE phone = '{phone}'\"\n",
    "percent format": (
        "def q(name: str) -> str:\n    return \"SELECT id FROM doctors WHERE name = '%s'\" % name\n"
    ),
    "str.format": "def q(table: str) -> str:\n    return 'DELETE FROM {} WHERE id = 1'.format(table)\n",
    "concatenation": "def q(table: str) -> str:\n    return 'SELECT id FROM ' + table + ' WHERE id = :id'\n",
    "update set": "def q(table: str) -> str:\n    return f'UPDATE {table} SET status = :status'\n",
    "ddl": "def q(table: str) -> str:\n    return f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY'\n",
    "grant": "def q(role: str) -> str:\n    return f'GRANT SELECT ON patients TO {role}'\n",
    "session set": "def q(schema: str) -> str:\n    return f'SET search_path TO {schema}'\n",
    "set_config": (
        "def q(tenant: str) -> str:\n    return f\"select set_config('app.tenant_id', '{tenant}', true)\"\n"
    ),
    "bare select list": "def q(expression: str) -> str:\n    return f'SELECT {expression}'\n",
    "format template": "SQL = 'CREATE FUNCTION {s}.lookup() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$'\n",
    "multi-line f-string": (
        "def q(column: str) -> str:\n"
        "    return (\n        'SELECT count(*) '\n        f'FROM t WHERE {column} = 1'\n    )\n"
    ),
}

SAFE = {
    "bound parameters": (
        "from sqlalchemy import text\nQ = text('SELECT id FROM doctors WHERE name = :name')\n"
    ),
    "literal pieces only": "Q = 'SELECT id ' + 'FROM doctors'\nR = ('SELECT id ' 'FROM doctors')\n",
    "prose with set": (
        "def m(section: str) -> str:\n    return f'section [{section}] must set history = tenant'\n"
    ),
    "prose with fields": "def m(day: str) -> str:\n    return f'Please choose a doctor for {day}.'\n",
    "json default": "DDL = \"ALTER TABLE t ADD COLUMN meta jsonb NOT NULL DEFAULT '{}'::jsonb\"\n",
    "transaction-local set_config": (
        "from sqlalchemy import text\nQ = text(\"select set_config('app.tenant_id', :t, true)\")\n"
    ),
    "docstring": '"""Never write f"SELECT * FROM {table}" or "ALTER TABLE {t}" in code."""\n',
    "log message": "def m(n: int) -> str:\n    return f'deleted {n} rows'\n",
}


# P7-S10-AC4: text built in the argument of a call that runs SQL fails even when it has no statement keyword,
# because the call shows it is SQL.
UNSAFE_AT_SINKS = {
    "f-string into text()": (
        "from sqlalchemy import text\n\ndef q(verb: str, table: str):\n    return text(f'{verb} {table}')\n"
    ),
    "% into op.execute": (
        "from alembic import op\n\n"
        "def q(template: str, name: str) -> None:\n    op.execute(template % name)\n"
    ),
    "+ into exec_driver_sql": (
        "async def q(conn, verb: str, table: str) -> None:\n"
        "    await conn.exec_driver_sql(verb + ' ' + table)\n"
    ),
    ".format() into session execute": (
        "async def q(session, clause: str) -> None:\n    await session.execute(CLAUSE.format(c=clause))\n"
    ),
    "f-string into executemany": (
        "async def q(conn, table: str, rows) -> None:\n    await conn.executemany(f'{table}', rows)\n"
    ),
    ".format() into asyncpg fetch": (
        "async def q(conn, table: str):\n    return await conn.fetch(QUERY.format(t=table))\n"
    ),
    "str.join into asyncpg fetchrow": (
        "async def q(conn, parts: list[str]):\n    return await conn.fetchrow(' '.join(parts))\n"
    ),
    "f-string into asyncpg fetchval": (
        "async def q(conn, column: str):\n    return await conn.fetchval(f'{column} AS n')\n"
    ),
    "+ into asyncpg fetchmany": (
        "async def q(conn, head: str, tail: str):\n    return await conn.fetchmany(head + tail, [])\n"
    ),
    "keyword argument": (
        "from alembic import op\n\ndef q(name: str) -> None:\n    op.execute(sqltext=f'{name}')\n"
    ),
}

SAFE_AT_SINKS = {
    "statement object": (
        "async def q(session, user_id: int):\n"
        "    return await session.execute(select(User).where(User.id == user_id))\n"
    ),
    "named query and bound values": (
        "async def q(conn, tenant):\n    return await conn.fetch(QUERY, tenant)\n"
    ),
    "literal statements": (
        "from alembic import op\nfrom sqlalchemy import text\n\ndef q() -> None:\n"
        "    op.execute('ALTER TABLE t ENABLE ROW LEVEL SECURITY')\n    text('select 1')\n"
    ),
    "a builder function's result": "def q(schema: str):\n    return text(table_sql(schema))\n",
    "not a call that runs SQL": (
        "def m(parts: list[str], n: int) -> None:\n    log.info(' '.join(parts), n=f'{n}')\n"
    ),
}


@pytest.mark.parametrize("source", UNSAFE.values(), ids=UNSAFE.keys())
def test_the_guard_finds_sql_built_by_formatting(source: str) -> None:
    assert sql_built_by_formatting(source)


@pytest.mark.parametrize("source", UNSAFE_AT_SINKS.values(), ids=UNSAFE_AT_SINKS.keys())
def test_the_guard_finds_text_built_in_a_call_that_runs_sql(source: str) -> None:
    assert sql_built_by_formatting(source)


@pytest.mark.parametrize("source", SAFE_AT_SINKS.values(), ids=SAFE_AT_SINKS.keys())
def test_the_guard_allows_statements_names_and_literals_in_calls_that_run_sql(source: str) -> None:
    assert sql_built_by_formatting(source) == []


def test_a_formatted_query_in_a_call_that_runs_sql_is_counted_once() -> None:
    source = "from alembic import op\n\ndef q(table: str) -> None:\n    op.execute(f'DROP TABLE {table}')\n"
    assert sql_built_by_formatting(source) == [Finding(4, "f-string", ("table",))]


def test_a_module_formatting_text_into_a_call_that_runs_sql_fails_the_check(tmp_path: Path) -> None:
    module = tmp_path / "src" / "clinic" / "fixture_fetch.py"
    module.parent.mkdir(parents=True)
    module.write_text(UNSAFE_AT_SINKS[".format() into asyncpg fetch"], encoding="utf-8")
    assert scan((tmp_path / "src",), tmp_path) == {
        "src/clinic/fixture_fetch.py": [
            "src/clinic/fixture_fetch.py:2 SQL built with .format() passed to fetch() from ['table']"
        ]
    }


@pytest.mark.parametrize("source", SAFE.values(), ids=SAFE.keys())
def test_the_guard_allows_bound_parameters_literals_and_prose(source: str) -> None:
    assert sql_built_by_formatting(source) == []


def test_a_module_with_an_fstring_query_fails_the_check(tmp_path: Path) -> None:
    module = tmp_path / "src" / "clinic" / "fixture_query.py"
    module.parent.mkdir(parents=True)
    module.write_text(UNSAFE["f-string query"], encoding="utf-8")
    assert scan((tmp_path / "src",), tmp_path) == {
        "src/clinic/fixture_query.py": [
            "src/clinic/fixture_query.py:2 SQL built with f-string from ['phone']"
        ]
    }


def test_an_identifier_allowed_in_one_file_is_not_allowed_in_another(tmp_path: Path) -> None:
    module = tmp_path / "src" / "clinic" / "fixture_ddl.py"
    module.parent.mkdir(parents=True)
    module.write_text(UNSAFE["ddl"], encoding="utf-8")
    assert "migrations/tenant/versions/0001_baseline.py" in CHECKED_IDENTIFIERS
    assert "table" in CHECKED_IDENTIFIERS["migrations/tenant/versions/0001_baseline.py"]
    assert list(scan((tmp_path / "src",), tmp_path)) == ["src/clinic/fixture_ddl.py"]


def test_a_checked_identifier_formatted_more_often_than_listed_fails(tmp_path: Path) -> None:
    module = tmp_path / "migrations" / "fixture_ddl.py"
    module.parent.mkdir(parents=True)
    module.write_text(
        UNSAFE["ddl"] + "\n\ndef r(table: str) -> str:\n    return f'DROP TABLE {table}'\n", encoding="utf-8"
    )
    allow_list = {"migrations/fixture_ddl.py": {"table": Checked(1, "loop over a constant tuple")}}
    assert scan((tmp_path / "migrations",), tmp_path, allow_list) == {
        "migrations/fixture_ddl.py": [
            "migrations/fixture_ddl.py: 'table' is formatted into SQL 2 times; CHECKED_IDENTIFIERS allows 1"
        ]
    }
    allow_list["migrations/fixture_ddl.py"]["table"] = Checked(2, "loop over a constant tuple")
    assert scan((tmp_path / "migrations",), tmp_path, allow_list) == {}


def test_ruff_s608_also_rejects_the_fixture_query(tmp_path: Path) -> None:
    module = tmp_path / "fixture_query.py"
    module.write_text(UNSAFE["f-string query"], encoding="utf-8")
    result = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache", "--select", "S608",
         "--output-format", "concise", str(module)],
        capture_output=True,
        text=True,
        check=False,
    )  # fmt: skip
    assert result.returncode == 1
    assert "S608" in result.stdout


def test_ruff_keeps_s608_on_for_application_scripts_and_migrations() -> None:
    config = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]
    assert "S" in config["select"]
    assert not {"S", "S6", "S60", "S608"} & set(config.get("ignore", []))
    for pattern, codes in config.get("per-file-ignores", {}).items():
        if not pattern.startswith("tests/"):
            assert not {"S", "S6", "S60", "S608"} & set(codes), pattern


def test_every_module_of_the_application_and_the_migrations_is_scanned() -> None:
    """P7-S10-AC4: every package under src/clinic and every migrations module, not a chosen list."""
    scanned = {path for root in SCANNED_ROOTS for path in root.rglob("*.py")}
    application = set((BACKEND / "src" / "clinic").rglob("*.py"))
    migrations = set((BACKEND / "migrations").rglob("*.py"))
    assert application
    assert migrations
    assert application | migrations <= scanned


def test_sql_is_never_built_by_formatting_except_from_checked_identifiers() -> None:
    assert all(root.is_dir() for root in SCANNED_ROOTS)
    assert scan(SCANNED_ROOTS, BACKEND) == {}


def test_every_checked_identifier_entry_is_still_used() -> None:
    used = {
        (relative, expression)
        for relative in CHECKED_IDENTIFIERS
        for finding in sql_built_by_formatting((BACKEND / relative).read_text(encoding="utf-8"))
        for expression in finding.expressions
    }
    stale = [
        f"{relative}: {expression}"
        for relative, expressions in CHECKED_IDENTIFIERS.items()
        for expression in expressions
        if (relative, expression) not in used
    ]
    assert stale == []
