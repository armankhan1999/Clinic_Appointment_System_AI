# Twenty-two evidenced features make SlotSense AI a hospital-chain SaaS

Version 3, 12 December 2026. This file holds the evidence. The short version for approval is `SlotSense-AI-Phase-2-BRD.html` in this folder, and both list the same features in the same order.

SlotSense AI's Phase 2 ships **22 features in five groups** and sells them as a **multi-tenant subscription SaaS** to multispecialty hospitals and hospital chains in India. Every feature states which plan includes it, what is metered and what each hospital configures, so a new hospital goes live by configuration, never by custom code. Plans are **Clinic, Hospital and Hospital chain**, priced **per facility per year**, with included WhatsApp and AI voice usage and published overage rates.

The groups are:
- **SaaS platform foundations:** the multi-hospital model, DPDP compliance, WhatsApp, an HIS integration hub and the SaaS operations console.
- **Patient identity:** family booking and two identity checks that follow how Indian hospitals verify patients. The first is **NABH's two-identifier rule at every booking, plus duplicate-record matching that staff approve**. The second is **ABHA verification with Scan & Share check-in**, which a peer-reviewed study linked to a fall in mean registration wait from **7.2 to 1.2 minutes**. Neither stores an Aadhaar number, which the Aadhaar Act bars.
- **Access and front office:** doctor profiles, a multilingual chat assistant, an AI voice receptionist, a contact centre, a smart OPD queue and no-show prevention.
- **Care after the consultation:** e-prescriptions and reports, video follow-ups, follow-up journeys, and feedback with complaints.
- **Money, knowledge and insight:** UPI-first payments, cost estimates with insurance tracking, an SOP knowledge hub and chain analytics.

AI drafts, suggests and finds answers, and people approve. It stays out of prices, tax, payments, slots, identity and clinical decisions. The stack keeps FastAPI, Next.js 16 and Supabase Postgres, and adds LangGraph, pgvector, Gemini on Vertex AI in Mumbai, real-time voice, Langfuse, Presidio, Razorpay and the ABDM V3 APIs. Three dates set the pace: WhatsApp's India INR-billing deadline on **31 December 2026**, about **two to four months** for ABDM certification, and DPDP's core obligations from **13 May 2027**. Most Indian outcome numbers in this market are vendor claims, so every pilot measures its own baseline.

What changed:
- **Version 3 (12 December 2026):** the SaaS commercial model ("How SlotSense AI is sold"), a SaaS block in every feature, and the changes that make today's single-clinic system multi-tenant.
- **Version 2 (11 December 2026):** eight features added (F5, F11, F12, F13, F15, F16, F17, F18), and features renumbered F1 to F22 in five groups. The voice receptionist, e-prescription and complaints, which version 1 kept out, are now in.

## Twenty-two features in five groups, each tied to one pain

Each feature below targets one evidenced pain point and extends code that already exists. Repo references point to `clinic-appointment-agent/` as read on 10 December 2026; references in the version 2 and 3 sections were read on 12 December 2026.

The realistic buyers are mid-size and regional chains. In Bain's 2026 interviews with 20+ Indian hospital CIOs, leaders said they "build more often than they buy". When they do buy, they want broad platforms from validated start-ups, held to a 90-day pilot clock ([Bain](https://www.bain.com/insights/ai-in-indian-healthcare-delivery/)). Apollo, Max and Narayana run their own patient platforms: Max MyHealth with family linking and AI doctor search, and Narayana's Athma ([Max IR, Nov 2025](https://max-website20-images.s3.ap-south-1.amazonaws.com/November_17_2025_Investor_Presentation_75ba88ef8b.pdf); [Narayana MD&A](https://www.indiainfoline.com/company/narayana-hrudayalaya-ltd-share-price/management-discussions/45107)).

Evidence is graded as follows:
- **Strong:** peer-reviewed studies, regulation or accreditation text.
- **Moderate:** government figures, surveys, analyst work or chain disclosures.
- **Weak:** vendor claims or inference.

| # | Feature | Pain point it solves | Evidence | AI / agent component | Plan | Main users |
|---|---|---|---|---|---|---|
| **SaaS platform foundations** | | | | | | |
| F1 | Multi-hospital, branch and department platform | Patients and call centres can't see doctors and slots across branches | Moderate | Department guide (never diagnosis) | Hospital, Hospital chain | Patients, call centre, chain admins |
| F2 | Privacy, security and compliance centre | Hospitals are liable for processors; DPDP penalties up to ₹250 crore | Strong | Personal data removed before AI calls; erasure reaches vectors and traces | Every plan | DPO, admins, patients |
| F3 | Omnichannel front door, WhatsApp first | Indian patients are on WhatsApp, not Telegram | Moderate | Same agent graph, fewer billable turns | Every plan | Patients |
| F4 | Integration hub for HIS and data sources | Double entry; legacy integration blocks 40% of CIOs | Moderate | None in the sync path, by design | Hospital, Hospital chain | Hospital IT, our implementation team |
| F5 | SaaS operations console | Hospitals buy on uptime, service levels and predictable cost | Moderate | None: usage is counted, not estimated | Every plan | Hospital admins and finance, our operations team |
| **Patient identity** | | | | | | |
| F6 | Family booking: one phone, many patients | Shared family phones; the schema allows one patient per phone | Moderate | "Who is this for?" picker | Every plan | Caregivers, front desk |
| F7 | Identity check 1: two identifiers and duplicate-record guard | Wrong-patient selection and duplicate hospital IDs | Strong (rule) / Weak (Indian rates) | Match scoring; staff approve merges | Every plan | Front desk, medical records |
| F8 | Identity check 2: ABHA verification, pre-registration and Scan & Share | Registration queues | Strong | None (government APIs) | Hospital, Hospital chain | Patients, registration desk |
| **Access and front office** | | | | | | |
| F9 | Doctor profiles for patients | Patients choose by department and language; NMC limits what profiles may say | Strong (rules) / Weak (preference) | Labelled, staff-approved bio drafts | Every plan | Patients |
| F10 | Multilingual AI chat assistant | Front desks can't cover every language and hour; p95 reply is 20.3 s | Moderate | LangGraph supervisor, RAG, human approval | Every plan (regional languages from Hospital) | Patients, contact centre |
| F11 | AI voice receptionist | Calls go unanswered at peak hours; language decides access | Weak (Indian outcomes) | Real-time voice agent with handoff | Hospital, Hospital chain | Patients who phone |
| F12 | Contact centre and enquiry desk | Slow replies to enquiries from many sources | Weak (vendor case study) | Summaries and intent tags, supervisor-confirmed | Hospital, Hospital chain | Call-centre agents, supervisors |
| F13 | Smart OPD queue and live wait time | 58.3% of OPD patients waited over 3 hours | Strong | ML wait estimate | Hospital, Hospital chain | Patients, doctors, front desk |
| F14 | No-show prevention and smart waitlist | Patients forget, and get no reminder | Strong | No-show risk score targets outreach | Every plan (risk scores from Hospital) | Patients, front desk |
| **Care after the consultation** | | | | | | |
| F15 | E-prescription and reports on WhatsApp | 36.8% of patients understood their prescriptions poorly | Strong | Dictation draft; the doctor signs | Hospital, Hospital chain | Doctors, patients, lab and radiology |
| F16 | Video teleconsultation for follow-ups | Follow-ups cost a day of travel | Moderate | None (fixed compliance rules) | Hospital, Hospital chain | Distant patients, doctors |
| F17 | Follow-up and discharge journeys | Only 31% of discharge notes were complete | Strong | Red-flag check; a nurse reviews | Hospital, Hospital chain | Patients, nurses, doctors |
| F18 | Feedback, complaints and verified doctor ratings | Patients choose by reviews; NABH requires complaint redressal | Moderate | Theme tagging; staff decide | Every plan (scorecards from Hospital) | Patients, quality team |
| **Money, knowledge and insight** | | | | | | |
| F19 | Billing and payments, UPI-first | Billing queues and unmatched collections | Moderate | None in the money path | Hospital, Hospital chain | Patients, cashiers, finance |
| F20 | Cost estimates and cashless-insurance companion | Bill surprises and slow cashless discharge | Moderate | Document check, staff-confirmed | Hospital, Hospital chain | Families, TPA desk |
| F21 | Staff knowledge hub for SOPs, policies and rules | NABH document control; staff use outdated SOPs | Strong (rule) / Weak (outcomes) | RAG over current approved versions only | Hospital, Hospital chain | All staff, quality team |
| F22 | Chain analytics and NABH quality KPIs | Chain leaders can't compare branches or prove KPI 22 | Moderate | None for the numbers; AI quality from traces | Hospital chain | COO, CFO, quality team |

## SaaS platform foundations

What every hospital or chain needs before go-live.

### F1. Multi-hospital, branch and department platform

**Pain:** patients who can't tell which specialty or branch they need walk in and queue.
- In a Kolkata tertiary hospital (2023 data), the gap between waiting time and consultation time was blamed on walk-ins with minor illnesses and on unnecessary referrals ([IJCM 2024](https://doaj.org/article/eddf9f61ef654d8ea8c61cea48214dd9)).
- A Faridabad study measured mean waits of **38.2 minutes for registration and 41.3 minutes for the doctor** ([IJPH 2024](https://doaj.org/article/3188389879544e6082b13f62ae635d03)). Both studies were read at abstract level.
- No Indian data on wrong-department visits exists.
- The problem is growing: 18 large chains plan **34,000+ beds** over FY2026–30 ([ICRA](https://www.icra.in/Research/ViewResearchReport/private-sector-investments-driving-capacity-growth-outlay-of-rs-40-000-crore-seen-over-fy2026-to-fy2030-towards-34-000-bed-additions/6779)).
- Manipal already sells "find the right specialist and book" on WhatsApp, framed as navigation, not diagnosis ([Manipal MAI](https://www.manipalhospitals.com/mai/)).

**What it does:**
- Models organisation → branch (with its HFR ID) → department → doctor (with HPR ID) → roster.
- Isolates tenants with Postgres row-level security, keeping the tenant ID in `app_metadata`, which users cannot edit ([Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security)).
- Scopes staff roles to a branch or department, and adds SAML SSO for chain staff (Pro plan and above) ([Supabase SSO](https://supabase.com/docs/guides/auth/enterprise-sso/auth-sso-saml)).
- Lets the bot or a central call-centre agent find the earliest slot for a specialty at any branch.

**AI:** a department-navigation step that:
- runs after the emergency filter;
- never names a condition;
- always offers the front desk instead.

**Users:** patients, central call-centre agents, and branch and chain admins.

**Builds on:** a single-clinic schema. `clinic_settings` holds one row (`id` defaults to 1), and `doctors` has only a free-text `specialty` (`apps/backend/src/clinic/db/models.py:100-130`). The slot engine, the double-booking index and the `list_doctors` and `check_availability` tools extend to branch scope.

**SaaS:**
- Plan: Departments in Hospital; many hospitals and branches, cross-branch search and single sign-on in Hospital chain.
- Metered: facilities, the unit each subscription is priced on.
- Each hospital sets: branches, departments, rosters, staff roles and price lists, all by configuration, never custom code.

### F2. Privacy, security and compliance centre

**Pain:** hospitals stay liable for what their processors do.
- DPDP penalties reach **₹250 crore for weak security safeguards** and **₹200 crore for failing to notify a breach** ([PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf)).
- The core duties apply from **13 May 2027**: notice and consent, safeguards, 72-hour breach reports, 90-day rights handling and one-year log retention ([Khaitan](https://www.khaitanco.com/sites/default/files/2025-11/ERGO%20-%20Digital%20Personal%20%20Data%20Protection%20Rules%20-%2015%20November%202025.pdf)).
- CERT-In already requires 6-hour incident reports and 180 days of logs kept in India ([CERT-In](https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf)).
- An Odisha health RFP (June 2026) makes DPDP compliance mandatory, demands "immutable audit trails" and ties 20% of payment to a successful VAPT ([Odisha RFP](https://health.odisha.gov.in/sites/default/files/2026-06/RFP-Final%20C4.pdf)).

**What it does:**
- A per-tenant consent ledger recording notice version, purpose, language, channel and time.
- One-tap consent withdrawal.
- A rights desk with a 90-day timer.
- A retention and erasure engine with a one-year floor for logs.
- A breach console with 6-hour and 72-hour timers.
- A hash-chained audit log stored in India.
- A processor agreement with a sub-processor register.
- Hosting in Mumbai (`ap-south-1`) ([Supabase regions](https://supabase.com/docs/guides/platform/regions)).

**AI:**
- Presidio, which ships recognisers for Aadhaar, PAN and voter ID, plus custom recognisers for UHID and ABHA numbers, strips identifiers before prompts and traces ([Presidio](https://presidio.dataprivacystack.org/supported_entities/)).
- Erasure also purges vectors, agent checkpoints and traces.

**Users:** the hospital DPO, chain admins and patients.

**Builds on:** consent-first registration (`patients.consent_at`, `consent_source`) and the existing `audit_log`, which already records actor, action, latency and request ID (`models.py:159-171, 302-319`).

**SaaS:**
- Plan: every plan; compliance is never an upsell. A dedicated database and customer-managed keys are a Hospital chain option.
- Metered: nothing.
- Each hospital sets: retention periods, consent wording, and data protection officer and breach contacts.

### F3. Omnichannel front door, WhatsApp first

**Pain:** Indian patients use WhatsApp.
- Third-party estimates put Indian users at **532–615 million** ([DemandSage](https://www.demandsage.com/whatsapp-statistics/)). Telegram's Indian reach is unknown.
- Structured forms beat free chat. Apollo 24|7 measured a **49% booking lift** with WhatsApp Flows over its chatbot flow, though for diagnostic tests in 2023 ([WhatsApp case study](https://business.whatsapp.com/resources/success-stories/apollo-24-7)).
- Costs changed in 2026. Since 1 October, bot replies are billable beyond 1,000 free service messages per number per month. India-sold accounts not on INR billing by 31 December 2026 stop delivering messages on 1 January 2027 ([Meta pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing)).

**What it does:**
- Gives each hospital its own INR-billed number and brand.
- Runs booking and family selection as Flows.
- Sends reminders as utility templates, at about ₹0.115 each before BSP markup and GST ([myOperator](https://myoperator.com/blog/whatsapp-business-api-pricing-india-2026)).
- Offers a human in every chat. Meta's 2026 terms bar general-purpose assistants but allow business-specific agents with human escalation ([TechCrunch](https://techcrunch.com/2025/10/18/whatssapp-changes-its-terms-to-bar-general-purpose-chatbots-from-its-platform)).
- Meters message cost per tenant.

**AI:** the same agent graph serves both channels, tuned to use fewer turns now that every reply costs money.

**Users:** patients.

**Builds on:** the conversation and agent modules sit apart from the Telegram adapter (`src/clinic/conversation`, `src/clinic/agent`, `src/clinic/bot`), so WhatsApp becomes a second adapter and Telegram stays as a secondary channel. Not verified: how much Telegram-specific logic leaks into the shared layers.

**Added in version 2:** SMS and email as fallbacks for patients without WhatsApp, plus a booking widget and web chat for the hospital's website, because hospital tenders also ask for SMS and email ([Odisha RFP 2026](https://health.odisha.gov.in/sites/default/files/2026-06/RFP-Final%20C4.pdf)). Telegram stays.

**SaaS:**
- Plan: every plan.
- Metered: WhatsApp messages by Meta category, at Meta's rate plus a published markup; SMS.
- Each hospital sets: its own INR-billed WhatsApp number and templates, channel switches and branding.

### F4. Integration hub for HIS and data sources

**Pain:** double entry kills adoption.
- **40% of hospital CIOs** cite difficulty integrating new apps with legacy systems ([EY](https://www.ey.com/en_in/newsroom/2025/09/indian-hospitals-to-hike-it-innovation)).
- Bain tells founders to "treat integration as the product" ([Bain](https://www.bain.com/insights/ai-in-indian-healthcare-delivery/)).
- Chains expect the HIS to stay the system of record for registration and billing.

**What it does:** configurable connectors per tenant:
- FHIR R4 REST using the NRCeS ABDM profiles, which include Appointment, Patient, Practitioner and Invoice ([NRCeS IG v6.5.0](https://nrces.in/ndhm/fhir/r4/index.html)).
- Vendor REST adapters.
- HL7 v2 (ADT and SIU messages) through an Open Integration Engine sidecar.
- Database or CSV batch for legacy systems.
- Signed webhooks.

Around those it adds slot hold-and-confirm against the HIS, retries, a dead-letter queue, idempotency keys, replay, credentials kept in a vault and a connector-health page. The HIS is the master for slots and bills by default.

**AI:** none in the sync path, on purpose. Mappings must stay deterministic and auditable.

**Users:** integration admins and SlotSense's implementation team.

**Builds on:** the booking service's appointment states and the Alembic-managed schema. Mirth Connect went closed-source from version 4.6, so bundle the community fork instead; its licence is unverified ([NextGen](https://www.nextgen.com/blog/industry-news/a-new-era-for-mirth-connect-by-nextgen-healthcare); [OIE](https://github.com/SagaHealthcareIT/open-integration-engine)).

**SaaS:**
- Plan: one standard HIS connector in Hospital; more and custom connectors in Hospital chain.
- Metered: connectors, each with a one-time setup fee.
- Each hospital sets: connector type, field mappings and sync schedule. A connector built for one HIS vendor is reused by every hospital on that HIS.

### F5. SaaS operations console

**Pain:** hospitals buy on service levels and predictable cost.
- A 2026 Odisha health-IT tender demands **at least 99% uptime**, a **4-hour fix** for critical incidents, and payment penalties below target ([Odisha RFP 2026](https://health.odisha.gov.in/sites/default/files/2026-06/RFP-Final%20C4.pdf)).
- An ICMR tender (5 June 2026) asks for 99.9% uptime and a security test by a CERT-In-empanelled auditor before deployment ([ICMR RFP](https://www.icmr.gov.in/icmrobject/uploads/Tender/1780892101_rfpdt05-06_2026.pdf)).

**What it does:**
- Guided onboarding: imports branches, departments, doctors and schedules from the HIS or a spreadsheet, and goes live branch by branch.
- Plans and feature switches per hospital; usage metering for messages, AI and call minutes; a monthly GST invoice to each hospital.
- White-label branding, a public status page with uptime against the SLA, and a support desk with response targets.
- The business numbers in "How SlotSense AI is sold" below, per tenant and per plan.

**AI:** none. Usage and AI cost per hospital are counted, not estimated.

**Users:** hospital admins and finance, and our operations and support team.

**Builds on:** the one-row `clinic_settings` table and the `audit_log` table (`apps/backend/src/clinic/db/models.py`), which become per-tenant settings and a per-tenant audit trail. No metering or billing exists today.

**SaaS:**
- Plan: every plan. Each hospital sees its plan, usage, invoices and the status page.
- Metered: this is where every meter in this document is counted, per hospital and per facility.
- Each hospital sets: feature switches within its plan, billing contacts, the GSTIN for each facility, and white-label branding.

## Patient identity

Indian hospitals verify patients in three layers:
- **At the front door:** OTP, ABHA or an ID document.
- **At the point of care:** two identifiers, such as name and date of birth.
- **In the back office:** matching against the master patient index.

Accreditation mandates only the second ([NABH 6th ed.](https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf)). F7 and F8 cover all three layers without ever touching an Aadhaar number.

### F6. Family booking: one phone, many patients

**Pain:** one phone books for the whole family, and India's identity systems already assume it.
- ABDM allows **up to six ABHA numbers per mobile** (error ABDM-1124) ([ABDM](https://docs.abdm.gov.in/docs/hiecm/v3/api/m1/errors)).
- The 2026 Aadhaar app stores up to five family profiles ([MediaNama](https://www.medianama.com/2025/12/223-explained-uidais-new-rule-aadhaar-based-verification/)).
- Families are also where mix-ups happen. Across six US NICUs, multiple-birth infants had **66.0 wrong-patient order events per 100,000 orders against 41.7** for single births, attributed to confusion within families ([PMC6714004](https://pmc.ncbi.nlm.nih.gov/articles/PMC6714004), search-summary level).
- SlotSense can't do this today. `patients.phone` and `patients.telegram_user_id` are unique, and there is no date-of-birth column (`models.py:159-171`).

**What it does:**
- Separates the account holder (the WhatsApp number) from the patients on it.
- Gives each dependant a full name, full date of birth, sex, relationship and timestamped consent from the account holder.
- Asks "who is this for?" with a picker, and confirms "Name (relationship, DOB)".
- Lets adult dependants claim their own profile later.
- Sends reminders to the account holder.

**AI:** the identity subgraph runs the picker. Patients are never selected from free text.

**Users:** caregivers and the front desk.

**Builds on:** the registration and consent flow, plus a reversible migration that moves phones to a contact table. Secondary summaries of the DPDP Fourth Schedule exempt clinical establishments from verifiable parental consent for a child's health services, but not for marketing ([dpdpa.com](https://www.dpdpa.com/schedule/schedule4.html)). Counsel should confirm the booking use before May 2027.

**SaaS:**
- Plan: every plan.
- Metered: nothing.
- Each hospital sets: the relationship list and how many members one phone can hold, up to ABDM's six.

### F7. Identity check 1: two identifiers and duplicate-record guard

**Pain:** wrong-patient selection and duplicate hospital IDs.
- NABH's 6th edition, in force since January 2025, requires "at least two identifiers" (COP.1.b) and a unique ID generated at registration (AAC.2.b) ([NABH](https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf)).
- Mobile numbers fail as identity keys. The CAG found **7,49,820 PM-JAY beneficiaries linked to 9999999999** ([Business Standard](https://business-standard.com/india-news/nearly-750-000-recipients-of-pmjay-linked-to-same-phone-number-cag-report-123080900450_1.html)).
- No Indian duplicate-UHID rate has been published.

**What it does:**
- The bot and the desk confirm full name plus full date of birth before every booking and check-in, and print both on the token.
- A matcher first compares exactly on ABHA number or address and on the HIS UHID.
- It then scores phonetic name, date of birth, sex, mobile and pincode.
- Likely duplicates go to a merge-review queue. Nothing is merged automatically, because published probabilistic matching reached only **0.64 sensitivity** even at near-perfect precision ([JAMIA, PMC9277641](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC9277641/)).

**AI:**
- Classical match scoring, not an LLM.
- LangGraph pauses for staff approval of each merge.
- Reviewed decisions tune the thresholds.

**Users:** the front desk and the medical-records department.

**Builds on:** the patients table, the audit log and the staff dashboard.

**SaaS:**
- Plan: every plan; a safety feature, never an upsell.
- Metered: nothing.
- Each hospital sets: match thresholds and which identifiers print on the token.

### F8. Identity check 2: ABHA verification, pre-registration and Scan & Share

**Pain:** registration queues.
- A peer-reviewed time-motion study of 1,565 patients in eight public hospitals (January 2026) found that Scan & Share cut mean registration-queue wait **from 7.2 to 1.2 minutes** (median 2.0 to 1.0) ([BMC HSR 2026](https://link.springer.com/article/10.1186/s12913-026-16042-4)). Patients chose their own pathway, so this is an association, not proof of cause.
- The government's claim of "one hour to 2–5 minutes" does not state its method ([PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/jul/doc202676912801.pdf)).
- No private-hospital data exists.

**What it does:**
- During WhatsApp booking, verifies an existing ABHA by OTP or creates one through ABDM's V3 M1 APIs. NHA, not SlotSense, performs the Aadhaar authentication ([ABDM M1](https://docs.abdm.gov.in/docs/hiecm/v3/milestones/m1)).
- Stores the ABHA number and address as a verified identifier.
- On arrival, the patient scans the counter QR. SlotSense's endpoint replies inside ABDM's 30-second window with a token pre-filled from the booking, then pushes the queue position on WhatsApp ([ABDM Scan and Register](https://docs.abdm.gov.in/docs/hiecm/v3/use-cases/scan-and-register)).
- Never stores Aadhaar numbers. Section 8A(4) of the Aadhaar Act bars offline verifiers from storing them ([UIDAI](https://uidai.gov.in/en/aadhaar-act)).

**AI:** none.

**Users:** patients and registration staff.

**Builds on:** walk-in registration, the daily schedule and the HFR ID per branch from F1.

**Go-live:** needs empanelled functional testing, a WASA audit by a CERT-In-empanelled firm and an NHA committee demo ([ABDM going live](https://docs.abdm.gov.in/docs/hiecm/v3/getting-started/going-live)). New PM-JAY empanelment reportedly requires an ABDM-enabled HMIS from 1 March 2026 ([ClaimsLens](https://www.claimslens.com/blog/pmjay-tms-vs-nhcx)). Not verified: whether NHA allows many hospitals' facility IDs under one vendor client ID.

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: nothing billed; verifications are counted for reports.
- Each hospital sets: its facility's HFR ID and counter QR codes.

## Access and front office

How patients reach the right doctor, by chat, phone or in person.

### F9. Doctor profiles for patients

**Pain:** patients choose by specialty and language, but hospital information is often English-only.
- Hyderabad's Gandhi Hospital posts its OPD hours in English that many visitors can't read ([The News Minute](https://www.thenewsminute.com/amp/story/telangana/hyd-health-files-how-language-barrier-affects-patients-gandhi-hospital-87024)).
- A FICCI-EY report found 83% of patients increasingly seek objective information ([EY](https://ey.com/en_in/newsroom/2025/10/transparency-drives-patient-choice-9-in-10-indians-willing-to-pay-more-for-certified-healthcare-ficci-ey-parthenon-report)).
- Profiles now carry legal risk. NMC's **Guidelines on Ethical Advertising (6 October 2026)** allow a factual directory with qualifications, registration details, availability and fees. They ban testimonials, "best doctor" claims, paid ranking of doctors and unlabelled AI-generated content, with penalties up to removal from the register ([Medical Dialogues](https://medicaldialogues.in/health-news/nmc/nmc-issues-ethical-advertising-public-communication-guidelines-for-doctors-hospitals-details-180731)).

**What it does:**
- Each profile shows: photo, recognised qualifications, council registration number, HPR ID, department, languages spoken, branches and OPD hours, next free slot and consultation fee.
- Ranking is neutral: by availability, distance to the branch and language match.
- A shareable WhatsApp card.

**AI:** optional bio drafts, labelled as AI-generated and published only after staff approval.

**Users:** patients. Admin staff edit the profiles.

**Builds on:** the `doctors` table, which holds only name and specialty, and the `list_doctors` tool. Fees exist today only as approved FAQ text in `clinic_info`, so this feature adds a structured fee master shared with F19.

**Added in version 2:** a verified-visit rating summary from F18, shown only if the hospital switches it on.

**SaaS:**
- Plan: every plan.
- Metered: nothing.
- Each hospital sets: which profile fields show, and whether rating summaries appear (off by default).

### F10. Multilingual AI chat assistant

**Pain:** phone lines and front desks can't keep up across languages and hours.
- Bain rates chatbot-led appointment scheduling as "ready to scale" ([Bain](https://www.bain.com/insights/ai-in-indian-healthcare-delivery/)).
- Narayana's patient-facing bots handle **35,000+ interactions a day** ([Narayana MD&A](https://www.indiainfoline.com/company/narayana-hrudayalaya-ltd-share-price/management-discussions/45107)).
- Manipal's MAI works in English, Hindi and regional languages ([MAI](https://www.manipalhospitals.com/mai/)).
- Indian outcome figures are vendor claims. Voiceoc, for example, reports 30.93% fewer care calls ([Voiceoc](https://voiceoc.com/us/voiceoc-helps-india-based-hospital-generate-%e2%82%b9168000-worth-new-bookings-per-month-reduce-customer-care-calls-by-30-93/)).
- SlotSense's own blocker is speed: **p95 reply time is 20.3 seconds** against a 5-second target, and the free-tier model alone takes 6–7 seconds per call (`README.md:23`).

**What it does:**
- Rebuilds the agent loop as a LangGraph supervisor that routes each turn to a specialist subgraph: booking, knowledge, family and identity, payments and estimates, or handoff.
- Answers questions from the approved knowledge base, with citations.
- Supports English, Hindi and the tenant's regional language through staff-approved translations.
- Hands off to a staff inbox with a response-time SLA.
- Resumes interrupted conversations from Postgres checkpoints.

**AI:**
- Supervisor and specialist subgraphs.
- Hybrid RAG.
- Human-in-the-loop interrupts.
- Deterministic emergency and grounding checks around every LLM call.

**Users:** patients. Call-centre staff take the handoffs.

**Builds on:**
- the eight existing tools in `agent/tools.py`: `list_doctors`, `check_availability`, `book_appointment`, `list_my_appointments`, `cancel_appointment`, `reschedule_appointment`, `get_clinic_info` and `handoff_to_staff`;
- `grounding.py` and `guardrails.py`;
- handoff tickets and emergency alerts;
- the 38-scenario evaluation suite.

**SaaS:**
- Plan: English and Hindi in Clinic; regional languages in Hospital and Hospital chain.
- Metered: AI conversations, against a monthly allowance. AI cost is counted per hospital.
- Each hospital sets: languages, approved answers, handoff hours, and the emergency number and phrases (already a per-clinic setting today).

### F11. AI voice receptionist

**Pain:** many patients still book by phone, and calls go unanswered at peak hours.
- No peer-reviewed or audited Indian figures exist, so the pilot measures answer rates first.
- Language decides access: a US secret-shopper study booked **61% of English callers but only 19% of Mandarin callers** ([TechTarget, on a JAMA Netw Open study](https://www.techtarget.com/patientengagement/news/366588456/Low-language-access-limits-patient-appointment-scheduling)).
- Since 27 November 2026, TRAI requires hospital companies with ₹500 crore or more turnover to place service calls from the 1601 series ([TRAI direction](https://www.trai.gov.in/sites/default/files/2026-11/Direction_27112026.pdf)).
- TRAI's September 2026 amendment to the commercial-communication rules also covers AI-voice calls ([TRAI](https://www.trai.gov.in/sites/default/files/2026-09/PR_No119of2026.pdf)).

**What it does:**
- Answers the hospital's existing number around the clock (by call forwarding) in English, Hindi and regional languages; books, reschedules, cancels and answers FAQs.
- Warm transfer to a person with a summary. Emergency words go straight to the casualty desk, and the caller is told to dial 108 or 112.
- Identity by caller number plus name and date of birth, with an OTP for sensitive changes; never by voice alone.
- Outbound reminder calls only from each hospital's own registered numbers.

**AI:** a real-time speech model uses the same booking tools as chat. The target is about 1.5 seconds per reply as the caller hears it, measured in the pilot. The agent graph writes the call summary afterwards.

**Users:** patients who phone; the contact centre takes transfers.

**Builds on:** the chat agent's booking tools (`list_doctors`, `check_availability` in `apps/backend/src/clinic/agent/tools.py`) and the emergency number and phrases already stored in `clinic_settings`. Full evidence: `research_notes/Hospital SaaS phase 2 additions/voice_ai_receptionist.md`.

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: AI voice minutes, against a monthly allowance per facility, then a per-minute rate. Voice is the largest usage cost.
- Each hospital sets: its numbers and call forwarding, the casualty-desk number, call hours, languages and outbound caller ID.

### F12. Contact centre and enquiry desk

**Pain:** enquiries arrive from Google, ads, walk-ins and referring doctors, and replies are slow.
- CK Birla Hospital reported **6 to 8 hour response times** before it tracked enquiries centrally (vendor case study) ([LeadSquared](https://www.leadsquared.com/case-studies/ck-birla-hospital-increases-patient-conversions/)).

**What it does:**
- One inbox for calls, WhatsApp, web chat and email, with call recording, callbacks and supervisor monitoring.
- Every enquiry tracked from source to booking and revenue, including OPD visits, surgeries and health-check packages.
- Referral intake from partner doctors and between branches, tracked by source, with no referral commissions.

**AI:** summarises calls and chats, tags enquiry intent, and drafts quality scores that a supervisor confirms.

**Users:** call-centre agents, supervisors, and marketing and referral teams.

**Builds on:** the handoff tickets (`handoff_tickets`) that staff already work from the dashboard.

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: call minutes on the hospital's phone lines. Staff seats are included.
- Each hospital sets: queues, working hours, response targets, enquiry sources and referral partners.

### F13. Smart OPD queue and live wait time

**Pain:** long OPD waits.
- In a 2026 Jharkhand study, **58.3% of OPD patients waited over 3 hours** in total, and longer waits sharply cut satisfaction and willingness to return ([Cureus 2026](https://pmc.ncbi.nlm.nih.gov/articles/PMC13682416/)).
- NABH KPI 22 asks for the OPD waiting time measured exactly ([NABH 6th ed.](https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf)).

**What it does:**
- One token sequence for booked and walk-in patients, a doctor "call next" button and waiting-hall display screens.
- WhatsApp updates such as "You are 3rd for room 12, about 15 minutes", and doctor delay or leave alerts with one-tap rebooking.
- Measures KPI 22 from the scheduled time (or arrival, for walk-ins) to the consultant starting.

**AI:** an ML wait estimate from each doctor's live pace.

**Users:** patients, doctors, the front desk and the quality team.

**Builds on:** attendance marking: staff already mark each appointment `completed` or `no_show` (`apps/backend/src/clinic/api/routes_staff.py:82`). The queue adds arrival and "consultant started" times. Full evidence: `research_notes/Hospital SaaS phase 2 additions/feedback_queue_followup.md`.

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: queue updates, as WhatsApp messages.
- Each hospital sets: token format, waiting-hall screens and delay-alert thresholds.

### F14. No-show prevention and smart waitlist

**Pain:** patients forget, and rescheduling is hard.
- Among 100 patients who booked online at an Indian tertiary teaching hospital and didn't attend, **forgetfulness (4.05 of 5) and missing reminders (4.00)** ranked highest. Distance didn't matter, and inflexible rescheduling mattered more than demographics ([Khaliq et al., IJCMPH 2026](https://dx.doi.org/10.18203/2394-6040.ijcmph20262291)).
- In a randomised trial at UMC Utrecht, phone outreach targeted by a risk model cut the odds of a no-show (**OR 0.69**) ([UMC Utrecht](https://www.uu.nl/en/research/ai-labs/ai-clinical-operations-lab/projects/no-show-prediction-model-predicting-missed-appointments-and-providing-targeted-telephone-support-in)).
- Top US health systems filled 38.8% of waitlist offers. Waitlist-booked visits were missed 3.1% of the time, against 6.6% overall ([JMIR 2026](https://www.jmir.org/2026/1/e90091/PDF)).
- The "32% Indian no-show rate" quoted online traces to no study.

**What it does:**
- Several WhatsApp reminders per appointment.
- One-tap rescheduling.
- A waitlist that auto-fills cancelled slots: the first patient to accept gets the slot, and offers expire.
- A daily call list of the highest-risk bookings.
- Overbooking suggestions that only staff can apply.

**AI:** a no-show risk score. It starts with rules (lead time, past no-shows) and moves to a model pooled across each chain once enough data builds up.

**Users:** patients, the front desk and the call centre.

**Builds on:** the existing 24-hour reminder with Confirm, Reschedule and Cancel buttons, and staff attendance marking (`reminders`, `appointments.attendance_marked_at`).

**SaaS:**
- Plan: reminders and waitlist in every plan; risk scores in Hospital and Hospital chain.
- Metered: reminder messages.
- Each hospital sets: the reminder schedule (today 24 hours and 2 hours before), waitlist rules and overbooking limits. Risk models learn only from that hospital's or chain's own data.

## Care after the consultation

Prescriptions, reports, follow-ups and the patient's voice. All four were added in version 2.

### F15. E-prescription and reports on WhatsApp

**Pain:** patients can't follow their prescriptions.
- In a 2025 Kolkata study, 96% of prescriptions were legible, yet **36.8% of patients understood them poorly** ([Medical Dialogues](https://medicaldialogues.in/medicine/news/handwritten-prescriptions-pose-barrier-to-patient-understanding-indian-study-finds-150068)).
- The Punjab & Haryana High Court (August 2025) made legible prescriptions part of the right to health ([Bar & Bench](https://www.barandbench.com/news/doctors-handwriting-ph-high-court-declares-patients-have-fundamental-right-to-legible-medical-prescriptions)).

**What it does:**
- A fast prescription pad for doctors (templates, favourites, generic names, registration number, e-signature), written back to the HIS. Used where the HIS has none.
- The prescription PDF on WhatsApp with a verification QR and a medicine schedule in the patient's language; sent to the patient's chosen pharmacy with consent.
- Lab and radiology "report ready" alerts with OTP-protected delivery, a hold on sensitive results, and family access only when the patient approves. Records link to the patient's ABHA through the HIS, or through SlotSense AI where the HIS can't.

**AI:** drafts the prescription from the doctor's dictation; the doctor checks and signs every line. AI never prescribes, as the Telemedicine Practice Guidelines require.

**Users:** doctors, patients and families, and the lab and radiology teams.

**Builds on:** nothing clinical exists today; this is a new module that writes back through the integration hub (F4). Full evidence: `research_notes/Hospital SaaS phase 2 additions/eprescription_teleconsult_reports.md`.

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: documents delivered, and storage.
- Each hospital sets: prescription templates and letterhead, rules for holding sensitive results, and partner pharmacies.

### F16. Video teleconsultation for follow-ups

**Pain:** follow-ups cost patients a day of travel.
- An eastern-India rheumatology tele-clinic saved patients a median **7 hours and about ₹6,700 per visit** ([NMJI](https://nmji.in/addressing-disparities-in-rural-and-remote-access-for-rheumatology-practice-through-a-transformative-tele-healthcare-delivery-system-experience-of-a-large-cohort-of-patients-in-eastern-india)).
- India's eSanjeevani passed 50 crore teleconsultations in 2026 ([DD News](https://ddnews.gov.in/en/esanjeevani-crosses-50-crore-milestone-women-account-for-57-of-utilisation/)).

**What it does:**
- Book, pay and join from a WhatsApp link in the browser, with no app to install.
- Built-in Telemedicine Practice Guidelines checks: follow-up rules, medicines allowed by consult type, recorded consent, and an adult present for minors.
- E-prescription straight after the call (F15), with video hosted in India.

**AI:** none. Compliance checks are fixed rules.

**Users:** patients far from the hospital, and doctors.

**Builds on:** the booking flow, payments (F19) and the prescription pad (F15).

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: video minutes.
- Each hospital sets: which doctors and departments offer video, their fees and follow-up rules.

### F17. Follow-up and discharge journeys

**Pain:** discharge instructions don't reach patients, and reminders alone don't bring them back.
- Only **31% of discharge notes** in three Indian hospitals had all the key information, and poor discharge communication was linked to death ([PLoS ONE 2020](https://pmc.ncbi.nlm.nih.gov/articles/PMC7159187/)).
- An Indian trial found WhatsApp reminders alone did not raise follow-up attendance (21.8% vs 19.6%) ([BMC Public Health 2024](https://pmc.ncbi.nlm.nih.gov/articles/PMC11382525/)).

**What it does:**
- Discharge and visit instructions in the patient's language, from templates the hospital's doctors approve.
- One-tap follow-up booking and medicine reminders taken from the e-prescription, not just reminder texts.
- Symptom check-ins after discharge: warning signs go to a nurse queue with a response target.

**AI:** fixed warning-sign rules always escalate; AI can add flags but never remove them, and never gives clinical advice. A nurse reviews every flag.

**Users:** patients and caregivers, nurses and doctors.

**Builds on:** the reminder job and its `reminders` table, and the clinic-notice outbox (`notifications`).

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: journey messages.
- Each hospital sets: journey templates approved by its own doctors, warning-sign rules and nurse response targets.

### F18. Feedback, complaints and verified doctor ratings

**Pain:** patients choose by reviews, and hospitals must handle complaints properly.
- **36% of urban Indians** regularly use reviews to choose healthcare, the highest of the markets YouGov surveyed in 2022 ([YouGov](https://yougov.com/articles/44679-do-consumer-reviews-guide-healthcare-choice)).
- NABH makes complaint redressal a core standard (PRE.7), while NMC bans paid ranking and fake or paid reviews ([NABH 6th ed.](https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf)).

**What it does:**
- A short WhatsApp survey after every completed visit: one verified rating per appointment, and the same invitation for every patient.
- Complaint tickets with the hospital's own deadline, escalation and corrective-action tracking.
- Doctor and branch scorecards for management. Public rating summaries are off by default: no incentives, no hiding of negatives, method shown, no published testimonials, never paid placement.

**AI:** tags each comment's topic, such as billing, waiting or staff. Staff decide severity and closure.

**Users:** patients, the quality team, branch heads and doctors.

**Builds on:** appointments that staff mark `completed`, which trigger the survey.

**SaaS:**
- Plan: surveys and complaints in every plan; doctor and branch scorecards in Hospital and Hospital chain.
- Metered: survey messages.
- Each hospital sets: survey questions, complaint deadlines and escalation, and whether public summaries appear (off by default).

## Money, knowledge and insight

Faster payments, clear costs, current SOPs and numbers leaders trust.

### F19. Billing and payments, UPI-first

**Pain:** billing queues and unmatched collections.
- In a Raigad time-motion study, billing for lab investigations took **30–45 minutes** for some patients ([BVMJ 2023](https://mcpune.bharatividyapeeth.edu/media/pdfs/journals/bvmj.in/journal/khot_2023.pdf), abstract level).
- UPI works even for deposits, because hospitals have a **₹5 lakh per-transaction UPI limit** ([Business Today](https://businesstoday.in/personal-finance/news/story/upis-increased-transfer-limit-for-hospitals-will-be-applicable-from-january-10-npci-411989-2024-01-05)).

**What it does:**
- Optional pay-to-confirm for OPD slots, set per department.
- Payment links, plus native WhatsApp payment cards through Razorpay or PayU ([Meta Payments](https://developers.facebook.com/documentation/business-messaging/whatsapp/payments/payments-in/overview)).
- A dynamic QR code at the counter.
- Refunds only to the original payment method.
- Payment receipts that carry the HIS's tax tags. The statutory bill stays in the HIS.
- A daily reconciliation that matches each gateway payment to its appointment and HIS receipt, and lists any gaps.

**Design rule:** SlotSense never holds funds. Money settles to the hospital's own merchant account. That keeps SlotSense outside RBI's payment-aggregator rules, which require **₹15 crore net worth**, and outside the card-storage ban ([RBI](https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12896&Mode=0)). Deposits remain an option to A/B-test, because no Indian evidence shows that they cut no-shows.

**AI:** none in the money path. The agent only sends links and reports status confirmed by the gateway's webhook.

**Users:** patients, cashiers and finance.

**Builds on:** the Confirm gate. A booking becomes "confirmed when the signed webhook arrives".

**Unresolved:** NPCI's 0.4% fee on UPI payments above ₹2,000 from 15 October 2026 conflicts with Razorpay's December page, which calls UPI MDR-free ([SCC Online](https://www.scconline.com/blog/post/2026/09/16/npci-released-upi-mdr-faqs-explained/); [Razorpay](https://razorpay.com/pricing/)).

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: nothing: patient money settles in the hospital's own gateway account, and SlotSense AI takes no share.
- Each hospital sets: its own gateway account (credentials encrypted per hospital), pay-to-confirm by department, and refund rules.

### F20. Cost estimates and cashless-insurance companion

**Pain:** surprise costs and slow cashless discharge.
- Insurers mostly meet IRDAI's clock. **96.69% of final authorisations** came within 3 hours from August 2024 to May 2025 ([Upstox, Lok Sabha reply](https://upstox.com/news/personal-finance/insurance/how-long-does-cashless-health-insurance-claim-authorisation-take-latest-irdai-rules-and-data/article-185553/)).
- Patients report otherwise. In a self-selected LocalCircles survey of 30,366 people, only 8% said discharge was instant and **21% waited 24–48 hours** ([Outlook Money](https://www.outlookmoney.com/amp/story/personal-finance/premiums-rising-fast-but-health-insurance-claims-still-test-patients-patience-localcircles-survey)). Over half of claimants reported rejection or partial approval ([Business Today](https://www.businesstoday.in/personal-finance/insurance/story/insurance-claims-over-50-health-cover-claims-faced-rejection-or-partial-approval-says-survey-459394-2025-01-02)).
- The gap sits in the hospital's paperwork before the request is sent.
- NABH PRE.6 gives patients a right to information on expected costs ([NABH](https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf)).

**What it does:**
- An itemised estimate from the HIS tariff, covering the package, room category and payer, with likely non-payables and the patient's share. It is sent as a dated PDF.
- Collects the policy card and e-card before admission.
- Sends status updates driven by HIS or TPA-desk events: pre-authorisation, queries, approved amount and final authorisation.
- Records timestamps that prove when the 3-hour clock started. Under IRDAI rules, the insurer pays any extra charges after 3 hours ([IRDAI](https://irdai.gov.in/documents/37343/365525/%e0%a4%b8%e0%a5%8d%e0%a4%b5%e0%a4%be%e0%a4%b8%e0%a5%8d%e0%a4%a5%e0%a5%8d%e0%a4%af+%e0%a4%ac%e0%a5%80%e0%a4%ae%e0%a4%be+%e0%a4%b5%e0%a5%8d%e0%a4%af%e0%a4%b5%e0%a4%b8%e0%a4%be%e0%a4%af+%e0%a4%aa%e0%a4%b0+%e0%a4%ae%e0%a4%be%e0%a4%b8%e0%a5%8d%e0%a4%9f%e0%a4%b0+%e0%a4%aa%e0%a4%b0%e0%a4%bf%e0%a4%aa%e0%a4%a4%e0%a5%8d%e0%a4%b0+_+Master+Circular++on+Health++Insurance+Business++29052024.pdf/5e707a91-b5de-1ec1-cf18-b66273a6839d?t=1716962621002&version=1.0)).
- Collects the patient's share through F19.
- Never blocks emergency care for payment, a principle Kerala's High Court upheld ([LiveLaw](https://www.livelaw.in/amp/high-court/kerala-high-court/hospitals-must-display-rates-mustnt-deny-emergency-care-kerala-high-court-clinical-establishments-act-311315)).

**AI:** reads the fields off the policy card and checks documents for completeness. The TPA desk confirms every result. This is unproven, so the pilot should measure first-time-right submissions. Insurers and TPAs are already automating their side: Medi Assist reports **45%+ of pre-authorisations processed straight through** ([Investing.com](https://www.investing.com/news/company-news/medi-assist-q2-fy27-slides-margins-expand-as-integration-completes-93CH-4989838)).

**Users:** patients and families, the TPA desk and billing.

**Builds on:** F3, F4 and F19.

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: documents read by AI, counted as cost.
- Each hospital sets: tariffs, packages, the payer list and TPA desk contacts.

### F21. Staff knowledge hub for SOPs, policies and rules

**Pain:** staff working from the wrong version of an SOP.
- NABH requires "an effective process for document control" (IMS.6.a).
- Its guidance requires controlled documents at the point of use around the clock, with obsolete copies removed everywhere ([NABH](https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf)).
- Evidence that hospitals pay for SOP assistants is thin, limited to one vendor's claim of 18–30% better first-time-right handling ([CXOToday](https://cxotoday.com/media-coverage/stratbeans-enables-healthcare-enterprises-to-streamline-training-and-sop-management-with-ai-powered-learning-intelligence/)). So this feature reuses the patient assistant's knowledge base rather than standing alone.

**What it does:**
- A controlled-document register: code, version, approval and review dates, and approver.
- An approval workflow and review-due reminders.
- Automatic archiving of superseded versions.
- Read-and-acknowledge tracking by branch and department.
- NABH control boxes on exported documents.
- A staff assistant that answers only from current approved versions, citing document code and version.

**AI:** a RAG pipeline:
- Docling parses the documents.
- pgvector search and Postgres full-text search run side by side, and their results are fused.
- A multilingual reranker orders the results.
- The assistant refuses when an answer isn't grounded, and routes unanswered questions to the document's owner.

Retrieval can be strong: a NICE-guideline system found the right passage in the top 10 results for **99.1% of 7,901 queries** (preprint) ([arXiv 2510.02967](https://www.arxiv.org/pdf/2510.02967)). But free-form rewriting adds hallucination risk in compliance settings ([Research Square](https://www.researchsquare.com/article/rs-11288339/v1)), so answers quote the source text.

**Users:** all staff, and the quality and NABH coordinators.

**Builds on:** `clinic_info`, the staff-approved FAQ store, which becomes one knowledge base with patient and staff scopes.

**SaaS:**
- Plan: Hospital and Hospital chain.
- Metered: document storage and AI answers, counted as cost.
- Each hospital sets: the document register, approvers and review cycles. Its documents are searchable only by its own staff.

### F22. Chain analytics and NABH quality KPIs

**Pain:** chain COOs can't compare branches.
- Boards track digital revenue. Max reported **~29% of revenue** from online marketing and web appointments in the first half of FY26 ([Max IR](https://max-website20-images.s3.ap-south-1.amazonaws.com/November_17_2025_Investor_Presentation_75ba88ef8b.pdf)).
- Half of Indian providers plan BI investments ([EY](https://www.ey.com/en_in/newsroom/2025/09/indian-hospitals-to-hike-it-innovation)).
- NABH KPI 22 defines OPD waiting time exactly: from the scheduled time to when the consultant starts, reported monthly with no sampling ([NABH](https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf)).

**What it does:** reports per branch, department and doctor on:
- the patient funnel, from enquiry to booking to arrival to no-show;
- slot utilisation;
- NABH KPIs 22 and 23;
- revenue by booking channel;
- AI containment and handoff rates, and cost per booking;
- consent and rights-request SLAs;
- ABHA linkage.

It also produces branch league tables and scheduled exports.

**AI:** none for the numbers. Natural-language querying waits, because off-the-shelf text-to-SQL scored near zero on a real enterprise warehouse ([BEAVER](https://arxiv.org/html/2409.02038v2)).

**Users:** the COO, CFO, quality team and branch heads.

**Builds on:** the weekly numbers and attendance marking. Dashboards are built natively in Next.js on row-level-secured materialised views. KPI 22 needs a "consultant started" timestamp, either from the HIS or from a doctor's "call next" button.

**SaaS:**
- Plan: Hospital chain, with embedded BI (Superset or Metabase) as a paid add-on.
- Metered: nothing.
- Each hospital sets: KPI targets, branch groupings and scheduled export recipients.

## How SlotSense AI is sold

One platform, sold to many hospitals on a yearly subscription. Each hospital or chain is a **tenant**: its data, settings, staff, branding and usage are its own, and a new hospital goes live by configuration, never by custom code. Figures below come from `research_notes/Hospital SaaS phase 2 additions/saas_commercial_model.md` (12 December 2026), which labels each one as verified or not.

### Three plans, priced per facility

| Plan | For | Includes | Usage |
|---|---|---|---|
| Clinic | A single clinic or day-care centre | F2, F3, F5, F6, F7, F9, F10 (English and Hindi), F14 (reminders and waitlist), F18 (surveys and complaints). Phase 1 already runs the core of this plan on Telegram | Monthly allowance of WhatsApp conversations per facility |
| Hospital | A multispecialty hospital | Everything in Clinic, plus F1 (departments), F4 (one standard HIS connector), F8, F10 (regional languages), F11 to F13, F14 (risk scores), F15 to F17, F18 (scorecards), F19 to F21 | Monthly allowance of WhatsApp conversations and AI voice minutes per facility |
| Hospital chain | Groups running many hospitals or branches | Everything in Hospital, plus F1 (multi-hospital and branch administration with single sign-on), F4 (full integration hub), F22. Option: a dedicated database and customer-managed keys, priced higher | Allowances pooled across the chain's facilities |

Add-ons on any plan where the base feature exists: extra voice minutes and WhatsApp conversations, extra HIS connectors, extra languages, embedded BI and faster support targets. The product website (`apps/site`) shows the same plan names and contents.

### Pricing model

- **Priced per facility per year, billed annually in advance.** Not per bed and not per staff seat: front-desk work follows appointments and calls, not beds, and Indian hospitals already buy software per care centre or per hospital ([Healthray](https://healthray.com/pricing/); [MocDoc](https://mocdoc.com/util/hms-pricing)). Bed or OPD bands only place a hospital in a size band, and staff seats are included.
- **A one-time onboarding fee per facility** covers the HIS connector, WhatsApp number and templates, voice-flow tuning and data import. MocDoc charges ₹50,000 to ₹1.5 lakh by hospital size. Onboarding is kept out of recurring revenue.
- **Included usage, then published overage rates.** Each facility gets a monthly allowance of WhatsApp conversations and AI voice minutes, with a per-conversation and per-minute rate above it. WhatsApp messages pass through at Meta's rate plus a published markup: Indian providers charge ₹0.128 to ₹0.150 per service or utility message against Meta's ₹0.115 ([Interakt](https://www.interakt.shop/pricing/); [AiSensy](https://aisensy.com/pricing)).
- **Monthly billing** is available at a premium; Interakt, AiSensy and Zoho give 10 to 20% off for yearly billing. Contracts carry an annual price-revision clause, as Healthray's do.
- **Chains** sign one master agreement, usually for three years, with usage pooled across branches. Government buyers pay against milestones (the 2026 Odisha tender pays 20% on passing the security audit and 25% at go-live) and expect a 3 + 2 year term ([Odisha RFP 2026](https://health.odisha.gov.in/sites/default/files/2026-06/RFP-Final%20C4.pdf)).
- **Patient payments never pass through SlotSense AI.** They settle into each hospital's own gateway account, and the hospital pays its gateway's fee. Taking a share of patient payments is not part of Phase 2; Razorpay Route is the published mechanism if that changes, after a payment-aggregator compliance check.
- **Market reference, not our price:** MocDoc HMS lists ₹3 to 15 lakh a year (up to 20 to 100 beds), Healthray's healthcare CRM ₹96,000 to ₹1.8 lakh per care centre a year, and Eka Clinic Pro ₹1 lakh a year after discount, all before GST ([Eka Care](https://eka.care/practice-management/plan-pricing)). Large HMS vendors (Practo Insta, KareXpert, Kranium) quote privately.

### What each unit of usage costs us

Estimates from list prices in December 2026; the pilot measures the real figures. They set the allowances and overage rates, and the operations console (F5) compares them with what each hospital pays.

| Unit | Cost to us | Basis |
|---|---|---|
| WhatsApp booking chat | About **₹1.3 to 1.8** for six bot replies, a confirmation and two reminders, including AI tokens | Meta ₹0.115 per service or utility message; since 1 October 2026 bot replies are charged after 1,000 free a month per number ([Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing.md)) |
| One WhatsApp reminder | **₹0.115** | Meta utility rate |
| Three-minute AI phone call | About **₹5 to 7.5** | ₹0.38 a minute for the phone line plus ₹1.30 to 2.13 a minute for the real-time speech model ([Plivo](https://www.plivo.com/voice/pricing/in/); [Gemini pricing](https://aistudio.google.com/docs/pricing)) |
| Patient payment | Paid by the hospital, not us: **2.36%** of the amount | Razorpay 2% plus 18% GST on the fee ([Razorpay](https://razorpay.com/pricing/)) |

Voice is the largest usage cost, so voice minutes get their own allowance and rate. The 1,000 free service messages cover about 166 six-reply chats per number per month. Every hospital's WhatsApp account must be billed in rupees by **31 December 2026**: Meta stops delivering messages from non-INR accounts on 1 January 2027.

### Billing, GST and TDS

- Prices are quoted plus **18% GST**. The GST exemption covers health care given by hospitals, not software sold to them ([Notification 11/2017](https://gstcouncil.gov.in/sites/default/files/2024-05/download_4.pdf); [Notification 12/2017](https://gstcouncil.gov.in/sites/default/files/2024-05/download_6_0.pdf)).
- Hospitals mostly make exempt supplies, so they probably cannot claim this GST back and will treat it as a real cost. **Not verified:** a chartered accountant must confirm.
- Hospitals deduct TDS from payments above **₹50,000 a year** ([Budget 2025 memo](https://www.indiabudget.gov.in/budget2025-26/doc/memo.pdf)), so finance reconciles each invoice against the tax credit statement. **Not verified:** the rate (2% or 10%) depends on how the fee is classified; a chartered accountant must confirm.
- E-invoices (IRN) become mandatory once our turnover passes **₹5 crore**, and must be reported within 30 days once it passes ₹10 crore ([GST Council](https://gstcouncil.gov.in/node/4365)).
- Each invoice goes to the GSTIN the customer names for that facility, with a usage breakdown per facility. Chains pay by bank transfer against invoice; smaller customers by card or UPI Autopay mandate (Razorpay Subscriptions: cards 0.9% plus the platform fee; UPI Autopay priced on request).

### Today's system, made multi-tenant

Phase 1 runs one clinic per installation: no table has a tenant column (`apps/backend/src/clinic/db/models.py`, checked 12 December 2026). Every existing feature stays and gains a tenant boundary:

| Existing capability | Today | As a SaaS |
|---|---|---|
| Booking assistant on Telegram | One bot per installation, from `TELEGRAM_BOT_TOKEN` in the environment | Each hospital's own channels, with credentials encrypted per tenant. Every incoming message is matched to a tenant before any data is read |
| Patients and consent | `patients.phone` and `patients.telegram_user_id` are unique across the whole database | Unique within a tenant, with one record per patient across a chain's branches (F1) and linked family members (F6) |
| Clinic settings | One row (`clinic_settings.id` defaults to 1): hours, emergency number and phrases, cut-off, booking window and limits | One settings row per tenant with branch overrides; limits from the tenant's plan are enforced in code |
| Doctors, hours, leave and slots | A partial unique index stops two booked appointments for one doctor at one time | A tenant column on every table. The index still holds because each doctor belongs to one tenant; slot search is scoped to the tenant and branch |
| Reminders and clinic notices | One job for the installation: 24 hours before (Confirm, Reschedule, Cancel) and 2 hours before (with the address) | The same jobs serve every tenant, in each tenant's time zone and channel, and count each message against that tenant's usage |
| Emergency alerts and handoff tickets | One queue | A queue per tenant and branch; alerts reach only that hospital's staff |
| Clinic answers (`clinic_info`) | One clinic's approved answers | Per tenant, later inside the knowledge hub (F21) with tenant-isolated search |
| Staff accounts and sign-in | All staff belong to the one clinic | Staff belong to a tenant, with branch or department roles, multi-factor login and single sign-on for chains |
| Activity log and weekly numbers | One `audit_log` and one report for the installation | Per tenant; the log is tamper-evident and exportable for the hospital's audits, and our own staff's access to a tenant is logged too |
| AI model access | One `GEMINI_API_KEY` | Vertex AI in Mumbai on our account, with tokens counted per tenant and per-tenant rate limits so one hospital cannot slow the others |

How isolation is enforced:
- **Pooled by default.** Tenants share the application and database, with a tenant ID on every row and Postgres row-level security as a second lock behind the application's checks. Table owners and roles with BYPASSRLS skip those policies, so tables use `FORCE ROW LEVEL SECURITY` and the application connects with a role that owns nothing ([PostgreSQL docs](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)). Index every column the policies filter on ([Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security)).
- **The tenant is set for each transaction** from the signed-in staff member or the channel number a message arrived on, never from anything a patient types.
- **Dedicated option for chains:** their own database or deployment and customer-managed keys, sold at a higher price ([AWS SaaS Lens](https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/silo-pool-and-bridge-models.html); [Azure tenancy models](https://learn.microsoft.com/en-us/azure/architecture/guide/multitenant/considerations/tenancy-models)).
- **Per-tenant limits** at the assistant's front door and on every AI call, so a busy hospital cannot slow the rest ([AWS SaaS PERF 1](https://wa.aws.amazon.com/saas.question.PERF_1.en.html)).
- **Usage is recorded in the database as it happens**, never estimated from sampled monitoring data, because invoices depend on it ([Azure](https://learn.microsoft.com/en-us/azure/architecture/guide/multitenant/considerations/measure-consumption)).
- **Reversible migrations.** The existing clinic becomes the first tenant, every row is backfilled with its tenant ID, and no data is deleted. Prompt and model changes roll out tenant by tenant.

### Numbers we run the business on

Shown in the operations console (F5), per tenant and per plan:
- Monthly recurring revenue without usage, with usage revenue shown separately; annual recurring revenue without onboarding fees ([Stripe definitions](https://docs.stripe.com/billing/subscriptions/analytics/glossary)).
- Facility churn, and net and gross revenue retention by customer cohort.
- Gross margin after each tenant's metered costs: WhatsApp, phone minutes, AI tokens and minutes, and hosting.
- Months to recover the cost of winning a customer, on margin-adjusted revenue, with a target under 18 months for mid-size hospitals ([Bessemer, 2021](https://www.bvp.com/atlas/scaling-to-100-million)).

### What hospitals ask for before they sign

- ISO 27001, a security test (VAPT) by a CERT-In-empanelled auditor before go-live, AES-256 encryption, role-based access and multi-factor login. Government buyers also ask for a MeitY-empanelled cloud ([ICMR RFP 2026](https://www.icmr.gov.in/icmrobject/uploads/Tender/1780892101_rfpdt05-06_2026.pdf)).
- 99.9% uptime, with penalties typically capped at 10% of the contract value (Odisha RFP 2026).
- A data processing agreement under the DPDP Rules: the hospital is the data fiduciary and SlotSense AI the processor, with logs kept for a year and breach details to the Data Protection Board within 72 hours. CERT-In already requires incident reports within 6 hours and 180 days of logs kept in India ([CERT-In](https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf)).
- SOC 2 and customer-managed keys did not appear in the two 2026 government tenders read. **Not verified** for private chains: ask the first target chains' security teams.

### Decisions needed before the first quote

1. Price per facility for each plan, onboarding fees, included allowances and overage rates, set from the unit costs above and competitor quotes.
2. A chartered accountant's opinion on hospitals' GST credit, TDS classification and the service code for our invoices.
3. Whether a dedicated deployment is offered from day one or built for the first chain that needs it.
4. The ISO 27001 timeline and the first CERT-In-empanelled security test.

## One supervised agent graph carries the AI and stays out of money and identity

**Framework: LangGraph 1.3.0**, MIT-licensed and released 8 December 2026 ([PyPI](https://pypi.org/project/langgraph/)).
- It runs inside the existing FastAPI service.
- Checkpoints go to Supabase Postgres through `langgraph-checkpoint-postgres` 3.2.1, with each thread keyed as `tenant_id:conversation_id`.
- Human approval uses LangGraph's built-in pause and resume: the graph stops at a node and continues when staff respond.
- Write the supervisor in core LangGraph. The `langgraph-supervisor` and `langgraph-swarm` add-ons have had no release in about a year.
- LangChain itself is optional. The existing google-genai tool functions can become graph tools directly.

**Rejected frameworks:**
- **CrewAI** and **NeMo Guardrails** declare `Requires-Python <3.14`, and the backend requires 3.14 or newer (`apps/backend/pyproject.toml`).
- **Google ADK 2.x** broke its session schema between major versions.
- **LangSmith's hosted deployment** costs about $155 a month per production deployment in uptime alone, and moves data outside residency controls ([LangChain pricing](https://www.langchain.com/langsmith-pricing)).

**Retrieval: pgvector on Supabase.**
- Row-level security on document chunks keeps each tenant's knowledge separate ([Supabase](https://supabase.com/docs/guides/ai/rag-with-permissions)).
- pgvector's HNSW index caps the `vector` type at **2,000 dimensions**. Gemini Embedding 2 returns 3,072, so store it as `halfvec`, which allows up to 4,000 ([pgvector](https://github.com/pgvector/pgvector)).
- Hybrid search fuses full-text and vector results ([Supabase](https://supabase.com/docs/guides/ai/hybrid-search)).
- Large chains get their own partition and index.
- Prices and slots always come from SQL tools, never from RAG.

**Residency:**
- Vertex AI lists only `text-embedding-005` for in-region embedding in Mumbai, and it retires on 1 April 2027 ([Vertex residency](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/learn/data-residency)). So use Gemini Embedding 2 only for documents without patient data, such as SOPs and tariffs. A 10,000-page corpus costs about $1 to embed at $0.20 per million tokens ([pricing](https://aistudio.google.com/docs/pricing)).
- Mumbai lists `gemini-3.5-flash-lite` (the current model, `.env.example:38`) for in-region processing. But processing in India is guaranteed only with **provisioned throughput**, and the default settings allow caching and storage ([Vertex governance](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/data-governance)). Turn off caching, set `store=false` and never use Google Search grounding on patient flows.
- Free-tier keys must go: free-tier content "is used to improve" Google's products.

**Regulatory line:** India's final software-as-a-medical-device guidance classifies software by intended use ([Emergo](https://www.emergobyul.com/news/india-cdsco-finalizes-guidance-medical-device-software?linkId=987899634)). Every AI component here stays administrative.

| Technique | Used in Phase 2 for | Kept out of |
|---|---|---|
| Supervisor with specialist subgraphs | Patient assistant (F10) and call summaries (F11): booking, knowledge, family and identity, payments and estimates, care follow-up, handoff | Free-form agent swarms; any booking committed without the Confirm gate |
| Real-time speech model | Phone calls (F11), using the same booking tools as chat | Calls that act without those tools |
| RAG over embeddings in pgvector | Patient FAQs (F10), staff SOP answers (F21), preparation instructions | Prices, fees, slots, tax classes (SQL tools instead); clinical advice |
| Drafts and tags that people confirm | Prescription drafts from dictation (F15), call and chat summaries (F12), comment themes (F18), doctor bio drafts (F9) | Anything sent to a patient before a person approves it |
| Human-in-the-loop pauses | Duplicate merges (F7), insurance-document checks (F20), overbooking (F14), refund exceptions (F19), low-confidence answers (F10, F21), prescription signing (F15), warning signs (F17), complaint severity (F18), emergencies | None: every irreversible action routes through a person or a deterministic rule |
| Feedback loop | Staff ratings and corrections become Langfuse scores, are promoted nightly into the regression set alongside the 38 scenarios, gate prompt and model changes on faithfulness scores, and roll out tenant by tenant | Learning online from patient data |
| Classical ML | No-show risk (F14), duplicate-match scores (F7), OPD wait estimates (F13), each trained only on one tenant's data | LLMs for any of them |
| Deterministic guard nodes | Emergency filter before, and grounding check after, every LLM call | None |

A staff RAG answer of about 4,000 input and 400 output tokens costs roughly **$0.0022** on Gemini 3.5 Flash-Lite at Gemini API list prices. That is computed from list prices, not measured.

## The stack keeps FastAPI, Next.js and Supabase and adds the layers below

Versions are as of 10 December 2026. Existing versions come from `uv.lock` and `package.json`. New versions were checked on PyPI and npm that day, or by the research team the same day. The voice, product-website and SaaS-billing rows were added in versions 2 and 3.

| Layer | Choice and version | Status | Notes |
|---|---|---|---|
| API | Python ≥3.14, FastAPI 0.162.0, Pydantic 2.14.2, SQLAlchemy 2.1.6 with asyncpg 0.32.0, Alembic 1.20.1, structlog 26.1.0, uvicorn 0.54.0 | Keep | Reversible Alembic migrations for the tenant, branch and family changes |
| Staff dashboard | Next.js 16.5.1, React 19.3.1, TypeScript 6.0.3, Tailwind 4.3.4, TanStack Query 5.105.3, zod 4.6.7; Vitest 5.1.0, Playwright 1.64.1 | Keep | Upgraded from 16.4.4 on the `dev` branch on 11 December 2026 to clear security advisories |
| Product website | Next.js 16.5.1 (static), GSAP 3.15.1 with ScrollTrigger and SplitText, Lenis 1.3.30 | Added | The public SlotSense AI homepage in `apps/site`, with the same three plans |
| Database and auth | Supabase Postgres in Mumbai (`ap-south-1`), forced row-level security with an application role that owns no tables, SAML 2.0 SSO | Extend | Shared database with row-level security by default; dedicated projects for large chains or government deals |
| Background jobs | procrastinate 3.12.0 (Postgres-based task queue, MIT) | Add | Reminders, connector syncs and retries outside the Telegram process. My recommendation; not evaluated in the research notes |
| LLM | Gemini on Vertex AI in Mumbai: `gemini-3.5-flash-lite` by default, `gemini-3.5-flash` for hard turns; google-genai 2.34.0 → **3.9.0** | Upgrade | A major SDK upgrade: run the 38-scenario suite before and after |
| Agent orchestration | langgraph 1.3.0, langgraph-checkpoint-postgres 3.2.1; langchain-core 1.9.3 only if needed | Add | Pin exact versions; LangGraph releases patches roughly weekly |
| Vector search | pgvector extension (README 1.0.0; Python 0.5.1), `halfvec` index, full-text search with result fusion; Qdrant (client 1.20.0) only if a chain outgrows Postgres | Add | The pgvector version Supabase ships was not verified |
| Embeddings and reranking | `gemini-embedding-2` for non-patient documents; `text-embedding-005` or a self-hosted model for sensitive text; Cohere Rerank 4 (cohere 7.3.2) or bge-reranker-v2-m3 (FlagEmbedding 1.4.2) | Add | Indic retrieval benchmarks not found; build an evaluation set per tenant |
| Document parsing | docling 2.157.0 | Add | No quality comparison on Indian scanned documents was found |
| LLM operations | Langfuse, self-hosted (SDK 5.3.0, MIT core); OpenTelemetry GenAI conventions, pinned because they are still in "Development"; ragas 0.4.4 or deepeval 4.3.7; promptfoo 0.127.0; litellm 1.113.1 | Add | Some Langfuse enterprise features need a licence ([Langfuse](https://langfuse.com/pricing-self-host)) |
| Personal-data redaction | presidio-analyzer 2.2.366 with custom recognisers for UHID and ABHA | Add | Declares `<3.15`, which caps a future Python upgrade |
| WhatsApp | Meta WhatsApp Cloud API with one INR-billed WhatsApp account per hospital; Flows; utility templates. Or a BSP for faster onboarding | Add | BSPs add about 3–25% markup or ₹1.5–3.8k a month. Meta's onboarding route for a multi-tenant SaaS was not researched |
| Telegram | python-telegram-bot 22.8 | Keep as secondary channel | |
| Payments | Razorpay (Python SDK 2.0.1): Payment Links, UPI, WhatsApp deep integration. Cashfree and PayU adapters behind one interface | Add | Each hospital signs its own merchant agreement |
| SaaS billing and metering | Usage events recorded per tenant in Postgres; subscription and usage invoices with GST and e-invoicing; TDS reconciliation; Razorpay Subscriptions for card and UPI Autopay mandates | Add | Usage is counted in the database, never sampled from monitoring |
| National health stack | ABDM V3: ABHA service, gateway (`apis.abdm.gov.in`), Scan & Share; RSA encryption | Add | Needs functional tests, a WASA audit and a committee demo |
| Interoperability | FHIR R4 per NRCeS IG v6.5.0 (FHIR 4.0.1); HL7 v2 through Open Integration Engine | Add | Python FHIR library not researched |
| Analytics | Native dashboards on materialised views; embedded Apache Superset or Metabase for a premium tier | Add | Embedding licences not verified |
| Security | Per-tenant envelope encryption with keys held in India, hash-chained audit log, 365 days of logs in India, clocks synced to NIC or NPL time servers | Add | The cloud and container host were not chosen in the research; check MeitY empanelment for government deals |
| Voice and video | Gemini Live API (real-time speech) on Vertex AI if a test call confirms it runs in Mumbai, otherwise Sarvam speech recognition and voice with Gemini Flash-Lite; LiveKit Agents 1.9 for calls and warm transfer, and LiveKit for video, self-hosted in Mumbai; Exotel or Tata Tele Smartflo lines, Plivo as an option | Add | Twilio can't make domestic Indian calls ([Twilio](https://www.twilio.com/en-us/guidelines/in/voice)) |

## Ten tempting features stay out of Phase 2

| Tempting feature | Left to | Why |
|---|---|---|
| Full EMR and ambient AI scribe | HIS vendors and scribe partners | We add only the prescription pad (F15). 72% of providers already prioritise documentation AI, and NHA chose Eka Care for its scribe ([EY](https://www.ey.com/en_in/newsroom/2025/09/indian-hospitals-to-hike-it-innovation); [Telecom Talk](https://telecomtalk.info/ekacare-ai-scribe-targets-india-public-hospitals/1013856/)) |
| GST tax invoices for patient bills | HIS | The HIS stays the bill of record, and tax class is an accountant's decision. SlotSense AI posts receipts into it |
| NHCX claim submission and denial management | HIS or claims vendor; later phase | NHCX runs through the hospital's facility ID and HMIS endpoint. Model the data on FHIR claim resources so it can be added later |
| Drug-interaction and allergy alerts | On hold | Likely medical-device software under CDSCO's 2026 guidance ([Emergo](https://www.emergobyul.com/news/india-cdsco-finalizes-guidance-medical-device-software?linkId=987899634)); needs a regulatory opinion first |
| AI symptom triage or diagnosis | Not planned | LLM self-triage accuracy was 57.8–76% across 19 studies ([npj review](https://pubmed.ncbi.nlm.nih.gov/40133390/)), and triage risks medical-device classification |
| Aadhaar e-KYC; storing Aadhaar numbers | Never | Needs government approval plus an AUA/KUA licence; barred by Aadhaar Act Sections 8A(4) and 29 |
| Paid doctor ranking, sponsored listings and published testimonials | Never | Banned by NMC's October 2026 guidelines (clauses 9.4 and 6.2) |
| Fetching a patient's records from other providers through ABDM (M3) | Later phase | Depends on deeper HIS integration and clinical review screens |
| Online medicine home delivery | Later | India's e-pharmacy rules are still not notified |
| International patient desk | Phase 3 | The evidence is still thin |

Also deferred, from the version 1 list: the Aadhaar-app offline QR or face check (later, per tenant, once registration fees and multi-hospital registration are known), commercial OCR and selfie-liveness KYC (a partner, only for fraud-sensitive admissions), and a UHI provider endpoint (later).

## Conclusion

The twenty-two features share one design rule. AI is used only where its mistakes are cheap and caught: drafts, suggestions, ranked candidates and cited retrieval, each behind a person. Money, identity, slots, tax and clinical decisions stay with rules and clinicians. That extends what SlotSense AI already does well (database-checked facts, staff-approved answers, nothing booked without Confirm) from one clinic to a chain, and it is harder to copy than another chatbot.

Selling it as a SaaS adds a second rule: **one product, configured per tenant**. Every feature names its plan, its meter and the settings each hospital controls; data is isolated in the database, not only in code; and usage is counted exactly, because voice minutes and WhatsApp replies now cost real money on every conversation.

The identity work also changes how the system thinks about patients. In India, identity is a **verification event, not an identifier**: store the ABHA number and a record such as "verified via ABHA on date X", never the Aadhaar number. With shared family phones as the norm, the main risk moves from impostors to mix-ups within a family, and two identifiers on every booking are the cheapest fix. Almost every Indian outcome figure in this market is a vendor claim. The first chain pilot should therefore measure no-show rate, KPI 22, registration time, call answer rate and cost per booking before switching features on. That gives SlotSense AI audited numbers where competitors have only claims.
