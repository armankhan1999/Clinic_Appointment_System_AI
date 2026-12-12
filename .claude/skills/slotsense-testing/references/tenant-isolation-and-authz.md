# Tenant isolation suite and authorisation matrix

Phase 1 has no tenant column and its RLS policies are `USING (true)` for the app role
(`apps/backend/migrations/versions/0001_baseline.py:373`); `tests/integration/test_schema.py:44` only checks
that RLS is enabled. Phase 2 (P2, ADR-204) adds `tenant_id`, FORCE RLS and a non-owner app role; this suite
is what proves it. The canonical cross-tenant pattern and the tenant-context rules are in
`slotsense-multitenancy` (`references/isolation-tests.md`, `references/tenant-context-and-rls.md`); this
file adds the QA view and the authorisation matrix. On expected behaviour (status codes, messages) the
backlog's criteria win over both skills; on the test pattern, follow the multitenancy skill.

Backlog P2-S10 (NFR-SEC-6) fixes the suite's shape:
- as `clinic_app` with tenant A's context, every tenant table returns none of B's rows; `UPDATE` and
  `DELETE` affect 0 rows; `INSERT` with B's `tenant_id` fails the RLS check (AC1);
- every staff and patient endpoint in the OpenAPI 3.1 document is called with A's session and B's object
  IDs and returns 404, never 200 or 403; an endpoint without a test fails the coverage check (AC2);
- B's vector search, document download and SQS job invoked in A's context return nothing, are refused
  and are rejected (AC3);
- a new table or endpoint without tenant scoping fails CI with its name (AC4); the suite runs on every
  pull request in under 10 minutes (Proposed) and keeps its report as a CI artifact (AC5).

## Schema-level tests (run on every migration)

1. Every table outside the `platform` schema (platform-wide tables with no patient data, per the design
   brief) and Alembic's bookkeeping table has `tenant_id uuid not null`.
2. Every such table has `relrowsecurity` and `relforcerowsecurity` true (`pg_class`).
3. Every such table has a policy that references the tenant setting, for the app role, for all commands.
4. Every such table has an index whose first column is `tenant_id`.
5. The app role owns no table and lacks `BYPASSRLS` (`pg_roles`, `pg_tables.tableowner`).
6. A new table without the above fails the test with its name, so nobody can forget it.

## Behaviour tests (per feature)

Create the same shaped data in tenant A and tenant B, with colliding natural keys (same phone, same doctor
name, same UHID string), then as tenant B:

| Path | Expect |
|---|---|
| GET by tenant A's object ID | 404, same body as a truly missing ID |
| List, search, count, export | Only tenant B rows; totals exclude A |
| PATCH or DELETE A's object | 404; A's row unchanged (check with the migrator connection) |
| Create with A's foreign keys (doctor, branch, patient of A) | 404 or 422; nothing written |
| Body field `tenant_id` set to A | Rejected as unknown field (`extra="forbid"`) |
| No tenant set on the connection | Query returns nothing or errors; never all rows |
| Agent tool call in tenant B's conversation naming A's doctor or appointment | Tool result says not found; no leak in the reply |
| Approval interrupt of A's thread resumed by B's staff | 404; graph not resumed |
| Queue job carrying tenant A processed | Runs with tenant A context only; a job missing tenant fails closed |
| Cache key, file key, vector search, trace query | Namespaced by tenant; B's query never returns A's entries |
| Webhook for A's provider account | Routed to A only; unknown account rejected |
| Rate limit or quota exhausted by A | B unaffected |

Unique constraints: patient phone and Telegram ID become unique within a tenant (BRD); test that the same
phone can exist in A and B and cannot repeat within A.

## Authorisation matrix

Build one table per epic: rows are actions (endpoint or tool), columns are roles with their scope, cells
are Allow, Forbidden or Not found:
- Forbidden (403 `forbidden`): the caller's role lacks the permission (P3-S05-AC3, E07-S06-AC4); 403
  `feature_not_in_plan` when the plan lacks the feature (E01-S02-AC5).
- Not found (404): another tenant's object, or an object in a branch or department outside the caller's
  scope, always with the same body as a truly missing ID (P2-S10-AC2, P2-S06-AC4, P3-S05-AC2,
  P3-S06-AC4, E01-S04-AC7, E13-S02-AC6, E19-S05-AC5).

Personas (backlog section 3 and the design brief, exact names): Patient; Caregiver (account holder booking
for family); Front-desk executive; Registration desk; Call-centre agent; Call-centre supervisor; Doctor;
Nurse; Lab and radiology staff; Cashier; Finance manager; TPA desk executive; Quality and NABH coordinator;
Data protection officer (DPO); Branch admin; Chain admin; Chain leadership (COO, CFO); Hospital IT and
integration admin; SlotSense operations (support and billing); SlotSense implementation engineer; Platform
operator (SlotSense engineer with audited break-glass access).

Rules:
- Generate the tests from the matrix (parametrised), so a new action without a matrix row fails.
- Branch-scoped staff are tested against a second branch of the same tenant: 404 for its objects.
- Plan entitlements: the same action on a tenant whose plan lacks the feature is denied with the
  entitlement error code.
- Platform operator access to tenant data is allowed only through just-in-time, audited access (P3-S08);
  test that access without an active grant is denied, that self-approval returns 403, that an expired
  grant returns 401, and that a granted access writes an audit row visible in the tenant's activity log.
- Step-up: actions that need fresh MFA within 5 minutes (E15-S02-AC2, E21-S02-AC1) are tested with a
  session older than 5 minutes.
- Patient OTP (P8-S03-AC2): the 4th attempt on a code is refused and new codes are blocked for 15
  minutes; the 6th code request for a number within an hour is refused; the same tests run for voice
  (E11-S03-AC3) and document links (E15-S04-AC2).
- Function-level checks (API5): every admin and operator route has a test with a non-admin session.
- Property-level checks (API3): server-owned fields in PATCH bodies are rejected or ignored, with a test
  per field.

## Evidence in the report

List the isolation tests and matrix rows by name with their results. "Isolation covered by RLS" without a
test is Not verified.
