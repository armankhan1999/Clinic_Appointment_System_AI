"""E09 (F9): doctor profiles within NMC rules, and the structured fee master shared with F19."""

from b_common import PLAN_ALL, a11y, audit, iso, story

S = []

S.append(story(
    "E09-S01", "Maintain structured doctor profiles", "Branch admin",
    "to keep each doctor's photo, qualifications, council registration, HPR ID, department, languages, branches and OPD hours in one profile",
    "patients and the assistant get the same factual information everywhere",
    "Must", "R1", 8, ["BE", "FE", "DB", "QA"], [], PLAN_ALL,
    [
        ("a doctor record with only name and specialty (Phase 1 `doctors`, `models.py:121-130`)",
         "an admin completes qualifications, council name and registration number, HPR ID, department, languages, branches and OPD hours",
         "the profile is saved as `draft` and becomes visible to patients only after a second staff member with `profile.publish` approves it"),
        ("a photo of 6 MB or not JPEG or PNG", "it is uploaded",
         "it is refused; accepted photos are resized to 600 px, stripped of EXIF metadata and stored in S3 with SSE-KMS"),
        ("a doctor's HPR ID and council registration number entered in the profile", "the profile is published",
         "they are shown without a badge until a second staff member with `profile.publish` records that they checked the number on the council's public register (who, when, which register, audited); only then the badge Registration checked by the hospital appears, and SlotSense does not verify HPR IDs automatically"),
        ("OPD hours that overlap at two branches on the same day", "the admin saves",
         "it is refused with the conflicting branch and time"),
        iso("Branch admin", "a doctor profile"),
        ("a profile is published or changed", "the audit log is read", audit("doctor.profile_published")),
        a11y("doctor profile editor"),
    ],
    "PO decision 12 Dec 2026: no story builds automatic HPR verification (E01 does not), so AC3 uses a recorded staff check. Not verified: whether the HPR registry offers a verification API that a private SaaS may call; if it does, a new story replaces the manual check.",
))

S.append(story(
    "E09-S02", "Keep a structured, versioned fee master", "Finance manager",
    "consultation fees held as structured, dated prices per doctor, branch and visit type",
    "the assistant, profiles and payments (E19) all quote the same correct fee",
    "Must", "R1", 8, ["BE", "FE", "DB", "QA"], [], PLAN_ALL,
    [
        ("a fee of Rs 800 for Dr Rao, Pune branch, visit type `new`, effective from 1 Feb",
         "the finance manager saves it",
         "it is stored as 80000 paise with effective-from 1 Feb as a calendar date in the branch's time zone (not a UTC timestamp), and the assistant quotes Rs 800 only from this record (prices only from SQL, ADR-215)"),
        ("a new fee overlapping an existing period for the same doctor, branch and visit type", "it is saved",
         "it is refused with the overlapping period named"),
        ("a fee change effective next Monday", "a patient books today for next Tuesday",
         "the booking stores the fee version that applies on the visit date, and the confirmation shows that fee"),
        ("a follow-up visit type with `free within 7 days`", "the rule is saved",
         "a follow-up booked within 7 days of a completed visit quotes Rs 0 and one booked on day 8 quotes the follow-up fee"),
        ("a fee API request from E19 or the assistant", "it is called",
         "it returns the fee version ID with the amount so payment and quote can be reconciled"),
        ("a fee change", "the audit log is read", audit("fees.price_changed", "with old and new paise values")),
    ],
    "Phase 1 fees exist only as approved FAQ text in `clinic_info` (F9). The fee master is shared with E19 (part c) and must not be duplicated there.",
))

S.append(story(
    "E09-S03", "Find a doctor with neutral ranking", "Patient",
    "to find doctors by specialty, branch, language and availability on the hospital's website and in chat",
    "I choose by facts, not by who paid to be first",
    "Must", "R1", 8, ["BE", "FE", "QA"], ["E09-S01", "E09-S02"], PLAN_ALL,
    [
        ("a patient searches `cardiology`, language Hindi, Pune",
         "results load",
         "doctors are ordered by next free slot, then distance to branch, then language match, with the order rule stated on the page, and each card shows qualifications, registration number, languages, next free slot and fee"),
        ("the ranking code", "it is reviewed",
         "no field exists for paid placement, sponsorship or manual boosting, and an automated test fails if one is added"),
        ("no doctor matches", "results load",
         "an empty state suggests removing a filter and offers `Talk to staff`"),
        ("the directory on a mobile at 320 px with 50 doctors", "the page loads",
         "results are paginated by cursor at 20 per page and the first page's Largest Contentful Paint is under 2.5 s in Lighthouse CI on the mobile profile of frontend LLD 12.16 (1.6 Mbps down, 750 kbps up, 150 ms RTT, 4x CPU slowdown; NFR-PERF-6)"),
        a11y("doctor directory and profile pages"),
    ],
))

S.append(story(
    "E09-S04", "Share a doctor card on WhatsApp", "Patient",
    "to receive and forward a doctor's card on WhatsApp with a Book button",
    "my family can book the same doctor easily",
    "Should", "R1", 3, ["BE", "INT", "QA"], ["E09-S01"], PLAN_ALL,
    [
        ("a patient asks the assistant about Dr Rao", "the card is sent",
         "it shows photo, name, qualifications, department, languages, next free slot and fee from published fields only, with a `Book` button that opens the booking Flow"),
        ("a field the tenant has hidden (for example HPR ID)", "the card is built",
         "the field does not appear"),
        ("a doctor's profile is unpublished", "a forwarded card's Book button is tapped",
         "the patient is told the doctor is not taking bookings and offered others in the same department"),
    ],
))

S.append(story(
    "E09-S05", "Draft doctor bios with AI and publish only after approval", "Branch admin",
    "an AI-drafted bio built only from the doctor's structured fields, labelled as AI-generated, which I edit and approve",
    "profiles are written quickly without invented claims and within NMC rules",
    "Should", "R1", 5, ["BE", "FE", "AI", "QA"], ["E09-S01", "E09-S06"], PLAN_ALL,
    [
        ("a profile with qualifications, languages and department",
         "the admin clicks Draft bio",
         "the call goes through the standard guard wrapper (emergency filter before, grounding check after), the model receives only those fields (no patient data), returns a draft of at most 120 words in English and Hindi, and the draft is labelled `AI-generated draft`"),
        ("the draft contains a qualification, year or claim not present in the structured fields",
         "the grounding check runs",
         "the draft is rejected and regenerated once; if it fails again the admin is told to write the bio manually"),
        ("the admin approves a bio", "it is published",
         "it carries an `AI-assisted` label on patient pages, the approver and time are stored, and nothing is published without approval"),
        ("Vertex times out after 8 s", "a draft is requested",
         "the admin sees `Draft not available, try again` and the editor stays usable"),
        ("a draft is generated", "the trace is inspected",
         "Langfuse shows prompt version, model, tokens and cost per tenant, and the tenant's AI kill switch disables the button when on"),
    ],
    "NMC Guidelines on Ethical Advertising (6 October 2026) ban unlabelled AI-generated content (F9). Not verified: exact clause numbers 6.2 and 9.4 cited in research; confirm against the NMC text.",
))

S.append(story(
    "E09-S06", "Block banned claims in every profile", "Quality and NABH coordinator",
    "every profile text checked against NMC rules before it is published",
    "the hospital and its doctors are not exposed to NMC penalties",
    "Must", "R1", 3, ["BE", "QA"], ["E09-S01"], PLAN_ALL,
    [
        ("a bio containing `best cardiologist`, `No. 1`, `guaranteed cure` or a patient testimonial",
         "it is submitted for publishing",
         "publishing is blocked with the phrase highlighted and the rule explained; the check runs in English and Hindi"),
        ("rating summaries are off for the tenant", "a profile is shown",
         "no rating, star or review appears"),
        ("an R1 tenant (rating summaries ship with E18-S08 in R2)", "a profile is shown or the profile settings are opened",
         "no rating, star or review appears and the rating-summary switch is not offered; from R2 the only rating a profile can show is E18's verified-visit summary with its method line, tested in E18-S08-AC3"),
        ("the banned-phrase list", "it is changed",
         "only SlotSense content reviewers can change it, every change is versioned, and existing profiles are re-checked"),
    ],
    "NMC bans testimonials, `best doctor` claims, paid ranking and unlabelled AI content, with penalties up to removal from the register (F9). Rating summaries are E18 (part c).",
))

S.append(story(
    "E09-S07", "Gate bio-drafting changes with an evaluation suite", "Quality and NABH coordinator",
    "a regression suite that every prompt or model change for bio drafts must pass",
    "a model update cannot start inventing qualifications or banned claims",
    "Should", "R1", 3, ["AI", "QA"], ["E09-S05"], PLAN_ALL,
    [
        ("a suite of 40 synthetic doctor profiles in English and Hindi", "a prompt or model change is proposed",
         "CI runs the suite and blocks the change unless 100% of drafts contain no unsupported facts and no banned phrases and every draft is 120 words or fewer"),
        ("the suite", "it runs",
         "results with per-case diffs are stored in Langfuse against the prompt version"),
        ("a tenant rollout of a new prompt version", "it is enabled",
         "it goes to one pilot tenant first and to others only after 7 days with no rejected drafts for unsupported facts"),
    ],
))

S.append(story(
    "E09-S08", "Choose which profile fields patients see", "Branch admin",
    "to choose which profile fields show to patients and, once E18-S08 ships in R2, whether rating summaries appear",
    "profiles fit our hospital's policy",
    "Must", "R1", 3, ["BE", "FE", "DB", "QA"], ["E09-S01"], PLAN_ALL,
    [
        ("default settings", "a tenant is created",
         "all factual fields show, and rating summaries are off"),
        ("an admin hides languages and HPR ID", "they save",
         "those fields disappear from patient pages, WhatsApp cards and assistant answers within 1 minute"),
        ("an admin tries to hide the council registration number", "they save",
         "it is refused because registration details are required for the factual directory"),
        ("a settings change", "the audit log is read", audit("settings.profiles.updated")),
    ],
    "Proposed: council registration number cannot be hidden, because the NMC guidelines allow a factual directory with registration details (F9). Not verified: whether NMC requires it to be shown.",
))

EPIC = {
    "id": "E09",
    "feature": "F9",
    "title": "Doctor profiles for patients",
    "group": "Access and front office",
    "goal": "Factual doctor profiles (qualifications, council registration, HPR ID, department, languages, branches, OPD hours, next slot, fee) with neutral ranking, a shareable WhatsApp card, labelled AI bio drafts that staff approve, and a structured fee master shared with E19.",
    "pain": "Patients choose by specialty and language but hospital information is often English-only; 83% of patients increasingly seek objective information (FICCI-EY); NMC's Guidelines on Ethical Advertising (6 October 2026) ban testimonials, `best doctor` claims, paid ranking and unlabelled AI content. Phase 1 `doctors` holds only name and specialty, and fees exist only as FAQ text (F9).",
    "in_scope": [
        "Structured doctor profiles with draft and publish",
        "Versioned fee master in paise shared with E19",
        "Directory with neutral ranking",
        "WhatsApp doctor card",
        "Labelled AI bio drafts with approval",
        "NMC banned-claims check",
        "Bio-draft evaluation gate",
        "Tenant field visibility settings",
    ],
    "out_of_scope": [
        "Paid ranking, sponsored listings and testimonials",
        "Patient reviews (E18 provides verified-visit rating summaries)",
        "Doctor-side self-service portal",
    ],
    "plans": "Every plan",
    "metered": "Nothing",
    "tenant_settings": "Which profile fields show and whether rating summaries appear (off by default)",
    "release": "R1",
    "priority": "Must",
    "depends_on": ["P2", "P6", "P8", "E01", "E03", "E18", "E19"],
    "compliance": [
        "NMC Guidelines on Ethical Advertising and Public Communication (6 October 2026)",
        "OWASP Top 10 for LLM Apps 2025: LLM09 misinformation (grounded bio drafts)",
    ],
    "nfrs": [],
    "success_metrics": [
        "100% of published profiles pass the banned-claims check",
        "Zero assistant fee answers not sourced from the fee master (eval and trace audit)",
        "Share of doctors with complete profiles per tenant tracked from R1",
    ],
    "risks": [
        "Not verified: the NMC guideline clause numbers and whether registration numbers must be shown",
        "Doctors may object to neutral ranking; mitigation: the rule is published and the same for all",
        "Fee data drift between HIS and fee master; mitigation: HIS-master fees through E04 where available",
    ],
    "stories": S,
}
