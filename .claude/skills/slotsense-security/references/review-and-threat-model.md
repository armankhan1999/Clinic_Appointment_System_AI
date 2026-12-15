# Security review procedure, threat-model upkeep and report format

## Inputs

- The story, its acceptance criteria and the task row (`slotsense-delivery`).
- `phase 2/SlotSense-AI-Phase-2-Security-Architecture.html`: threats `TH-nn` (section 4), controls
  CTL-01..CTL-75 (section 5), OWASP and India mappings. If a section you need is missing, say so and use
  the Phase 1 documents for that part.
- `phase 2/SlotSense-AI-Phase-2-Product-Backlog.html`: the story's criteria (they win on behaviour), P7
  and NFR-SEC-1..6.
- Phase 1: `docs/security/threat-model.md` (STRIDE per trust boundary, threats T-01..T-23, residual
  risks) and `docs/security/security-review.md` (controls with evidence, OWASP 2021 mapping).
- The diff (`git diff dev...HEAD` or the files named in the task) and the tests that cover it.

## Procedure

1. **Scope.** List the trust boundaries the change crosses: patient channel, staff browser, BFF, API,
   database, queue, provider webhook, provider API, model provider, file store, operator console.
2. **Data.** List the personal data touched and its class (identifier, contact, health, payment
   reference, credential). Check minimisation: is each field needed?
3. **Threats.** STRIDE for each boundary, plus the tenant dimension: can tenant A read, change, infer,
   exhaust or impersonate anything of tenant B? Add the API, LLM and agentic lists where they apply.
4. **Controls.** For each threat, find the control in code and the test that proves it. No test means the
   control is Not verified.
5. **Abuse tests.** Run or write: cross-tenant read and write by ID, wrong role, wrong branch, missing or
   wrong CSRF, replayed and forged webhook, expired or reused token, oversized and malformed input,
   injection strings in every free-text field and in RAG documents, rate-limit bursts.
6. **Checklist.** Walk [secure-coding-checklist.md](secure-coding-checklist.md) for each layer touched.
7. **Map.** OWASP Top 10:2025, API Top 10 2023, LLM/Agentic IDs, and the ASVS 5.0.0 chapter, with the
   level the module targets (L2, or L3 for identity, payments and compliance).
8. **Update the threat model** (P7-S04). When an epic reaches design review, update the threat model for
   the contexts it touches (`docs/security/threat-model/<context>.md`; steps in its `index.md`) and link it
   from the epic. New threat: add a row with the next ID, the
   boundary, an owner, the mapped control and a test or evidence reference. Changed control: update its
   evidence. A threat without a control blocks the release unless the security lead accepts the risk with
   an expiry date; record who accepted it and why. Phase 2 threats use the Security Architecture IDs
   (`TH-nn`, `CTL-nn`); keep Phase 1 `T-nn` rows and cross-reference them.
9. **Fix or hand back.** The security engineer fixes defects in scope with a failing test first; anything
   outside the task goes back to the owner agent as a finding.

## Severity

| Severity | Meaning in SlotSense |
|---|---|
| Critical | Cross-tenant data access or change; authentication bypass; remote code execution; secret exposure in production; payment or booking manipulation at scale |
| High | Patient data exposure within a tenant beyond the user's role; stored XSS in staff apps; webhook forgery; missing audit for money or identity actions; AI tool reachable with another patient's ID |
| Medium | Missing rate limit on an expensive or sensitive flow; verbose errors; missing security header; weak session settings |
| Low | Defence-in-depth gaps with no direct exploit path |

Fix-by deadlines (P7-S08, NFR-SEC-4, values Proposed): critical 7 days, high 30, medium 90, low 180,
tracked in the vulnerability register (CTL-70). External findings carry the auditor's CVSS score; map it
to these levels. Risk acceptances need a reason, an approver and an expiry of at most 90 days. If the
Security Architecture's fix deadlines (CTL-70 points to its section 11.12) differ, the backlog wins: tell
the user about the difference.

## Report format

```
## Security review: <task or story id> - <title>
Scope: <boundaries, files, data classes>
Baselines: OWASP 2025 <ids>; API 2023 <ids>; LLM/ASI <ids>; ASVS 5.0.0 <chapters>, level <L2|L3>

### Findings
| # | Severity | Title | Where (file:line) | Evidence (test, command, request) | Mapping | Fix / owner |

### Controls verified
| Control (CTL-nn or T-nn) | Test or command | Result |

### Threat model changes
<rows added or changed, with IDs>

### Not verified
<item, why, how to verify>

Verdict: Pass | Pass with findings | Fail
```

A review with any Critical or High finding open is Fail; the task stays In review.

## Incident handling (pointer)

On a suspected incident: preserve evidence (logs and snapshots copied with hashes to a restricted bucket
before anything changes, P7-S09-AC2), tell the user at once, follow the incident runbook (P7-S09, CTL-69).
External clocks: CERT-In report within 6 hours of noticing (https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf);
the hospital's DPDP Rule 7 notices to the Board (without delay, then detail within 72 hours) and to each
affected patient (without delay). Details: `slotsense-india-healthcare-compliance`.
