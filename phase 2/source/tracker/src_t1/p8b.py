"""P8 Patient web app foundation: stories S05-S07."""

from common import BE_AGENT, INT_AGENT, UI, qa, story, t

story(
    "P8-S05",
    t("BE", "Add link step-up: a fresh code to the delivery phone grants 10 minutes for one object",
      "`POST /api/patient/v1/links/step-up` and `.../links/step-up/verify` (backend LLD 7.4): the `X-Link-Token` header names one "
      "document delivery (token hashed in `document_deliveries`, created in revision 0024 by E15-S01-T01); a fresh OTP to the phone the link was delivered to grants 10 minutes for "
      "that object only, reusing the P8-S03 OTP service and limits. Done when: the grant opens only the linked document (P8-S05-AC1).",
      4, acs=[1], deps=["P8-S03-T02", "E15-S01-T01"]),
    t("BE", "Serve entitled documents through 5-minute presigned URLs with audit, and hold sensitive results",
      "`GET /api/patient/v1/documents/current` and `POST /documents/current/url`: checks the session or link grant and entitlement (own "
      "document, or a dependant's where `family_links` permits), returns an S3 presigned URL valid 5 minutes (backlog and frontend LLD "
      "12.9; `PRESIGNED_URL_TTL_SECONDS` = 300, RENAMES.md) with `Cache-Control: no-store`; another patient's or tenant's document returns 404 and "
      "logs `security.cross_tenant_denied` or a document-access event; a held sensitive result (E15-S07 rules) returns a held state and "
      "no URL; each view or download writes audit `document.viewed` with patient, document, time and IP. Done when: P8-S05-AC1, AC2, AC3 "
      "and AC4 pass.",
      8, acs=[1, 2, 3, 4], deps=["T01"]),
    t("FE", "Fetch documents with progress and offer a download for large files",
      "Data flow in `/d/[token]`: step-up with the P8-S03 components, URL request, streamed fetch reporting progress, and a download "
      "option for PDFs over 2 MB on a slow connection (Network Information API where available, otherwise by measured throughput). Done "
      "when: P8-S05-AC5 passes in a throttled Playwright run.",
      4, acs=[5], deps=["T02"]),
    t("FE", "Design the secure document viewer and the held-result message",
      "`/d/[token]` (frontend LLD 12.6): PDF view with progress, download option, the held-result text 'Your doctor will release this "
      "result after discussing it with you', and accessible controls. Done when: axe passes (P8-S05-AC3, AC5).",
      6, acs=[3, 5], deps=["T03"], agent=UI),
    t("SEC", "Review document access, URL lifetime and audit",
      "Verifies CTL-56 (document access by authorization and OTP) and CTL-75 (session binding): presigned URLs are short-lived, never "
      "cached, and only issued after authorization; cross-patient and cross-tenant probes return 404. Done when: findings closed "
      "(P8-S05-AC1, AC2, AC4).",
      3, acs=[1, 2, 4], deps=["T02"]),
    t("DOC", "Document the document and link step-up endpoints",
      "Add the link step-up, document metadata and URL endpoints, the 5-minute URL lifetime and the held-result state to "
      "`docs/api/patient-api.md`. Done when: matches the OpenAPI document (P8-S05-AC1, AC3).",
      1, acs=[1, 3], deps=["T02"], agent=BE_AGENT),
    qa("Automate the document viewer acceptance tests",
       "`apps/backend/tests/integration/test_patient_documents.py` with RLS on and `apps/patient/tests/e2e/documents.spec.ts`: an entitled "
       "own and dependant document returns a 5-minute URL with `no-store` (AC1); another patient's and another tenant's document ids "
       "return 404 with a security event (AC2); a held result shows the message and no URL (AC3); each view and download writes the audit "
       "row with patient, document, time and IP (AC4); a 3 MB PDF on a throttled profile shows progress and the download option (AC5). "
       "Done when: all pass.",
       8, deps=["T04", "T05"]),
)

story(
    "P8-S06",
    t("BE", "Show payment amount and purpose from the server's payment intent and never 'Paid' before the webhook",
      "`GET /api/patient/v1/payments/current` and `POST /payments/current/checkout` (backend LLD 7.4): amount, purpose and hospital come "
      "from the `payment_intents` row (revision 0025, E19-S02-T01; intents created by E19-S02-T02) named by the link token, never from the URL; status comes only from the webhook-confirmed record "
      "(state machine of E19-S03-T02), so a return from checkout before the webhook shows `pending_confirmation`; a live-update event "
      "`payment.status_changed` tells the page when the webhook confirms. Done when: P8-S06-AC1 and AC2 pass.",
      6, acs=[1, 2], deps=["E19-S02-T02", "E19-S03-T02"]),
    t("INT", "Hand off to the hospital's own gateway checkout and handle an unreachable gateway",
      "Create or fetch the hosted payment page URL from the tenant's own gateway account (frontend decision FE-02; through the `PaymentGateway` adapter of E19-S01-T01, Razorpay first) "
      "with the gateway's idempotency key; when the gateway or the video service is unreachable return `PAYMENT_UNAVAILABLE` or "
      "`PROVIDER_UNAVAILABLE` so the page shows a clear error with the hospital phone, and log the failure. Done when: P8-S06-AC1 hand-off "
      "and AC5 pass.",
      4, acs=[1, 5], deps=["T01", "E19-S01-T01"], agent=INT_AGENT),
    t("BE", "Gate video joining by time window, OTP and recorded consent",
      "`GET /api/patient/v1/visits/current` returns the server time and slot window: more than 15 minutes (Proposed) before the slot the "
      "page shows a countdown; within the window `POST /visits/current/consent` records consent and `POST /visits/current/join-token` "
      "is allowed only after OTP step-up and consent; the room-scoped token itself is issued by E16-S03-T01, which depends on this story, and the visit is read from `teleconsults` (revision 0024, created by E16-S02-T06). Done when: P8-S06-AC3 passes.",
      6, acs=[3], deps=["P8-S05-T01", "E16-S02-T06"]),
    t("FE", "Wire payment status updates, media permission handling and error logging",
      "In `/pay/[id]` and `/visit/[id]`: payment status refresh from the live update with polling fallback, `getUserMedia` permission "
      "handling that detects a denial, and client error reporting to the backend log endpoint without personal data. Done when: "
      "P8-S06-AC2, AC4 and AC5 pass in Playwright with mocked permissions.",
      6, acs=[2, 4, 5], deps=["T01", "T03"]),
    t("FE", "Design the payment and video-join pages",
      "`/pay/[id]` and `/visit/[id]` (frontend LLD 12.6): amount and purpose, continue to the hospital's payment page, 'Payment pending "
      "confirmation' (never 'Paid' from the redirect), countdown, consent step, permission-denied help with rebook or call options, and "
      "error states with the hospital phone. Done when: axe passes (P8-S06-AC1, AC2, AC3, AC4, AC5).",
      8, acs=[1, 2, 3, 4, 5], deps=["T04"], agent=UI),
    t("SEC", "Review payment integrity and video access on the patient pages",
      "Verifies CTL-35 (payment integrity: amounts from the server, confirmation only by webhook) and CTL-74 (video consultation access: "
      "OTP and consent before a room token). Done when: findings closed (P8-S06-AC1, AC2, AC3).",
      3, acs=[1, 2, 3], deps=["T02", "T03"]),
    t("DOC", "Document the payment and visit endpoints of the patient API",
      "Add the payment status and checkout, visit, consent and join-token endpoints, and the rule that status comes only from the "
      "webhook-confirmed record, to `docs/api/patient-api.md`. Done when: matches the OpenAPI document (P8-S06-AC1, AC2, AC3).",
      1, acs=[1, 2, 3], deps=["T03"], agent=BE_AGENT),
    qa("Automate the payment and video-join acceptance tests",
       "`apps/backend/tests/integration/test_patient_payment_visit.py` with gateway and LiveKit fakes, and `apps/patient/tests/e2e/"
       "pay-visit.spec.ts`: amount and purpose come from the intent even with a tampered URL and checkout goes to the gateway page (AC1); "
       "returning before the webhook shows 'Payment pending confirmation', then updates when the signed webhook confirms (AC2); a join "
       "link opened 20 minutes early shows the countdown and in the window joins after OTP and consent (AC3); denied camera permission "
       "shows how to allow it and the rebook or call options (AC4); unreachable gateway or video service shows the error with the phone "
       "and logs it (AC5). Done when: all pass.",
       8, deps=["T05", "T06"]),
)

story(
    "P8-S07",
    t("BE", "Return facility steps for a counter QR, or registration-desk instructions when ABDM is off",
      "`GET /api/patient/v1/scan/{facility_code}` (backend LLD 7.4): facility name, whether the branch is ABDM-enabled (HFR ID and "
      "counters from E08-S01-T02) and the Scan & Share steps; a branch that is not ABDM-enabled returns the registration desk instructions; "
      "an unknown code returns 404 without tenant details. No personal data is read or stored. Done when: P8-S07-AC1 and AC3 pass (server "
      "side).",
      3, acs=[1, 3], deps=["P8-S02-T01", "E08-S01-T02"]),
    t("FE", "Keep the scan landing route free of cookies and tracking",
      "`/scan/[facility]` route configuration: no session lookup, no cookie set (including the language choice, which comes from the path "
      "or `Accept-Language`), no analytics. Done when: the response carries no `Set-Cookie` (P8-S07-AC2).",
      2, acs=[2], deps=["P8-S01-T01"]),
    t("FE", "Design the scan landing page in the patient's language",
      "`/scan/[facility]` (frontend LLD 12.6): explains the Scan & Share options in the patient's language with a link to the official "
      "ABHA app, or the registration desk instructions; collects nothing. Done when: axe passes in English and Hindi (P8-S07-AC1, AC2, "
      "AC3).",
      4, acs=[1, 2, 3], deps=["T01", "T02"], agent=UI),
    t("DOC", "Document the scan landing endpoint",
      "Add `GET /api/patient/v1/scan/{facility_code}` with its ABDM-enabled and not-enabled answers and the 404 rule to "
      "`docs/api/patient-api.md`. Done when: matches the OpenAPI document (P8-S07-AC1, AC3).",
      1, acs=[1, 3], deps=["T01"], agent=BE_AGENT),
    qa("Automate the scan landing acceptance tests",
       "`apps/patient/tests/e2e/scan.spec.ts` and a backend test: an ABDM-enabled branch's QR shows the steps in the chosen language with "
       "the official app link (AC1); the page has no form inputs, no `Set-Cookie` and no third-party request (AC2); a branch without ABDM "
       "shows the registration desk instructions and an unknown code shows a 404 page without tenant details (AC3). Done when: all pass.",
       4, deps=["T03"]),
)
