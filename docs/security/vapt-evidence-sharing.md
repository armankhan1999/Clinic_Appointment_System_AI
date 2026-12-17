# Sharing VAPT evidence with a hospital

Draft, needs approval by the security lead (P7-S05-T04). Written on 16 December 2026. No VAPT has been done yet.

A VAPT is a security test by an outside auditor. This rule says what a hospital may see of the result.

**The rule (P7-S05-AC4): a hospital gets a summary letter, under a signed NDA. It never gets the full report or any
detail that helps someone attack us.**

Points marked Proposed are our suggestion. No Phase 2 document sets them.

## Who does what

| Step | Who |
|---|---|
| Keep the full report, and write and release the summary letter | Security lead |
| Share the letter with the hospital and record it | The hospital's account owner |
| Approve any exception | Security lead |

Nobody else shares VAPT evidence. If a hospital asks you for it, pass the request to the account owner.

## How to share

1. The hospital asks for evidence. The account owner writes down who asks and why.
2. Check that the hospital has signed an NDA that covers our security information. No NDA, no letter.
3. Ask the security lead for the current letter. The security lead checks that it is still true.
4. Send it to the named person only, through a link that needs a sign-in or as a file with a password. Send the password
   by another route (Proposed).
5. Record it in the sharing log on the same day.

A letter is current until the next VAPT or for 12 months, whichever comes first (Proposed). Before the auditor's retest
shows that no critical or high finding is open, there is no letter. Say that the test is under way and give the expected
date.

## What the letter says

| The letter has | The letter never has |
|---|---|
| The auditor's name, and that it was on CERT-In's list on the test dates | How to repeat a finding: steps, payloads, screenshots |
| The test dates, what was tested and the method | Addresses, host names, API paths, versions or account names |
| Whether the test ran on staging or on production | The title or text of any finding |
| The number of findings for each severity, and how many are fixed | Findings that are still open, except their number |
| The date of the retest, and that no critical or high finding is open | Another hospital's name, or personal data |
| What was not tested, and when the next VAPT is due | Any promise that the product has no weaknesses |

The letter must not say more than the report does. If the audit contract limits use of the auditor's name, follow the
contract.

## Sharing log

One line for each time a letter is shared:

| Field | Example of what to write |
|---|---|
| Date shared | Date in UTC |
| Letter | Its number and date |
| Hospital, and the person who received it | Name, role and work email |
| NDA | Its reference and date |
| Shared by, released by | Account owner, security lead |
| How | Link or file |

The log holds names of hospitals and people, so it does not go into this repository. Keep it with the letters in the
restricted evidence store. That store is not built yet (P7-S07-T02). Until then the security lead chooses one restricted
folder. Keep each line while the NDA is in force, and for at least one year (Proposed). P7-S05-T06 will check the log.

## Keeping the full report

- Only the security lead and the people who fix findings may open it. It is not stored in this repository.
- Findings go into the [vulnerability register](vulnerability-register.md) without exploit steps.
- The auditor sends it only to the contact that we name, over a protected channel (CERT-In guidelines 16.5).

## When the answer is different

| Case | What to do |
|---|---|
| CERT-In or another authority asks | Send it to the security lead at once. An authority may be entitled to more than the letter. Record what was given |
| The auditor reports to CERT-In | Expected. Auditors must send audit metadata and reports to CERT-In within 5 days of finishing (guidelines 10.6 and 13.2.1) |
| A tender or a hospital insists on the full report or a certificate | Do not send it. The security lead decides and records why. See the open question below |
| A serious weakness is found after the letter was sent | The security lead withdraws the letter and decides what to tell the hospitals that have it |
| Someone shares the report, or the wrong file | Treat it as a security incident ([process](../operations/incident-response.md)) |

## Open points

- **Certificate.** P7-S05-AC3 asks for a Safe-to-Host certificate, and P7-S05-AC4 allows only the summary letter. No
  document says whether a hospital may have the certificate. Until the security lead decides, it is not shared.
- **NDA text.** Not verified: whether our customer contract already covers this, or a separate NDA is needed. Counsel
  decides.
- **CERT-In guidelines.** They apply to auditors on CERT-In's list and to audited organisations "covered under the
  relevant provisions". Not verified: whether SlotSense is one of them. Counsel decides. We follow them in any case.

## Sources

| Source | Read on |
|---|---|
| CERT-In, Comprehensive Cyber Security Audit Policy Guidelines, version 1.0, 25 July 2025: https://www.cert-in.org.in/PDF/Comprehensive_Cyber_Security_Audit_Policy_Guidelines.pdf | 16 December 2026 |
| Product backlog, P7-S05 (`phase 2/source/backlog/a_src/`) | 16 December 2026 |
