# CERT-In Directions of 28 April 2022 (IT Act s.70B(6))

Sources (read 12 Dec 2026):
- Directions: https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf
- FAQs: https://www.cert-in.org.in/PDF/FAQs_on_CyberSecurityDirections_May2022.pdf
- Index page (lists no newer 70B direction as of 12 Dec 2026): https://www.cert-in.org.in/Directions70B.jsp

| Direction | Requirement | SlotSense implementation |
|---|---|---|
| (i) Time | Sync to NIC or NPL NTP, or sources traceable to them; FAQ Q42 lets cloud customers use the cloud's native time service; FAQ Q43 lists samay1.nic.in, samay2.nic.in, time.nplindia.org; FAQ Q40: UTC is fine if the time zone is recorded | UTC timestamps with zone in every log line and record; NTP config in IaC |
| (ii) Reporting | Report Annexure I incidents **within 6 hours** of noticing to incident@cert-in.org.in (phone 1800-11-4949, fax 1800-11-6969) | Incident runbook with a 6-hour clock; on-call can file without waiting for root cause |
| (iii) Point of contact | Designate a PoC (Annexure II format to info@cert-in.org.in); comply with CERT-In orders, "up to and including near real-time" | Named PoC in the runbook; log export tooling ready |
| (iv) Logs | Enable logs of all ICT systems; keep them securely for a **rolling 180 days** "within the Indian jurisdiction"; provide with reports or on order | 365-day log retention in `ap-south-1` (P5) covers this and DPDP's one year. FAQ Q35 says logs "may be stored outside India" if produced in reasonable time, but keep them in India anyway (tenders and DPDP) |
| (v) Subscriber records | Data centres, VPS, cloud and VPN providers keep validated subscriber information 5 years | Not SlotSense's role as a SaaS (inference); confirm if SlotSense ever offers hosting |

Annexure I has 20 incident types. Most relevant: unauthorised access to systems or data, attacks on
applications, data breach, data leak, malicious mobile apps, attacks affecting cloud systems, attacks on
AI/ML systems.

FAQ Q37 log types (not exhaustive): firewall, IPS, SIEM, web, database, mail, proxy, event logs of critical
systems, application logs, SSH and VPN logs.

Not verified: the contents of CERT-In's "AI Security Auditing Guidelines" and "Technical Guidelines on SBOM,
QBOM & CBOM, AIBOM and HBOM Version 2.0" (listed on the CERT-In site, not opened), and the "Comprehensive
Cyber Security Audit Policy Guidelines" of 25 Jul 2025 (secondary sources only).

Relation to DPDP: a personal-data breach triggers both CERT-In (SlotSense reports as the entity that
noticed it) and DPDP Rule 7 (the hospital notifies the Board and patients). The DPA must say who files what
and how fast SlotSense informs the hospital.
