# Renames for the task update pass (task name -> LLD name)

## From the frontend gap fill (routes)
- E18-S06-T05 `apps/web/app/(staff)/reports/pre7/page.tsx` -> route `/feedback/pre7` (`/reports` is the lab and radiology list).
- P5-S08-T06 "Service status" view -> route `/service-status`.
- E02-S10-T06 "under `(staff)/compliance/`" -> routes `/compliance/dpa` and `/compliance/sub-processors`.
- E02-S11-T06 -> route `/compliance/privacy-shield`.
- E13-S04-T05 "pairing code entry page" -> the unpaired state of `/queue/display/[screenId]` (no separate route).
- P3-S08-T07 "staff-console approval card for write scope" -> a card on `/compliance/audit`.
- E12-S08-T04 `apps/patient /referral/[partnerToken]` -> `apps/patient/app/[lang]/referral/[partnerToken]/page.tsx`.
- Patient page paths that omit `[lang]` -> `apps/patient/app/[lang]/<route>`: E09-S03-T04, E03-S05-T04, E18-S02-T06 (two paths), E02-S03-T04, E15-S04-T05, E15-S05-T04, E15-S06-T06, E18-S08-T04, E03-S07-T04, E15-S08-T05, E02-S04-T05, E20-S03-T03, E15-S02-T06, E16-S03-T04, E16-S07-T04.
- Confirmed unchanged: E12-S05-T05 wallboard = Supervisor tab of `/contact-centre`; E05-S10-T07 collections = tab in ops `/invoices`.

## From the data gap fill (tables, columns, values, meters)
- `calls`: `caller_number_hash` -> `remote_number_bidx`; `caller_number_ct` -> `remote_number_ct`; `did` -> `did_number`; there is no `from_number`.
- `callbacks`: `caller_number_hash`, `caller_number_ct` -> `remote_number_bidx`, `remote_number_ct` (+ `remote_number_last4`).
- `fee_schedules`: `effective_from_at`, `effective_to_at` -> `effective_from`, `effective_to` (dates in the branch time zone).
- HIS ids: `doctors|doctor_departments|doctor_schedules.his_ref` -> `connector_mappings.external_code` (entity doctor, department, schedule); `his_content_hash` -> `connector_mappings.content_hash`. `external_id` on branches/doctors/doctor_schedules (E05-S02 import): check data 3 (doctors have an import id unique key).
- `department_payment_rules` -> `branch_departments.pay_to_confirm` + `payment_hold_minutes`.
- `platform.ai_price_versions` -> `platform.provider_rate_cards`.
- `survey_responses.removed_at|removed_reason|removed_by` -> `survey_response_exclusions.created_at|reason|excluded_by`.
- `prescription_lines.guard_override_reason` -> `guard_override_reason_ct` (encrypted).
- Identifier kinds: `his_uhid` -> `uhid`; `mobile` is not an identifier (use `patients.phone_ct|phone_bidx|phone_last4`).
- Consent purpose `health_services` -> `booking_and_reminders` given by a guardian (`actor_kind = 'guardian'`, `on_behalf_of_minor = true`).
- `family_links.released_at` and status `released` removed: a claimed dependant's link ends `revoked` (reason `claimed` in the audit).
- Meters: `whatsapp.utility.*` and `documents.delivered` -> `meter.whatsapp_message` with `attributes.purpose`; `sms.reminder|sms.journey` -> `meter.sms_segment` with purpose; `documents.storage_mb` -> `meter.document_storage_mb`; `video.minutes` -> `meter.video_minute`; `ai_conversation` -> `meter.ai_conversation`; `ai.staff_answer|ai.document_read` -> `meter.ai_token` with purpose. Meter codes from t2/t3 (`meter.his_connector_*`, `meter.abha_*`, `meter.scan_share_token`, `meter.voice_ai_minute`, `meter.call_minute`, `meter.staff_seat`): see the meter catalogue in data 3 (`features` rows).
- Duty doctor -> setting `alerts.on_call_doctor_staff_user_id`; staff work mobile -> `staff_users.work_phone` (+ `work_phone_verified_at`).
- Daily usage totals -> derived from `usage_rollups` (hourly ledger on IST hours).
- Tenant status `terminated` -> `offboarding`, then `closed`.
- `fact_enquiries` "booked" -> `converted`; KPI 23 times -> `reports.diagnostic_wait_started_at`, `diagnostic_wait_basis`, `encounter_class`.
- Waitlist: setting `waitlist.confirm_hold_minutes`; offer states `accepted`, `confirmed`, `lapsed`; hold release reason `confirm_lapsed`.
- New tables now defined: `provider_rate_cards`, `usage_rollups`, `mrr_snapshots`, `tenant_assignments`, `drug_master`, `code_system_versions`, `code_system_concepts`, `idp_group_mappings`, `channel_opt_outs`, `knowledge_questions`, `teleconsult_events`, `survey_response_exclusions`, `complaint_tag_agreement`, `analytics.fact_enquiries`; view `inbox_items`. `teleconsults` exists (revision 0024).

## From the backend gap fill (endpoints, codes, jobs, settings, meters)
- Endpoints: `PATCH /api/ops/v1/tenants` -> `PATCH /api/ops/v1/tenants/{tenant_id}`; `PATCH /api/v1/idp-connections` -> `PATCH /api/v1/idp-connections/{idp_id}`; `PATCH /v1/settings` -> `PATCH /api/v1/settings`; WAF rule `/api/auth/*` (P1-S04-T02) -> `/api/v1/auth/*`; `POST /branches/{id}/go-live/approve` -> `POST /branches/{branch_id}/activate` (one transition for E05-S03 and E01-S02); `POST /api/patient/v1/uploads/current` -> `/api/patient/v1/uploads/current/presign` + `/uploads/current/complete`; `DELETE /api/patient/v1/delegations` -> `DELETE /api/patient/v1/delegations/{link_id}`; `DELETE /analytics/export-schedules` -> `.../{schedule_id}`; `DELETE /result-hold-rules` -> `.../{rule_id}`; `GET /analytics/metrics/nabh_kpi22` -> `GET /analytics/metrics/{metric_key}` with key `nabh_kpi22`; `GET /reports/mfa-coverage` -> `GET /api/v1/compliance/mfa-coverage`; `GET /reports/pre7` and `/reports/pre7/export` -> `GET /api/v1/feedback/reports/pre7` and `/feedback/reports/pre7/export`.
- Problem codes: `ENTITLEMENT_REQUIRED` -> `FEATURE_NOT_IN_PLAN`; `ENTITLEMENT_LIMIT_REACHED` -> `PLAN_LIMIT_REACHED`; `REAUTH_REQUIRED` -> `STEP_UP_REQUIRED`; `UPSTREAM_UNAVAILABLE` -> `PROVIDER_UNAVAILABLE`; 403 `FORBIDDEN` reason `second_approver_required` (E09-S01-T02, E10-S12-T03) -> `SEGREGATION_OF_DUTIES`; `FAMILY_LIMIT_REACHED` -> `PLAN_LIMIT_REACHED` with reason `family_members`. New codes: `METHOD_NOT_ALLOWED` 405, `QUEUE_PAUSED` 409, `RESPONSE_TARGETS_REQUIRED` 422.
- Environment: `LOCAL_LOGIN_ENABLED` -> `LEGACY_PASSWORD_LOGIN` (old endpoint returns 410 `LEGACY_LOGIN_DISABLED`, not 404).
- Jobs: `audit.seal_and_anchor` -> `audit.chain` (sealer, every minute) + `audit.anchor` (daily 00:30 IST).
- Meters (final, data catalogue wins): `meter.whatsapp_message` and `meter.sms_segment` with `attributes.purpose`; `meter.video_minute`; `meter.document_storage_mb`; `meter.ai_conversation`; AI staff answers and document reads -> `meter.ai_token` with `attributes.purpose`.
- Limits: `Entitlements.limit('facilities')` -> `limit.branches`.
- Settings keys: `profiles.rating_summaries` -> `ratings.public_summaries`; on-call doctor -> `alerts.on_call_doctor_staff_user_id`; waitlist confirm window -> `waitlist.confirm_hold_minutes`.
- Permission for model activation: `models.activate` (endpoints under `/api/v1/prediction-models`). Prescription correction: `POST /api/v1/prescriptions/{id}/cancel` then re-issue.
- Presigned URLs (including sync-run error reports) last 5 minutes (`PRESIGNED_URL_TTL_SECONDS` = 300), never 60 s.
- Display pairing (E13-S04-T02): device `POST /display-devices/pair` -> `POST /api/v1/display-devices/{device_id}/pairing-codes` (TV gets the 6-digit code, no session); admin step -> `POST /api/v1/display-devices/{device_id}/pair`; admin creates the screen with `POST /api/v1/display-devices`; `GET /queue/display` answers 401 until paired.
- Settings keys now in both catalogues (backend 11.5 = data settings_doc): `queue.delay_alert_minutes`, `queue.update_cap`, `queue.update_position`, `queue.update_eta_shift_minutes`, `waitlist.min_notice_minutes`, `waitlist.max_active_entries`, `teleconsult.doctor_join_grace_minutes`, `teleconsult.patient_join_grace_minutes`, `teleconsult.rejoin_minutes`, `estimates.validity_days` (default 7), `contact_centre.attribution_window_days`, `voice.transfer_number`. Use these exact keys.
