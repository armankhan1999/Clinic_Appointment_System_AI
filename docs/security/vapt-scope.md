# VAPT scope and how to choose the auditor

Draft, needs approval by the owner, after a check by the security lead (P7-S05-T01). Written on 16 December 2026.

No auditor is chosen, and this document names none. Choosing and signing one is the owner's decision. The task is done
when the signed scope and the list of deliverables are stored.

A VAPT is a security test by an outside auditor on CERT-In's list. We need one before R2 (the Hospital plan) goes live
and every 12 months after that (NFR-SEC-5). Points marked Proposed are our suggestion. No Phase 2 document sets them.

## What is tested

| Target | Named in P7-S05-AC1 | Exists today |
|---|---|---|
| `apps/web`, the staff console | Yes | Yes |
| `apps/patient`, the patient web app | Yes | No (P8) |
| `apps/ops`, our own operations console | Yes | Yes, first version |
| Staff API | Yes | Yes |
| Patient API | Yes | No (P8) |
| Webhook API | Yes | The service runs; it has no provider routes yet (P4-S04-T02) |
| AWS accounts | Yes | No accounts yet (P1-S01) |
| Operations API, behind `apps/ops` | No; Proposed, as it can reach every tenant | No |
| `apps/site`, the public website | No; Proposed, as it is on the internet under our name | Yes |

A VAPT today would miss most of the product. Book it when the targets for the release exist on staging, and leave time to
fix and retest. CERT-In asks that the scope comes from an up-to-date list of assets (guidelines 13.1.1 c). We have no such
list yet.

## What the auditor must try

- Sign in as each role, in at least two test hospitals, and try to reach the other hospital's data. This is our most
  serious risk (TH-20, TH-21).
- Use a lower role to do what only a higher role may do.
- Sign-in, sessions, one-time codes and rate limits.
- Forged and repeated webhooks.
- File uploads, text fields, and links that make our servers call other addresses.
- The chat agent: text that tries to change its instructions, reach another patient or misuse a tool.
- AWS: access rights, network, storage, keys and logs.
- The database configuration and the source code. For critical systems CERT-In asks for a database configuration audit
  and for static as well as dynamic testing (guidelines 13.1.3). Proposed: treat ours as critical.

The measure is OWASP ASVS 5.0.0, level 2, and level 3 for identity, payments and compliance (Security Architecture 9.1).

## Where it is tested

On staging, built in the same way as production (P7-S05-AC1), with made-up data only. P7-S05-T02 prepares it.

This needs a decision. CERT-In says that the final report comes after a follow-up audit "of the application hosted on
production environment", and that a report limited to staging must say so (guidelines 16.3 v). Proposed: run the full test
on staging, then let the auditor repeat the safe checks on production before go-live.

## What is not tested

- The data centres and platforms of AWS, Supabase, Google, Meta and other suppliers. We rely on their own reports.
- A hospital's own systems, network, identity provider and payment account.
- Flooding a service until it fails (denial of service). AWS forbids it and has a separate policy for simulated attacks.
- Tricking our staff or a hospital's staff (social engineering), and entering buildings.

CERT-In asks for separate written permission for denial-of-service and social-engineering tests (guidelines 13.2.7).

Supplier rules to check before the test:

- **AWS** allows tests without asking only for the services on its list. On 16 December 2026 the list had CloudFront, WAF,
  load balancers, ECS, Fargate and RDS. It did not have Cognito, S3, SQS, KMS or Secrets Manager. For those we must ask AWS.
- **Supabase**: its platform security page says nothing about customer tests. Not verified: whether we need permission.
  Ask in writing.
- **Google and Meta**: Not verified.

## Rules during the test

1. No test starts before the contract, the NDA and the written permission are signed.
2. The permission names the testers, their addresses, the targets, the dates and the hours.
3. Both sides name a contact who can stop the test at any time.
4. The auditor tells us about a critical or high finding on the day it is found (guidelines 16.3 ii).
5. If the auditor sees real personal data, the test stops there and the security lead is told.
6. We remove the test accounts and access when the retest ends.

## What we must receive

| Deliverable | Why |
|---|---|
| Full report: each finding with CVSS, EPSS, CWE and CVE where one exists, proof, advice, and a summary for management | P7-S05-AC1; guidelines 16.2 |
| Retest, and a letter that no critical or high finding is open | P7-S05-AC2 |
| Safe-to-Host certificate, or a written statement that the auditor does not offer it | P7-S05-AC3, Proposed |
| A statement of what was tested, the versions, the dates, and staging or production | Guidelines 9.5, 13.2.3 and 16.3 |
| A letter that we may show to hospitals, or permission to write our own | [Evidence sharing](vapt-evidence-sharing.md) |
| A certificate that our data is deleted from the auditor's computers | Guidelines 10.3 |

After the certificate, CERT-In asks for no code changes to the audited version (guidelines 9.5). We release often, so
record the tested version. CERT-In also asks for an audit of every major change (guidelines 13.1.2). Our design has a
yearly VAPT and a smaller test for each release with new attack surface (Security Architecture 11.11, Proposed). The
security lead decides which changes are major.

## Choosing the auditor

An auditor must meet every point in the first list. If one is missing, do not go on.

**Must have**

1. It is on CERT-In's list on the day we sign and on the day the test starts. Save a copy of the list with the date.
2. It names the testers. They are employees declared to CERT-In, not freelancers, interns or another company
   (guidelines 12.2 and 12.3).
3. It has no conflict of interest. It did not build, run or fix our product.
4. It signs an NDA before it starts. CERT-In has a template.
5. It keeps our data only in India, encrypted, and deletes it on an agreed date (guidelines 10.3). It sends nothing abroad.
6. The price includes one full retest, and the fee does not depend on the result (guidelines 7 and 9.3).
7. It accepts this scope, the rules and the deliverables in writing.

**Compare**

| Question | Why it matters |
|---|---|
| Has it tested products shared by many customers, APIs and AWS in the last 12 months? | Our main risk is one hospital seeing another's data |
| Has it tested health software? | It knows what patient data needs |
| Can it test an AI chat agent? | Few standard test plans cover it |
| How much is done by hand, and how much by a tool? | CERT-In discourages tests that use tools only (guidelines 8) |
| Can it also do the ABDM test (WASA, P7-S06)? | One auditor may save time. Not verified: whether the two can be combined |
| Does it offer a Safe-to-Host certificate? | Some hospitals may ask for it |
| Start date, length, time to retest, price | Planning |

Speak with the testers and check their certificates before signing (guidelines 12.2). Proposed: ask at least three
auditors for an offer with this document, and write down why one was chosen.

## What the owner must decide

| # | Decision | Our suggestion |
|---|---|---|
| 1 | Which auditor, and who signs for SlotSense | Choose with the lists above |
| 2 | When the first test is: only before R2, or a smaller one before R1 too (Q-SEC-10) | Both. Some tenders ask for a VAPT before any use |
| 3 | The budget, with the retest | Ask for offers first |
| 4 | Is production tested too, or only staging? | Full test on staging, safe checks on production |
| 5 | Are the operations API and `apps/site` in scope? | Yes |
| 6 | Is the source code reviewed by the auditor? | Yes |
| 7 | One test, or a contract for two to three years | CERT-In suggests two to three years for critical applications (guidelines 12.4). Start with one year and an option to extend |
| 8 | Is the Safe-to-Host certificate required or only wanted? | Wanted, until a customer requires it |
| 9 | Who accepts a finding that we do not fix | CERT-In says the head of the organisation (guidelines 9.2). Our rule says the security lead. For VAPT findings, let both sign |

## Not verified

- Whether the CERT-In guidelines bind SlotSense. They cover auditors on the list and audited organisations "covered under
  the relevant provisions". Counsel decides. We follow them in any case.
- What a Safe-to-Host certificate must contain, and who accepts it.
- What each tender requires. Read each one.

## Sources

| Source | Read on |
|---|---|
| CERT-In, Comprehensive Cyber Security Audit Policy Guidelines, version 1.0, 25 July 2025: https://www.cert-in.org.in/PDF/Comprehensive_Cyber_Security_Audit_Policy_Guidelines.pdf | 16 December 2026 |
| CERT-In, list of empanelled auditors: https://www.cert-in.org.in/PDF/Empanel_org.pdf | 16 December 2026 |
| CERT-In, NDA template, linked from the guidelines: https://www.cert-in.org.in/PDF/NON-Disclosure_Agreement.pdf | Not opened |
| AWS, penetration testing policy: https://aws.amazon.com/security/penetration-testing/ | 16 December 2026 |
| Supabase, platform security: https://supabase.com/docs/guides/security/platform-security | 16 December 2026 |
| Product backlog P7-S05 and NFR-SEC-5; Security Architecture 9 and 11.11 | 16 December 2026 |
