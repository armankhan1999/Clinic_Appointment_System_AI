# Data protection in the database

The LLD section 5 (data lifecycle and protection) is authoritative for retention classes and the erasure
cascade. Compliance questions go to `slotsense-healthcare-compliance-analyst`.

## Encryption

- At rest, Supabase encrypts with AES-256 under Supabase-managed keys; there is no customer-managed key
  option documented (https://supabase.com/security). That is the baseline, not the control for our most
  sensitive fields.
- **Field-level envelope encryption** (ADR-212, LLD 6.7) for the most sensitive fields (identifiers,
  tenant integration credentials, OAuth tokens): data keys from KMS `GenerateDataKey` wrapped by the
  tenant's KMS key in `ap-south-1`; AES-256-GCM with associated data `tenant_id|table|column|row_id`, so a
  ciphertext copied to another row or tenant fails to decrypt; stored in `bytea` `_ct` columns with an
  `enc_key_version` per table; done in `clinic/shared/crypto.py` only. Plaintext data keys are cached in
  memory for at most 5 minutes and 10,000 uses (Proposed). AES-GCM needs the `cryptography` package, a new
  dependency (Proposed in the LLD; ask before adding). The field list and key hierarchy are LLD section 5.
- **Blind index** for fields searched by exact value (phone in E.164, ABHA number without separators):
  store `HMAC-SHA256(per-tenant key, normalised_value)` in a 32-byte `_bidx` column and query by it. Phase 1
  already uses this idea for failed-login usernames (`login_failures.username_hash`, keyed by
  `AUTH_SECRET`, `0003_login_failures.py:1-5`). Normalise before hashing; never index the plaintext.
- Tokens and secrets are stored only as hashes when they are verifiers (Phase 1 stores only the SHA-256 of
  session tokens, `uq_staff_sessions_token_hash`), or encrypted when they must be used (provider tokens).

## What must never be stored

- Aadhaar numbers (Aadhaar Act s.8A(4)/s.29 per the brief; `NFR-PRIV-7`: 0 in any database, log, trace,
  checkpoint or file). Mask or drop them at the edge; Presidio's `IN_AADHAAR` recogniser exists but is off
  by default (https://presidio.dataprivacystack.org/supported_entities/, `data-ai-infra.md`).
- Chat text in the database or logs (Phase 1 principle, `hld-lld.md` A5.7), except where a story
  explicitly requires storing a message with a retention class and the compliance analyst agreed.
- Card data (gateways tokenise; we never see card numbers).

## Retention and erasure

- Every table with personal data has a retention class in the LLD; the scheduler runs retention jobs per
  tenant (dropping old partitions where possible).
- DPDP Rules 2025 require keeping personal data, associated traffic data and logs of processing for at
  least one year from processing (Rule 8(3), Rule 6(1)(e)), then erasing unless another law requires
  longer (security-compliance-integrations.md section 6, source
  https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf).
- Erasure (rights request or purpose ended; `NFR-PRIV-5`: within 30 days of approval, Proposed, always
  inside 90) cascades to: database rows (or anonymisation as Phase 1 does,
  with a `CHECK` that deleted rows hold no identifiers, `0002_patients_deleted_anonymised.py`), vectors
  and chunks, LangGraph checkpoints, Langfuse traces (our own deletion job: Langfuse retention policies
  need the Enterprise licence), S3 objects, cache entries, search indexes. Backups age out under their own
  retention; document that in the response to the person.
- Erasure and its evidence are audit-logged without the erased values.

## Audit trail integrity (ADR-225)

- `audit_log` is append-only: app role has `INSERT`/`SELECT` only, a trigger rejects `UPDATE`/`DELETE`
  (`0001_baseline.py`).
- Phase 2 adds a per-tenant hash chain (each row stores the hash of the previous row's hash plus its own
  canonical content) and a daily anchor of each chain head to S3 Object Lock.
- Verification job: recompute the chain per tenant and alert on any break.

## Backups

- PITR is required for HIPAA-flagged Supabase projects and replaces daily backups; restores cause
  downtime and stay in the project's region (https://supabase.com/docs/guides/platform/backups).
- Region-loss recovery to Hyderabad needs a separate mechanism (logical dumps copied to `ap-south-2`, or a
  replica): Not verified that Supabase offers `ap-south-2`; the devops engineer owns the DR design.
- Test restores on a schedule; a backup never restored is not a backup.
