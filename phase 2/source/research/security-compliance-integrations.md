# Security, compliance and integration facts (verified 12 Dec 2026)

Scope: facts a multi-tenant healthcare SaaS in India must design for. Every bullet ends with its source and a status.

- **Verified (fetched)** means I read the page or document in this session. For gazettes and PDFs I downloaded the official file and read the extracted text.
- **Not verified** means I could not reach a primary source, or the primary source is silent. The reason is given each time.

Gazette PDFs from meity.gov.in, cert-in.org.in and egazette.gov.in refused the web fetcher (HTTP 403). I downloaded them with curl and read them with PyMuPDF. Local copies are in `C:\Users\Arman\AppData\Local\Temp\claude\e29bcdca68a3b14a\bcea70d6-0fd4-4fd3-85df-4594634f3a78\scratchpad\tmp-sec-research\`.

---

## A. Security standards

### 1. OWASP Top 10 (web applications)

- **Status:** the 2025 edition is final. The repo README says "OWASP Top 10 2025 - RELEASED" and "We have released the OWASP Top10:2025 (Final)". The project page says "The most current released version is the OWASP Top 10 2025" and "Latest Version: 2025". Sources: https://github.com/OWASP/Top10/blob/master/README.md and https://owasp.org/www-project-top-ten/. Verified (fetched).
- **Release date:** Not verified. No official OWASP page I fetched gives a date. The README, the project page, the 2025 introduction (https://top10.owasp.org/2025/0x00_2025-Introduction/) and GitHub releases (no releases published) are all silent. Secondary press says it was presented at Global AppSec on 6 Nov 2025 and finalised around Jan 2026. Treat that as a lead only.
- **The ten categories**, verbatim from https://top10.owasp.org/2025 (owasp.org/Top10/2025 redirects there with a 308). Verified (fetched):
  - A01:2025 - Broken Access Control
  - A02:2025 - Security Misconfiguration
  - A03:2025 - Software Supply Chain Failures
  - A04:2025 - Cryptographic Failures
  - A05:2025 - Injection
  - A06:2025 - Insecure Design
  - A07:2025 - Authentication Failures
  - A08:2025 - Software or Data Integrity Failures
  - A09:2025 - Security Logging and Alerting Failures
  - A10:2025 - Mishandling of Exceptional Conditions

### 2. OWASP API Security Top 10 2023

All ten from https://api-security.owasp.org/editions/2023/en/0x11-t10 (owasp.org/API-Security redirects there). Verified (fetched).

- API1:2023 - Broken Object Level Authorization
- API2:2023 - Broken Authentication
- API3:2023 - Broken Object Property Level Authorization
- API4:2023 - Unrestricted Resource Consumption
- API5:2023 - Broken Function Level Authorization
- API6:2023 - Unrestricted Access to Sensitive Business Flows
- API7:2023 - Server Side Request Forgery
- API8:2023 - Security Misconfiguration
- API9:2023 - Improper Inventory Management
- API10:2023 - Unsafe Consumption of APIs

### 3. OWASP Top 10 for LLM Applications

**2025 edition.** Source: https://genai.owasp.org/llm-top-10/. Verified (fetched).

- LLM01:2025 Prompt Injection
- LLM02:2025 Sensitive Information Disclosure
- LLM03:2025 Supply Chain
- LLM04:2025 Data and Model Poisoning
- LLM05:2025 Improper Output Handling
- LLM06:2025 Excessive Agency
- LLM07:2025 System Prompt Leakage
- LLM08:2025 Vector and Embedding Weaknesses
- LLM09:2025 Misinformation
- LLM10:2025 Unbounded Consumption

**2026 edition (new).** A page titled "2026 Top 10 Critical Security Risks for LLM Applications" now exists. Source: https://genai.owasp.org/top-10-for-llm-applications-2026/. List verified (fetched). Its status is **Not verified**: the page has no status or date, and its download button still points to the 2025 PDF.

- LLM01:2026 Prompt Injection
- LLM02:2026 Sensitive Information Disclosure
- LLM03:2026 Excessive Agency
- LLM04:2026 Supply Chain
- LLM05:2026 Data and Model Poisoning
- LLM06:2026 Unbounded Consumption
- LLM07:2026 Misinformation
- LLM08:2026 Hidden Context Exposure (new)
- LLM09:2026 Vector and Embedding Weaknesses
- LLM10:2026 Improper Output Handling

Recommendation: cite 2025 as the stable reference, and also map controls to 2026.

### 4. OWASP Top 10 for Agentic Applications

- **Published edition:** "OWASP Top 10 for Agentic Applications 2026". Source: https://genai.owasp.org/top-10-for-agentic-applications-2026/. Verified (fetched).
- **Publication date:** Not verified. The page states none. A genai.owasp.org blog URL dated 2025-12-09 announces it (seen in search results, not fetched).
- **The ten entries.** Verified (fetched), same URL:
  - ASI01:2026 - Agent Goal Hijack
  - ASI02:2026 - Tool Misuse and Exploitation
  - ASI03:2026 - Identity and Privilege Abuse
  - ASI04:2026 - Agentic Supply Chain Vulnerabilities
  - ASI05:2026 - Unexpected Code Execution (RCE)
  - ASI06:2026 - Memory & Context Poisoning
  - ASI07:2026 - Insecure Inter-Agent Communication
  - ASI08:2026 - Cascading Failures
  - ASI09:2026 - Human-Agent Trust Exploitation
  - ASI10:2026 - Rogue Agents

### 5. OWASP ASVS

- **Current version:** ASVS 5.0.0, "Stable release", published 30 May 2025. The site says "Get the latest stable version of the ASVS (5.0.0)". Source: https://asvs.owasp.org/ (owasp.org/asvs redirects there). Verified (fetched). The site lists no 5.0.x or 5.1 release.
- **Levels.** Source: https://github.com/OWASP/ASVS/blob/master/5.0/en/0x03-What-is-the-ASVS.md. Verified (fetched).
  - L1 is the minimum baseline, about 20% of requirements: "the minimum requirements to consider when securing an application".
  - L2 brings the total to about 70%: "Most applications should be striving to achieve this level of security".
  - L3 adds the final roughly 30%: "the goal for applications looking to demonstrate the highest levels of security". It is mostly defence in depth, for high-sensitivity applications such as banking.
- **Chapters** (17, from file names in `5.0/en`). Source: https://github.com/OWASP/ASVS/tree/master/5.0/en. Verified (fetched).
  - V1 Encoding and Sanitization
  - V2 Validation and Business Logic
  - V3 Web Frontend Security
  - V4 API and Web Service
  - V5 File Handling
  - V6 Authentication
  - V7 Session Management
  - V8 Authorization
  - V9 Self-contained Tokens
  - V10 OAuth and OIDC
  - V11 Cryptography
  - V12 Secure Communication
  - V13 Configuration
  - V14 Data Protection
  - V15 Secure Coding and Architecture
  - V16 Security Logging and Error Handling
  - V17 WebRTC
- **Chapters for the areas you asked about** (mapped from the chapter titles above; I did not read each requirement):

  | Area | ASVS 5.0 chapters |
  |---|---|
  | Authentication | V6 (plus V9 tokens, V10 OAuth/OIDC) |
  | Session management | V7 |
  | Access control | V8 Authorization |
  | API | V4 |
  | Logging | V16 |
  | Data protection | V14 (plus V11 crypto, V12 transport) |
  | File handling | V5 |

---

## B. India regulation

### 6. Digital Personal Data Protection (DPDP) Rules, 2025 and DPDP Act, 2023

**Notification and commencement**

- **The Rules:** G.S.R. 846(E), dated 13 November 2025, Gazette of India Extraordinary. The draft was G.S.R. 02(E) of 3 Jan 2025. The PDF was digitally signed on 14 Nov 2025, which is why some sources say "14 Nov". Source: https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf. Verified (fetched).
- **Phased commencement, Rule 1.** Same PDF. Verified (fetched).
  - **Immediately (13 Nov 2025):** Rules 1, 2 and 17 to 21. These are definitions and the Board's set-up, meetings and staff.
  - **After one year (13 Nov 2026, already in force):** Rule 4, registration and obligations of Consent Managers.
  - **After 18 months (13 May 2027):** Rules 3, 5 to 16, 22 and 23. That covers notice, security safeguards, breach intimation, retention and erasure, children, Significant Data Fiduciaries, rights, cross-border transfer, appeals and calls for information.
- **Act commencement:** G.S.R. 843(E), 13 Nov 2025. Source: https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf. Verified (fetched).
  - **In force now:** s.1(2), s.2, ss.18–26, 35, 38–43, s.44(1) and (3).
  - **After one year:** s.6(9) and s.27(1)(d).
  - **After eighteen months:** ss.3–5, s.6(1)–(8) and (10), ss.7–17, s.27 (except (1)(d)), ss.28–34, 36, 37 and 44(2).
  - India Code records the same dates: https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf. Verified (fetched).
- **Data Protection Board of India:** established by G.S.R. 844(E), 13 Nov 2025, with its head office in the National Capital Region. Source: https://www.meity.gov.in/static/uploads/2025/11/cc217843dc3bcb37b2b05bcc3b4e031f.pdf. Verified (fetched).
- **Corrigenda of 10 Dec 2025:** editorial only. They change "of this Gazette" to "in the Official Gazette" and re-letter "(a) to (f)" as "(a) to (g)" in the Fourth Schedule notes. Source: https://www.meity.gov.in/static/uploads/2025/12/3c7ebbae0e5456f493f486e6845df86b.pdf. Verified (fetched).
- **DPDP (Removal of Difficulties) Order, 2026:** S.O. 5458(E), dated 5 Oct 2026, published 6 Oct 2026. It makes textual fixes to s.9(1) of the Act (children / person with disability wording) and s.10(2)(c)(ii) (audit becomes "data audit"). It does not change timelines. Source: https://egazette.gov.in/WriteReadData/2026/276885.pdf. Verified (fetched).
- **Proposal to shorten the 18-month timeline:** Not verified. Law-firm commentary from Jan–Apr 2026 reports a MeitY proposal to cut 18 months to 12 for some obligations, mainly Significant Data Fiduciaries and Rule 8(3). I found no amending gazette notification. Plan for 13 May 2027 and monitor. Leads: https://ssrana.in/articles/meity-plans-to-cut-short-dpdp-compliance-timeline-and-notify-cross-border-restrictions-for-sdfs/ and https://takshashila.org.in/content/blogs/20260126-meity-considers-reducing-dpdpa-compliance-timelines.html (secondary sources).

**Notice and consent (Rule 3 and Act s.5).** Source: Rules PDF above, Rule 3. Verified (fetched). The notice must:

- stand on its own, "understandable independently of any other information"
- use clear, plain language and give "at the minimum": "an itemised description of such personal data", and "the specified purpose or purposes of, and specific description of the goods or services to be provided or uses to be enabled by, such processing"
- give "the particular communication link" to the website or app, and other means, through which she may:
  - withdraw consent, "with the ease of doing so being comparable to that with which such consent was given"
  - exercise her rights under the Act
  - complain to the Board

Act s.5(1) says the notice must accompany or precede the consent request. Source: https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf. Verified (fetched).

**Security safeguards (Rule 6).** The minimum list. Verified (fetched), Rules PDF.

- encryption, obfuscation, masking or virtual tokens
- access control on computer resources
- "visibility on the accessing of such personal data, through appropriate logs, monitoring and review"
- continuity measures, such as backups
- **(e)** "retain such logs and personal data for a period of one year, unless compliance with any law for the time being in force requires otherwise"
- **(f)** contract terms with the Data Processor requiring safeguards
- **(g)** technical and organisational measures

**Breach intimation (Rule 7).** Verified (fetched), Rules PDF.

- **To each affected Data Principal,** "without delay", through her user account or any registered mode of communication. The notice must include:
  - a description of the breach (nature, extent, timing)
  - the likely consequences for her
  - mitigation measures taken
  - safety measures she can take
  - business contact information of a person who can respond
- **To the Board, in two stages:**
  - (a) "without delay": a description including nature, extent, timing, location and likely impact.
  - (b) "within seventy-two hours of becoming aware of the breach, or within such longer period as the Board may allow on a request made in writing":
    - updated, detailed information
    - the broad facts and reasons that led to the breach
    - mitigation measures
    - any findings about the person who caused it
    - remedial measures to prevent recurrence
    - a report on the intimations given to Data Principals
- **Penalty for failing to notify:** up to ₹200 crore (Act Schedule item 2). Source: https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf. Verified (fetched).

**Retention and erasure (Rule 8).** Verified (fetched), Rules PDF.

- **Rule 8(3):** the fiduciary must retain personal data, "associated traffic data and other logs of the processing", for "a minimum period of one year from the date of such processing", including processing done by a Data Processor. It must then erase them, unless another law requires longer retention.
  - Illustration Case 2 says the fiduciary must ensure its cloud processor also keeps data and logs for at least one year.
  - Rule 8(3) is tied to Seventh Schedule purposes: State uses and SDF assessment.
- **Rule 8(1)–(2):** the Third Schedule deemed-erasure periods apply only to large e-commerce platforms, online gaming intermediaries (5 million+ users) and social media intermediaries (20 million+ users). Healthcare SaaS is not listed. Where a schedule applies, the Data Principal must be warned 48 hours before erasure.
- **Act s.8(7):** the fiduciary must erase data on consent withdrawal or when the purpose is no longer served, whichever is earlier, unless law requires retention. It must also make its processor erase. Source: Act PDF above. Verified (fetched).

**Data Fiduciary vs Data Processor (Act s.8).** Source: https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf. Verified (fetched).

- **s.8(1):** the fiduciary is responsible for compliance, "irrespective of any agreement to the contrary", including for processing done by its processor.
- **s.8(2):** a fiduciary may use a processor "only under a valid contract".
- **s.8(5):** the fiduciary must take reasonable security safeguards, including over its processor.
- **s.8(6):** the fiduciary must notify the Board and affected Data Principals of a breach.
- **s.8(7)(b):** the fiduciary must make its processor erase data.
- **s.8(9):** publish the contact details of a DPO or responsible person.
- **s.8(10):** run an effective grievance mechanism.
- The Act places no direct statutory duties on processors. Their duties come through the contract (Rule 6(1)(f)) and the fiduciary's obligations. In our model, the hospital is the fiduciary and our SaaS is the processor for patient data. We are a fiduciary for our own customer and staff account data. That split is my inference from these sections, not a quoted text.

**Children (Act s.9, Rules 10 and 12, Fourth Schedule).** Sources: Act PDF and Rules PDF. Verified (fetched).

- Processing a child's data (under 18) needs verifiable parental consent.
- No processing likely to cause a "detrimental effect on the well-being of a child".
- s.9(3): "shall not undertake tracking or behavioural monitoring of children or targeted advertising directed at children".
- **Rule 10:** verify that the parent is an identifiable adult. Use reliable identity and age details already held, or details or a virtual token from an authorised entity, such as DigiLocker.
- **Fourth Schedule Part A, item 1:** s.9(1) and s.9(3) do not apply to "A Data Fiduciary who is a clinical establishment, mental health establishment or healthcare professional". The condition is that "Processing is restricted to provision of health services to the child by such establishment or professional, to the extent necessary for the protection of her health".
  - Item 2 gives the same exemption to allied healthcare professionals, limited to supporting the treatment and referral plan.
  - Definitions come from the Clinical Establishments Act 2010 s.2(c), the Mental Healthcare Act 2017 and the NCAHP Act 2021.
- **Rule 11:** for persons with disability, verify that the lawful guardian was appointed by a court, designated authority or local level committee.

**Health-relevant legitimate uses without consent (Act s.7).**

- (f) "responding to a medical emergency involving a threat to the life or immediate threat to the health" of the Data Principal or any other individual
- (g) medical treatment or health services "during an epidemic, outbreak of disease, or any other threat to public health"
- (h) safety and assistance during a disaster

Source: Act PDF. Verified (fetched).

**Rights requests and grievances (Rules 9 and 14; Act ss.11–14).** Verified (fetched), Rules PDF and Act PDF.

- **Rule 14(1):** publish how to make a request, and the identifier needed to identify the requester.
- **Rule 14(3):** the fiduciary must publish its response period, "within a reasonable period not exceeding ninety days under its grievance redressal system for responding to the grievances of Data Principals", and implement measures to meet it.
  - **So the 90 days in your earlier notes is correct, but as a maximum for grievance response.** I found no separate, shorter deadline for access, correction or erasure requests in the Rules.
  - Act s.13(3): the Data Principal must use the fiduciary's grievance route before going to the Board.
- **Rule 14(4):** the right to nominate one or more individuals (Act s.14).
- **Rule 9:** every response to a rights request must include the DPO's or responsible person's business contact information.

**Cross-border transfer (Rule 15):** allowed, subject to requirements the Central Government may specify by order for transfers to a foreign State or its agencies. No negative list has been notified in the Rules themselves. Rule 13(4) lets the government restrict specified data of Significant Data Fiduciaries to India. Verified (fetched), Rules PDF.

**Consent Managers (Rule 4, First Schedule):** must be a company incorporated in India with net worth of at least ₹2 crore, registered with the Board. In force from 13 Nov 2026. Verified (fetched), Rules PDF.

**Board inquiries (Rule 19(9)):** completed within six months of receiving the intimation or complaint, extendable by up to three months at a time. Verified (fetched), Rules PDF.

**Penalties (Act Schedule, maximums).** Source: https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf. Verified (fetched).

| Breach | Maximum penalty |
|---|---|
| Failure to take reasonable security safeguards, s.8(5) | ₹250 crore |
| Failure to notify the Board or Data Principals of a breach, s.8(6) | ₹200 crore |
| Children's obligations, s.9 | ₹200 crore |
| Significant Data Fiduciary obligations, s.10 | ₹150 crore |
| Data Principal duties, s.15 | ₹10,000 |
| Breach of a voluntary undertaking | as for the original breach |
| Any other provision | ₹50 crore |

### 7. CERT-In Directions of 28 April 2022 (section 70B(6), IT Act)

Main source: Direction No. 20(3)/2022-CERT-In, dated 28 April 2022, effective 60 days after issue. https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf. Verified (fetched).

- **(i) NTP:** all service providers, intermediaries, data centres, body corporates and government organisations "shall connect to the Network Time Protocol (NTP) Server of National Informatics Centre (NIC) or National Physical Laboratory (NPL) or with NTP servers traceable to these NTP servers". Multi-geography entities may use another accurate standard time source that does not deviate from NPL and NIC.
- **(ii) Six-hour reporting:** report Annexure I incidents to CERT-In "within 6 hours of noticing such incidents or being brought to notice about such incidents". Channels: incident@cert-in.org.in, phone 1800-11-4949, fax 1800-11-6969.
- **(iii) Point of Contact:** designate a PoC (Annexure II format, sent to info@cert-in.org.in). Comply with CERT-In orders in the format and timeframe they specify, "up to and including near real-time".
- **(iv) Logs:** "mandatorily enable logs of all their ICT systems and maintain them securely for a rolling period of 180 days and the same shall be maintained within the Indian jurisdiction". Logs must be provided with incident reports or on order.
- **(v):** data centres, VPS, cloud and VPN service providers must keep validated subscriber information for 5 years.
- **Annexure I** lists 20 reportable incident types. Those most relevant to a healthcare SaaS:
  - unauthorised access to IT systems or data
  - attacks on applications
  - data breach
  - data leak
  - malicious mobile apps
  - attacks affecting cloud systems
  - attacks affecting AI/ML systems
- **Log types,** from FAQ Q37: "Firewall logs, Intrusion Prevention Systems logs, SIEM logs, web / database/ mail / FTP / Proxy server logs, Event logs of critical systems, Application logs, ATM switch logs, SSH logs, VPN logs etc." The FAQ says the list "is not exhaustive". Source: https://www.cert-in.org.in/PDF/FAQs_on_CyberSecurityDirections_May2022.pdf. Verified (fetched).
- **Log location:** FAQ Q35 says "The logs may be stored outside India also as long as the obligation to produce logs to CERT-In is adhered to by the entities in a reasonable time". This softens direction (iv). Q36 says any provider serving users in India must keep logs and records of financial transactions in Indian jurisdiction. Same FAQ. Verified (fetched).
- **Time zone:** FAQ Q40 says IST is not mandatory; NTP gives UTC. "The time zone information shall also be recorded along-with time". Q42 says cloud customers may use the cloud's native time service. Q43 lists the NTP servers: samay1.nic.in, samay2.nic.in and time.nplindia.org. Same FAQ. Verified (fetched).
- **Updates in 2025–2026:**
  - The official page https://www.cert-in.org.in/Directions70B.jsp ("Last Updated On December 12, 2026") lists only three items under section 70B: the 28.04.2022 Directions, the FAQs, and the 27.06.2022 extension of timelines for MSMEs and for subscriber validation. No new 70B direction is listed. Verified (fetched).
  - The same CERT-In site lists newer guidelines, such as "Artificial Intelligence (AI) Security Auditing Guidelines" and "Technical Guidelines on SBOM, QBOM & CBOM, AIBOM and HBOM Version 2.0". Their contents are Not verified (not opened).
  - "Comprehensive Cyber Security Audit Policy Guidelines", 25 Jul 2025, is Not verified: seen only in secondary sources.

### 8. ABDM (Ayushman Bharat Digital Mission) integration

The official sandbox documentation (https://sandbox.abdm.gov.in/sandbox/v3/new-documentation) is a client-rendered app; the fetch returned only the word "SandBox". devforum.abdm.gov.in and abdm.gov.in:8081 refused connections from here. Where the official docs were unreachable, I used NHA's own GitHub code (NHA-ABDM/ABDM-wrapper) and official PDFs instead.

- **Go-live steps.** The National Medical Commission (NMC) circular N-16021/2/2026-IT-NMC, dated 03-03-2026, Annexure I, lists:
  - register on the ABDM Sandbox (the vendor registers for vendor software; the hospital registers for custom software)
  - complete milestones M1 (ABHA creation and verification), M2 (record linking and exchange through HIE-CM), M3 (consent-based sharing) and M4 (HPR/HFR creation and verification)
  - "Production Certification Requirements":
    - "FT: Third Party Functional Testing"
    - "WASA: CERT-In empanelled Web Application Security Assessment"
    - "Internal Demo: Demonstration before NHA Integration Support Team"
    - "HTC: Health Tech Committee Certification"
    - "Final Approval: Go-Live Approval for Production Environment"

  Source: https://nmc.org.in/whats-new/download/950. Verified (fetched).
- **Production keys:** the HIP/HIU guidelines (version 24 Oct 2022, §8) say "Access keys to ABDM production systems will be issued only post verification of the entity in the ABDM Registry and software being certified". Source: https://abdm.gov.in/strapicms/uploads/HIP_HIU_Guidelines_f85df336ec.pdf. Verified (fetched).
- **One vendor serving many facilities (HRP / bridge model):**
  - The HIP/HIU guidelines define a Health Repository Provider (HRP) as a software provider that lets healthcare providers become HIPs. They cite NIC e-Hospital, which "would enable one or more district hospitals", and say "An access key is issued once they make their software compliant". Source: https://abdm.gov.in/strapicms/uploads/HIP_HIU_Guidelines_f85df336ec.pdf. Verified (fetched).
  - The NMC circular, Scenario 1: "The vendor will provide a Bridge ID for linking. The Facility Manager can link the software to the facility through the NHPR portal". Source: https://nmc.org.in/whats-new/download/950. Verified (fetched).
  - The HFR Pathways deck (undated, about 2023) describes the facility flow: Software Linkage, then "Add HRP Bridge Id", then "Register HIP". Source: https://abdm.gov.in/strapicms/uploads/HFR_Pathways_cbd50f5183.pdf. Verified (fetched).
  - **Limit:** the same deck says "The existing construct in ABDM allows linkage of one facility to a single HRP (HMIS/LMIS etc) only", and that NHA "will work on revision of architecture". Same source. Verified (fetched). Whether this limit still applies in 2026 is Not verified.
  - **Per-facility routing in code:** NHA's V3 wrapper reads the `X-HIP-ID` header on each incoming gateway request and stores `hipId` per patient, for example in `ProfileShareV3Service.shareProfile`. So one client and callback URL serves many HIPs, with each request tagged by facility. Source: https://github.com/NHA-ABDM/ABDM-wrapper (file `src/main/java/in/nha/abdm/wrapper/v3/hip/hrp/share/ProfileShareV3Service.java`). Verified (read via GitHub API).
  - **Official statement that one client ID may serve many facilities in production:** Not verified. Secondary search summaries attribute it to devforum posts, but devforum was unreachable.
- **Gateway authentication, from NHA wrapper code.** Source: https://github.com/NHA-ABDM/ABDM-wrapper (README and `src/main/java/in/nha/abdm/wrapper/v1/common/requests/SessionManager.java`). Verified (read via GitHub API).
  - Session request: `clientId` and `clientSecret` with `grantType: "client_credentials"`.
  - Headers on session calls: `X-CM-ID` (environment: "sbx" in sandbox, "abdm" in production, per the README), `REQUEST-ID` (a UUID) and `TIMESTAMP`.
  - Gateway calls use `Authorization: Bearer <accessToken>`.
  - A code comment says "The accessToken expires at 20 minutes post creating", so the wrapper refreshes every 15 minutes.
  - V3 gateway paths are under `/api/hiecm/gateway/v3/` (README). Callback paths include `/api/v3/hip/patient/share` (`GatewayURL.java`).
  - The bridge (callback) URL is registered with the gateway, and the README says callbacks "should be behind facility's firewall".
- **Health-data transfer encryption (Fidelius scheme).** NHA wrapper code says "The encryption algorithm is replicated from https://github.com/sukreet/fidelius". Source: https://github.com/NHA-ABDM/ABDM-wrapper (files `v1/common/cipher/CipherKeyManager.java` and `v1/hip/hrp/dataTransfer/encryption/EncryptionService.java`). Verified (read via GitHub API).
  - ECDH key agreement with `CURVE = "curve25519"` (BouncyCastle `CustomNamedCurves`, the Weierstrass form) and a 32-byte random nonce for each party.
  - The two nonces are XORed: salt = the first 20 bytes; IV = the last 12 bytes.
  - The AES key comes from HKDF-SHA256 over the shared secret, producing a 32-byte (AES-256) key.
  - The cipher is AES-GCM with a 128-bit tag.
  - The HIP returns its public key and nonce with the encrypted care contexts.
- **RSA encryption of ABHA inputs (Aadhaar number, OTP, mobile) with the ABDM public certificate:** Not verified. The official V3 docs were unreachable. Search snippets of devforum posts mention "RSA/ECB/OAEPWithSHA-1AndMGF1Padding" and a `/v3/profile/public/certificate` endpoint. Confirm in the sandbox docs before coding.
- **Scan & Share flow.** Source: the official playbook, https://abdm.gov.in/strapicms/uploads/ABDM_Scan_and_Share_Onboarding_Manual_18_01_2023_1_0600fe7747.pdf. Verified (fetched).
  - The patient scans the facility's HIP QR code with an ABDM PHR app and consents. Name, age, gender and ABHA number are shared to the hospital HMIS.
  - The HMIS "generates a token number", which appears in the PHR app, and the counter retrieves the details by token.
  - "The average validity of the token is 30 mins and the wait time is 4-5 mins."
  - For patients without a smartphone, the counter scans the ABHA card QR code.
- **Token validity in the wrapper:** the token is cached and reused "with a token validity of 30 mins" (`isTokenNotExpired`: `plusMinutes(30)`). Source: https://github.com/NHA-ABDM/ABDM-wrapper (`v1/hip/hrp/share/TokenNumberGenerator.java`). Verified (read via GitHub API).
- **HIP response window for profile share (said to be 30 seconds):** Not verified. It comes only from an unofficial mirror (kiranma72.github.io/abdm-docs). The official V3 doc was unreachable.
- **Whether V3 is mandatory for new integrations:** Not verified. A secondary search summary cites a devforum reply saying V3 is not a mandate for M1. NHA's wrapper does target V3 paths.

---

## C. Integration security facts

### 9. Meta WhatsApp Cloud API (multi-tenant)

- **Partner types.** Source: https://developers.facebook.com/docs/whatsapp/solution-providers. Verified (fetched).
  - **Solution Partners** have credit lines they can extend to clients, so clients add no payment method.
  - **Tech Providers** "do not have credit lines", and clients "must provide their own payment method after onboarding is complete". Meta bills the client; the Tech Provider bills separately for its service.
  - **Tech Partners** are Tech Providers that are, or become, Meta Business Partners.
- **Becoming a Tech Provider.** Source: https://developers.facebook.com/docs/whatsapp/solution-providers/get-started-for-tech-providers. Verified (fetched).
  - Create a Meta app with the WhatsApp use case and a business portfolio.
  - Complete business verification; this is required before App Review.
  - Pass App Review, which needs two screen-recorded videos.
  - Get Advanced access to `whatsapp_business_messaging` and `whatsapp_business_management`. Without it, calls on accounts the business does not own return error code 200.
  - Onboarding volume caps: Not verified (the page is silent).
- **Embedded Signup (how a hospital connects its own WhatsApp Business Account).** Source: https://developers.facebook.com/docs/whatsapp/embedded-signup. Verified (fetched).
  - The hospital logs in with Facebook or Meta Business, grants your app access, selects or creates a portfolio and account, and verifies a phone number.
  - The flow returns `waba_id`, `phone_number_id` and a code (`response.authResponse.code`). "You must exchange this code for a business token using a server-to-server call."
  - Next steps: register the number for Cloud API, subscribe your app to webhooks on the customer's account, and (Solution Partners only) share the credit line.
  - "Embedded Signup v2 and v3 were deprecated on October 15, 2026", so build on v4.
  - Meta is splitting the WABA into a "WhatsApp account" and a "Messaging account". Existing `waba_id` values now denote Messaging account IDs.
- **Webhook signature.** Source: https://developers.facebook.com/docs/graph-api/webhooks/getting-started. Verified (fetched).
  - The header is `X-Hub-Signature-256`, with value `sha256=<hex>`.
  - It is an HMAC-SHA256 over the payload, keyed with the **App Secret**. Compare it to your own computed value.
  - Verification handshake: a GET with `hub.mode=subscribe`, `hub.challenge` and `hub.verify_token`.
- **mTLS (optional):** Meta presents a client certificate signed by a Meta CA. Trust `meta-outbound-api-ca-2025-12.pem`, which replaced the DigiCert certificate that expired 15 Apr 2026, and check that CN = `client.webhooks.fbclientcerts.com`. Same source. Verified (fetched).
- **Webhook retries (WhatsApp).** Source: https://developers.facebook.com/docs/whatsapp/webhooks. Verified (fetched).
  - On a non-200 response or a delivery failure, Meta "retries delivery with decreasing frequency until the request succeeds, for up to 7 days".
  - Retries "can result in duplicate webhook notifications".
  - "Webhook payloads can be up to 3 MB."
  - Meta recommends mTLS over IP allowlisting because its IPs change.
  - The generic Graph webhooks page says 36 hours instead. The WhatsApp page is the more specific source; the conflict is noted.
- **Expected response time:** Not verified. Neither page states a timeout. Respond `200 OK` immediately and process asynchronously.
- **WhatsApp Flows endpoint encryption.** Sources: https://developers.facebook.com/documentation/business-messaging/whatsapp/flows/guides/whatsapp-business-encryption/ and https://developers.facebook.com/docs/whatsapp/flows/guides/implementingyourflowendpoint. Verified (fetched).
  - A 2048-bit RSA key pair. Upload the public key in PEM format via `POST /PHONE_NUMBER_ID/whatsapp_business_encryption` with `business_public_key`. "this API must be called to sign the business public key for each phone number". Status values are VALID or MISMATCH.
  - Requests carry `encrypted_flow_data`, `encrypted_aes_key` (a 128-bit AES key encrypted with "RSA/ECB/OAEPWithSHA-256AndMGF1Padding") and `initial_vector` (128 bits).
  - The payload is AES-GCM with a 128-bit tag appended.
  - The response is encrypted with the same AES key and the IV with all bits inverted, then Base64-encoded.
  - Requests are also signed with `X-Hub-Signature-256` (HMAC-SHA256 with the app secret).
  - Return HTTP 421 if decryption fails.
- **Flows endpoint health:** "aim to return a response in less than 1 second". If metrics deteriorate, Meta may throttle the Flow (10 messages per hour) or block it. Source: https://developers.facebook.com/documentation/business-messaging/whatsapp/flows/guides/healthmonitoring/. Verified (fetched).
- **Throughput.** Source: https://developers.facebook.com/docs/whatsapp/throughput. Verified (fetched).
  - "up to 80 messages per second (mps) by default" per registered business number, inbound and outbound combined.
  - An automatic upgrade to 1,000 mps needs an unlimited portfolio messaging limit, 100K+ unique users outside the customer service window in 24 hours, and quality YELLOW or better.
  - Error `130429` means over the limit; error `131057` means an upgrade is in progress.
  - There is a pair rate limit on messages to the same user.
- **Messaging limits.** Source: https://developers.facebook.com/docs/whatsapp/messaging-limits. Verified (fetched).
  - Tiers: 250, then 2,000, 10,000, 100,000 and Unlimited unique users outside the customer service window per rolling 24 hours.
  - "calculated and set at the business portfolio level" and "shared by all business phone numbers within a portfolio".
- **Pricing.** Source: https://developers.facebook.com/docs/whatsapp/pricing. Verified (fetched).
  - Per-message pricing since 1 Jul 2025. Charged categories are marketing, utility, authentication, service and Meta Business Agent. Charges apply only on delivery. User-to-business messages are free.
  - **Service messages:** free since 1 Nov 2024, but Meta "resumed charging" from 1 Oct 2026. "Each business phone number has one free tier of 1,000 delivered service messages per month", and unused messages do not roll over. **Your notes are correct.**
  - The customer service window is 24 hours from the user's last message. Outside it, only templates can be sent.
  - Free entry point windows from Click-to-WhatsApp ads last up to 7 days.
- **INR billing:** localisation launched 1 Jan 2026 for Solution Providers and directly integrated businesses whose Sold-To country is India. "Eligible customers must ensure all Messaging accounts in their business portfolio are migrated to INR" by **31 December 2026**. "as of January 1, 2027 Meta will no longer deliver" messages from non-INR accounts. A Currency Migration API exists. Same pricing page. Verified (fetched). **Your notes are correct.**

### 10. Razorpay

- **Webhook signature.** Source: https://razorpay.com/docs/webhooks/validate-test/. Verified (fetched).
  - The header is `X-Razorpay-Signature`, "calculated using HMAC with SHA256 algorithm", "with your webhook secret set as the key". This is the secret set on the webhook, separate from the API key secret in the SDK examples.
  - The message is the raw request body: "Do not parse or cast the webhook request body".
- **Idempotency:** the `x-razorpay-event-id` header, "unique per event". Same page. Verified (fetched).
- **Retries.** Source: https://razorpay.com/docs/webhooks/best-practices/ (and https://razorpay.com/docs/webhooks/). Verified (fetched).
  - Any non-2xx response is a failure.
  - Exponential backoff "for 24 hours" from event creation, then the webhook is disabled and an alert email is sent.
  - A 5-second response window; after a timeout the event is resent.
  - Delivery is at-least-once, and order is not guaranteed.
  - Ports 80 and 443 only. Whitelist Razorpay webhook IPs (list at https://razorpay.com/docs/security/whitelists/, not fetched).
- **Payment Links and UPI.** Sources: https://razorpay.com/docs/payments/payment-links/ and https://razorpay.com/docs/api/payments/payment-links/create-upi/. Verified (fetched).
  - Payment Links accept card, UPI, netbanking, wallet, EMI, pay later and bank transfer.
  - A UPI-only link needs `upi_link: true` and has these limits:
    - INR only
    - no partial payments
    - not supported in Test Mode
    - `reference_id` must be unique (max 40 characters; reuse returns 400)
    - `expire_by` no more than 6 months ahead and at least 15 minutes in the future
    - minimum amount 100 paise
- **Subscriptions.** Source: https://razorpay.com/docs/payments/subscriptions/. Verified (fetched).
  - Payment methods: cards, UPI AutoPay ("all major UPI apps") and eMandate (Aadhaar, netbanking or debit card).
  - "Card details are securely tokenised as per RBI guidelines".
  - Usage-based billing and add-ons are supported.
  - UPI AutoPay amount limits and pre-debit notification rules: Not verified (the page is silent; RBI e-mandate rules not fetched).
- **Partner OAuth model (act for many merchants without storing their API keys).** Sources: https://razorpay.com/docs/partners/technology-partners/onboard-businesses/integrate-oauth/ and https://razorpay.com/docs/partners/technology-partners/onboard-businesses/integrate-oauth/integration-steps/. Verified (fetched).
  - Requires Technology Partner status.
  - Authorize at `https://auth.razorpay.com/authorize`, with `state` for CSRF protection. Scopes include `read_only` and `read_write`.
  - Token exchange at `POST https://auth.razorpay.com/token`.
  - The access token "expires every 90 days"; the sample `expires_in` is 7862400 seconds (about 91 days). The refresh token expires 180 days after it is issued and rotates on use.
  - API calls use `Authorization: Bearer <ACCESS_TOKEN>` "instead of key_id and key_secret", server-to-server only.
  - A `public_token` is used for Checkout.
  - Revoke at `POST https://auth.razorpay.com/revoke`. Merchants can also revoke from their Dashboard.
  - Subscribe to the `account.app.authorization_revoked` webhook.
  - Production clients are live-mode only and need HTTPS redirect URIs.
  - The docs say partners act "without them having to compromise their API key secret".
- **Route (for later).** Source: https://razorpay.com/docs/payments/route/. Verified (fetched).
  - Splits payments to linked accounts, with deferred or held settlements and reversals.
  - RBI-driven eligibility: domestic turnover above ₹40 lakh (or exports above ₹5 lakh) in FY25 or FY26.
  - The linked account "must directly interface with your customers to provide goods or services", with a written use-case confirmation.
  - Proofs were due 31 Dec 2025; Route was disabled for those who did not submit.
- **RBI Payment Aggregator net worth.** Source: Master Direction on Regulation of Payment Aggregator (PA), RBI/DPSS/2025-26/141, dated 15 Sep 2025, "Updated as on November 11, 2026". https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12896. Verified (fetched).
  - "a minimum net-worth of ₹15 crore at the time of tendering application for authorisation", and "shall attain a minimum net-worth of ₹25 crore by the end of third financial year of grant of authorisation". Maintained on an ongoing basis.
  - Existing non-bank PA-P entities had to apply by 31 Dec 2025 or wind up by 28 Feb 2026.
  - A payment gateway that provides only technology, without handling funds, is outside the Direction. A PA "shall not carry out marketplace business".
  - **Your notes are correct.**

### 11. Subscription billing tools (Indian B2B SaaS)

| Capability | Chargebee | Zoho Billing |
|---|---|---|
| GST tax invoices | Yes. CGST/SGST/IGST, GSTIN on customer, HSN on plans (SAC not mentioned). https://www.chargebee.com/docs/indian-gst.html. Verified (fetched) | Yes. Positioned as GST billing software; e-invoicing setup requires "configured GST". https://www.zoho.com/in/billing/help/sales/e-invoicing/set-up.html. Verified (fetched) |
| E-invoicing (IRN via IRP) | Partial. "E-invoicing is available as a paid Addon" (contact support). The IRP is named only as a sandbox test destination (https://www.chargebee.com/docs/billing/2.0/kb/billing/how-to-configure-einvoicing-in-my-chargebee-app). A KB article says "Invoices generated in Chargebee do not automatically include the e-invoice QR code and IRN"; Chargebee links to the provider's copy (https://www.chargebee.com/docs/billing/2.0/kb/invoices-credit-notes-and-quotes/is-it-possible-to-download-einvoices-in-bulk). Storecove is named as the third-party e-invoicing provider. Verified (fetched); the full India flow is Not verified | Yes. "Zoho is a registered GST Suvidha Provider (GSP)". It pushes to the IRP, which returns "a unique Invoice Registration Number (IRN) ... along with a QR code". "available only for certain plans". https://www.zoho.com/in/billing/help/sales/e-invoicing/. Verified (fetched) |
| Usage-based billing | Yes. Usages API (metered item prices; 5,000 usages per subscription lifetime) and a newer Usage Events API. https://apidocs.chargebee.com/docs/api/usages. Not verified (seen in search results only, not fetched) | Yes. Usage-based recurring add-ons, billed at renewal or on demand. https://www.zoho.com/us/billing/help/sales/subscriptions/usage-billing.html. Verified (fetched). Recording usage via API: Not verified (the page is silent) |
| INR | Yes. Through Razorpay, "Customers in India pay in INR". https://www.chargebee.com/docs/payments/2.0/payment-gateways-and-configuration/razorpay. Verified (fetched) | Yes. Razorpay settles in INR, including foreign-currency payments. https://www.zoho.com/in/billing/help/online-payments/razorpay.html. Verified (fetched) |
| Razorpay as gateway | Yes. Cards (one-time and recurring; 3DS mandatory), UPI mandates and Netbanking e-mandates. Same Chargebee Razorpay URL. Verified (fetched) | Yes. Connected by Razorpay login and Authorize (not API keys). Webhooks for `payment.authorized` and `payment.captured`. Card auto-charge only on request. UPI AutoPay needs Razorpay and then Zoho to enable it. Same Zoho Razorpay URL. Verified (fetched) |
| Data hosting in India | **No.** Billing offers "one of three data hosting regions: AU, US, or EU": US East (N. Virginia), EU (Frankfurt), Asia Pacific (Sydney). https://www.chargebee.com/docs/billing/2.0/getting-started/data-centers. Verified (fetched) | **Yes.** India data center at accounts.zoho.in: primary Mumbai, secondary Chennai (https://www.zoho.com/know-your-datacenter.html, https://help.zoho.com/portal/en/kb/accounts/manage-your-zoho-account/articles/data-center-for-zoho-account). Verified (fetched) |

The GST e-invoicing turnover threshold is Not verified against a CBIC or GSTN notification. Chargebee's KB says above ₹5 crore, and Zoho's page says ₹5 crore or more.

---

## Design implications

1. **Security baseline.**
   - Target ASVS 5.0.0 Level 2, which ASVS recommends for most applications.
   - Tag every control and test with:
     - OWASP Top 10:2025 (final)
     - API Security Top 10 2023
     - LLM Top 10 2025, plus the 2026 list (status unconfirmed)
     - Agentic Top 10 2026, for any agent or tool-calling feature
   - Use the ASVS chapters as the checklist: V6/V7/V8 for authentication, sessions and access; V4 for APIs; V5 for file uploads; V14 for data protection; V16 for logging.
2. **Tenant isolation is the top risk.** A01:2025 and API1/API3/API5:2023 map directly onto a multi-hospital SaaS. Enforce tenant (hospital) and object authorisation on every request. Derive the tenant from the auth context, never from client input. Add automated cross-tenant tests.
3. **DPDP roles and contracts.**
   - The hospital is the Data Fiduciary for patient data; we are its Data Processor.
   - Ship a data processing agreement covering:
     - safeguards (Rule 6(1)(f))
     - breach support
     - erasure on instruction (s.8(7)(b))
     - minimum one-year log retention (Rule 8(3), Illustration Case 2)
   - We are a fiduciary for hospital staff accounts and billing data.
4. **Consent and notice service.**
   - A per-tenant notice (Rule 3) with:
     - an itemised data list
     - specific purposes
     - a withdraw link as easy as giving consent
     - a rights link
     - how to complain to the Board
   - An append-only consent ledger.
   - Legitimate-use flags (s.7(f) and (g)) for emergency care, so care is never blocked waiting for consent.
   - Must be live by 13 May 2027. Monitor the proposed 12-month cut.
5. **Rights and grievances.**
   - Build request intake, identity check, nomination (Rule 14(4)) and DPO contact in every reply (Rule 9).
   - Publish an SLA well under the 90-day ceiling (Rule 14(3)).
   - Track SLA timers per tenant, because each hospital publishes its own period.
6. **Incident response with three clocks.**
   - **CERT-In:** 6 hours from noticing, for us as body corporate and for hospitals.
   - **DPDP Board:** "without delay", plus a detailed report within 72 hours (the fiduciary files it; we must supply the facts fast).
   - **Each affected patient:** "without delay", via their account or registered channel (WhatsApp, SMS or email).
   - Pre-build templates holding the exact Rule 7 fields, and a CERT-In point of contact.
7. **Logs and time.**
   - Enable logs on all ICT systems. Include patient-record access logs: who viewed what, when, and from which tenant.
   - Retain at least one year (DPDP Rules 6(1)(e) and 8(3), which exceed CERT-In's 180 days), then erase unless another law requires longer.
   - Store in an Indian region to satisfy CERT-In direction (iv) literally.
   - Use UTC with the time-zone recorded, and NTP traceable to NIC/NPL (samay1.nic.in, samay2.nic.in, time.nplindia.org) or the cloud's native time service.
8. **Children.**
   - Patient records for minors fall under the clinical-establishment exemption only for health services.
   - Marketing or engagement messages, analytics profiling and "tracking or behavioural monitoring" of minors need verifiable parental consent (Rule 10), or must be disabled.
   - Store date of birth and guardian links, and gate non-clinical messaging on age.
9. **ABDM as a multi-tenant HRP.**
   - Use one sandbox and production client and one bridge (callback) URL. Route every callback by `X-HIP-ID` to the right tenant.
   - Each hospital links our Bridge ID through HFR Software Linkage.
   - Plan for the documented "one facility to a single HRP" limit (it may block hospitals that already have an HMIS).
   - Budget the go-live path: third-party functional testing, CERT-In-empanelled WASA, NHA demo, HTC certificate, final approval.
   - Cache the gateway session token (about 20 minutes).
   - Implement Fidelius exactly: ECDH on Weierstrass Curve25519, HKDF-SHA256, AES-256-GCM, a fresh key pair and nonce per transfer.
   - Scan & Share tokens are valid about 30 minutes.
10. **WhatsApp as Tech Provider (recommended over Solution Partner unless we want to resell Meta credit).**
    - Use Embedded Signup v4 and store each tenant's business token encrypted.
    - Verify `X-Hub-Signature-256` (HMAC-SHA256 with the App Secret) over the raw body.
    - Acknowledge with 200 immediately, queue the work, and dedupe on message or status IDs (retries last up to 7 days).
    - Optionally use mTLS with Meta's new CA.
    - Model per-tenant cost: service messages beyond 1,000 per number per month have been charged since 1 Oct 2026.
    - Messaging limits are per business portfolio.
    - Each hospital's Messaging account must be in INR by 31 Dec 2026, or delivery stops on 1 Jan 2027.
    - Flows endpoints need a 2048-bit RSA key per phone number and should respond in under 1 second.
11. **Razorpay as Technology Partner with OAuth.**
    - Never store hospital API keys.
    - Store OAuth access and refresh tokens encrypted.
    - Refresh before about 90 days; refresh tokens last 180 days and rotate.
    - Handle `account.app.authorization_revoked`.
    - Verify `X-Razorpay-Signature` (HMAC-SHA256 with the webhook secret, raw body).
    - Dedupe on `x-razorpay-event-id`, respond within 5 seconds, and reconcile by polling, because webhooks stop after 24 hours of failures.
    - Money must flow straight to each hospital's own merchant account. If our platform collected and settled funds, it would be acting as a Payment Aggregator, which needs RBI authorisation (₹15 crore net worth at application, ₹25 crore by year 3). Defer Route until the use case passes Razorpay's RBI-driven eligibility.
12. **Our own SaaS billing.**
    - Zoho Billing fits India-hosted data (Mumbai/Chennai), IRN through Zoho as GSP, Razorpay UPI AutoPay and usage add-ons.
    - Chargebee has no India hosting region, and its India IRN/QR is an add-on with gaps.
    - If India residency of billing data matters, choose Zoho Billing or build in-house.

## Open questions

1. **DPDP timeline:** will MeitY gazette the proposed cut from 18 to 12 months (and the 3-month Rule 8(3) change)? I found no notification as of 12 Dec 2026. Plan for 13 May 2027 but design now.
2. **DPDP retention versus erasure:** does any health-records law (Clinical Establishments rules, NMC/MCI record-retention regulations, state rules) require patient records to be kept longer than DPDP purpose-based erasure? Not researched here.
3. **ABDM, official confirmation of three points** (sandbox docs and devforum were unreachable from this machine):
   - one client ID serving many facilities in production
   - whether the "one facility, one HRP" limit still applies
   - the profile-share response window (said to be 30 seconds) and the RSA padding for ABHA V3
4. **ABDM:** is V3 mandatory for new M1–M3 certifications? What do WASA and functional testing cost, and how long do they take with CERT-In-empanelled auditors?
5. **CERT-In log location:** direction (iv) says "within the Indian jurisdiction", but FAQ Q35 allows storage outside India if logs can be produced. Do we simply keep everything in an India region (recommended)?
6. **WhatsApp:** Tech Provider or Solution Partner? Are there onboarding caps on new client businesses (not documented on the pages fetched)? Are our hospitals "eligible customers" for the INR migration (Sold-To country India)?
7. **Razorpay:** does the OAuth `read_write` scope cover the Subscriptions and Payment Links APIs on a merchant's behalf? What are the Technology Partner approval criteria and timeline? What are the UPI AutoPay limits and pre-debit notification rules (RBI e-mandate)?
8. **GST e-invoicing:** confirm the current turnover threshold from a CBIC or GSTN notification (vendor pages say ₹5 crore). Confirm whether our SaaS must issue IRNs from day one.
9. **OWASP:** is the LLM Top 10 2026 final? What is the official release date of the Top 10:2025?
