# Security baseline lists (as read on 12 Dec 2026)

Use these exact names and IDs in reviews. Release dates marked Not verified were not confirmed on the
official pages. All lists were read by the research team on 12 Dec 2026
(`phase 2/source/research/security-compliance-integrations.md`, section A).

## OWASP Top 10:2025 (web applications)

Source: https://top10.owasp.org/2025 ; project status: https://owasp.org/www-project-top-ten/ .
Release date: Not verified.

| ID | Category |
|---|---|
| A01:2025 | Broken Access Control |
| A02:2025 | Security Misconfiguration |
| A03:2025 | Software Supply Chain Failures |
| A04:2025 | Cryptographic Failures |
| A05:2025 | Injection |
| A06:2025 | Insecure Design |
| A07:2025 | Authentication Failures |
| A08:2025 | Software or Data Integrity Failures |
| A09:2025 | Security Logging and Alerting Failures |
| A10:2025 | Mishandling of Exceptional Conditions |

`docs/security/security-review.md` still maps to the 2021 list (A03 Injection, A10 SSRF and so on). When
you update it, remap to the 2025 IDs above: Injection is now A05, and SSRF has no category of its own in
2025. Which 2025 category OWASP folds SSRF into is Not verified: read
https://top10.owasp.org/2025/0x00_2025-Introduction/ before you map it, and keep API7:2023 for SSRF in API
reviews.

## OWASP API Security Top 10 2023

Source: https://api-security.owasp.org/editions/2023/en/0x11-t10

| ID | Risk |
|---|---|
| API1:2023 | Broken Object Level Authorization |
| API2:2023 | Broken Authentication |
| API3:2023 | Broken Object Property Level Authorization |
| API4:2023 | Unrestricted Resource Consumption |
| API5:2023 | Broken Function Level Authorization |
| API6:2023 | Unrestricted Access to Sensitive Business Flows |
| API7:2023 | Server Side Request Forgery |
| API8:2023 | Security Misconfiguration |
| API9:2023 | Improper Inventory Management |
| API10:2023 | Unsafe Consumption of APIs |

SlotSense examples: API1 another tenant's appointment by ID; API3 a receptionist setting `fee` or
`tenant_id` in a PATCH body; API4 OTP or chat floods; API6 slot hoarding by bots, waitlist abuse; API10
trusting HIS, ABDM, WhatsApp or Razorpay responses without validation.

## OWASP Top 10 for LLM Applications 2025

Source: https://genai.owasp.org/llm-top-10/ . SlotSense controls per item are in the
`slotsense-ai-engineering` skill, `references/owasp-llm-agentic.md`.

| ID | Risk |
|---|---|
| LLM01:2025 | Prompt Injection |
| LLM02:2025 | Sensitive Information Disclosure |
| LLM03:2025 | Supply Chain |
| LLM04:2025 | Data and Model Poisoning |
| LLM05:2025 | Improper Output Handling |
| LLM06:2025 | Excessive Agency |
| LLM07:2025 | System Prompt Leakage |
| LLM08:2025 | Vector and Embedding Weaknesses |
| LLM09:2025 | Misinformation |
| LLM10:2025 | Unbounded Consumption |

A 2026 list exists at https://genai.owasp.org/top-10-for-llm-applications-2026/ (status Not verified: no
date or status on the page). Use 2025 as the baseline and track 2026 (new item: LLM08:2026 Hidden Context
Exposure).

## OWASP Top 10 for Agentic Applications 2026

Source: https://genai.owasp.org/top-10-for-agentic-applications-2026/ (publication date Not verified).

| ID | Risk |
|---|---|
| ASI01:2026 | Agent Goal Hijack |
| ASI02:2026 | Tool Misuse and Exploitation |
| ASI03:2026 | Identity and Privilege Abuse |
| ASI04:2026 | Agentic Supply Chain Vulnerabilities |
| ASI05:2026 | Unexpected Code Execution (RCE) |
| ASI06:2026 | Memory & Context Poisoning |
| ASI07:2026 | Insecure Inter-Agent Communication |
| ASI08:2026 | Cascading Failures |
| ASI09:2026 | Human-Agent Trust Exploitation |
| ASI10:2026 | Rogue Agents |

## OWASP ASVS 5.0.0

Source: https://asvs.owasp.org/ ; stable release 30 May 2025. Levels:
https://github.com/OWASP/ASVS/blob/master/5.0/en/0x03-What-is-the-ASVS.md ; chapters:
https://github.com/OWASP/ASVS/tree/master/5.0/en

- Level 1 is about 20% of requirements; Level 2 about 70% ("Most applications should be striving" for
  it); Level 3 adds the final 30%.
- SlotSense target: Level 2 everywhere; Level 3 for identity and access (P3, E07, E08), payments and SaaS
  billing (E19, E05) and the privacy and compliance centre (E02).

| Chapter | Title | Where it bites in SlotSense |
|---|---|---|
| V1 | Encoding and Sanitization | Channel message rendering, PDF generation, CSV exports (formula injection) |
| V2 | Validation and Business Logic | Booking limits, waitlist offers, refunds, pay-to-confirm holds |
| V3 | Web Frontend Security | CSP, cookies, `apps/web`, `apps/patient`, `apps/site` |
| V4 | API and Web Service | FastAPI routes, BFF, webhooks |
| V5 | File Handling | Reports, prescriptions, insurance documents, imports |
| V6 | Authentication | Cognito staff login, MFA, patient OTP |
| V7 | Session Management | Server-side sessions, idle and absolute timeouts, sign-out everywhere |
| V8 | Authorization | Tenant, role, branch, department, plan entitlements |
| V9 | Self-contained Tokens | Cognito JWT validation, ABDM tokens, signed links |
| V10 | OAuth and OIDC | Chain SSO, Razorpay partner OAuth, Meta Embedded Signup |
| V11 | Cryptography | Envelope encryption, Fidelius (ABDM), hashing |
| V12 | Secure Communication | TLS everywhere, DB `verify-full`, SIP TLS/SRTP |
| V13 | Configuration | Secrets, environments, debug off, IaC |
| V14 | Data Protection | Minimisation, retention, erasure, caching headers |
| V15 | Secure Coding and Architecture | Dependencies, concurrency, safe defaults |
| V16 | Security Logging and Error Handling | Audit chain, redaction, RFC 9457 errors |
| V17 | WebRTC | Video teleconsultation (F16) and voice (F11) on LiveKit |

Requirement IDs inside chapters were not copied; cite them from the ASVS repo when you map a finding.
