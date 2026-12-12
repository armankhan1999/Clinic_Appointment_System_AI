# DPDP Act 2023 and DPDP Rules 2025

Sources (read 12 Dec 2026):
- Rules, G.S.R. 846(E), 13 Nov 2025: https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf
- Act commencement, G.S.R. 843(E): https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf
- Act text (India Code): https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf
- Removal of Difficulties Order, S.O. 5458(E), 5 Oct 2026 (textual fixes to s.9(1) and s.10(2)(c)(ii); no
  timeline change): https://egazette.gov.in/WriteReadData/2026/276885.pdf
- Proposal to shorten timelines: Not verified (leads: https://ssrana.in/articles/meity-plans-to-cut-short-dpdp-compliance-timeline-and-notify-cross-border-restrictions-for-sdfs/ ,
  https://takshashila.org.in/content/blogs/20260126-meity-considers-reducing-dpdpa-compliance-timelines.html)

## Commencement

- Immediately (13 Nov 2025): Rules 1, 2, 17-21.
- 13 Nov 2026: Rule 4 (Consent Managers: company incorporated in India, net worth at least ₹2 crore).
- **13 May 2027**: Rules 3, 5-16, 22, 23 (notice, safeguards, breach, retention and erasure, children,
  Significant Data Fiduciaries, rights, cross-border, appeals, calls for information). Act ss.3-5, 6(1)-(8)
  and (10), 7-17 and the rest per G.S.R. 843(E).

## Roles: hospital is fiduciary, SlotSense is processor (for patient data)

- s.8(1): the fiduciary is responsible "irrespective of any agreement to the contrary", including for its
  processor's processing. s.8(2): a processor only "under a valid contract".
- s.8(5) safeguards, s.8(6) breach notice, s.8(7)(b) make the processor erase, s.8(9) publish DPO or contact,
  s.8(10) grievance mechanism: all fiduciary duties.
- The Act puts no direct statutory duties on processors; they arrive through the contract (Rule 6(1)(f)).
- SlotSense is processor for patient data and fiduciary for its own customer, staff-account and SaaS
  billing data. This split is an inference from s.8, not quoted text.

Product consequence: the data processing agreement and the product must let the hospital meet every
fiduciary duty: notices, consent records, rights handling, breach notice inputs, erasure across all copies
(database, backups by expiry, vectors, traces, recordings, provider copies), retention settings, exports.

## Notice and consent (Rule 3, Act s.5, s.6)

The notice must be understandable on its own, in clear and plain language, and give at minimum:
- an itemised description of the personal data;
- the specified purposes and the goods, services or uses enabled;
- a link and other means to withdraw consent ("with the ease of doing so being comparable to that with
  which such consent was given"), exercise rights, and complain to the Board.

The notice accompanies or precedes the consent request (s.5(1)). Product rules: per-purpose consent
(appointments, reminders, WhatsApp, voice recording, AI assistant, feedback, marketing); notice versions
per tenant and language; consent ledger with version, channel, time and withdrawal; withdrawal from the
same channel in one step.

## Legitimate uses without consent (s.7)

- (f) responding to a medical emergency involving a threat to life or immediate threat to health;
- (g) medical treatment or health services during an epidemic, outbreak or other public-health threat;
- (h) safety and assistance during a disaster.

Commentary (secondary, search summary only: https://www.taxmann.com/post/blog/legitimate-uses-section-7-dpdp-act)
says routine care does not qualify under (f). Do not use s.7 to skip consent
for ordinary booking or reminders.

## Security safeguards (Rule 6) - minimum list

(a) encryption, obfuscation, masking or virtual tokens; (b) access control; (c) visibility on access through
logs, monitoring and review; (d) continuity (backups); **(e) retain logs and personal data one year** unless
another law requires otherwise; (f) processor contract terms requiring safeguards; (g) technical and
organisational measures.

## Breach intimation (Rule 7)

- To each affected data principal, **without delay**: description (nature, extent, timing), likely
  consequences, mitigation taken, safety steps she can take, business contact of a person who can respond.
- To the Board: (a) **without delay**, a description with nature, extent, timing, location, likely impact;
  (b) **within 72 hours** of becoming aware (or longer if the Board allows in writing): updated details,
  facts and reasons, mitigation, findings about the person responsible, remedial measures, report on the
  intimations to data principals.
- Product: a breach workflow that produces these fields per tenant, the affected-patient list and notice
  drafts in each patient's language for the hospital to send.

## Retention and erasure (Rule 8, s.8(7))

- Rule 8(3): keep personal data, traffic data and processing logs at least **one year** from processing,
  including processing by processors (Illustration, Case 2), for Seventh Schedule purposes; then erase
  unless another law requires longer.
- The Third Schedule deemed-erasure periods do not list healthcare.
- s.8(7): erase on withdrawal or when the purpose is served, whichever is earlier, unless law requires
  retention; make the processor erase too.
- Clinical records follow medical-records norms and NABH IMS.6: retention periods are per-hospital settings.

## Children and persons with disability

- Child = under 18. s.9: verifiable parental consent; no processing with a detrimental effect; no tracking,
  behavioural monitoring or targeted advertising at children (s.9(3)).
- Rule 10: verify the parent is an identifiable adult, using reliable details already held or a virtual
  token from an authorised entity (for example DigiLocker).
- Fourth Schedule Part A item 1: s.9(1) and (3) do not apply to a clinical establishment, mental health
  establishment or healthcare professional, if processing is restricted to providing health services to
  the child "to the extent necessary for the protection of her health". Item 2 extends this to allied
  healthcare professionals supporting the treatment and referral plan.
- Rule 11: for persons with disability, verify the lawful guardian (court, designated authority or local
  level committee).
- Product: date of birth drives a `minor` flag; family booking (F6) records the guardian relationship;
  outreach, surveys beyond care, no-show risk outreach and marketing exclude minors unless verified parental
  consent exists.

## Rights and grievances

- Rule 14(1): publish how to make a request and the identifier needed.
- Rule 14(3): published response period, "not exceeding ninety days" for grievances. No shorter statutory
  deadline for access, correction or erasure was found in the Rules.
- Rule 14(4): nomination (s.14). Rule 9: every response includes the DPO or contact person's details.
- s.13(3): the data principal must exhaust the fiduciary's grievance route before the Board.
- Rule 19(9): Board inquiries finish within six months, extendable by three months at a time.

## Cross-border transfer (Rule 15)

Allowed subject to requirements the Central Government may specify by order; no negative list in the Rules.
SlotSense still keeps patient data and logs in India (ADR-228) because hospitals and tenders ask for it.
Known flows that leave India and need a decision recorded: Supabase logs (EU), any non-India model or
reranker, Meta (WhatsApp), Langfuse if not self-hosted in Mumbai.

## Penalties (Act Schedule, maximums)

| Breach | Maximum |
|---|---|
| Reasonable security safeguards, s.8(5) | ₹250 crore |
| Breach notice to Board or data principals, s.8(6) | ₹200 crore |
| Children, s.9 | ₹200 crore |
| Significant Data Fiduciary duties, s.10 | ₹150 crore |
| Any other provision | ₹50 crore |
| Data principal duties, s.15 | ₹10,000 |
