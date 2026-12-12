"""E07 two identifiers and duplicate-record guard, stories S06-S10."""

from common import A11Y, A11Y_R1STAFF, A11Y_TEST_EN, AUDIT, BEE, CMP, FEE, OPSE, PG, UI, T, story

S06 = story(
    "E07-S06",
    T(
        "DB",
        "Add pair suppression and row versions for merge review",
        "In the next free revision add `merge_candidates.suppressed_fields_hash bytea` (data LLD 3.5, with "
        "`ck_merge_candidates_suppressed`; hash of the matched field values at the `not_duplicate` decision) and confirm `merge_candidates.version` from the standard profile M columns "
        "backs the ETag; index (`tenant_id`, `status`, `score` DESC) for the open queue. Reversible. "
        "Done when: E07-S06-AC3 and AC5 are storable, covered by `test_migrations.py`.",
        3,
        [3, 5],
        ["E07-S05-T01"],
    ),
    T(
        "BE",
        "Serve the merge-review queue and side-by-side detail with score breakdown",
        "In `apps/backend/src/clinic/patients/api/staff.py` serve `GET /api/v1/merge-candidates` (cursor pagination, "
        "open first by score) and `GET /api/v1/merge-candidates/{candidate_id}` with `ETag`: both records with name, "
        "date of birth, sex, identifiers (ABHA number masked to the last 4), branches, visit count (from the scheduling "
        "contract) and the per-field score with a `differs` flag per field. Requires the `identity.merge` permission "
        "for merge actions and the review read permission for REG and QA roles (P3-S05). "
        "Done when: E07-S06-AC1 passes `apps/backend/tests/integration/test_merge_review.py`.",
        6,
        [1, 4],
        ["T01", "E07-S05-T03", "P3-S05-T02"],
    ),
    T(
        "BE",
        "Merge and dismiss with step-up, If-Match, re-pointing through contracts and a decision record",
        "Add `apps/backend/src/clinic/patients/app/merge.py`. `POST /api/v1/merge-candidates/{candidate_id}/merge` "
        "(step-up per P3-S09, `If-Match`, `Idempotency-Key`, permission `identity.merge`) takes the survivor and the "
        "value to keep per field; one unit of work moves `person_identifiers` and `family_links`, re-points "
        "appointments through `scheduling.contracts.Booking.repoint_person` and consents through "
        "`compliance.contracts.Consents` (new ledger rows for the survivor, because `consent_records` is append-only), "
        "sets `merged_into_id` and `merged_at` on the other record (nothing deleted), writes `merge_decisions` with "
        "`moved_doc` listing every moved id, and emits `person.merged` (integration notifies the HIS when a connector is "
        "master for patients). `POST /api/v1/merge-candidates/{candidate_id}/dismiss` sets `not_duplicate` and "
        "`suppressed_fields_hash`; the matcher skips the pair until a matched field changes. A missing permission "
        "returns 403 `FORBIDDEN` and is audited; a stale ETag returns 412 `PRECONDITION_FAILED` and only one decision "
        "applies. Audit action `identity.merge_decided` with both person ids, score and reviewer. " + AUDIT + " "
        "Done when: E07-S06-AC2 to AC6 pass `test_merge_review.py`.",
        12,
        [2, 3, 4, 5, 6],
        ["T02", "P3-S09-T01", "E06-S02-T02"],
    ),
    T(
        "FE",
        "Wire merge review queries and mutations with ETag, step-up and 412 handling",
        "Add `apps/web/features/patients/merge-review/api.ts`: list and detail queries, merge and dismiss mutations "
        "with `If-Match` from the detail ETag and `Idempotency-Key`; 401 `STEP_UP_REQUIRED` sends the "
        "user through the P3-S09 step-up and back without losing the choices; 412 shows `changed by someone else` and "
        "refetches; never optimistic. "
        "Done when: Vitest covers E07-S06-AC4 and AC5 handling.",
        3,
        [4, 5],
        ["T03"],
        FEE,
    ),
    T(
        "FE",
        "Build `/patients/merge-review` with side-by-side records and per-field choice",
        "Build `apps/web/app/(staff)/patients/merge-review/page.tsx` and `apps/web/features/patients/merge-review/`: "
        "queue table, side-by-side detail with differences marked by text and icon, the per-field score, survivor and "
        "per-field value choice, `Merge` and `Not the same person` with a confirmation dialog naming both people; "
        f"{A11Y_R1STAFF}. "
        "Done when: E07-S06-AC1, AC2, AC3 and AC7 are met on desktop and tablet projects.",
        12,
        [1, 2, 3, 7],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review merge for step-up, authorisation, concurrency and audit",
        "Review that only `identity.merge` holders can merge after a fresh step-up, decisions are single-applied under "
        "concurrent submits, re-pointing is complete per `moved_doc`, and audit rows hold ids and score only. Verifies "
        "CTL-10, CTL-12, CTL-15, CTL-24 and CTL-57. "
        "Done when: E07-S06-AC2, AC4, AC5 and AC6 are confirmed with no open high finding.",
        4,
        [2, 4, 5, 6],
        ["T03"],
    ),
    T(
        "DOC",
        "Document merge-review endpoints",
        "Update `docs/api/staff-api.md` for the merge-candidate list, detail, merge and dismiss endpoints with step-up, "
        "If-Match and the decision record. "
        "Done when: the guide matches E07-S06-AC1 to AC5.",
        1,
        [1, 2, 3, 4, 5],
        ["T03"],
        BEE,
    ),
    T(
        "QA",
        "Automate merge-review criteria including concurrent reviewers",
        f"Integration tests ({PG}): detail content (AC1); merge re-points appointments, identifiers, family links and "
        "consents and keeps both records (AC2); dismiss suppresses until a matched field changes (AC3); 403 without "
        "the permission, audited (AC4); two concurrent submits give one decision and one 412 (AC5); audit content "
        "(AC6). Playwright `apps/web/tests/e2e/merge-review.spec.ts` with "
        f"{A11Y_TEST_EN} (AC7; Hindi staff text from R2). "
        "Done when: E07-S06-AC1 to AC7 pass.",
        12,
        [1, 2, 3, 4, 5, 6, 7],
        ["T03", "T05"],
    ),
)

S07 = story(
    "E07-S07",
    T(
        "DB",
        "Link an unmerge decision to the merge it reverses",
        "Add `merge_decisions.reverses_decision_id uuid` with a composite foreign key to `merge_decisions` (NOT VALID "
        "then VALIDATE), `ck_merge_decisions_reversal` and `ux_merge_decisions_reversed` (a merge is undone at most "
        "once) in the next free revision, as data LLD 3.5 specifies; `decision` already allows `unmerge`. Reversible. "
        "Done when: E07-S07-AC1 and AC2 can be traced from decision to decision, covered by `test_migrations.py`.",
        2,
        [1, 2],
        ["E07-S06-T01"],
    ),
    T(
        "BE",
        "Unmerge from the recorded `moved_doc`, suppress the pair, re-score both, respect HIS master",
        "Add `POST /api/v1/merge-decisions/{decision_id}/unmerge` (step-up, `If-Match`, `Idempotency-Key`, permission "
        "`identity.merge`, required reason) in `apps/backend/src/clinic/patients/app/merge.py`: restore the merged "
        "record, move back exactly the ids in the merge's `moved_doc` through the same contracts, list items created "
        "on the survivor after the merge in the response and in a `handoff_tickets` row (reason `identity_review`) for "
        "manual review, set the pair to `not_duplicate` with its suppression hash, and run `score_duplicates` for both "
        "records. When a connector is master for patients the call returns 409 `CONFLICT` saying the HIS must be "
        "corrected first and opens a `handoff_tickets` row in the `his_exceptions` work queue. Audit action "
        "`identity.unmerged` with the reason. " + AUDIT + " "
        "Done when: E07-S07-AC1 to AC4 pass `apps/backend/tests/integration/test_unmerge.py`.",
        8,
        [1, 2, 3, 4],
        ["T01", "E07-S06-T03"],
    ),
    T(
        "FE",
        "Wire the unmerge mutation with step-up and conflict handling",
        "Add the unmerge mutation to `apps/web/features/patients/merge-review/api.ts` with reason, `If-Match`, "
        "step-up redirect and the HIS-master 409 message. "
        "Done when: Vitest covers the E07-S07-AC4 mapping.",
        2,
        [4],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Add `Unmerge` with reason and the post-merge item list to the person profile",
        "On `apps/web/app/(staff)/patients/[personId]/page.tsx` merge history, add `Unmerge` with a required reason, "
        "the list of items that stayed on the survivor for manual review, and the HIS-must-be-corrected message; "
        f"{A11Y_R1STAFF}. "
        "Done when: E07-S07-AC1 and AC4 are visible to a Quality and NABH coordinator.",
        6,
        [1, 4],
        ["T03"],
        UI,
    ),
    T(
        "SEC",
        "Review unmerge for completeness and authorisation",
        "Review that unmerge moves back only recorded ids, cannot be replayed, needs step-up and the merge permission, "
        "and is audited with the reason. Verifies CTL-10, CTL-24 and CTL-57. "
        "Done when: E07-S07-AC1 and AC3 are confirmed with no open high finding.",
        3,
        [1, 3],
        ["T02"],
    ),
    T(
        "DOC",
        "Document the unmerge endpoint",
        "Add `POST /api/v1/merge-decisions/{decision_id}/unmerge` to `docs/api/staff-api.md`. "
        "Done when: the guide matches E07-S07-AC1 and AC4.",
        1,
        [1, 4],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate unmerge criteria",
        f"Integration tests ({PG}): a merge 10 days old is undone, moved items return and later items are listed (AC1); "
        "pair suppressed and both re-scored (AC2); audit with reason (AC3); HIS-master refusal with an integration "
        "task (AC4, fake connector configuration). Playwright on the profile page. "
        "Done when: E07-S07-AC1 to AC4 pass.",
        8,
        [1, 2, 3, 4],
        ["T02", "T04"],
    ),
)

S08 = story(
    "E07-S08",
    T(
        "BE",
        "Open, list, resume and expire identity-check interrupts",
        "In `apps/backend/src/clinic/assistant/app/interrupts.py`: `Interrupts.open` upserts `agent_interrupts` "
        "(kind `identity_check`, keyed by `agent_run_id` and kind, candidate ids encrypted in `payload_ct`), opens a "
        "`merge_candidates` review item, adds a `scheduled_jobs` expiry timer at the tenant's handoff target and emits "
        "`agent.interrupted`. Serve `GET /api/v1/assistant/interrupts` and "
        "`POST /api/v1/assistant/interrupts/{interrupt_id}/resume` (`If-Match`, `Idempotency-Key`, permission "
        "`patients.identity.decide`); a `match` must name one of the candidate ids; resolution emits "
        "`agent.interrupt_resolved` on the conversation's `agent-turns` FIFO group. On expiry `timers.fire_due` moves "
        "the item to the handoff inbox (`handoff_tickets` reason `identity_review` with `sla_due_at`). "
        "Done when: E07-S08-AC1 to AC3 pass `apps/backend/tests/integration/test_identity_interrupts.py`.",
        6,
        [1, 2, 3],
        ["E07-S05-T03", "E10-S07-T02", "E10-S01-T02"],
    ),
    T(
        "AI",
        "Pause the `family_identity` subgraph with `interrupt()` and resume from the checkpoint",
        "In `apps/backend/src/clinic/assistant/graph/subgraphs/family_identity.py` split the step into "
        "`prepare_identity_review` (idempotent side effects through `Interrupts.open`) and `await_identity_decision` "
        "(only `interrupt()`, LLD 9.6). The turn runner sends the holding text `identity_review_pending` "
        "(`Our front desk will confirm your details and message you`) in the conversation language. Resume calls "
        "`graph.ainvoke(Command(resume=...))` with thread id `tenant_id:conversation_id` from the Postgres checkpointer; "
        "the person comes only from the staff decision; the Confirm step is still required; any person id in model "
        "output is ignored and logged. "
        "Done when: E07-S08-AC1, AC2 and AC4 pass graph tests with a fake model and the Postgres checkpointer.",
        8,
        [1, 2, 4],
        ["T01", "E06-S03-T02"],
    ),
    T(
        "FE",
        "Show identity-check decisions to the desk and submit the chosen person",
        "Add an identity decision panel to `/inbox` (`apps/web/features/inbox/identity-decision.tsx`): candidates with "
        "their two identifiers read from the patients API (not from the interrupt payload), choose a person, register "
        "a new one or reject, submitted with `If-Match`; SLA timer shown as text; "
        f"{A11Y_R1STAFF}. "
        "Done when: E07-S08-AC2 and AC3 are usable by a Front-desk executive.",
        6,
        [2, 3],
        ["T01", "E10-S07-T05"],
        UI,
    ),
    T(
        "SEC",
        "Review the identity interrupt for decision integrity and data exposure",
        "Review per-kind permission on resume, single decision under concurrency, encrypted payload, the holding text "
        "revealing nothing about other persons, and model output never setting the person. Verifies CTL-47, CTL-48 and "
        "CTL-49. "
        "Done when: E07-S08-AC2 and AC4 are confirmed with no open high finding.",
        3,
        [2, 4],
        ["T02"],
    ),
    T(
        "DOC",
        "Document the identity-check interrupt endpoints",
        "Add `GET /api/v1/assistant/interrupts` and `POST /api/v1/assistant/interrupts/{interrupt_id}/resume` for kind "
        "`identity_check` (permission, If-Match, decision values, expiry escalation) to `docs/api/staff-api.md`. "
        "Done when: the guide covers E07-S08-AC2 and AC3.",
        1,
        [2, 3],
        ["T01"],
        BEE,
    ),
    T(
        "QA",
        "Automate identity interrupt criteria",
        f"Integration tests ({PG}) with the real graph, a fake model and the Postgres checkpointer: two candidates above "
        "threshold raise the interrupt, review item and holding text in Hindi and English (AC1); a staff decision "
        "resumes the same thread and still requires Confirm (AC2); expiry escalates to the handoff inbox with the SLA "
        "timer (AC3); a model-proposed person id is ignored (AC4). Playwright for the inbox decision panel. "
        "Done when: E07-S08-AC1 to AC4 pass.",
        8,
        [1, 2, 3, 4],
        ["T02", "T03"],
    ),
)

S09 = story(
    "E07-S09",
    T(
        "BE",
        "Compute the tuning report and the threshold preview from reviewed decisions",
        "Add `apps/backend/src/clinic/patients/app/tuning.py` and serve `GET /api/v1/identity/matching/tuning` and "
        "`POST /api/v1/identity/matching/threshold-preview` (QA and BA roles): labels from `merge_decisions` (merge = "
        "duplicate, not_duplicate = distinct) joined to candidate scores; precision and recall at 0.70 to 0.95 in steps "
        "of 0.05 once at least 200 decisions exist (otherwise the count needed is returned); the preview gives expected "
        "weekly review volume from recent scores and the number of past confirmed duplicates the new threshold would "
        "have missed. Tenant data only, aggregates only. "
        "Done when: E07-S09-AC1 and AC2 pass `apps/backend/tests/integration/test_matcher_tuning.py`.",
        6,
        [1, 2],
        ["E07-S06-T03", "E07-S10-T02"],
    ),
    T(
        "BE",
        "Build the matcher regression check against a synthetic labelled set",
        "Add `apps/backend/tests/fixtures/matching/labelled_pairs.jsonl` (synthetic names and dates only) and "
        "`apps/backend/scripts/matcher_regression.py`, which scores the set with the current code and weights and "
        "compares with the committed baseline `apps/backend/tests/fixtures/matching/baseline.json`; it fails when recall "
        "drops by more than 1 percentage point or precision by more than 2 points. "
        "Done when: E07-S09-AC3 passes `apps/backend/tests/unit/test_matcher_regression.py` with a deliberately worse "
        "weight set.",
        4,
        [3],
        ["E07-S05-T02"],
    ),
    T(
        "OPS",
        "Make the matcher regression check a required CI step",
        "Add a job to `.github/workflows/ci.yml` that runs `matcher_regression.py` when `patients/domain/matching.py`, "
        "`transliteration.py` or the weights change, and mark it required in branch protection for `dev`. "
        "Done when: E07-S09-AC3 blocks a pull request with a worse weight set.",
        2,
        [3],
        ["T02"],
        OPSE,
    ),
    T(
        "BE",
        "Export reviewed pairs for CI only as de-identified features",
        "Add `export_labelled_pairs` to `apps/backend/src/clinic/patients/jobs.py`: per reviewed pair it emits only "
        "per-field similarity values and the label (no names, dates of birth, phones or ids), for a staff-approved "
        "refresh of the synthetic set. "
        "Done when: E07-S09-AC4 passes a test asserting the export holds no name, date or id fields.",
        3,
        [4],
        ["T01"],
    ),
    T(
        "FE",
        "Wire the tuning report and preview calls",
        "Add queries for the tuning report and the preview mutation to `apps/web/features/settings/identity/api.ts`. "
        "Done when: Vitest covers E07-S09-AC1 and AC2 data shapes.",
        2,
        [1, 2],
        ["T01"],
        FEE,
    ),
    T(
        "FE",
        "Show precision and recall per threshold and the preview before saving",
        "On `apps/web/app/(staff)/settings/identity/page.tsx` add the tuning table (threshold, precision, recall, with "
        "column headers and a text summary) and a preview of weekly volume and missed duplicates shown before the "
        f"threshold is saved; {A11Y}. "
        "Done when: E07-S09-AC1 and AC2 are visible to a Quality and NABH coordinator.",
        6,
        [1, 2],
        ["T05", "E07-S10-T04"],
        UI,
    ),
    T(
        "SEC",
        "Review the labelled-set export for de-identification",
        "Check that no real name, date of birth, phone or id leaves the tenant database through the export or CI "
        "artefacts, and that the report shows aggregates only (DPDP data minimisation). Verifies CTL-42. "
        "Done when: E07-S09-AC4 is confirmed in a written review.",
        2,
        [4],
        ["T04"],
        CMP,
    ),
    T(
        "DOC",
        "Document the tuning and preview endpoints",
        "Add both endpoints to `docs/api/staff-api.md` with the 200-decision minimum. "
        "Done when: the guide matches E07-S09-AC1 and AC2.",
        1,
        [1, 2],
        ["T01"],
        BEE,
    ),
    T(
        "QA",
        "Automate tuning, preview, regression gate and export criteria",
        f"Integration tests ({PG}): 200 seeded synthetic decisions give the expected precision and recall table (AC1); "
        "the preview numbers match a hand-computed fixture (AC2); the CI gate fails on a worse weight set (AC3); the "
        "export holds no personal fields (AC4). Playwright for the settings page. "
        "Done when: E07-S09-AC1 to AC4 pass.",
        6,
        [1, 2, 3, 4],
        ["T03", "T04", "T06"],
    ),
)

S10 = story(
    "E07-S10",
    T(
        "DB",
        "Backfill identity defaults into existing `clinic_settings` rows",
        "Data revision that adds `identity.review_threshold = 0.85` and `identity.token_identifiers = [name, "
        "date_of_birth]` to `clinic_settings.settings_doc` where missing (batched, idempotent, reversible by removing "
        "only keys it added). "
        "Done when: E07-S10-AC1 holds for tenant 1 and new tenants, covered by `test_migrations.py`.",
        2,
        [1],
        ["E06-S01-T01"],
    ),
    T(
        "BE",
        "Validate identity settings: threshold 0.70-0.99, defaults, apply to new scoring only, audited",
        "Add `IdentitySettings` to `apps/backend/src/clinic/platform/domain/settings.py` (`review_threshold` 0.70 to "
        "0.99, default 0.85; token identifiers from E07-S02) set on `tenant.created`; `PATCH /api/v1/tenant/settings` "
        "refuses 0.5 or 1.2 with `VALIDATION_ERROR` naming the range. A change applies to scoring after it is saved "
        "and never re-scores existing `merge_candidates` (`matcher_version` records what was used). Audit action "
        "`settings.identity.updated` with old and new values. " + AUDIT + " "
        "Done when: E07-S10-AC1 to AC3 pass `apps/backend/tests/integration/test_identity_settings.py`.",
        4,
        [1, 2, 3],
        ["T01", "E07-S02-T01", "P2-S06-T03"],
    ),
    T(
        "FE",
        "Wire identity settings read and update",
        "Add the identity settings schema and If-Match mutation to `apps/web/features/settings/identity/api.ts` with "
        "field-error mapping. "
        "Done when: Vitest covers the E07-S10-AC2 error mapping.",
        2,
        [2],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Build `/settings/identity` for the threshold and token identifiers",
        "Build `apps/web/app/(staff)/settings/identity/page.tsx`: review threshold input with the allowed range "
        f"stated, token identifier checkboxes with name and date of birth fixed on; {A11Y_R1STAFF}. "
        "Done when: E07-S10-AC1, AC2 and AC4 are met for a Branch admin.",
        4,
        [1, 2, 4],
        ["T03"],
        UI,
    ),
    T(
        "DOC",
        "Document the identity tenant settings",
        "Add `identity.review_threshold` and `identity.token_identifiers` to the settings reference in "
        "`docs/api/staff-api.md`. "
        "Done when: the reference matches E07-S10-AC1 to AC3.",
        1,
        [1, 2, 3],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate identity settings criteria",
        f"Integration tests ({PG}): defaults (AC1); 0.5 and 1.2 refused (AC2); a change scores new persons only and the "
        "audit row has old and new values (AC3). Playwright `apps/web/tests/e2e/identity-settings.spec.ts` with "
        f"{A11Y_TEST_EN} (AC4; Hindi staff text from R2). "
        "Done when: E07-S10-AC1 to AC4 pass.",
        4,
        [1, 2, 3, 4],
        ["T02", "T04"],
    ),
)

TASKS = S06 + S07 + S08 + S09 + S10
