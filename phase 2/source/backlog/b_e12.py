"""E12 (F12): contact centre and enquiry desk."""

from b_common import LEADERSHIP, OPS, PLAN_HOSP, a11y, audit, iso, story

S = []

S.append(story(
    "E12-S01", "Work calls, WhatsApp, web chat and email from one inbox", "Call-centre agent",
    "one inbox where calls, WhatsApp chats, web chats and emails arrive in my queues",
    "I do not switch between tools and nothing is missed",
    "Must", "R2", 8, ["BE", "FE", "DB", "QA"], [], PLAN_HOSP,
    [
        ("queues `Appointments` and `Health checks` with skills, and an agent with the `Appointments` skill",
         "a WhatsApp handoff, a web chat, an email and a call event arrive for `Appointments`",
         "all four appear in the agent's inbox within 5 s, each with channel shown as icon plus text, waiting time and SLA timer"),
        ("an email to the tenant's enquiry address", "it is received",
         "it is threaded by message ID, attachments are malware-scanned and stored in S3 with SSE-KMS, and replies go out from the tenant's verified sender"),
        ("two agents open the same item", "both reply",
         "the item is assigned to whoever claimed it first; the second sees who owns it and cannot send"),
        ("the inbox with 500 open items", "it loads",
         "the first page of 50 renders in under 1 s at p95 and new items arrive by server push without reload"),
        iso("Call-centre agent", "an inbox item"),
        a11y("unified inbox"),
    ],
    "Builds on `handoff_tickets` (F12) and the E10 handoff inbox.",
))

S.append(story(
    "E12-S02", "Connect the telephony provider for click-to-call and screen pop", "Call-centre agent",
    "to call patients with one click and see who is calling before I answer",
    "I handle calls faster without a separate dialer",
    "Must", "R2", 8, ["BE", "FE", "INT", "SEC", "QA"], ["E12-S01"], PLAN_HOSP,
    [
        ("an inbound call on a tenant line", "the provider sends the ringing event to the webhook inbox",
         "the event is verified, deduplicated by provider call ID, and the agent's screen shows the matched account holder and family members, or `unknown caller`, within 2 s"),
        ("an agent clicks Call on a callback task", "the provider API is called",
         "the call is placed from the tenant's line with the agent's extension, and the call record links to the task"),
        ("the call ends", "the agent sets a disposition",
         "dispositions come from the tenant's list (for example `booked`, `information given`, `call back`, `not interested`), and the call cannot be closed without one"),
        ("the provider API times out or fails", "click-to-call is attempted",
         "the agent sees `Call could not be placed` with a retry option and the failure is counted; no duplicate call is placed on retry"),
        ("a webhook without a valid provider signature or from an IP outside the provider's list", "it arrives",
         "it is rejected with 401 and logged; for a provider that does not sign webhooks, a per-number secret in the webhook URL plus the provider's IP list is the check, and the telephony decision (DECISIONS-FOR-USER item 14) records which applies"),
    ],
    "Integrate the telephony vendor; do not build a dialer (Odisha RFP research). Not verified: which provider's CTI APIs support screen-pop events and signatures; chosen with E11's telephony decision.",
))

S.append(story(
    "E12-S03", "Record calls with notice and controlled playback", "Call-centre supervisor",
    "calls on the hospital's lines recorded with notice, kept for each queue's retention period and played back only by permitted staff",
    "we can review quality and resolve disputes lawfully",
    "Must", "R2", 5, ["BE", "FE", "DB", "SEC", "QA"], ["E12-S02"], PLAN_HOSP,
    [
        ("recording is on for a queue", "a call starts",
         "the caller hears the tenant's recording notice before the agent joins"),
        ("a call ends", "the provider makes the recording available",
         "it is copied to S3 in Mumbai with SSE-KMS under the tenant prefix within 15 minutes, and the provider copy is deleted where the provider allows"),
        ("a queue with 30-day retention", "a recording is 31 days old",
         "it is deleted by lifecycle rule unless on legal hold, and the deletion is logged"),
        ("an agent without `calls.recording.play`", "they try to play a recording",
         "the API returns 403 and the attempt is audited"),
        ("playback", "it starts", audit("calls.recording_played")),
    ],
    "Per-campaign retention and recording are in the Odisha RFP requirements (research notes).",
))

S.append(story(
    "E12-S04", "Call back missed and abandoned callers automatically", "Call-centre agent",
    "callback tasks created for missed, abandoned and no-answer transfer calls, scheduled within working hours",
    "no caller who gave up waiting is forgotten",
    "Must", "R2", 5, ["BE", "FE", "QA"], ["E12-S02"], PLAN_HOSP,
    [
        ("a caller hangs up after waiting 40 s in queue", "the abandoned event arrives",
         "a callback task is created with the caller's hashed number, queue and due time within 15 minutes inside working hours"),
        ("a missed call at 23:00 when working hours start at 08:00", "the task is created",
         "it is due at 08:00 and ordered by original call time"),
        ("a callback attempt is not answered", "the agent records `no answer`",
         "the task is rescheduled after 2 hours, up to 3 attempts, then closed as `unreachable` and a WhatsApp message offers booking"),
        ("the same caller has called 4 times", "tasks are created",
         "one open task exists per caller per queue, with the call count shown"),
    ],
))

S.append(story(
    "E12-S05", "Monitor queues and agents live", "Call-centre supervisor",
    "a live wallboard of queues and agents, with listen, whisper and barge where the provider supports them",
    "I can move staff to where patients are waiting",
    "Must", "R2", 8, ["BE", "FE", "INT", "QA"], ["E12-S01", "E12-S02"], PLAN_HOSP,
    [
        ("3 queues and 12 agents", "the wallboard is open",
         "it shows per queue the waiting count, longest wait, SLA percentage today and abandoned count, and per agent the state and time in state, updated within 5 s"),
        ("a queue's longest wait exceeds its target", "the threshold passes",
         "the queue is marked `over target` with text and icon and the supervisor is notified"),
        ("a supervisor reassigns a chat from one agent to another", "they confirm",
         "the chat moves with its history and the change is audited"),
        ("the provider supports listen, whisper and barge", "a supervisor selects Listen on a live call",
         "they hear the call without the caller hearing them, and the action is audited; when the provider does not support it the buttons are hidden; the provider adapter's capability flags decide, and QA tests Listen on the chosen provider's sandbox and the hidden path with a provider stub that reports no support"),
        a11y("wallboard"),
    ],
    "Not verified: listen, whisper and barge support in the chosen telephony provider's API.",
))

S.append(story(
    "E12-S06", "Track every enquiry from source to outcome", "Call-centre agent",
    "every enquiry recorded with its source, owner and status and linked to its calls, messages and resulting booking",
    "we follow up every lead and know where patients come from",
    "Must", "R2", 8, ["BE", "FE", "DB", "QA"], ["E12-S01"], PLAN_HOSP,
    [
        ("a WhatsApp message asking about knee replacement cost", "the agent creates an enquiry",
         "it records source (call, WhatsApp, web chat, email, walk-in, referral, campaign), service of interest, owner, status `new` and links the conversation"),
        ("an enquiry", "its status changes",
         "allowed states are `new`, `contacted`, `qualified`, `converted` and `lost` (data LLD); `converted` requires a linked booking and `lost` requires a reason from the tenant's list"),
        ("the person books an OPD visit within the attribution window", "the booking is created",
         "the enquiry moves to `converted` and links the appointment"),
        ("an enquiry for the same person and service is already open", "a new one is created",
         "the agent is shown the open enquiry and the new contact is attached to it instead"),
        ("enquiries", "they are listed",
         "they can be filtered by source, owner, status, service and date, with cursor pagination"),
        iso("Call-centre agent", "an enquiry"),
    ],
    "Proposed: attribution window 30 days from the latest enquiry to booking, set per tenant.",
))

S.append(story(
    "E12-S07", "Report enquiry-to-revenue by source", LEADERSHIP,
    "a funnel from enquiry to booking to collected revenue by source, service and branch",
    "we invest in the channels that bring patients",
    "Should", "R2", 8, ["BE", "FE", "DB", "QA"], ["E12-S06"], PLAN_HOSP,
    [
        ("enquiries linked to bookings, and payments recorded in SlotSense (E19 gateway payments, and cash or card taken on the HIS and recorded with its HIS receipt number, E19-S05-AC3)",
         "the report runs for last month",
         "it shows enquiries, contacted, qualified, converted (booked) and collected revenue in rupees (stored in paise) by source, service type (OPD, surgery, health-check package) and branch"),
        ("a converted enquiry whose booking has no payment recorded in SlotSense yet", "the report runs",
         "its revenue is shown as `pending` and is not added to collected revenue"),
        ("a chain leadership user", "they open the report",
         "they see all branches; a branch admin sees only their branch"),
        ("the report", "it is exported to CSV",
         "the export contains aggregates only, no patient names or phone numbers, and the export is audited"),
        ("a month with 50,000 enquiries", "the report runs",
         "it returns in under 3 s from pre-aggregated tables refreshed hourly"),
    ],
    "PO decision 12 Dec 2026: no E04 story syncs bills from the HIS, so revenue comes only from payments recorded in SlotSense (E19); the data LLD's `enquiries.billed_amount_paise`, described as from the HIS bill, needs that source changed. Funnel stages follow the data LLD statuses (E12-S06-AC2).",
))

S.append(story(
    "E12-S08", "Take referrals from partner doctors and other branches without commissions", "Front-desk executive",
    "to receive referrals from partner doctors and from our other branches, track them and update the referrer",
    "referred patients are seen quickly and referrers stay informed, within NMC rules",
    "Should", "R2", 8, ["BE", "FE", "DB", "SEC", "QA"], ["E12-S06"], PLAN_HOSP,
    [
        ("a registered partner doctor opens their own referral link (a signed link the hospital issues to that partner and can revoke) and submits a referral with patient name, date of birth, phone, reason and a letter",
         "the form is submitted",
         "a referral enquiry is created with source `partner referral` and the referrer identified from the link (council registration taken from the partner record, never typed on the form), the letter stored securely, and the patient receives a WhatsApp message to confirm consent; a revoked or altered link is refused with 404 `not_found` and nothing is stored"),
        ("the patient does not confirm consent", "48 hours pass",
         "no status is shared with the referrer and the referral stays visible only to staff"),
        ("the patient has consented and is booked", "the booking is created",
         "the referrer is told only `appointment booked` with date, not clinical details"),
        ("a branch refers a patient to another branch of the same tenant", "the referral is created",
         "it appears in the receiving branch's queue with source `inter-branch`"),
        ("the referral data model", "it is reviewed",
         "it has no commission, fee-share or payout field, and an automated test fails if one is added"),
        ("the referral form", "it is submitted 10 times in 10 minutes from one IP",
         "further submissions get HTTP 429, and a CAPTCHA-free honeypot field blocks simple bots"),
    ],
    "NMC bans referral commissions (research notes); referrals are tracked by source only.",
))

S.append(story(
    "E12-S09", "Draft summaries, intent tags and quality scores for supervisor confirmation", "Call-centre supervisor",
    "AI drafts of the summary, intent tags and a quality score for each call and chat that a supervisor confirms or corrects",
    "reviews are faster and the final record is a person's decision",
    "Should", "R2", 8, ["BE", "FE", "AI", "QA"], ["E12-S01", "E12-S03"], PLAN_HOSP,
    [
        ("a completed call with a transcript", "the drafting job runs",
         "the emergency filter runs before the LLM call and the grounding check after it, and the summary, intent tags (from the tenant's tag list) and quality score are saved as `draft` with the label `AI draft`"),
        ("a summary that names a date, time or amount not present in the transcript or tool results",
         "the grounding check runs",
         "the draft is rejected and marked `needs manual summary`"),
        ("a supervisor confirms or edits the draft", "they save",
         "the confirmed version is stored with the supervisor ID, the correction is recorded as a Langfuse score, and only confirmed values appear in reports"),
        ("a draft quality score", "it is shown",
         "it is never used for agent performance reports until a supervisor confirms it"),
        ("a transcript", "it is sent to the model",
         "names, phone numbers and identifiers are masked by Presidio first and restored only in the stored draft"),
    ],
))

S.append(story(
    "E12-S10", "Gate summary and intent-tag changes with evaluations", "Quality and NABH coordinator",
    "a labelled set of transcripts that every summary or tagging prompt and model change must pass",
    "AI drafts do not get worse silently",
    "Should", "R2", 5, ["AI", "QA"], ["E12-S09"], PLAN_HOSP,
    [
        ("at least 100 synthetic or de-identified transcripts in English and Hindi with reference summaries and tags",
         "a change is proposed",
         "CI blocks it unless intent-tag macro F1 is at least 0.85, zero summaries contain unsupported dates, times or amounts, and results are no worse than the current version"),
        ("supervisor corrections accumulate", "the monthly review runs",
         "a reviewer may promote de-identified corrected cases into the set, never automatically"),
        ("a new version passes", "it is released",
         "it goes to one pilot tenant first, with per-tenant rollback"),
    ],
    "Proposed thresholds: macro F1 0.85 and zero unsupported facts; set from a baseline run before R2.",
))

S.append(story(
    "E12-S11", "Meter call minutes on the hospital's lines", OPS,
    "call minutes on each hospital's lines counted from the provider's records, with staff seats included",
    "hospitals are billed for telephony use as the plan says",
    "Must", "R2", 3, ["BE", "DB", "QA"], ["E12-S02"], PLAN_HOSP,
    [
        ("a 4 min 20 s agent call on a tenant line", "the provider's call-end record arrives",
         "5 call minutes (rounded up per call) are written to the E05 ledger with the provider call ID as idempotency key"),
        ("the same record arrives twice", "it is processed",
         "only one usage event exists"),
        ("staff seats", "the invoice preview is built",
         "seat counts are shown for information with no seat charge"),
        ("the month closes", "reconciliation runs",
         "metered minutes are compared with the provider's CDR export and differences above 1% create a reconciliation task"),
    ],
))

S.append(story(
    "E12-S12", "Set queues, hours, targets, sources and referral partners per hospital", "Call-centre supervisor",
    "to set queues and skills, working hours, response targets, routing rules, enquiry sources, lost reasons and referral partners",
    "the contact centre runs the way our hospital works",
    "Must", "R2", 5, ["BE", "FE", "DB", "QA"], ["E12-S01"], PLAN_HOSP,
    [
        ("a supervisor creates queue `Health checks` with skill `packages`, hours 08:00-20:00 IST, response target 10 minutes and priority 2",
         "they save",
         "routing sends matching items to agents with that skill, by priority then waiting time, and items outside hours get the queue's after-hours message"),
        ("time-of-day routing that sends calls after 20:00 to the voice agent (E11)", "a call arrives at 20:30",
         "it routes to the voice agent if the tenant has it enabled, otherwise to voicemail and a callback task"),
        ("a referral partner", "it is added",
         "it needs a name, council registration number and contact, and can be deactivated but not deleted while referrals reference it"),
        ("any change", "the audit log is read", audit("settings.contact_centre.updated")),
        a11y("contact-centre settings page"),
    ],
))

EPIC = {
    "id": "E12",
    "feature": "F12",
    "title": "Contact centre and enquiry desk",
    "group": "Access and front office",
    "goal": "One inbox for calls, WhatsApp, web chat and email with recording, callbacks and supervisor monitoring through the hospital's telephony provider; every enquiry tracked from source to booking and revenue; referral intake from partner doctors and branches without commissions; AI summaries, intent tags and quality scores that a supervisor confirms.",
    "pain": "Enquiries arrive from Google, ads, walk-ins and referring doctors, and replies are slow: CK Birla Hospital reported 6 to 8 hour response times before tracking enquiries centrally (vendor case study, F12).",
    "in_scope": [
        "Unified inbox across calls, WhatsApp, web chat and email",
        "Telephony provider integration (click-to-call, screen pop, dispositions)",
        "Call recording with retention",
        "Automatic callbacks",
        "Supervisor wallboard and live monitoring",
        "Enquiry object and enquiry-to-revenue reporting",
        "Partner and inter-branch referral intake without commissions",
        "AI summaries, intent tags and QA drafts confirmed by a supervisor",
        "Evaluation gate for drafts",
        "Call-minute metering",
        "Tenant contact-centre settings",
    ],
    "out_of_scope": [
        "Building a dialer or PBX",
        "Referral commissions or payouts",
        "Marketing campaign management beyond enquiry source tracking",
        "Workforce scheduling for agents",
    ],
    "plans": "Hospital and Hospital chain",
    "metered": "Call minutes on the hospital's phone lines; staff seats included",
    "tenant_settings": "Queues and skills, working hours, response targets, routing rules, enquiry sources and lost reasons, recording retention, referral partners",
    "release": "R2",
    "priority": "Should",
    "depends_on": ["P3", "P4", "P5", "P6", "E03", "E04", "E05", "E10", "E11", "E19"],
    "compliance": [
        "NMC: no referral commissions",
        "DPDP Act 2023: recording notice, purpose limitation, erasure of recordings",
        "TRAI TCCCPR for outbound callbacks from registered numbers",
    ],
    "nfrs": [],
    "success_metrics": [
        "Median first response to enquiries under 15 minutes in working hours (baseline measured in pilot; vendor case cites 6-8 hours elsewhere)",
        "100% of enquiries carry a source and an outcome within 30 days",
        "Abandoned calls receive a first callback attempt within 15 minutes in working hours, 90% of the time",
        "Share of AI drafts confirmed without edits tracked monthly",
    ],
    "risks": [
        "Telephony provider APIs vary; mitigation: provider adapter with a contract test, one provider at launch",
        "Revenue attribution disputes; mitigation: published attribution rule per tenant",
        "Not verified: provider support for listen, whisper and barge",
    ],
    "stories": S,
}
