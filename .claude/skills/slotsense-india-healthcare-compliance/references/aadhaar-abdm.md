# Aadhaar limits and ABDM integration

Research: `research_notes/Hospital chain SaaS phase 2 features/patient_identity_verification.md` and the
12 Dec 2026 security and integration research. Official ABDM V3 docs were unreachable from the research
machine; facts below come from NHA's own code and official PDFs as noted.

## Aadhaar: what SlotSense must never do

| Rule | Source |
|---|---|
| s.8A(4): an offline verification-seeking entity shall not "collect, use, or store an Aadhaar number or biometric information of any individual for any purpose" | Aadhaar Act, https://uidai.gov.in/en/aadhaar-act |
| s.29(4): no Aadhaar number, demographic information or photograph "shall be published, displayed or posted publicly" except as regulations specify | same |
| Aadhaar (Sharing of Information) Regulations 2016, reg. 6(1): the Aadhaar number "shall not be published, displayed or posted publicly" | https://www.uidai.gov.in/images/The_Aadhaar_Sharing_of_information_regulation_2016.pdf (search summary only; current wording after the 2024 amendment Not verified) |
| Aadhaar authentication by a private hospital needs ministry application, UIDAI examination and MeitY approval (Good Governance Amendment Rules, 31 Jan 2025), and in practice an AUA/KUA arrangement (Not verified) | research note section 2 |

Product rules:
- No Aadhaar number field anywhere: database, logs, traces, prompts, files, exports. Presidio's
  `IN_AADHAAR` recogniser is enabled so typed numbers are redacted before AI and logs.
- Record "verified via ABHA (Aadhaar OTP) on date, method" plus the ABHA number or address, never the
  Aadhaar number (verification event, not identifier).
- Aadhaar e-KYC and storing Aadhaar numbers are in the BRD's "Never" list.

## ABDM

| Topic | Fact | Source |
|---|---|---|
| Go-live path | Sandbox registration; milestones M1 (ABHA creation and verification), M2 (record linking and exchange), M3 (consent-based sharing), M4 (HPR/HFR); then FT (third-party functional testing), WASA (CERT-In-empanelled web application security assessment), internal demo to the NHA integration team, HTC certification, final go-live approval | NMC circular N-16021/2/2026-IT-NMC, 03-03-2026: https://nmc.org.in/whats-new/download/950 |
| Production keys | Issued only after registry verification and software certification | HIP/HIU guidelines §8: https://abdm.gov.in/strapicms/uploads/HIP_HIU_Guidelines_f85df336ec.pdf |
| Vendor model | The vendor provides a Bridge ID; the facility manager links software to the facility on the NHPR portal | NMC circular, Scenario 1 |
| One facility, one HRP | "The existing construct in ABDM allows linkage of one facility to a single HRP (HMIS/LMIS etc) only"; whether this still applies is Not verified | https://abdm.gov.in/strapicms/uploads/HFR_Pathways_cbd50f5183.pdf |
| Many facilities, one client | NHA's V3 wrapper routes each gateway request by the `X-HIP-ID` header and stores `hipId` per patient. So one client and one bridge URL serve many HIPs (verified in NHA's code; the design brief section 11 and backlog P7-S06 rely on it). An official NHA statement that one client ID may serve many facilities in production is Not verified | https://github.com/NHA-ABDM/ABDM-wrapper |
| Gateway auth | `client_credentials` session; headers `X-CM-ID` (`sbx` sandbox, `abdm` production), `REQUEST-ID` (UUID), `TIMESTAMP`; bearer token expires about 20 minutes after creation (code comment) | same repo |
| Health data encryption (Fidelius) | ECDH on curve25519 (Weierstrass form), 32-byte nonces XORed (salt = first 20 bytes, IV = last 12), HKDF-SHA256 to a 32-byte key, AES-256-GCM with a 128-bit tag | same repo (`EncryptionService.java`) |
| ABHA inputs | RSA encryption of Aadhaar number, OTP and mobile with the ABDM public certificate; padding (OAEP with SHA-1 per forum snippets) Not verified | search snippets only |
| Scan & Share | Patient scans the facility QR in a PHR app; HMIS generates a token; "average validity of the token is 30 mins"; counter scans the ABHA card QR for patients without smartphones | https://abdm.gov.in/strapicms/uploads/ABDM_Scan_and_Share_Onboarding_Manual_18_01_2023_1_0600fe7747.pdf |
| ABHA per mobile | Up to 6 ABHA numbers per mobile; mobile-OTP login can return several ABHAs (shared family phones) | https://docs.abdm.gov.in/docs/hiecm/v3/milestones/m1 (via research note) |
| Not verified | The 30-second HIP response window; whether V3 is mandatory for new integrations | unofficial mirrors and forum summaries only |

Product rules:
- Start ABDM certification early (2-4 months, design brief R2); WASA needs a CERT-In-empanelled auditor.
- One HIP ID per facility mapped to tenant and branch; bridge callbacks route by `X-HIP-ID` to the tenant
  and are rejected if the HIP ID is unknown or inactive.
- ABHA number and address are sensitive identifiers: encrypted at rest with the tenant key, masked in UI
  and logs, never sent to the LLM.
- Fetching records from other providers (M3 pull) is a later phase (BRD kept-out list).

## Two identifiers and duplicate records (NABH, F7)

- NABH COP.1.b: "uses at least two identifiers"; AAC.2.b: unique identification number at the end of
  registration; IMS.3.a: unique identifier for the medical record. See [nabh.md](nabh.md).
- Booking and check-in confirm name plus full date of birth (not age); both appear on the token or OPD slip.
- Duplicate matching: deterministic on ABHA number or address, then probabilistic on name phonetics, date
  of birth, sex, mobile and pincode; **flag for human merge review, never auto-merge** (research note).
