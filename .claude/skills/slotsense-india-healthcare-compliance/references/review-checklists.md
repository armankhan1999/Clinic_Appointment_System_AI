# Compliance review checklists per feature type

Use every list that matches the feature. Each unchecked line becomes a Gap, a Needs counsel item or an
acceptance criterion. Clause sources are in the topic files.

## Consent and notices (E02, E03, E06, any new data collection)

- [ ] Each personal data item is listed with its purpose; nothing collected "for later" ([dpdp.md](dpdp.md), Rule 3).
- [ ] Notice shown before or with the consent request, in the patient's language, standalone and plain.
- [ ] Separate consent per purpose: care communication, reminders, WhatsApp, voice recording, AI assistant,
      feedback, marketing. Marketing is never bundled with care.
- [ ] Withdrawal from the same channel in one step; effect immediate; recorded with time and channel.
- [ ] Notice and consent text versioned per tenant and language; the version a patient saw is stored.
- [ ] Links to rights requests and to the Board complaint route included.
- [ ] Consent Manager integration considered only as a later option (Rule 4 in force since 13 Nov 2026).

## Records, documents and retention (E02, E15, E17, E21, F22 exports)

- [ ] Retention period per record type is a tenant setting with a documented default; logs kept at least
      one year (Rules 6(1)(e), 8(3)) and ICT logs 180 days in India ([cert-in.md](cert-in.md)).
- [ ] Erasure reaches every copy: tables, files, embeddings, traces, recordings, caches, provider copies;
      backups expire on schedule; erasure is audited (s.8(7)).
- [ ] Rights requests: access, correction, erasure, nomination; response within the tenant's published
      period (at most 90 days for grievances, Rule 14(3)); DPO contact in every response (Rule 9).
- [ ] Clinical record retention follows medical-records norms and NABH IMS.6, not DPDP defaults.
- [ ] Documents shown to staff are current approved versions with a control box (NABH IMS.6.a, [nabh.md](nabh.md)).
- [ ] Exports are role-restricted, audited and free of identifiers the recipient does not need.

## Identity (E06, E07, E08)

- [ ] No Aadhaar number collected, stored, displayed or sent to AI ([aadhaar-abdm.md](aadhaar-abdm.md)).
- [ ] Two identifiers (name + full date of birth) confirmed at booking and check-in (COP.1.b).
- [ ] Duplicate matches go to human merge review; merges audited and reversible.
- [ ] ABHA flows follow ABDM certification steps; production keys only after certification.
- [ ] ABHA number and address encrypted, masked in UI and logs.
- [ ] Shared family phones: patient selection is explicit; one person's data never shown to another
      family member without the relationship and consent recorded (F6).

## Messaging and calls (E03, E11, E12, E14, E17)

- [ ] Each hospital is its own WhatsApp business account and its own telecom sender; INR billing checked
      ([payments-insurance-telecom-whatsapp.md](payments-insurance-telecom-whatsapp.md)).
- [ ] Reminders are utility or service content with no upsell; promotional content uses the promotional
      route and the patient's marketing consent.
- [ ] Outbound automated calls: A2P declaration and CLIs recorded for the hospital before the first call;
      no shared CLI pool; 1601 status known for large hospitals.
- [ ] AI disclosed at the start of calls and chats (policy); human handoff always available (Meta terms).
- [ ] Recordings and transcripts covered by the notice; retention and erasure set.
- [ ] Doctor-originated messages carry the doctor's registration number (TPG 3.2.5).
- [ ] Outbound calls only 09:00-20:00 IST (E11-S07-AC5) and within frequency caps; opted-out patients get
      WhatsApp or SMS instead (E11-S07-AC4).

## Payments and insurance (E05, E19, E20)

- [ ] Patient money settles to the hospital's own merchant account; SlotSense never holds or splits funds.
- [ ] Prices, fees and estimates come from SQL tariffs approved by the hospital, never from AI.
- [ ] Cost information available before care (NABH PRE.6).
- [ ] Cashless steps timestamped to evidence IRDAI 1-hour and 3-hour clocks.
- [ ] Refunds and exceptions approved by a person; audited.
- [ ] SaaS invoices: tax values from finance configuration; open CA questions listed
      ([tax-items-for-ca.md](tax-items-for-ca.md)).

## Doctor-facing and public content (E09, E18, `apps/site`)

- [ ] Factual fields only; registration number shown ([nmc-telemedicine.md](nmc-telemedicine.md)).
- [ ] No testimonials, superlatives, before/after images, paid ranking or inducements.
- [ ] AI-drafted text labelled and approved by the hospital before publication.
- [ ] Ratings: public display only after the open NMC question is answered.

## AI features (E10-E12, E15, E17, E18, E20, E21)

- [ ] AI drafts or finds; people decide money, identity, slots, tax and clinical matters.
- [ ] No counselling, diagnosis, triage or prescribing by AI (TPG 5.4); drafts signed by the doctor.
- [ ] Processing in India (Vertex `asia-south1` with SZPT for patient data; India-committed embeddings for
      patient text); any exception recorded as a decision.
- [ ] Emergency handling deterministic and first; s.7(f) used only for genuine emergencies.
- [ ] AI-generated patient-facing content labelled where it is promotional or published.

## Minors and wards (any feature touching patients)

- [ ] Date of birth captured; `minor` derived, not typed.
- [ ] Care-only processing for minors relies on the Fourth Schedule exemption; anything beyond care
      (marketing, surveys beyond care, risk-score outreach, profiling) is off or needs verifiable parental
      consent (Rule 10).
- [ ] Guardian relationship recorded and verified for family booking and caregiver teleconsults (TPG 4.2,
      Rule 11 for persons with disability).
- [ ] Teleconsult with a minor requires an identified accompanying adult (TPG 3.2.3).
