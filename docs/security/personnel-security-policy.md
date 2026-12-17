# Security policy for people with access

Draft, needs approval by the owner, after a review by the security lead and by counsel (P7-S11-T01). Written on
16 December 2026. Counsel must read sections 2, 3 and 8 before anyone uses this policy.

Our product holds patients' data for hospitals. This policy says who may reach our systems, what they must do first, and
what happens when they leave.

It covers employees, contractors and anyone else who can reach production, AWS, the operator console, the source code or
our secrets. Points marked Proposed are our suggestion. No approved document sets them.

## 1. Before anyone gets access

All three must be on record before access is given (P7-S11-AC1):

| Proof | Valid |
|---|---|
| Signed confidentiality agreement | While the person works with us, and after they leave |
| Finished background check | Until the person moves to a role with more access (Proposed) |
| Security and privacy training | 12 months |

If one is missing, the answer is no. There is no exception for an urgent case. Each person gets only the access their work
needs, in their own name.

The person's manager asks and the security lead decides. Nobody approves their own access. A request form that refuses
incomplete requests is planned (P7-S11-T02). Until then the security lead checks by hand and keeps the record.

People who have access today need the same three proofs. The security lead sets one date for this when the policy is
approved.

## 2. Background check

**Do not start any check until counsel has approved this section.** Not verified: which checks are lawful in each Indian
state, what we must tell the person, and how long we may keep the result.

Proposed content, for counsel to confirm:

- Identity, from an official document.
- Past jobs, and one reference.
- The qualification the role needs, if any.
- A criminal record check only if counsel confirms that it is lawful and needed for the role.

We tell the person in writing what we check and why, before we start. We keep only the result, the date and who did the
check. We do not keep copies of documents. Only the security lead and the person who handles staff records can see it.

If a check finds a problem, the owner decides after hearing the person.

## 3. Confidentiality agreement

It covers patient data, hospital data, security details, secrets and source code. It continues after the person leaves.
Counsel writes the text. Contractors sign it themselves, even if their company has signed one. Each person's contract
refers to this policy.

## 4. Training

Everyone with access is trained before they start and every 12 months (P7-S11-AC1 and AC4).

| Topic | What people must know afterwards |
|---|---|
| Duties under the DPDP Act | Patients have rights over their data, and the hospital decides how it is used. We act only on the hospital's instructions. We collect only what is needed |
| Reporting | Report anything suspicious at once, even if unsure. CERT-In must hear about certain incidents within 6 hours of us noticing |
| Phishing and false requests | How to spot them. Never give your own password or one-time code to anybody |
| Safe handling of patient data | Where it may be, and where it may never be (section 5) |
| For people who set up hospitals | Do not download a hospital's patient or doctor list to a laptop (TH-90) |

The record has the name, the date, the topics and the version of the material. Keep it for at least 1 year (P7-S11-AC4).

Proposed: remind people 30 days before their training runs out, and pause their access if it does.

## 5. Every day

**Patient data**

- It stays in our systems in India. Never put it on a laptop, a phone, paper or a USB stick.
- Never put it in email, chat, screenshots, tickets, test data or an AI tool that the company has not approved.
- Look at it only when the hospital's request needs it.

**Accounts and secrets**

- Use your own account, with multi-factor sign-in. Never share it.
- Keep passwords in a password manager. Never put a secret in code, chat or a ticket.

**Laptops**

- Use the laptop the company has approved. Its disk is encrypted, updates are on, malware protection is on, and it locks
  after 5 minutes (Proposed).
- Lock the screen when you leave it. Do not leave the laptop in a car or a public place.
- When you work outside an office, make sure nobody can read the screen. Other people, family included, do not use the
  laptop.
- Before a repair, resale or disposal, the security lead has the disk wiped or removed, and records it.

**If something goes wrong**

Tell the on-call engineer or the security lead at once: a lost laptop, a wrong recipient, a clicked link, a leaked
password. Do not wait to be sure. Nobody is punished for an honest mistake that they report quickly. The
[incident process](../operations/incident-response.md) says what happens next.

## 6. Changing role or leaving

All access that the person no longer needs is removed within 24 hours (Proposed, P7-S11-AC2). Count from the end of the
last working day or from the change of role. If the person is dismissed or there is a doubt about trust, remove it before
they are told (Proposed).

| Remove | Done by |
|---|---|
| Operator console account and its sessions | Security lead |
| AWS access | Platform engineering lead |
| Source code and build system | Platform engineering lead |
| Secrets. Change every shared secret that the person knew ([runbook](../operations/runbooks/secrets-rotation.md)) | Platform engineering lead |
| Email, chat, password manager and supplier accounts | The person who handles staff records |

The laptop, keys and cards come back on the last day. The security lead files a list with the time of each removal. The
next access review checks it. The automation is planned (P7-S11-T03).

## 7. Access review

Every three months the security lead lists everyone with access to production, AWS or the operator console. For each
person an approver writes keep or remove, with a reason. Nobody decides about their own access. Removals are finished
within 5 working days (Proposed, P7-S11-AC3).

## 8. When the rules are broken

The owner decides after hearing the person. It can lead to more training, loss of access, or action under the contract.
Access may be paused while we look into it. Not verified: what Indian labour law and our contracts allow. Counsel
confirms.

## 9. Records

| Record | Kept by | For |
|---|---|---|
| Training | Security lead | At least 1 year |
| Access requests, removals and reviews | Security lead | At least 1 year (Proposed) |
| Result of the background check | The person who handles staff records | Not verified; counsel decides |
| Confidentiality agreement | The person who handles staff records | Not verified; counsel decides |

These are personal data of our own people. For them, SlotSense itself has the duties of the DPDP Act. Records stay in a
restricted folder and never in this repository.

## 10. Hospital staff

A hospital manages its own people. We give its call-centre staff training material about callers who pretend to be someone
else (CTL-73). That material is not written yet, and no task names it.

## What is missing before this works

- Names for the roles: security lead, platform engineering lead, the person who handles staff records.
- The confidentiality agreement and the approved background check, from counsel.
- The training material (P7-S11-T04 runs the yearly cycle).
- A way to manage laptops: encryption, updates, remote wipe. No task covers it.
- The request form, the leaver automation and the quarterly review (P7-S11-T02 to T04).

## Sources

| Source | Read on |
|---|---|
| Product backlog P7-S11; Security Architecture CTL-73 and TH-90 | 16 December 2026 |
| CERT-In Directions of 28 April 2022, direction (ii), 6 hours: https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf | 16 December 2026 |
| DPDP Act 2023, section 8: https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf | 12 December 2026, by the project research. Could not be read again on 16 December |
| DPDP Rules 2025, rule 6 (security safeguards, in force from 13 May 2027): https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf | 12 December 2026, by the project research. Could not be read again on 16 December |

Not verified: that SlotSense acts for the hospital as a processor and has its own duties only for its staff and customer
accounts. This is the project's reading of section 8, and counsel should confirm it. Also not verified: whether the Act or
the Rules ask for background checks or yearly training. Our research does not mention either.
