# Findings from the task breakdown (to close after all six parts land)

## t4 (E09-E12): 301 tasks, 1,488 h, validator clean
### Names the tasks use that the LLD does not define yet
- Tables: `fact_enquiries` (analytics), `inbox_items` (a view).
- Columns: `doctors.profile_status, profile_submitted_by, profile_published_by, profile_published_at, hpr_verified_at, slug, bio_ai_assisted`; `fee_schedules.effective_from_at, effective_to_at`; `appointments.fee_schedule_id`; `branches.latitude, longitude`; `calls.caller_number_hash, caller_number_ct, did, failure_class, disposition, handled_by_staff_user_id, callback_id`; `callbacks.caller_number_hash, caller_number_ct, call_count, due_at, first_call_at`; `channel_accounts.call_hours_doc, failover_number, dlt_evidence_document_id, outbound_enabled_at, outbound_suspended_at`; `work_queues.priority, required_skills, recording_enabled, recording_notice_key`; `referrals.enquiry_id, consent_requested_at, consent_deadline_at`; `referral_partners.link_token_hash`; `handoff_tickets.sla_breached_at`; `interaction_summaries.status`; `reply_drafts.edit_distance`; `ai_usage.thread_id`.
- Staff API: `GET /calls/{call_id}/recording`, `PATCH /calls/{call_id}`, `POST /calls/{call_id}/monitor`, `POST /callbacks/{callback_id}/call`, `GET /contact-centre/wallboard`, `PATCH /interaction-summaries/{summary_id}`, `GET|POST /work-queues`, `PATCH /work-queues/{queue_id}`, `GET|POST /referral-partners`, `PATCH /referral-partners/{partner_id}`, `POST /answers/{answer_id}/approve`, `POST /voice/numbers/{number_id}/dlt-evidence`, `POST /voice/numbers/{number_id}/test-call`.
- Other APIs: `POST /api/patient/v1/referrals`, `POST /api/ops/v1/ai/eval-cases/{case_id}/promote`, `POST /internal/v1/calls/{call_id}/otp`, `POST /internal/v1/calls/{call_id}/otp/verify`; gateway webhooks `POST /v1/email/inbound`, `POST /v1/telephony/{provider}/{channel_account_id}`.
- Routes: `apps/patient /referral/[partnerToken]`, `apps/web /settings/contact-centre`.
- Other: voice tool `confirm_caller_identity`; meters `meter.voice_ai_minute`, `meter.call_minute`, `meter.staff_seat`; banned-phrase folder `org/domain/banned_phrases/`.
### LLD differs from backlog (tasks follow backlog)
- API catalogue publish row says "doctor and an admin approve"; E09-S01 says a second staff member with `profile.publish`.
- `calls.from_number` stored in plain text; E11-S01-AC5 asks for a hashed caller number (and phone-encryption rule).
- `clinic_info` has no approval or version columns.
- Backend 6.1 says `engagement` owns callbacks; data LLD says `channels`.
### Backlog problems (product owner to decide)
- E09-S01-AC3 relies on "E01 HPR verification"; no story builds HPR verification.
- E09-S02-AC1 effective-from in UTC; data LLD uses a local `date`.
- E09-S03-AC4 2.5 s target names no device or network profile.
- E09-S06-AC3 needs the E18-S08 rating summary (R2) while E09 is R1.
- E10-S03-AC1 5 s latency at asia-south1 is not verified (gate may fail for reasons outside the code).
- E10-S04-AC6: no R1 story defines booking a diagnostic test or package.
- E10-S10-AC3: "tracked metrics" are not named.
- E11-S02-AC4: "p50 about 1.5 s" has no tolerance; only p95 is gated.
- E11-S07-AC6: no data source for calls flagged by recipients; TRAI threshold wording not verified.
- E11-S10-AC4: a reporting duty, not a pass/fail check.
- E12-S02-AC5 and E12-S05-AC4 depend on the telephony provider's capabilities.
- E12-S06-AC2: backlog status `booked`, data LLD `qualified`.
- E12-S07-AC1: no E04 story syncs bills from the hospital system.
- E12-S08-AC1: how a partner doctor proves identity on a public form is undefined (tasks use a signed link per partner).

## t3 (E04, E06, E07, E08): 304 tasks, 1,424 h, validator clean
### Names not yet in the LLD
- Columns: `account_holders` and `patients`: `phone_ct, phone_bidx, phone_last4`; `family_links`: `consent_record_id, receives_reminders, can_view_history, released_at`; `patients`: `consent_review_due_at, pincode, name_phonetic, name_translit`; `merge_candidates`: `field_scores_doc, matcher_version, suppressed_fields_hash`; `merge_decisions.reverses_decision_id`; `connectors`: `adapter_version, mapping_version`; `connector_types`: `certification_doc, allowed_hosts_doc` + unique (code, adapter_version); `connector_credentials.tested_at`; `his_ref, his_content_hash` on `doctors, doctor_departments, doctor_schedules`; `his_slots.his_content_hash`; `sync_runs`: `source_object_key, file_sha256`; `outbound_webhook_subscriptions`: `previous_secret_ct, previous_secret_expires_at, approved_fields_doc, fields_approved_by`; `dead_letters`: `correlation_id, error_class, held_until, held_by, payload_object_key`; `abdm_counters`: `qr_issued_at, retired_at`; `scan_share_tokens`: `queue_token_id, received_at, on_share_status, on_share_attempts`; `documents.appointment_id`; `platform.features.billable`.
- Tables: `platform.code_system_versions`, `platform.code_system_concepts`.
- Values: OTP purposes `profile_claim, family_consent, family_change`; consent purpose `health_services`; identifier kind `mobile`; route kind `abdm_hip`; meters `meter.his_connector_setup, meter.his_connector_month, meter.abha_verified, meter.abha_created, meter.scan_share_token, meter.abha_failed`; settings keys `family.*`, `identity.*`.
- Endpoints: `/connectors/{id}/disable`, `/connectors/{id}/upgrade`, `/connectors/{id}/mappings/dry-run`, `/sync-runs/{id}/error-report`, `/webhook-subscriptions/{id}/approved-fields`, `/integration/dead-letters/{id}/payload`, `/integration/dead-letters/{id}/hold`, `/api/patient/v1/family/claims`, `/api/patient/v1/family/claims/{id}/verify`, `/compliance/consents/report`, `/appointments/{id}/slip`, `/appointments/{id}/documents`, `/documents/{id}/url`, `DELETE /persons/{id}/identifiers/{identifier_id}`, `GET /merge-candidates/{id}`, `/merge-decisions/{id}/unmerge`, `/identity/matching/tuning`, `/identity/matching/threshold-preview`, `/branches/{id}/abdm-counters` (+ retire), `/abdm/status`; analytics metric `abha_events`.
- Screens: `/settings/identity`, `/settings/integrations/webhooks`, patient `/family/claim`.
- Problem codes: `MEMBER_EXISTS`, `FAMILY_LIMIT_REACHED`, `CLAIM_AGE_RESTRICTED`, `IDENTIFIERS_REQUIRED`.
### Contradictions (tasks follow the backlog)
- Hindi labels on R1 staff screens (E06-S09-AC5, E07-S01-AC6, E07-S06-AC7, E07-S10-AC4) versus frontend LLD 12.14 (Hindi staff screens in R2).
- E06-S10-AC1 relationship list versus the fixed list in `family_links` (data 3.5); E06-S06-AC1 needs a `released` link status.
- E07-S03-AC1 identifier types `his_uhid` and `mobile`, and uniqueness without `issuer`, versus `person_identifiers`.
- E06-S02-AC4 `family_limit_reached` versus LLD 11.1 `ENTITLEMENT_LIMIT_REACHED`.
- E06-S08 date-of-birth change after OTP (backlog) versus LLD 7.4 staff review.
### Untestable or record-only criteria (QA records a manual or evidence check)
- Screen-reader checks (NVDA, TalkBack) in E04-S01-AC6, E04-S10-AC5, E04-S12-AC6, E06-S02-AC6, E06-S09-AC5, E07-S01-AC6, E07-S06-AC7, E07-S10-AC4, E08-S01-AC6; WhatsApp Flow accessibility (E06-S02-AC6) is rendered by WhatsApp.
- Process criteria checked against records: E08-S07-AC2/AC4, E08-S08-AC2/AC3, E08-S09-AC1/AC2.
- Depend on unknowns: HIS vendor sandbox (E04-S04-AC1, E04-S05-AC1); ABDM timings and RSA padding (E08-S04-AC1/AC4, E08-S02-AC1); WhatsApp 10 MB media (E08-S05-AC2); SFTP in Mumbai (E04-S07-AC1); SNOMED CT, ICD-10, LOINC licences (E04-S12-AC5).

## t6 (E18-E22): 291 tasks, 1,394 h, validator clean
### Names not yet in the LLD
- Tables: `complaint_tag_agreement`, `department_payment_rules` (trigger blocks pay-to-confirm on emergency departments), `knowledge_questions`.
- Columns: `complaints`: `severity, harm, preferred_contact, tags_model, tags_prompt_version`; `survey_responses`: `removed_at, removed_reason, removed_by`; `capa_actions`: `root_cause, action_description, effectiveness_note`; `knowledge_documents.department_id`; `knowledge_document_versions.rejection_comment`; `tariffs.his_tax_tags_doc`; `estimates.patient_share_max_paise`.
- Values and codes: `payments.verified_via` gains `external`; `scheduled_jobs` kind `knowledge_question_response`; problem codes `SEGREGATION_OF_DUTIES`, `METHOD_NOT_ALLOWED`; meter `whatsapp.utility.survey`; permission `feedback.comment_view`; feature `F22.embedded_bi`; jobs `tariffs.sync`, `exports.scheduled_run`; events `analytics.cross_tenant_filter`, `knowledge.ask`.
- Settings keys: `complaints.ack_hours, complaints.resolve_days, complaints.escalation_matrix, scorecards.min_responses, ratings.public_summaries, payments.*` (refund tiers, fallback mode, counter_qr_expiry_minutes), `estimates.validity_days, knowledge.withdraw_on_expiry, knowledge.owner_answer_target_days, analytics.min_cell_count`.
- Endpoints (/api/v1): `feedback-settings`, `branches/{id}/feedback-settings`, `branches/{id}/rating-summaries`, `capa`, `capa/{id}`, `capa/{id}/close`, `complaints/tag-agreement`, `complaints/{id}/acknowledgement`, `reports/pre7`, `reports/pre7/export`, `survey-responses/{id}/remove`, `payment-intents/{id}/external`, `insurance-cases/{id}/fields/{field}/confirm`, `insurance-cases/{id}/share-request`, `insurance-cases/{id}/timeline.pdf`, `insurance/extraction-accuracy`, `payers`, `payers/{id}`, `knowledge/coverage`, `knowledge/documents/{id}/archive`, `knowledge/documents/{id}/review`, `knowledge/downtime-packs/{branch}/latest`, `knowledge/questions`, `knowledge/settings`, `knowledge/to-acknowledge`, `assistant/eval-cases/{id}/promote`, `analytics/embed-token`, `analytics/league`, `analytics/settings`; patient `/api/patient/v1/uploads/current`.
### Contradictions
- E18-S01-AC3 and E18-S08-AC5 need `survey_responses` editable for 7 days; data 3.11 makes it append-only.
- E18-S01-AC2 versus backend 8.5 `surveys.dispatch` also excluding minors without guardian consent (tasks follow the criterion; check DPDP children rule before deciding).
- E22-S01-AC1/AC3 say materialized views refreshed concurrently; data DATA-A-09 uses RLS roll-up tables (backlog wording to update).
- E22-S01-AC2 says "zero rows" without tenant context; data 2.4 raises 42501 (backlog wording to update).
- E20-S03-AC2 says nothing is stored for an infected file; data LLD keeps the `documents` row as evidence.
- E18-S02-AC1 reference format `CMP-2026-00412` versus the data counter `CMP-000045` (minor).
### Not testable yet
- E22-S04-AC2/AC3: no table holds lab or radiology "diagnostic start" events for KPI 23.
- Provider-dependent: E19-S04-AC1 (WhatsApp payment card), E19-S05-AC1 (QR behaviour), E19-S08-AC1 (settlement report API), E20-S08-AC3 (UPI limit error), E22-S11-AC1 (BI licence; needs a user decision on the BI tool).
### Cross-part assumption to confirm
- E21-S01 assumes part t4's E10-S04 creates the knowledge tables (migration 0020).

## t2 (E01, E02, E05, E03): 351 tasks, 1,603 h, validator clean
### Names not yet in the LLD
- Tables: `platform.tenant_assignments`, `platform.provider_rate_cards`, `platform.mrr_snapshots`, `channel_opt_outs`. Columns: `branches.latitude, longitude, map_url`; `external_id` on `branches, doctors, doctor_schedules`.
- Event: `branch.deactivated`.
- Endpoints: `POST /api/v1/branches/{branch_id}/activate|deactivate`, `DELETE /api/v1/departments/{department_id}`, `GET /api/v1/departments/mapping-review`, `POST /api/v1/doctors/{doctor_id}/schedule/preview`, `POST /api/v1/tickets/{ticket_id}/move`, `POST /api/v1/retention-policies/dry-run`, `POST /api/v1/legal-holds`, `DELETE /api/v1/legal-holds/{hold_id}`, `POST /api/ops/v1/security-incidents`, `POST /api/v1/dpa/acceptances`, `GET /api/v1/dpa/acceptances/{acceptance_id}/document`, `POST /api/v1/sub-processors/{sub_processor_id}/objections`, `GET /api/v1/privacy-shield`, `GET|POST /api/v1/identifier-patterns`, `POST /api/v1/identifier-patterns/{pattern_id}/approve`, `GET /api/v1/access-reviews`, `GET /api/v1/access-reviews/{review_id}`, `POST /api/v1/access-reviews/{review_id}/items/{item_id}/decision`, `POST /api/v1/access-reviews/{review_id}/attest`, `PUT /api/ops/v1/tenants/{tenant_id}/assignments`, `POST /api/v1/branches/{branch_id}/go-live/approve|pause|resume`, `POST /api/ops/v1/price-books/{price_book_id}/submit|approve`, `POST /api/ops/v1/subscriptions/{subscription_id}/status-approvals`, `GET /api/v1/feature-switches`, `PUT /api/v1/feature-switches/{feature_code}`, `POST /api/ops/v1/usage/corrections`, `POST /api/ops/v1/provider-bills`, `GET /api/v1/tenant/usage/export`, `POST /api/ops/v1/invoices/{invoice_id}/credit-notes`, `POST /api/ops/v1/bank-statements`, `POST /v1/billing/razorpay` (SlotSense's own account), `GET|POST /api/v1/support/tickets`, `POST /api/ops/v1/business/costs`, `POST /api/patient/v1/embed/refusals`, `GET /api/v1/tenant/usage/events/{usage_event_id}`.
### Contradictions and decisions
- BACKLOG-INTERNAL: logo limits E03-S10-AC2 (3 MB; PNG, JPEG, SVG) versus E05-S06-AC4 (512 KB; PNG, SVG); frontend LLD says 200 KB raster. One shared upload endpoint; product owner to pick one (task E03-S10-T03 waits).
- E02-S09-AC1 hashes each audit row at write time; data LLD 5.7 seals rows 1-3 minutes later in a job (tasks follow the LLD; backlog wording to align or LLD to change).
- Paise versus micros: E05-S07-AC1 unit cost in paise and E05-S04-AC1 overage rates in paise versus LLD `cost_micros`, `overage_price_micros`.
- E05-S07-AC4 daily usage totals versus data `usage_aggregates` monthly and backend 8.5 hourly roll-up.
- E05-S07-AC2 unique on meter and source key versus LLD key including `occurred_at`.
- E03-S01: Meta Embedded Signup runs Meta's script in the browser, breaking ADR-221 (no third-party scripts); needs an architect-approved CSP exception limited to `/settings/channels`.
- E01-S01: revision 0011 split by story (R0 revision holds only branches); review to confirm against data 4.6.
- E03-S07-AC6: SameSite=Lax cookie is not sent in a third-party iframe; OTP and payment open a top-level tab, chat uses the token header (BE-24). Browser behaviour Not verified.
- Cross-part cycles avoided: E01-S01 depends only on P2-S02, P2-S04, P2-S05; E05-S07 and E02-S08 do not depend on P6-S07 or P7-S09.
### Depend on access or data we do not have
- E05-S01-AC2 and E03-S09-AC5 (Meta billing-currency field, analytics endpoint); E05-S09-AC4 (IRP sandbox); E05-S07-AC5 (real provider bills); Proposed thresholds E01-S08-AC2, E01-S10-AC3, E02-S09-AC6.

## t5 (E13-E17): 339 tasks, 1,507 h, validator clean (full name list in tracker\src_t5\gaps.py)
### Names not yet in the LLD (summary)
- Tables: `platform.drug_master` (source and licence Not verified), `teleconsult_events`.
- Columns and values: `queue_tokens.started_by_role` + per-visit update and ETA fields; `doctors.roster_role`, `doctors.video_follow_up_window_days`; `doctor_delays` reason `break`; `display_devices.rooms`; `prediction_models.kind = opd_eta`; `fact_opd_visits.scheduled_start`; `branch_departments.is_sensitive`; minute offsets in `reminders.type`; consent purposes `waitlist_offers`, `video_recording`; `no_show_scores.reason_codes`; `reminders.patient_action` values; `slot_holds.kind = overbook`; index `ix_appointments_tenant_outcome`; `doctor_schedules.overbook_limit`; prescription version and signature columns; `partner_pharmacies.source`; `reports.ordering_doctor_id`; `notifications.staff_user_id`; `family_links.document_scope, access_expires_at`; `prescription_lines.guard_override_reason`; `journey_flags.kind, source, model_version`; `journeys.med_reminder_times`; `ck_journey_templates_targets`.
- 16 endpoint groups (queue start/priority/transfer/pause, display pairing and stream, ETA accuracy, KPI 22 corrections, call outcomes, drug search, pharmacy shares, report discuss, delegations, letterhead upload, hold rules, partner pharmacies, teleconsult admit/events/no-show/reschedule/refund, doctor teleconsult settings, journey rules); problem codes `QUEUE_PAUSED`, `OVERBOOKING_DISABLED`, `RESPONSE_TARGETS_REQUIRED`, `IDENTIFIERS_REQUIRED`; events `his.consult_started`, `his.prescription.requested`; jobs `noshow.call_list`, `teleconsult.health_watch`; routes `/queue/eta-accuracy`, `/analytics/kpi22`; doc `docs/api/patient-api.md`.
### Backlog-internal problems (product owner)
- HIS hold timeout: E13-S06-AC4, E14-S02-AC7, E17-S04-AC5 say 10 s; E04-S04-AC3 and LLD 10.8 say 8 s per call, 2 attempts.
- "Tenant's or chain's rows" (E13-S07-AC3, E14-S08-AC1): a chain is one tenant (ADR-204); reword.
- Automatic model activation (E13-S07-AC3, E14-S08-AC2) versus data LLD requiring `approved_by` (a person activates a model).
- KPI 22 formula (E13-S08-AC1) counts booked patients from scheduled time; LLD `fact_opd_visits` counts from arrival; quality coordinator to confirm.
- Display pairing direction (E13-S04-AC1: TV enters the code) versus frontend LLD 12.5 (admin enters it).
- 15-minute reminder offsets (E14-S01-AC1) versus the LLD's hours-only `reminders.type`.
- Double metering: purpose meters in E13-S10-AC1, E14-S10-AC1, E15-S12-AC1, E17-S09-AC1 overlap the per-message meter in E05-S07-AC1 and E03-S09-AC1 (risk of billing twice).
- Prescription amendment: E15-S02-AC4 versions versus LLD cancel and re-issue.
- Two audit names for one save: E14-S05-AC5 `risk.settings_update` versus E14-S09-AC3 `noshow.settings_update`.
- "Within 15 minutes" usage visibility (E13-S10-AC3, E14-S10-AC3, E17-S09-AC3) versus hourly roll-up.
- "Duty doctor" and staff SMS (E15-S07-AC2, E17-S07-AC2) have no home in the data LLD.
### Not automatable or blocked
- Screen-reader criteria need manual passes; E16-S03-AC1 needs real Android Chrome and iOS Safari; E16-S06-AC1, E15-S12-AC2 staging-only.
- E15-S09-AC2 needs 200 de-identified dictations (source unnamed); E15-S09-AC1 depends on Vertex terms for clinical documentation; E15-S05-AC3 Meta template to a non-opted-in pharmacy; E15-S06-AC2 vendor PACS view-only links.
### LLD inconsistency spotted
- LLD 11.2 `PRESIGNED_URL_TTL_SECONDS` = 60 and patient API 7.4 says 60 s; P8-S05-AC1 says 5 minutes.

## From the frontend/HLD/security reviewer: backlog-internal problems
- `entitlement_missing` (E03-S10-AC4, E10-S06-AC3) and `feature_not_in_plan` name the same condition: use `feature_not_in_plan`.
- `entitlement_limit_reached` (E04-S01-AC2) and `plan_limit_reached` 409 (P2-S07-AC4, E01-S02-AC3) name the same condition: use `plan_limit_reached`. (Also E06-S02-AC4 `family_limit_reached`, see t3.)
- E03-S07-AC4 counts 5 OTPs per 15 minutes; P8-S03-AC2 says at most 5 per hour.
- E08-S02-AC4 locks ABHA OTPs for 30 minutes; P8-S03-AC2 says one policy for every patient OTP (15 minutes). Note: ABHA OTPs are ABDM's own, so ABDM's limits may apply; decide and say so.
- E14-S02-AC7 HIS hold 10 s versus E04-S04-AC3 8 s x 2 (same as t5).

## t1 (P1-P8): 497 tasks, 2,482 h, validator clean
- Names not in the LLD: tables `idp_group_mappings`, `platform.ai_price_versions`; columns `platform.tenants.is_canary`, approval columns on `channel_routes`; endpoints `POST /api/ops/v1/tenants/{id}/terminate`, `/api/ops/v1/tenants/{id}/channel-routes` (+ `/approve`), `POST /api/ops/v1/tenants/{id}/replays`, `GET /api/ops/v1/replays/{id}`, `POST /api/v1/staff/{id}/mfa-reset`, `GET /api/v1/reports/mfa-coverage`, `POST /api/v1/staff/{id}/invitations/resend`, `GET|DELETE /api/v1/staff/{id}/sessions`, `POST /api/v1/operator-grants/{id}/approve-write`, `GET /api/v1/integration/inbox-failures`, `POST /api/patient/v1/csp-reports`; screens `/compliance/mfa`, `/settings/ai`, staff "Service status", `apps/ops/app/tenants/[id]/replays`; problem codes `TENANT_SLUG_TAKEN`, `INVALID_TENANT_TRANSITION`, `TENANT_CONTEXT_MISSING`, `PLAN_LIMIT_REACHED`; reasons and events `missing_tenant` (LLD says `tenant_inactive`), `rejected_schema`, `idp_disabled`, `incident.possible_breach_flagged`, `security.ops_route_on_staff_origin`.
- Tables pulled into R0 (data LLD schedules them in p003, p004 or 0022): `platform_audit_log`, `platform_outbox_events`, `unrouted_webhooks`, `job_runs`, `plans`, `features`, `plan_features`, `tenant_entitlements`, `prompt_versions`, `prompt_rollouts`, `tenant_identifier_patterns` (data 4.6 revision grouping to follow).
- Cross-part cycles: t1 broke its side with ports (P4-S07 ConsentChecker and channel adapter ports; P8-S04, P8-S05, P8-S06 dependencies narrowed). 44 cycle edges remain among parts t2-t6 (E08-S04/E13-S01, E03-S04/E06-S07, E07-S01/E10-S01 and others).
- Gaps: no DB task in t2-t6 creates `teleconsults` (E16 in t5 should). Overlaps to dedupe: P4-S07-AC1 with E03-S06; P8-S04 with E03-S07 (P8-S04 builds the web-chat adapter, E03-S07 reuses it); P8-S05 front end with E15-S04-T04; P7-S06 with E08-S08.
