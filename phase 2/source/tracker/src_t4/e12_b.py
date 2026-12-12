"""E12 S07-S12: enquiry-to-revenue, referrals, AI drafts, evaluation gate, call metering, settings."""

from common import (A11Y, A11Y_R2, SR, AIE, AUDIT, BE, COMP, DBE, FEN, PO, RLS, SECE, UI, XT, ep, evn, finding, job,
                    judgement, needs_doc, new_col, new_ep, new_other, new_route, new_table, story, tb)


def build() -> None:
    s07()
    s08()
    s09()
    s10()
    s11()
    s12()


def s07() -> None:
    s = story("E12-S07")
    s.task("DB", DBE, 6, "Create the hourly enquiry funnel roll-up table",
           f"{tb('fact_enquiries')} in schema `analytics` as data LLD 3.16 specifies (creating the schema if E22 has "
           f"not yet): tenant-local day, source, service type (OPD, surgery, health-check package), branch, counts "
           f"of enquiries, contacted, qualified and converted, collected revenue and pending revenue in paise; "
           f"unique cell key for upserts; an RLS table like {tb('kpi_daily')}. Reversible. {RLS}. Done when: AC1, "
           f"AC2 and AC5 have storage and a 50,000-enquiry month reads in under 3 s in an `EXPLAIN ANALYZE` check.",
           acs=[1, 2, 5], deps=["P2-S04-T05", "P2-S10-T01"])
    s.task("BE", BE, 6, "Refresh enquiry funnel aggregates hourly from payments recorded in SlotSense",
           f"In {job('kpi.refresh')}: hourly per tenant, roll {tb('enquiries')}, {tb('enquiry_links')} and "
           f"appointments into the funnel table; collected revenue is `enquiries.billed_amount_paise`: the "
           f"converted booking's payments recorded in SlotSense (E19 gateway captures, and cash or card taken on "
           f"the HIS and recorded with its HIS receipt number) minus processed refunds; a converted enquiry with no "
           f"payment recorded yet shows its revenue as `pending` and adds nothing to collected revenue. Done when: "
           f"AC1, AC2 and AC5 pass in `apps/backend/tests/integration/analytics/test_enquiry_funnel.py`.",
           acs=[1, 2, 5], deps=["T01", "E12-S06-T03", "E19-S03-T02", "E19-S05-T02"])
    s.task("BE", BE, 4, "Serve the funnel by branch scope and export aggregates only, audited",
           f"Metric `enquiry_funnel` on {ep('GET', '/analytics/metrics/{metric_key}')}: chain leadership sees all "
           f"branches, a branch admin only their branch (scope from memberships); "
           f"{ep('POST', '/analytics/exports')} produces CSV with aggregates only (no names or phone numbers) and "
           f"writes an audit row. Done when: AC3 and AC4 pass in "
           f"`apps/backend/tests/integration/analytics/test_enquiry_funnel_access.py`.",
           acs=[3, 4], deps=["T02", "P3-S05-T02", "E02-S09-T01"])
    s.task("FE", UI, 6, "Build the enquiry funnel report with pending revenue and CSV export",
           f"Enquiry funnel view in `/analytics`: enquiries, contacted, qualified, converted (booked) and collected "
           f"revenue in rupees by source, service type and branch; `Pending` revenue labelled in text; 'as of' "
           f"refresh time; export button. {A11Y_R2}. Done when: AC1, AC2, AC3 and AC4 pass in "
           f"`apps/web/tests/e2e/enquiry-funnel.spec.ts`.",
           acs=[1, 2, 3, 4], deps=["T03"])
    s.task("SEC", SECE, 2, "Review funnel scoping and export content",
           "Verifies CTL-19 (tenant-safe analytics and branch scope), CTL-42 (aggregates only) and CTL-57 (export "
           "audit). Done when: AC3 and AC4 are confirmed.",
           acs=[3, 4], deps=["T03"])
    s.qa(6, "Automate AC1-AC5: funnel stages and collected revenue from seeded gateway and HIS-receipt payments, "
         "a converted enquiry without payment shown as pending and kept out of collected revenue, scope by role, "
         "aggregate-only export with audit, and the 3 s read on 50,000 enquiries. Done when: all five pass.")


def s08() -> None:
    s = story("E12-S08")
    judgement("E12-S08", "Issuing and revoking the signed partner link is folded into E12-S08-T02 (estimate raised "
              "to 12 h) through `PATCH /api/v1/referral-partners/{partner_id}`, instead of a new task.")
    s.task("DB", DBE, 4, "Create the referral tables with signed-link and consent fields and no commission fields",
           f"Revision creating {tb('referral_partners')} and {tb('referrals')} as data LLD 3.11 specifies (no other "
           f"part's task creates them), including `link_token_hash`, `link_issued_at` and `link_revoked_at` on "
           f"partners and `enquiry_id`, `consent_requested_at` and `consent_deadline_at` on referrals. A schema test "
           f"`apps/backend/tests/unit/engagement/test_no_referral_commission.py` fails if any column named like "
           f"commission, fee share or payout appears on referral tables. Reversible. {RLS}. Done when: AC1, AC2 "
           f"and AC5 have storage and the schema test passes.",
           acs=[1, 2, 5], deps=["E12-S06-T01", "E02-S02-T01", "E15-S01-T01", "P2-S04-T05", "P2-S10-T01"])
    s.task("BE", BE, 12, "Accept partner referrals through signed, revocable links with consent before any update",
           f"Staff issue, reissue and revoke a partner's signed referral link through "
           f"{ep('PATCH', '/referral-partners/{partner_id}')} (a reissue writes a new `link_token_hash` and clears "
           f"`link_revoked_at`). {ep('POST', '/referrals', 'patient')} on the tenant host takes the token: a revoked "
           f"or altered link gets 404 `NOT_FOUND` (backlog `not_found`) and nothing is stored; otherwise patient "
           f"name, date of birth, phone, reason (encrypted) and a letter through a scanned presigned upload create a "
           f"referral enquiry with source `partner referral`, the referrer identified from the link and the council "
           f"registration taken from the partner record, never typed on the form. The patient gets an approved "
           f"WhatsApp consent request recorded in {tb('consent_records')}; without consent in 48 hours nothing is "
           f"shared and the referral stays staff-only; after consent and booking the referrer gets only "
           f"`appointment booked` with the date. More than 10 submissions in 10 minutes from one IP get 429 "
           f"`RATE_LIMITED`; a filled honeypot field is dropped silently. Done when: AC1, AC2, AC3 and AC6 pass in "
           f"`apps/backend/tests/integration/engagement/test_partner_referrals.py`, including revoked and altered "
           f"links.",
           acs=[1, 2, 3, 6], deps=["T01", "E12-S06-T02", "P8-S01-T02", "E02-S02-T03", "P2-S08-T02", "P7-S10-T05"])
    s.task("BE", BE, 4, "Route inter-branch referrals to the receiving branch's queue",
           f"{ep('POST', '/referrals')} by staff to another branch of the same tenant creates the referral with "
           f"source `inter-branch`, visible in the receiving branch's queue; {ep('PATCH', '/referrals/{referral_id}')} "
           f"updates status and outcome. Done when: AC4 passes in "
           f"`apps/backend/tests/integration/engagement/test_interbranch_referrals.py`.",
           acs=[4], deps=["T01", "E12-S06-T02"])
    s.task("FE", UI, 8, "Build the public referral form and the staff referrals list",
           f"`apps/patient/app/[lang]/referral/[partnerToken]/page.tsx` with a letter upload, a not-found page for "
           f"revoked or altered links, and a honeypot field hidden from people and assistive technology; "
           f"`/contact-centre/referrals` for staff with source, consent state, status and link issue or revoke for "
           f"partners. {A11Y_R2}. Done when: AC1, AC4 and AC6 pass in `apps/patient/tests/e2e/referral-form.spec.ts` "
           f"and `apps/web/tests/e2e/referrals.spec.ts`.",
           acs=[1, 4, 6], deps=["T02", "T03"])
    s.task("SEC", SECE, 4, "Test the public referral form against abuse and data exposure",
           "Tests for rate limits, honeypot, oversized or malicious letters, revoked, altered and guessed link tokens, replay, and the "
           "referrer update content; verifies CTL-02, CTL-26, CTL-55, CTL-21 and CTL-44. Done when: AC1, AC2, AC3 "
           "and AC6 hold under the tests.",
           acs=[1, 2, 3, 6], deps=["T02"])
    s.task("SEC", COMP, 2, "Check referrals against the NMC ban on referral commissions",
           "Confirm the data model and APIs carry no commission, fee-share or payout data, and that referrer updates "
           "hold no clinical details, against NMC rules cited in the story notes. Done when: AC3 and AC5 are signed "
           "off.",
           acs=[3, 5], deps=["T01", "T02"])
    needs_doc("E12-S08")
    s.task("DOC", BE, 2, "Document the public referral endpoint and the partner link",
           "Patient OpenAPI entry for the referral form, rate limits and consent behaviour in "
           "`docs/api/patient-api.md`. Done when: AC1 and AC6 behaviour is documented.",
           acs=[1, 6], deps=["T02"])
    s.qa(8, "Automate AC1-AC6: form submission through a signed partner link with the letter and consent request, "
         "404 with nothing stored for a revoked or altered link, the 48-hour no-consent case, referrer told only "
         "`appointment booked` with date, inter-branch routing, the no-commission schema test, and the 429 and "
         "honeypot cases. Done when: all six pass.")


def s09() -> None:
    s = story("E12-S09")
    s.task("AI", AIE, 6, "Draft summaries, intent tags and quality scores for calls and chats",
           f"Extend the `interaction_summary` task (E11-S08) to chats and staff calls: Presidio masks names, phone "
           f"numbers and identifiers before the model and placeholders are restored only in the stored encrypted "
           f"draft; emergency filter before, grounding after (a date, time or amount not in the transcript or tool "
           f"results rejects the draft and sets `needs_manual_summary`); intent tags only from the tenant's tag "
           f"list; quality score 0-100; saved as `draft` labelled `AI draft` in {tb('interaction_summaries')}. Done "
           f"when: AC1, AC2 and AC5 pass in `apps/backend/tests/unit/assistant/test_interaction_summary.py`.",
           acs=[1, 2, 5], deps=["E11-S08-T03", "E10-S02-T05"])
    s.task("BE", BE, 6, "Let supervisors confirm or correct drafts and report only confirmed values",
           f"{ep('PATCH', '/interaction-summaries/{summary_id}')} "
           f"(If-Match) stores the confirmed version with `reviewed_by`, posts the correction to Langfuse as a "
           f"score, and sets status `confirmed`, or `corrected` when the supervisor edited it; report queries and agent performance views read only confirmed "
           f"rows, so a draft quality score is never used. Done when: AC3 and AC4 pass in "
           f"`apps/backend/tests/integration/channels/test_summary_review.py`.",
           acs=[3, 4], deps=["T01"])
    s.task("FE", UI, 6, "Build the supervisor review panel for AI drafts",
           f"Panel in `/contact-centre` and `/inbox/[conversationId]`: `AI draft` label, editable summary, tags "
           f"from the tenant list, score with confirm, and the `Needs manual summary` state. {A11Y_R2}. Done when: AC1, "
           f"AC2, AC3 and AC4 pass in `apps/web/tests/e2e/summary-review.spec.ts`.",
           acs=[1, 2, 3, 4], deps=["T02"])
    s.task("SEC", SECE, 3, "Review masking and confirmation of AI drafts",
           "Verifies CTL-46 and CTL-54 (masking before the model and traces), CTL-49 (only confirmed values reach "
           "reports) and CTL-38 (drafts encrypted). Done when: AC4 and AC5 are confirmed.",
           acs=[4, 5], deps=["T01", "T02"])
    s.qa(8, "Automate AC1-AC5: drafts with both guards and the label, rejection to manual summary, supervisor "
         "confirmation with Langfuse score, unconfirmed scores excluded from reports, and masking before the model. "
         "Done when: all five pass.")


def s10() -> None:
    s = story("E12-S10")
    s.task("AI", AIE, 8, "Build the labelled transcript set and gate summary and tagging changes on it",
           f"At least 100 synthetic or de-identified transcripts in English and Hindi with reference summaries and "
           f"tags (repository fixtures plus approved {tb('eval_cases')} rows of suites `summaries` and "
           f"`intent_tags`); the CI gate requires intent-tag macro F1 at least 0.85, zero summaries with unsupported "
           f"dates, times or amounts, and results no worse than the current version. Done when: AC1 passes in CI "
           f"with a seeded regression blocked.",
           acs=[1], deps=["E12-S09-T01", "P6-S06-T01", "P6-S06-T02"])
    s.task("AI", AIE, 4, "Let a reviewer promote corrected cases monthly, never automatically",
           f"Monthly review list of de-identified supervisor corrections for the two suites; promotion through the "
           f"reviewer action built in E10-S10, audited as `eval.case_promote`. Done when: AC2 passes in "
           f"`apps/backend/tests/integration/assistant/test_summary_case_promotion.py`.",
           acs=[2], deps=["T01", "E10-S10-T03"])
    s.task("AI", AIE, 3, "Roll out summary prompt versions to a pilot tenant first with per-tenant rollback",
           f"Rollout policy for the `interaction_summary` prompt key in {tb('prompt_rollouts')}: canary tenant "
           f"first, per-tenant rollback. Done when: AC3 passes in "
           f"`apps/backend/tests/integration/assistant/test_summary_rollout.py`.",
           acs=[3], deps=["T01", "P6-S05-T02", "P6-S05-T03"])
    s.task("SEC", SECE, 2, "Confirm the summary gate and de-identification of promoted cases",
           "Verifies CTL-51 (gate enforced in CI and rollout) and CTL-46 (promoted cases de-identified). Done when: "
           "AC1 and AC2 are confirmed.",
           acs=[1, 2], deps=["T01", "T02"])
    s.qa(4, "Automate AC1-AC3: gate self-test with F1 and unsupported-fact checks, reviewer-only promotion, and "
         "pilot rollout with rollback. Done when: all three pass.")


def s11() -> None:
    s = story("E12-S11")
    s.task("DB", DBE, 2, "Seed call-minute and staff-seat meters",
           f"Platform migration adding the `meter.call_minute` and `meter.staff_seat` rows to {tb('features')} as "
           f"the data LLD 3.2 meter catalogue lists them, with price-book terms (seat price zero, information only). "
           f"Reversible. Done when: AC1 and AC3 can be rated.",
           acs=[1, 3], deps=["E05-S04-T01", "P2-S07-T01"])
    s.task("BE", BE, 6, "Meter call minutes from the provider's call-end record exactly once",
           f"On the provider call-end record from the webhook inbox: minutes rounded up per call to "
           f"{tb('usage_events')} as `meter.call_minute` with the provider call id as idempotency key, so a repeated record adds nothing. "
           f"Done when: AC1 and AC2 pass in `apps/backend/tests/integration/platform/test_call_minutes.py` (4 min "
           f"20 s gives 5; duplicate record).",
           acs=[1, 2], deps=["T01", "E12-S02-T02", "E05-S07-T02"])
    s.task("BE", BE, 3, "Show staff seat counts on the invoice preview without a charge",
           "The E05-S09 invoice preview lists seat counts per facility for information with no seat line amount. "
           "Done when: AC3 passes in `apps/backend/tests/integration/platform/test_invoice_preview_seats.py`.",
           acs=[3], deps=["T01", "E05-S09-T04"])
    s.task("BE", BE, 4, "Reconcile call minutes with the provider's monthly CDR export",
           f"Add staff-line minutes to the telephony comparison in {job('usage.reconcile_providers')}; a difference "
           f"above 1% opens a reconciliation task. Done when: AC4 passes in "
           f"`apps/backend/tests/integration/platform/test_call_cdr_reconcile.py`.",
           acs=[4], deps=["T02", "E11-S09-T04"])
    s.task("SEC", SECE, 2, "Review call-minute metering for idempotency",
           "Verifies CTL-24 (one usage event per provider call id under redelivery) and CTL-19. Done when: AC1 and "
           "AC2 are confirmed.",
           acs=[1, 2], deps=["T02"])
    s.qa(6, "Automate AC1-AC4: rounding, duplicate records, seat counts without charge, and the 1% reconciliation "
         "rule. Done when: all four pass.")


def s12() -> None:
    s = story("E12-S12")
    s.task("DB", DBE, 4, "Add queue priority, skills and routing rules and the contact-centre lists",
           f"Expand revision: `priority` and "
           f"`required_skills` (data LLD 3.7) on {tb('work_queues')}, "
           f"a validated schema for `hours_doc` (hours, after-hours message key, time-of-day routing to the voice "
           f"agent or voicemail); `contact_centre` lists (enquiry sources, lost reasons, dispositions) in "
           f"`settings_doc` of {tb('clinic_settings')}; {tb('referral_partners')} keeps `status` for deactivation "
           f"and its foreign keys block deletion while referrals exist. Reversible. {RLS}. Done when: AC1, AC2 and "
           f"AC3 have storage.",
           acs=[1, 2, 3], deps=["E12-S01-T01", "E12-S08-T01"])
    s.task("BE", BE, 6, "Manage queues and route by skill, priority, waiting time and time of day",
           f"{ep('GET', '/work-queues')}, "
           f"{ep('POST', '/work-queues')} and "
           f"{ep('PATCH', '/work-queues/{queue_id}')}; routing sends items to "
           f"agents with the skill by priority then waiting time, and out-of-hours items get the queue's message; a "
           f"time-of-day rule after 20:00 sends calls to the voice agent when the tenant has `F11`, otherwise to "
           f"voicemail and a callback task. Audit action `settings.contact_centre.updated` {AUDIT}. Done when: AC1, "
           f"AC2 and AC4 pass in `apps/backend/tests/integration/channels/test_queue_settings.py`.",
           acs=[1, 2, 4], deps=["T01", "E12-S01-T02", "E11-S01-T02"])
    s.task("BE", BE, 3, "Manage referral partners that can be deactivated but not deleted while in use",
           f"{ep('GET', '/referral-partners')}, "
           f"{ep('POST', '/referral-partners')} "
           f"and {ep('PATCH', '/referral-partners/{partner_id}')}; "
           f"delete of a referenced partner returns 409 `CONFLICT`; every change audited as "
           f"`settings.contact_centre.updated`. Done when: AC3 and AC4 pass in "
           f"`apps/backend/tests/integration/engagement/test_referral_partners.py`.",
           acs=[3, 4], deps=["T01", "E12-S08-T01"])
    s.task("FE", FEN, 3, "Add queue, list and partner calls to the staff API client",
           "Zod schemas and calls for queues, contact-centre lists and partners; If-Match and 409 handling. Done "
           "when: AC1 and AC3 are covered in `apps/web/tests/unit/contact-centre-settings-api.test.ts`.",
           acs=[1, 3], deps=["T02", "T03"])
    s.task("FE", UI, 8, "Build the contact-centre settings page",
           f"`/settings/contact-centre` in `apps/web`: "
           f"queues with skills, hours, response targets and priority, time-of-day routing, enquiry sources, lost "
           f"reasons, dispositions and referral partners with deactivate. {A11Y_R2}. Done when: AC1, AC2, AC3 and AC5 "
           f"pass in `apps/web/tests/e2e/contact-centre-settings.spec.ts`.",
           acs=[1, 2, 3, 5], deps=["T04"])
    s.task("SEC", SECE, 2, "Review contact-centre settings access and audit",
           "Verifies CTL-15 (only supervisors and admins change settings) and CTL-57 (every change audited). Done "
           "when: AC4 is confirmed.",
           acs=[4], deps=["T02", "T03"])
    needs_doc("E12-S12")
    s.task("DOC", PO, 2, "Document the contact-centre tenant settings",
           "Admin guide `docs/product/tenant-settings/contact-centre.md`: queues, skills, hours, targets, routing "
           "after hours, lists and partners. Done when: AC1-AC3 setup is described.",
           acs=[1, 2, 3], deps=["T02", "T03"])
    s.qa(8, "Automate AC1-AC5: queue routing by skill, priority and wait with the after-hours message, 20:30 call "
         "to the voice agent or voicemail and callback, partner rules, audit rows, and Playwright with axe-core and "
         "en/hi, plus the NVDA and TalkBack manual pass recorded for the release. Done when: all five pass.")
