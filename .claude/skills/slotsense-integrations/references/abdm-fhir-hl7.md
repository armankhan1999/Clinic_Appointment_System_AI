# ABDM, FHIR and HL7 v2

## ABDM V3

Facts from `security-compliance-integrations.md` section 8 (verified 12 December 2026). The official
sandbox documentation (https://sandbox.abdm.gov.in/sandbox/v3/new-documentation) is client-rendered and
devforum was unreachable, so several facts come from NHA's own wrapper code
(https://github.com/NHA-ABDM/ABDM-wrapper) and official PDFs. Confirm each in the sandbox docs before coding.

### Go-live path (plan it early: R2 starts certification)

From the NMC circular N-16021/2/2026-IT-NMC of 03-03-2026 (https://nmc.org.in/whats-new/download/950):
register on the ABDM Sandbox; complete M1 (ABHA creation and verification), M2 (record linking and
exchange through HIE-CM), M3 (consent-based sharing), M4 (HPR/HFR); then third-party functional testing,
CERT-In-empanelled WASA, an internal demo before the NHA integration support team, Health Tech Committee
certification, and final go-live approval. Production keys are issued only after registry verification
and certification (HIP/HIU guidelines,
https://abdm.gov.in/strapicms/uploads/HIP_HIU_Guidelines_f85df336ec.pdf).

### Multi-tenant (HRP / bridge) model

- One vendor client and one bridge (callback) URL can serve many facilities: each hospital links our
  Bridge ID through HFR software linkage; NHA's V3 wrapper reads `X-HIP-ID` on each incoming gateway
  request and stores the HIP per patient. Route every callback to the tenant by `X-HIP-ID`.
- **Risk:** an older NHA deck says "one facility to a single HRP (HMIS/LMIS etc) only"
  (https://abdm.gov.in/strapicms/uploads/HFR_Pathways_cbd50f5183.pdf). Not verified as current; it may
  block hospitals that already use another HMIS. Ask during onboarding.
- ADR-232 (Proposed in the HLD) adopts this model: one SlotSense AI client for many facilities, linked by
  Bridge ID and routed by `X-HIP-ID`. Not verified: an official statement that one client id may serve
  many facilities in production.

### Gateway authentication and headers (from the NHA wrapper)

- Session: `clientId`, `clientSecret`, `grantType: "client_credentials"`; headers `X-CM-ID` ("sbx" in
  sandbox, "abdm" in production per the wrapper README), `REQUEST-ID` (UUID), `TIMESTAMP`.
- Calls use `Authorization: Bearer <accessToken>`; the token "expires at 20 minutes", the wrapper refreshes
  every 15 minutes. Cache it per environment in Valkey with a lock to avoid refresh stampedes.
- V3 gateway paths under `/api/hiecm/gateway/v3/`; callback paths include `/api/v3/hip/patient/share`.
  Callbacks land in `gateway` and the inbox.

### Health-data encryption (Fidelius)

ECDH on Curve25519 (BouncyCastle Weierstrass form), a 32-byte random nonce per party, XOR of the nonces
(salt = first 20 bytes, IV = last 12 bytes), HKDF-SHA256 to a 32-byte AES key, AES-GCM with a 128-bit tag;
a fresh key pair and nonce per transfer. Implement exactly and test against the wrapper's vectors or
sandbox exchanges.

### Scan & Share

The patient scans the facility QR in a PHR app; name, age, gender and ABHA number come to the HMIS, which
issues a token number; "The average validity of the token is 30 mins"
(https://abdm.gov.in/strapicms/uploads/ABDM_Scan_and_Share_Onboarding_Manual_18_01_2023_1_0600fe7747.pdf).

### Not verified (confirm in the sandbox docs)

- The HIP response window for profile share (said to be 30 seconds by an unofficial mirror). `NFR-PERF-5`
  states the 30-second window as a target; our design answers the callback with 200 immediately and sends
  the on-share token asynchronously, target under 5 s (LLD 7.6), with an internal budget of 10 s
  (LLD frontend, Proposed), which fits either way.
- RSA padding for encrypting ABHA inputs (search snippets mention RSA/ECB/OAEPWithSHA-1AndMGF1Padding and a
  `/v3/profile/public/certificate` endpoint).
- Whether V3 is mandatory for new M1-M3 certifications.

Never store Aadhaar numbers, even when ABHA creation flows pass them through: encrypt in transit to ABDM
and drop them.

## FHIR R4 (ADR-220)

- FHIR R4 resources profiled per the NRCeS implementation guide for India. Not verified in this research:
  the current NRCeS IG version and URL; fetch it from the NRCeS site and pin the version in the LLD
  before building.
- Validate outgoing resources against the pinned profiles in tests; never send more data than the
  consent artefact allows.
- The HIS is master for slots and bills by default (ADR-220); our copies are caches with a sync status.

## HL7 v2 through Open Integration Engine

Facts from `data-ai-infra.md` section 5 (verified 12 December 2026):

- Open Integration Engine (fork of Mirth Connect), MPL-2.0, latest **v4.7.0** (21 Oct 2026);
  https://github.com/OpenIntegrationEngine/engine
- Java 17 minimum; 4.7.0 builds with Gradle and its installers bundle Temurin 21.
- 4.7.0 changes: no default `admin/admin` (set `server.initialadminpassword`), 15-character password
  minimum, DOCTYPE rejected in the strict HL7 v2 XML parser and in XSLT, SQL Server driver
  `encrypt=true` by default, three engine CVEs fixed.
  Source: https://github.com/OpenIntegrationEngine/engine/releases/tag/v4.7.0
- Docker Hub images stop at 4.5.2 (August 2025) and lack the 4.7.0 fixes: **build our own image from the
  4.7.0 source, scan and sign it** (`slotsense-devops-sre`).
- Design: OIE runs as its own container per environment (per-tenant channels configured as code), turns
  HL7 v2 into our canonical events, and posts them to `gateway` with a per-connector signature; our
  backend never parses raw HL7 in request paths. Admin UI reachable only from the operations network.

## Connector framework rules

- Per-tenant connector config (endpoint, credentials, mapping version, schedule) as data, not code.
- Every inbound message has an idempotency key (message control id plus connector id); DLQ and replay.
- Mapping changes are versioned and tested with recorded messages from that hospital (scrubbed).
