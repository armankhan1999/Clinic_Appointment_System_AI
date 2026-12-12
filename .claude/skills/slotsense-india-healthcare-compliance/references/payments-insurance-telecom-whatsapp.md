# Payments, insurance, telecom and WhatsApp

## RBI: SlotSense must not become a payment aggregator

Master Direction on Regulation of Payment Aggregators, RBI/DPSS/2025-26/141, 15 Sep 2025, updated
11 Nov 2026: https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12896
- A payment aggregator needs ₹15 crore net worth at application and ₹25 crore by the end of the third
  financial year after authorisation.
- A gateway that provides only technology, without handling funds, is outside the Direction.

Product rule: patient payments settle into each hospital's own gateway merchant account; SlotSense only
creates links and reads statuses (Razorpay partner OAuth). Splitting or holding patient money (Razorpay
Route) is out of Phase 2 and needs a compliance check first (BRD).

## Razorpay facts used in the design

| Fact | Source |
|---|---|
| Technology Partner OAuth: access token "expires every 90 days"; refresh token expires 180 days after issue and rotates on use; `state` for CSRF; scopes `read_only`, `read_write`; handle the `account.app.authorization_revoked` webhook | https://razorpay.com/docs/partners/technology-partners/onboard-businesses/integrate-oauth/integration-steps/ |
| Webhook: `X-Razorpay-Signature` HMAC-SHA256 of the raw body with the webhook secret; dedupe on `x-razorpay-event-id` | https://razorpay.com/docs/webhooks/validate-test/ |
| 5-second response window; retries for 24 h with backoff, then the webhook is disabled; at-least-once, order not guaranteed | https://razorpay.com/docs/webhooks/best-practices/ |
| UPI-only Payment Link (`upi_link: true`): INR only, no partial payments, not in Test Mode, unique `reference_id` (max 40 chars), `expire_by` between 15 minutes and 6 months ahead, minimum 100 paise | https://razorpay.com/docs/api/payments/payment-links/create-upi/ |
| Subscriptions support cards, UPI AutoPay and eMandate; UPI AutoPay limits and pre-debit notice rules Not verified | https://razorpay.com/docs/payments/subscriptions/ |
| Route eligibility tied to turnover and a direct customer relationship | https://razorpay.com/docs/payments/route/ |

## IRDAI cashless timelines (F20)

IRDAI Master Circular on Health Insurance Business, 29 May 2024:
https://irdai.gov.in/documents/37343/365525/%e0%a4%b8%e0%a5%8d%e0%a4%b5%e0%a4%be%e0%a4%b8%e0%a5%8d%e0%a4%a5%e0%a5%8d%e0%a4%af+%e0%a4%ac%e0%a5%80%e0%a4%ae%e0%a4%be+%e0%a4%b5%e0%a5%8d%e0%a4%af%e0%a4%b5%e0%a4%b8%e0%a4%be%e0%a4%af+%e0%a4%aa%e0%a4%b0+%e0%a4%ae%e0%a4%be%e0%a4%b8%e0%a5%8d%e0%a4%9f%e0%a4%b0+%e0%a4%aa%e0%a4%b0%e0%a4%bf%e0%a4%aa%e0%a4%a4%e0%a5%8d%e0%a4%b0+_+Master+Circular++on+Health++Insurance+Business++29052024.pdf/5e707a91-b5de-1ec1-cf18-b66273a6839d?t=1716962621002&version=1.0
- Para 15(b): insurer decides a cashless authorisation request "immediately but not more than one hour".
- Para 16(a): final authorisation "within three hours of the receipt of discharge authorization request
  from the hospital".
- Para 16(b): if delayed beyond 3 hours, any additional amount the hospital charges is borne by the insurer
  from shareholders' funds.

Product rule: timestamp every step (request sent, query raised, response, final bill and discharge summary
sent) so the hospital can show when the insurer's clock started. AI only checks documents for completeness;
TPA staff confirm (BRD).

## TRAI: automated calls and SMS

| Fact | Source |
|---|---|
| TCCCPR Third Amendment, 18 Sep 2026: an A2P call is one "initiated by an application, software system, or automated platform without direct human dialling", including "artificial voice" | https://www.trai.gov.in/sites/default/files/2026-09/Regulation_18092026.pdf |
| Every sender declares A2P use and CLI ranges to its originating operator in advance, recorded on DLT; undeclared A2P calls are treated as unsolicited commercial communication | same |
| "Service Call" (i): information about a product or service the customer procured, not promotional, no explicit consent needed. (ii) transaction facilitation needs explicit consent valid 7 days | same |
| "Relationship": an inquiry within the preceding 7 days or an application within the preceding 3 months | same |
| Reg 21A: 140xx, 1600xx and 1601xx CLIs may not be flagged as spam | same |
| Reg 35A (5 paise per minute A2P termination charge) deferred to a date to be notified | Fourth Amendment, 4 Nov 2026: https://www.trai.gov.in/sites/default/files/2026-11/Regulation_TCCCPR_04112026.pdf |
| Five or more flagged CLIs of a sender in 10 days triggers re-verification and barring; action falls on the intermediary if it owns the CLIs | PR 119/2026: https://www.trai.gov.in/sites/default/files/2026-09/PR_No119of2026.pdf |
| 1600 series is for BFSI and Government; 1601 for service and transactional calls by others | Third Amendment analysis |
| Direction of 27 Nov 2026 adds Hospitals and Diagnostic Laboratories to mandatory 1601 adoption, only for companies registered in India with turnover of ₹500 crore or more; operators onboard within 180 days | https://www.trai.gov.in/sites/default/files/2026-11/Direction_27112026.pdf |
| No AI-disclosure duty and no calling-hours rule found in the amendment text | full-text search by the research team |

Product rules: inbound AI answering is outside the A2P regime (inference); outbound reminder and callback
calls are A2P and need each hospital's own declaration and CLIs; no shared CLI pool across tenants;
reminder scripts contain no upsell; outbound calls only 09:00-20:00 IST (E11-S07-AC5) with per-patient
frequency caps (product rules, not law: TCCCPR sets no calling hours for service calls);
disclose the AI at the start of every call (policy). The compliant route for hospitals below ₹500 crore or
run as trusts and societies is unresolved: needs counsel.

## Meta WhatsApp Business

| Fact | Source |
|---|---|
| "AI Providers" clause: new users from 15 Oct 2025, existing from 15 Jan 2026; bars general-purpose AI assistants; business-specific bots with human escalation remain allowed (Meta terms text itself Not verified) | https://techcrunch.com/2025/10/18/whatssapp-changes-its-terms-to-bar-general-purpose-chatbots-from-its-platform/ |
| Tech Providers have no credit line: each hospital pays Meta with its own payment method | https://developers.facebook.com/docs/whatsapp/solution-providers |
| Embedded Signup v2 and v3 deprecated 15 Oct 2026: build on v4; the returned code is exchanged server-to-server for a business token | https://developers.facebook.com/docs/whatsapp/embedded-signup |
| Service messages charged again from 1 Oct 2026, with 1,000 free delivered service messages per business number per month; 24-hour customer service window; outside it only templates | https://developers.facebook.com/docs/whatsapp/pricing |
| All messaging accounts of an Indian business must be billed in INR by 31 Dec 2026; from 1 Jan 2027 Meta stops delivering from non-INR accounts | same |
| Messaging limits are set per business portfolio and shared by its numbers; throughput up to 80 messages per second per number by default | https://developers.facebook.com/docs/whatsapp/messaging-limits ; https://developers.facebook.com/docs/whatsapp/throughput |

Product rules: one WhatsApp business account per hospital (F3); utility templates for reminders, never
marketing in utility templates; human handoff visible in every conversation; INR billing checked during
tenant onboarding.
