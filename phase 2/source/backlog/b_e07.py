"""E07 (F7): two identifiers and duplicate-record guard."""

from b_common import PLAN_ALL, a11y, audit, iso, story

S = []

S.append(story(
    "E07-S01", "Confirm full name and date of birth at every booking, call and check-in", "Front-desk executive",
    "every booking, phone call and check-in to require the patient's full name and full date of birth",
    "the right patient is booked and seen every time (NABH COP.1.b)",
    "Must", "R1", 5, ["BE", "FE", "AI", "QA"], [], PLAN_ALL,
    [
        ("a person with no date of birth on record (migrated from Phase 1)",
         "they book on any channel",
         "the assistant or form asks for the full date of birth before the confirmation step, and no booking is confirmed without it"),
        ("a booking in chat", "the confirmation is shown",
         "it states full name and full date of birth, for example `Kamla Devi, 12 Jan 1956`, and the Confirm button acts only after that text is shown"),
        ("the front desk checks a patient in",
         "the check-in screen opens",
         "it shows name and date of birth with a required `Two identifiers confirmed` action, and the API refuses check-in without it with 409 `identifiers_required`"),
        ("a date of birth typed as `12/01/56` or `12-1-1956`", "it is parsed",
         "it is normalised to 12 Jan 1956 and read back for confirmation; two-digit years are never stored without read-back"),
        ("a confirmation of identifiers", "the audit log is read",
         audit("identity.identifiers_confirmed", "with channel and method")),
        a11y("check-in identifier confirmation"),
    ],
))

S.append(story(
    "E07-S02", "Print both identifiers on the token and slip", "Registration desk",
    "tokens and appointment slips to print the full name and date of birth, plus any extra identifiers my hospital chooses",
    "staff at every counter can confirm identity from the token",
    "Must", "R1", 3, ["BE", "FE", "QA"], ["E07-S01"], PLAN_ALL,
    [
        ("default tenant settings", "a token is printed",
         "it shows token number, full name and full date of birth"),
        ("a tenant that also prints HIS UHID and ABHA address", "a token is printed",
         "UHID and ABHA address appear, and ABHA number is shown masked except the last 4 digits"),
        ("a name longer than 40 characters", "the token is printed on 80 mm paper",
         "the full name wraps onto two lines and is never truncated"),
        ("a staff member tries to configure tokens without date of birth", "they save",
         "it is refused because name and date of birth are mandatory"),
    ],
))

S.append(story(
    "E07-S03", "Store verified identifiers without ever storing Aadhaar", "Registration desk",
    "ABHA number, ABHA address and hospital identifiers (UHID, HIS patient ID, legacy MRN) stored as typed identifiers with their verification status, and the mobile number kept as an encrypted contact",
    "we match patients reliably and stay within the Aadhaar Act",
    "Must", "R1", 5, ["BE", "DB", "SEC", "QA"], [], PLAN_ALL,
    [
        ("an identifier of kind `abha_number`, `abha_address`, `uhid`, `his_patient_id` or `legacy_mrn`", "it is saved",
         "it is stored encrypted with an HMAC blind index, its issuer (the HIS connector for hospital identifiers, `abdm` for ABHA), status, `verified_at` and the verification method, and an active (tenant, kind, issuer, blind index) is unique, so one identifier belongs to one patient; the mobile number is not an identifier kind and stays an encrypted contact on the account holder (E06-S01)"),
        ("a 12-digit number that passes the Verhoeff check is entered in any identifier or free-text field",
         "the form or chat message is processed",
         "it is rejected or redacted before storage and logging, with the message `We do not store Aadhaar numbers`"),
        ("a UHID already linked to another person in the same tenant", "it is saved for a second person",
         "it is refused and a merge-review item is opened (E07-S06)"),
        iso("Registration desk", "a patient identifier"),
        ("an identifier is added or removed", "the audit log is read", audit("identity.identifier_added")),
    ],
    "Aadhaar Act s.8A(4) bars offline verifiers from storing Aadhaar numbers (F8). The Verhoeff check reduces false positives on other 12-digit numbers.",
))

S.append(story(
    "E07-S04", "Match exactly on ABHA and HIS UHID first", "Registration desk",
    "registration to find an existing record by exact ABHA or UHID before creating a new one",
    "returning patients are not registered twice",
    "Must", "R1", 3, ["BE", "QA"], ["E07-S03"], PLAN_ALL,
    [
        ("a person with ABHA address `asha@abdm` exists in the tenant",
         "a new registration carries the same verified ABHA address",
         "the existing person is returned and no new person is created"),
        ("the exact match finds a person whose date of birth differs",
         "the match is evaluated",
         "the registration pauses with a review item instead of linking, and staff see both records"),
        ("the same ABHA exists in another tenant", "registration runs",
         "matching never crosses tenants, and a new person is created in this tenant"),
        ("an exact match", "it completes",
         "it takes under 100 ms at p95 using the blind-index lookup"),
        ("a tenant whose HIS is master for patients and the HIS UHID lookup through E04 does not answer within 5 s",
         "a registration runs",
         "registration continues on the local match only, the person is flagged `his_match_pending`, and the worker retries the HIS lookup within 15 minutes and opens a review item if it finds a different record"),
    ],
))

S.append(story(
    "E07-S05", "Score likely duplicates with a classical matcher", "Quality and NABH coordinator",
    "a deterministic score on phonetic name, date of birth, sex, mobile and pincode for every new or edited person",
    "likely duplicates are caught without trusting an AI to decide identity",
    "Must", "R1", 8, ["BE", "DB", "QA"], ["E07-S04"], PLAN_ALL,
    [
        ("a new person `Sunita Sharma`, 5 Mar 1980, female, mobile ending 4321, pincode 411001, and an existing `Suneeta Sharma` with the same date of birth, sex and pincode",
         "the matcher runs",
         "it returns a score between 0 and 1 with a per-field breakdown, and a score at or above the tenant's review threshold opens a merge-review item"),
        ("any score, including 1.0", "the matcher finishes",
         "no records are merged automatically; the only outputs are a score, a review item or nothing"),
        ("the mobile is a known shared or placeholder number such as `9999999999`", "scoring runs",
         "the mobile field contributes zero weight for that number"),
        ("names written in Devanagari and Latin script for the same person", "scoring runs",
         "both are transliterated to a common form before phonetic comparison"),
        ("a tenant with 1 million persons", "a new person is scored",
         "blocking keys limit candidates so scoring finishes in under 200 ms at p95"),
        ("the matcher code", "it is reviewed",
         "it calls no LLM, and its weights and thresholds are versioned per tenant"),
    ],
    "Published probabilistic matching reached only 0.64 sensitivity at near-perfect precision (JAMIA, PMC9277641, cited in F7), which is why nothing merges automatically. CAG found 7,49,820 PM-JAY beneficiaries linked to 9999999999 (F7). Proposed: default review threshold 0.85.",
))

S.append(story(
    "E07-S06", "Review and merge likely duplicates", "Quality and NABH coordinator",
    "a merge-review queue showing both records side by side with the score breakdown",
    "a person decides every merge and the decision is recorded",
    "Must", "R1", 8, ["BE", "FE", "DB", "QA"], ["E07-S05"], PLAN_ALL,
    [
        ("an open review item", "the reviewer opens it",
         "both records show name, date of birth, sex, identifiers (ABHA masked), branches, visit count and the per-field score, with differences highlighted by text and icon, not colour alone"),
        ("the reviewer chooses Merge, picks the surviving record and the value to keep per field",
         "they confirm",
         "appointments, identifiers, family links and consents move to the survivor, the other record becomes `merged_into` the survivor (nothing is deleted), and the HIS is notified if a connector is master for patients"),
        ("the reviewer chooses `Not the same person`", "they confirm",
         "the pair is suppressed so it is not suggested again unless a matched field changes"),
        ("a staff user without the `identity.merge` scope", "they try to merge",
         "the API returns 403 and the attempt is audited"),
        ("two reviewers act on the same item at once", "both submit",
         "the second gets 412 because the item's ETag changed (ADR-222), and only one decision is applied"),
        ("a merge or rejection", "the audit log is read",
         audit("identity.merge_decided", "with both person IDs, score and reviewer")),
        a11y("merge-review screen"),
    ],
))

S.append(story(
    "E07-S07", "Undo a wrong merge", "Quality and NABH coordinator",
    "to reverse a merge that turned out to be wrong",
    "a mistaken merge never leaves one patient's visits on another patient's record",
    "Should", "R1", 5, ["BE", "FE", "DB", "QA"], ["E07-S06"], PLAN_ALL,
    [
        ("a merge done 10 days ago", "a reviewer chooses Unmerge and states a reason",
         "the merged record is restored, the items moved by the merge return to it, and items created after the merge stay on the survivor and are listed for manual review"),
        ("an unmerge", "it completes",
         "the matched pair is suppressed and both records are re-scored against other candidates"),
        ("an unmerge", "the audit log is read", audit("identity.unmerged", "with the reason")),
        ("a connector where the HIS is master for patients", "an unmerge is attempted",
         "SlotSense AI shows that the HIS must be corrected first and records an integration task, rather than diverging from the HIS"),
    ],
))

S.append(story(
    "E07-S08", "Pause the assistant for a staff identity decision", "Patient",
    "the assistant to tell me when staff must check my details instead of guessing who I am",
    "I am never booked under someone else's record",
    "Must", "R1", 5, ["BE", "AI", "QA"], ["E07-S05"], PLAN_ALL,
    [
        ("during a chat booking the details entered match two existing persons above the review threshold",
         "the family-and-identity subgraph evaluates them",
         "the graph raises a LangGraph `interrupt()`, a review item is created, and the patient is told `Our front desk will confirm your details and message you` in their language"),
        ("staff resolve the item by choosing a person", "they submit",
         "the graph resumes with `Command(resume=...)` from the Postgres checkpoint and continues the booking for that person, with the Confirm step still required"),
        ("no staff decision within the tenant's handoff target", "the target passes",
         "the item escalates to the handoff inbox with the SLA timer shown"),
        ("the LLM output names a person ID", "the identity subgraph runs",
         "the ID is ignored; only the staff decision or the picker sets the person"),
    ],
    "F7: LangGraph pauses for staff approval. Interrupt and resume per research notes (langgraph 1.3.0).",
))

S.append(story(
    "E07-S09", "Tune thresholds from reviewed decisions and gate matcher changes", "Quality and NABH coordinator",
    "reviewed merge decisions turned into a labelled set that shows precision and recall at each threshold",
    "threshold changes are evidence-based and matcher changes cannot silently miss more duplicates",
    "Should", "R2", 5, ["BE", "FE", "QA"], ["E07-S06"], PLAN_ALL,
    [
        ("at least 200 reviewed decisions in a tenant", "the tuning report runs",
         "it shows precision and recall at thresholds 0.70 to 0.95 in steps of 0.05, computed from the tenant's own labels"),
        ("an admin proposes a new threshold", "they preview it",
         "the expected weekly review volume and the number of past confirmed duplicates that would have been missed are shown before saving"),
        ("a change to matcher code or weights", "CI runs",
         "the release is blocked if recall on the synthetic labelled set drops by more than 1 percentage point or precision drops by more than 2 points"),
        ("the labelled set", "it is exported for CI",
         "it is synthetic or de-identified; no real names or dates of birth leave the tenant's database"),
    ],
))

S.append(story(
    "E07-S10", "Set match thresholds and token identifiers per hospital", "Branch admin",
    "to set the review threshold and which identifiers print on the token",
    "the duplicate guard fits our patient volume and our counters",
    "Must", "R1", 3, ["BE", "FE", "DB", "QA"], ["E07-S05"], PLAN_ALL,
    [
        ("a new tenant", "settings are created",
         "the review threshold is 0.85 and the token prints name and date of birth"),
        ("an admin sets the threshold to 0.5 or 1.2", "they save",
         "it is refused because the allowed range is 0.70 to 0.99"),
        ("a threshold change", "it is saved",
         "it applies to new scoring only, and the audit log records the old and new values"),
        a11y("identity settings page"),
    ],
))

EPIC = {
    "id": "E07",
    "feature": "F7",
    "title": "Identity check 1: two identifiers and duplicate-record guard",
    "group": "Patient identity",
    "goal": "Confirm full name plus full date of birth at every booking, call and check-in and print both on the token; match exactly on ABHA and HIS UHID, score likely duplicates classically, and send them to a merge-review queue where a person decides every merge.",
    "pain": "NABH 6th edition requires at least two identifiers (COP.1.b) and a unique ID at registration (AAC.2.b); mobile numbers fail as identity keys (CAG: 7,49,820 PM-JAY beneficiaries linked to 9999999999); probabilistic matching reached only 0.64 sensitivity (JAMIA). No Indian duplicate-UHID rate has been published (F7).",
    "in_scope": [
        "Two identifiers at booking, call and check-in",
        "Identifiers on tokens and slips",
        "Typed identifier store with blind indexes and Aadhaar rejection",
        "Exact match on ABHA and HIS UHID",
        "Classical scoring on phonetic name, DOB, sex, mobile and pincode",
        "Merge-review queue, merge and unmerge",
        "Assistant interrupt for staff identity decisions",
        "Threshold tuning and matcher regression gate",
    ],
    "out_of_scope": [
        "Automatic merging at any score",
        "LLM-based identity matching",
        "Cross-tenant matching",
        "Biometric or face matching",
    ],
    "plans": "Every plan (a safety feature, never an upsell)",
    "metered": "Nothing",
    "tenant_settings": "Review threshold (0.70-0.99, default 0.85) and which identifiers print on the token",
    "release": "R1",
    "priority": "Must",
    "depends_on": ["P2", "P3", "E01", "E04", "E10"],
    "compliance": [
        "NABH 6th ed. COP.1.b (two identifiers)",
        "NABH 6th ed. AAC.2.b (unique ID)",
        "Aadhaar Act s.8A(4) and s.29 (no Aadhaar storage)",
        "DPDP Act 2023 accuracy duty",
    ],
    "nfrs": [],
    "success_metrics": [
        "100% of confirmed bookings carry full name and date of birth from R1",
        "Zero automatic merges (audit query)",
        "Median merge-review age under 2 working days in the pilot",
        "Duplicate rate per 1,000 registrations measured monthly from go-live (no Indian baseline exists)",
    ],
    "risks": [
        "Review queue overload at low thresholds; mitigation: tuning report shows volume before change",
        "Transliteration errors across scripts; mitigation: script-aware normalisation and labelled test set",
        "HIS merges disagree with SlotSense decisions; mitigation: HIS-master rule and review items for HIS A40 merges",
    ],
    "stories": S,
}
