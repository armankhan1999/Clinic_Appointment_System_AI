# Known cross-document conflicts to reconcile (the backlog wins on behaviour, the HLD on architecture, the LLD on implementation detail)

1. Waitlist offers: backlog part C (E14) = batches of 3, 15 min expiry, at least 3 h notice, stop 60 min before the slot. LLD-frontend s13-10 = 3 offers, 20 min expiry, stop 2 h before. Align the LLD to the backlog.
2. Late payment after the pay-to-confirm hold expires: backlog (E19) = the late webhook confirms the booking if the slot is still free, otherwise a full refund starts automatically. LLD s13-3 = re-hold if free, otherwise a cashier-approved refund. Decide one; the backlog is the default.
3. Patient OTP: backlog (E15 documents) = 6 digits, 5 min validity, 3 attempts, 15 min lock, 7-day link. LLD s12 = 6 digits, 5 min, 5 attempts; step-up grant 10 min; presigned URL 60 s. Align the attempts to 3 plus a 15 min lock.
4. Event names: LLD-frontend uses dotted names (appointment.changed, queue.changed, ...) as plain text; LLD-backend defines the `evt-` catalogue. Align the names.
5. Double-booking index: must cover every slot-occupying status (booked, pending_payment, HIS hold), relayed to LLD-data.
6. MFA factors: LLD-frontend FE-04a proposes passkeys first, then email OTP, with no TOTP (a Cognito replica can't run TOTP). The backlog P3 may say TOTP. Reconcile; flag for the user if it conflicts.
7. Backlog part C epics have empty `nfrs`; map the NFR ids from part A.
8. Backlog part B notes mark as "Not verified" facts the security research has since verified: the WhatsApp `X-Hub-Signature-256` header, Embedded Signup (v4, since v2/v3 were deprecated 15 Oct 2026), the Flows 2048-bit RSA key per number, and ABDM one-client-many-facilities via Bridge ID / `X-HIP-ID` (verified, but the one-HRP-per-facility risk stays Not verified). Update those notes and cite security-compliance-integrations.md.
9. Waitlist across all three docs: part B has nothing; part C E14 vs LLD s13-10 (item 1).
10. HIS timeout: part B E04-S04 = 8 s after 2 tries, then `pending_his`; LLD-frontend s13-9 = hold expiry 5 min, confirm timeout reconciled within 5 min. These are compatible (different timers), but check the status names match the LLD-data enum.

## Resolutions (coordinator, 12 Dec 2026)
- Item 1 and 9 (waitlist): RESOLVED. LLD s13-10 and frontend meta.json now follow E14-S04: batches of 3, 15-minute expiry, at least 3 h notice, stop when the slot starts within 60 minutes.
- Item 2 (late payment): RESOLVED. LLD s13-3 now follows E19-S03-AC4: confirm if the slot is still free, otherwise an automatic full refund to the original method, patient told, case in reconciliation.
- Item 3 (patient OTP): RESOLVED. One policy for every patient OTP (P8-S03, E11-S03, E15-S04): 6 digits, 5 minutes, 3 wrong attempts per code, then 15-minute block, at most 5 codes per number per hour. P8-S03-AC2 changed from 5 to 3 attempts. Presigned document URL 5 minutes (P8-S05-AC1); patient session 30 minutes idle (P8-S03-AC3), 2 hours absolute.
- Item 6 (staff MFA): RESOLVED. P3-S02 now requires a passkey, or a password plus email OTP; no TOTP and no SMS, because the Cognito DR replica cannot verify TOTP (verified, research/cloud-aws-vertex.md). Not verified: whether "MFA required" pools accept passkey sign-in as MFA.
- Item 7 (NFR links for E03-E22): RESOLVED in render_backlog.py via backlog/nfr_map.json.
- Item 8 (part B notes): RESOLVED. E03-S01, E03-S02, E03-S03 and E08-S01 notes and risks now cite the verified WhatsApp and ABDM facts; the one-facility-one-HRP limit stays Not verified.
- Items 4 (event names), 5 (double-booking index) and 10 (HIS status names): with the backend and data LLD agents; check at the consistency review.
- E11-S10-AC1: simulated-call gate p95 < 2 s kept, stated as deliberately stricter than the 2.5 s pilot target (NFR-PERF-4).
- Backlog gaps from the security architecture: ADDED P3-S09 (step-up re-authentication, CTL-10), P7-S10 (input validation and output encoding, CTL-21), P7-S11 (personnel security, CTL-73). Part A now 107 stories.
- Security agent A's "other documents" table was stale: HLD and frontend LLD already carry the backlog values (checked by grep on 12 Dec 2026).
- Item 4 (event names): RESOLVED by backend LLD 8.6 (12 frontend names mapped; payment.changed renamed payment.status_changed).
