"""E06 (F6): family booking, one phone and many patients."""

from b_common import CAREGIVER, IMPL, PLAN_ALL, a11y, audit, iso, story

S = []

S.append(story(
    "E06-S01", "Split account holders from patients with a reversible migration", IMPL,
    "a migration that moves Phase 1 patients into account holders, persons and contacts without losing a booking",
    "one phone can hold a whole family and we can roll back if anything goes wrong",
    "Must", "R1", 8, ["BE", "DB", "QA", "DOC"], [], PLAN_ALL,
    [
        ("tenant 1 data from Phase 1 with unique `patients.phone` and `patients.telegram_user_id`",
         "the expand migration runs",
         "each patient becomes one account holder, one `self` person and one or two contacts (phone, Telegram), every appointment points to the person, and row counts before and after match exactly"),
        ("the migration has run", "the downgrade runs",
         "the Phase 1 tables and columns are restored with the same values, and the Phase 1 test suite passes against the restored schema"),
        ("a Phase 1 patient with no date of birth (the column does not exist today)",
         "the person is created",
         "`date_of_birth` is null and the person is flagged `dob_missing`, which E07-S01 resolves at the next booking or check-in"),
        ("the new tables", "they are created",
         "each has `tenant_id`, FORCE ROW LEVEL SECURITY and a policy on `tenant_id`, and contact values are stored encrypted with an HMAC blind index for lookup (ADR-212)"),
        ("the migration on a copy of production-size data (10x tenant 1 rows)", "it runs",
         "it completes in under 5 minutes without locking `appointments` for more than 1 s, verified on the staging database"),
    ],
    "Phase 1 evidence: `patients.phone` and `telegram_user_id` are unique and there is no DOB column (`models.py:159-171`). Expand and contract steps are owned in detail by the LLD migration plan.",
))

S.append(story(
    "E06-S02", "Add a family member with consent", CAREGIVER,
    "to add my mother, children or spouse to my number with their full name, date of birth, sex and relationship",
    "I can book for them without the hospital creating wrong or duplicate records",
    "Must", "R1", 5, ["BE", "FE", "DB", "QA"], ["E06-S01"], PLAN_ALL,
    [
        ("an account holder with 2 members on a tenant whose limit is 6",
         "they add `Kamla Devi`, 12 Jan 1956, female, relationship `parent` and tap I confirm",
         "the person is created and linked with the relationship and a UTC consent timestamp, the consent wording version is stored, and the person appears in the picker"),
        ("a date of birth in the future, more than 120 years ago, or a name shorter than 2 or longer than 100 characters",
         "the form is submitted",
         "it is refused with a field-level message in the patient's language and nothing is saved"),
        ("the account already has a member with the same normalised name and date of birth",
         "the same person is added again",
         "it is refused with 409 `member_exists` and the existing member is offered"),
        ("the account holds the tenant's maximum number of members", "another member is added",
         "it is refused with 409 `plan_limit_reached` with reason `family_members` in the problem detail, and the message explains the hospital's limit and how to ask the front desk (no upgrade link is shown to patients)"),
        ("a member is added", "the audit log is read", audit("family.member_added")),
        a11y("add-member form in the patient web app", "the WhatsApp Flow version is rendered by WhatsApp, so for it QA checks only that every field has a label and error text from the approved English and Hindi strings"),
    ],
    "F6: each dependant has full name, full date of birth, sex, relationship and timestamped consent from the account holder.",
))

S.append(story(
    "E06-S03", "Pick who the visit is for", CAREGIVER,
    "the assistant to ask who the visit is for with a picker and read back the person's name, relationship and date of birth",
    "my son is never booked under my name by mistake",
    "Must", "R1", 5, ["BE", "FE", "AI", "QA"], ["E06-S02"], PLAN_ALL,
    [
        ("an account with 3 members starts a booking on WhatsApp, web or Telegram",
         "the booking reaches the patient step",
         "a picker lists each member as `Name (relationship, DOB)` plus `Someone new`, and the booking continues only after a picker choice"),
        ("the caregiver types `book for my son Rohan` instead of tapping",
         "the assistant processes it",
         "it does not select a person from the text; it shows the picker again with Rohan highlighted if exactly one member matches, and still requires the tap"),
        ("a person is selected", "the confirmation step is shown",
         "it reads `Rohan Verma (son, 03 Jul 2015)` with doctor, date and time, and the tool call carries the person ID from the session, never from the LLM (Phase 1 `ToolContext`, `tools.py:42-59`)"),
        ("an account with only a `self` person", "a booking starts",
         "the picker is skipped and the confirmation still shows name and date of birth"),
        ("a person ID belonging to another account is injected into a Flow or API call",
         "the booking service receives it",
         "it is refused with 404 `not_found` and `security.idor_attempt` is audited"),
    ],
))

S.append(story(
    "E06-S04", "Book for several family members in one conversation", CAREGIVER,
    "to book visits for two or more family members in one conversation",
    "I can book both children's check-ups in one go",
    "Should", "R1", 5, ["BE", "AI", "QA"], ["E06-S03"], PLAN_ALL,
    [
        ("a caregiver books Rohan and Asha with the same paediatrician on the same day",
         "they pick both members and two consecutive slots",
         "the confirmation lists each person with name, relationship, date of birth and time, and each booking is created only after the Confirm tap"),
        ("one of the two slots is taken before Confirm", "Confirm is tapped",
         "the free booking is created, the patient is told which one failed and offered fresh slots for it, and no booking is silently dropped"),
        ("a member already has 3 upcoming appointments (tenant limit)", "another is requested",
         "that member's booking is refused with the limit stated, and limits are counted per person, not per account"),
        ("a multi-person booking", "reminders are scheduled",
         "each appointment gets its own reminder naming the person"),
    ],
    "Phase 1 limits: max upcoming 3, max 1 per doctor per day (`clinic_settings`, `models.py:100-118`) become per-tenant settings applied per person.",
))

S.append(story(
    "E06-S05", "Send reminders for dependants to the account holder", CAREGIVER,
    "reminders and updates for my family's visits to come to my number and name the person",
    "I know whose appointment each message is about",
    "Must", "R1", 3, ["BE", "QA"], ["E06-S03"], PLAN_ALL,
    [
        ("Asha's appointment tomorrow at 10:30", "the reminder job runs",
         "the account holder receives the utility template `Reminder: Asha Verma's appointment with Dr Rao on 13 Feb at 10:30`, and the dependant gets nothing unless they have claimed their profile"),
        ("an adult dependant has claimed their profile and chosen to receive their own reminders",
         "a reminder is due",
         "it goes to the dependant's number only, unless they also allowed the caregiver"),
        ("a reminder template", "it is rendered",
         "it contains the person's name, doctor, branch, date and time only, with no diagnosis or other clinical text"),
    ],
    "Reminder scheduling itself is E14 (part c); this story sets the recipient rule.",
))

S.append(story(
    "E06-S06", "Let an adult dependant claim their own profile", "Patient",
    "to take over my own profile that my parent created when I turn 18 or get my own phone",
    "I control my own bookings and health data",
    "Should", "R2", 8, ["BE", "FE", "DB", "SEC", "QA"], ["E06-S02"], PLAN_ALL,
    [
        ("a dependant aged 18 or over",
         "they start a claim from their own number and pass an OTP plus full name and date of birth that match",
         "the claim is pending for the dispute window (a setting, default 48 hours; user decision 24 Dec 2026) and the claimant and every current caregiver are notified at once; during the window the caregiver's links stay as they are, the claimant does not see the record, the claimant can cancel the claim, and a caregiver can dispute it, which creates a front-desk review item and keeps the claim pending until staff uphold or reject it (the decision is audited); with no dispute, when the window ends the claimant becomes the account holder of their own person, the caregiver's link ends with status `revoked` (reason `claimed` in the audit entry), the caregiver's waiting change requests close, and both are notified"),
        ("name or date of birth do not match the person record", "the claim is attempted",
         "it is refused after 3 attempts with no hint of which field failed, and a front-desk review item is created"),
        ("a dependant under 18", "they try to claim",
         "it is refused with 422 `claim_age_restricted` and the reason is explained"),
        ("a claim completes",
         "the former caregiver views the family list",
         "the claimed person no longer appears for new bookings, existing future bookings stay valid, and history is visible to the caregiver only if the claimant grants it"),
        ("a claim is opened, disputed, cancelled, decided, completes or is refused", "the audit log is read", audit("family.profile_claimed", "and each step of the window writes its own entry the same way (`family.profile_claim_opened`, `family.profile_claim_disputed`, `family.profile_claim_cancelled`, `family.profile_claim_decided`)")),
    ],
))

S.append(story(
    "E06-S07", "Record guardian consent for children and block marketing to them", "Data protection officer (DPO)",
    "consent for a child's health services recorded from the guardian, and marketing to children blocked",
    "we follow the DPDP rules for children's data",
    "Must", "R1", 3, ["BE", "DB", "SEC", "QA"], ["E06-S02"], PLAN_ALL,
    [
        ("a dependant under 18 is added", "the caregiver confirms",
         "consent is recorded in the E02 ledger with purpose `booking_and_reminders`, given by the caregiver as guardian (`actor_kind = guardian`, `on_behalf_of_minor = true`), with the consent text version"),
        ("a marketing template or campaign", "its audience is built",
         "persons under 18 are excluded regardless of the account holder's marketing consent"),
        ("a child turns 18", "the daily job runs",
         "the person is flagged so the next interaction asks the now-adult patient for their own consent"),
        ("the DPO opens the consent report", "they filter by children",
         "it lists counts per purpose and branch without names"),
    ],
    "Secondary summaries of the DPDP Fourth Schedule exempt clinical establishments from verifiable parental consent for a child's health services, but not for marketing (F6). Not verified: that booking falls inside the exemption; counsel to confirm before May 2027.",
))

S.append(story(
    "E06-S08", "Edit or remove a family member safely", CAREGIVER,
    "to correct a family member's details or remove them from my number",
    "the list stays accurate without breaking existing appointments",
    "Should", "R1", 3, ["BE", "FE", "QA"], ["E06-S02"], PLAN_ALL,
    [
        ("a member with no future appointments", "the caregiver removes them",
         "the link is ended with a timestamp, the person record is retained per its retention class, and the member leaves the picker"),
        ("a member with 1 future appointment", "removal is requested",
         "it is refused until the appointment is cancelled or completed, and the message names the appointment"),
        ("a caregiver changes a member's date of birth", "they save",
         "after an OTP to the account holder the change goes to a front-desk review item, the stored date of birth changes only when a Registration desk or Front-desk executive approves it, the old value is kept in history, and E07 re-runs duplicate matching after approval"),
        ("the SMS and WhatsApp OTP sends both fail or time out after 10 s",
         "the caregiver saves a date-of-birth change",
         "nothing is changed, the caregiver is told to retry in a few minutes or ask the front desk, and the OTP failure is counted per provider"),
        ("an edit or removal", "the audit log is read", audit("family.member_updated")),
    ],
))

S.append(story(
    "E06-S09", "Manage a family at the front desk", "Front-desk executive",
    "to find a family by phone and add or correct members at the counter",
    "walk-in families are registered correctly once",
    "Must", "R1", 5, ["BE", "FE", "QA"], ["E06-S02"], PLAN_ALL,
    [
        ("a front-desk executive searches by a 10-digit mobile",
         "the search runs",
         "the account holder and members are shown with name, relationship and date of birth, matched through the HMAC blind index, in under 300 ms at p95"),
        ("a new member is added at the counter", "the executive saves",
         "the account holder's consent is captured by OTP to their number or by a recorded verbal-consent checkbox with the staff ID, and the method is stored"),
        ("a staff user of branch A in a chain", "they search",
         "they see families across the tenant's branches as their role allows, never another tenant's"),
        iso("Front-desk executive", "a family record"),
        a11y("family panel on the front-desk screen"),
    ],
))

S.append(story(
    "E06-S10", "Set relationships and family size per hospital", "Branch admin",
    "to set the relationship list and how many members one phone can hold",
    "family booking fits our hospital's policy",
    "Must", "R1", 3, ["BE", "FE", "DB", "QA"], ["E06-S01"], PLAN_ALL,
    [
        ("default settings", "a new tenant is created",
         "the relationship codes are self, spouse, child, parent, sibling, grandparent and other (the fixed list every tenant shares, data LLD 3.5), all offered, and the member limit is 6"),
        ("an admin sets the member limit to 8", "they save",
         "it is refused because the maximum is 6, matching ABDM's six ABHA numbers per mobile (ABDM-1124)"),
        ("an admin lowers the limit to 4 while some accounts hold 5", "they save",
         "existing members stay, new additions are blocked on those accounts, and the page shows how many accounts are over the new limit"),
        ("an admin edits the display label of a relationship code or stops offering a code", "they save",
         "a label needs both English and Hindi text before it can be saved, codes cannot be added or renamed, and existing links keep their code"),
        ("any change", "the audit log is read", audit("settings.family.updated")),
    ],
    "ABDM-1124 (six ABHA numbers per mobile) is confirmed only on the demo-auth path (research notes); the cap mirrors it by product choice.",
))

EPIC = {
    "id": "E06",
    "feature": "F6",
    "title": "Family booking: one phone, many patients",
    "group": "Patient identity",
    "goal": "Separate the account holder (the phone) from the patients on it so a caregiver books for each family member through a picker, every confirmation reads `Name (relationship, DOB)`, reminders go to the account holder, and adult dependants can claim their own profile.",
    "pain": "One phone books for the whole family and India's identity systems assume it (ABDM allows six ABHA numbers per mobile, ABDM-1124); families are where mix-ups happen (66.0 vs 41.7 wrong-patient order events per 100,000 for multiple-birth infants, US NICUs). Phase 1 cannot do it: `patients.phone` and `telegram_user_id` are unique and there is no DOB column (`models.py:159-171`).",
    "in_scope": [
        "Account holders, persons, family links and contacts with a reversible migration",
        "Add, edit and remove members with timestamped consent",
        "Who-is-this-for picker on WhatsApp, web and Telegram",
        "Several members in one conversation",
        "Reminders to the account holder",
        "Adult dependants claiming their profile",
        "Guardian consent for children and no marketing to children",
        "Front-desk family management",
        "Tenant relationship list and member limit",
    ],
    "out_of_scope": [
        "Selecting a patient from free text",
        "Child ABHA creation (limited to select government integrators)",
        "Aadhaar-app family profile import",
    ],
    "plans": "Every plan",
    "metered": "Nothing",
    "tenant_settings": "Relationship list (English and Hindi) and maximum members per phone, 1 to 6",
    "release": "R1",
    "priority": "Must",
    "depends_on": ["P2", "P8", "E02", "E03", "E10"],
    "compliance": [
        "NABH 6th ed. COP.1.b (two identifiers on every confirmation)",
        "DPDP Act 2023 s.9 and Fourth Schedule (children's data; counsel to confirm booking use)",
        "ABDM M1: six ABHA numbers per mobile (ABDM-1124)",
    ],
    "nfrs": [],
    "success_metrics": [
        "Zero bookings created from free-text person selection (checked by eval and audit query)",
        "Share of bookings for dependants measured from month 1 as the adoption baseline",
        "Migration row counts match 100% and downgrade tested in staging before production",
    ],
    "risks": [
        "Not verified: whether DPDP's Fourth Schedule exemption covers booking for a child; counsel to confirm before May 2027",
        "Shared phones in extended families may hold more than 6 people; mitigation: front-desk registration without a phone link",
        "Migration on live data; mitigation: expand and contract with a tested downgrade",
    ],
    "stories": S,
}
