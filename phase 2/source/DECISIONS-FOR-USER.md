# Decisions the user needs to make (collected during Phase 2 design, 12 Dec 2026)

1. ADR-203 database: stay on Supabase (platform logs incl. pgaudit stored in the EU; no customer-managed keys; 99.9% SLA only on Enterprise; Team plan has no SLA) with mitigations, or move production to Amazon RDS/Aurora in Mumbai.
2. ADR-208 async: SQS + outbox replaces the BRD's procrastinate suggestion.
3. ADR-219 billing: in-house metering, Zoho Billing (India DC, issues IRNs) for invoices behind an interface, after a spike.
4. Vertex AI: buy Single Zone Provisioned Throughput (SZPT) for tenants that need guaranteed in-India processing, and sign the Google Cloud Master Agreement (exempts the account from abuse-monitoring prompt logging).
5. Cognito plan: Essentials (USD 0.015/MAU) or Plus (USD 0.020/MAU, threat protection for local users only, not federated SSO users).
6. AWS Shield Advanced: buy or not.
7. Staff console CSP: move apps/web to a nonce-based CSP (recommended: the console is behind sign-in and per-user; cost: every page renders dynamically and `cacheComponents`/partial prerendering are lost, per apps/web/node_modules/next/dist/docs/app/guides/content-security-policy.md:38), or keep the static policy with 'unsafe-inline' as a residual risk (security TH-12).
8. Langfuse: buy the Enterprise licence (server-side masking, retention, audit logs) or keep our own masking, retention and erasure jobs.
9. ABDM: the one-facility-one-HRP limit may block hospitals already linked to another HMIS; confirm with NHA before R2.
10. Chartered accountant sign-off on GST/TDS items (rates, sections, place of supply, SAC, invoice numbering).
11. Commercial: prices, allowances and overage rates (features doc decision 1).
12. Region-loss recovery targets (HLD OD-4): NFR-AVAIL-2 and P1-S10-AC2 ask for RPO 5 minutes / RTO 4 hours; with verified Supabase features the honest promise is about RPO 1 hour / RTO 8 hours. Options: relax the targets, buy Supabase Enterprise, or use RDS/Aurora with a cross-Region replica.
13. Supabase Enterprise for production (HLD OD-2): needed for the 99.9% SLA; Team has no SLA.
14. Telephony trunk and Indian speech provider (HLD OD-5), after a test call.
15. Where TLS terminates (HLD OD-6): CloudFront edge or a Mumbai load balancer.
16. Razorpay Technology Partner application (HLD OD-7).
17. Log retention 400 days instead of 365 (HLD OD-12).
18. Self-hosted multilingual embedding model after text-embedding-005 retires on 1 Apr 2027 (HLD OD-13, ADR-230).
19. WhatsApp commercial model (HLD OD-15): as a Tech Provider, Meta bills each hospital directly, so the BRD's "Meta rate plus markup" becomes a platform fee.
20. When to build the dedicated-database option (HLD OD-10).
21. New dependencies the design relies on (each needs your approval before it is added, with a maintenance and vulnerability check at that time): langgraph, langgraph-checkpoint-postgres, presidio-analyzer, docling, livekit-agents, @axe-core/playwright (approved on 19 Dec 2026 as a dev dependency, D-82); optionally one eval tool (ragas, deepeval or promptfoo). Also from the task breakdown: a classical ML library for ETA and no-show models (E13-S07, E14-S08), a PDF renderer for prescriptions (E15-S02) and `livekit-client` for video (E16-S03).
22. Embedded BI tool for chain analytics (E22-S11, a paid add-on): choose the tool (for example Apache Superset or Metabase) and confirm its licence allows embedding in a commercial SaaS before that story is built.
23. Waitlist offer content (E14-S04): if Accept is also the identity Confirm, the outbound offer template must carry the patient's full name and date of birth, sent to a phone that a family may share. The alternative is a separate Confirm step after Accept (backlog change). Recommendation: keep the date of birth out of the template and confirm it in the chat after Accept.
24. Outbound AI reminder calls (E11-S07, R2): telecom counsel to confirm whether a hospital not eligible for the 1601 number series may call from ordinary numbers once declared under TRAI rules.
25. Staff and business email addresses: the design encrypts every patient-side contact (phone, WhatsApp id, email) with a blind index, but keeps staff, operator, invitation, privacy-contact, referral-partner and billing emails in plain text so sign-in lookups and published notices work. Confirm, or extend encryption to them.
26. Audit hash chain (E02-S09), decided by the coordinator and reversible: a sealer job hashes audit rows into the chain within a few minutes of writing (data LLD 5.7), so writers never wait on a per-tenant lock; the backlog criteria are being reworded to match. Say if you want hashing at write time instead.
