"""Write ../meta.json for the whole security document, merging agent A's notes-a.json with agent B's sources."""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE.parent

B_FILES = [
    "phase 2/source/DESIGN-BRIEF.md (sections 7, 8 and 11)",
    "phase 2/source/KNOWN-CONFLICTS.md (items 1-3, 5, 6, 10)",
    "phase 2/source/backlog/part-a.json, part-b.json, part-c.json (stories, acceptance criteria and NFRs cited in sections 6-14)",
    "phase 2/source/lld/frontend/meta.json (proposed decisions and values compared in section 14.6)",
    "phase 2/Hospital chain SaaS phase 2 features.md (F9, F11, F15, F16, F18; Odisha RFP)",
    "research_notes/Hospital chain SaaS phase 2 features/compliance_interop_platform.md (NABH 6th edition PRE, IMS, KPI 22-23)",
    "research_notes/Hospital chain SaaS phase 2 features/patient_identity_verification.md (NABH COP.1.b; Aadhaar Act)",
    "research_notes/Hospital chain SaaS phase 2 features/patient_access_channels.md (NMC guidelines, 6 Oct 2026)",
    "research_notes/Hospital SaaS phase 2 additions/voice_ai_receptionist.md (TRAI Third and Fourth Amendments; 1601 Direction)",
    "research_notes/Hospital SaaS phase 2 additions/eprescription_teleconsult_reports.md (Telemedicine Practice Guidelines 2020)",
    "research_notes/Clinic platform feature roadmap/compliance_interop.md (TRAI SMS directions)",
    "research_notes/Clinic platform feature roadmap/engagement_competitors.md (WhatsApp Business Messaging Policy; AI Providers clause)",
    "research_notes/Clinic platform feature roadmap/insurance_claims_rcm.md (IRDAI master circular, 29 May 2024)",
    "apps/backend/pyproject.toml (ruff S rules, line 49)",
]

B_NOT_VERIFIED = [
    "OWASP Top 10:2025 release date, and the status of the OWASP LLM Top 10 2026 list (OI-17)",
    "ASVS 5.0.0 requirement texts inside each chapter; no requirement numbers are cited (OI-08)",
    "MeitY proposal to shorten parts of the DPDP 18-month timeline (OI-01)",
    "Whether a processor's awareness starts the fiduciary's 72-hour DPDP Board clock (OI-06)",
    "Current CERT-In incident report form and Data Protection Board report format (OI-07)",
    "Whether CERT-In direction (v) on 5-year subscriber records applies to a SaaS provider (OI-03)",
    "Contents of CERT-In's AI Security Auditing Guidelines and SBOM technical guidelines (OI-04)",
    "Traceability of the AWS native time service to NIC or NPL (OI-15)",
    "ABDM Health Data Management Policy duties (OI-05); whether one WASA covers every tenant's facilities",
    "Primary texts of Meta's AI Providers clause, the IRDAI master circular and the NMC guidelines; secondary sources were read (OI-18)",
    "Cashfree and PayU webhook signature schemes (OI-14)",
    "GitHub push protection availability on our plan; AWS Shield Advanced pricing",
    "Whether ECS enforces image signatures natively (OI-12)",
    "Cognito replica in ap-south-2 and passkeys on a replica (OI-09)",
    "Supabase CMK under contract, read replicas in ap-south-2 and an India-only platform-log option (OI-11)",
    "Processing location of Indian speech-to-text and text-to-speech vendors (OI-16)",
    "Whether a Significant Data Fiduciary notification will apply to any tenant",
    "Tool names in section 11 are Proposed, not evaluated",
]


def main() -> None:
    notes_path = OUT / "notes-a.json"
    notes = json.loads(notes_path.read_text(encoding="utf-8")) if notes_path.exists() else {}
    urls: set[str] = set()
    for part in OUT.glob("part-*.html"):
        if int(part.stem.split("-")[1]) >= 20:
            urls |= set(re.findall(r'href="(https?://[^"]+)"', part.read_text(encoding="utf-8")))
    sources: list[str] = []
    for item in list(notes.get("sources", [])) + B_FILES + sorted(urls):
        key = item.split(" (")[0]
        if not any(s.split(" (")[0] == key for s in sources):
            sources.append(item)
    not_verified: list[str] = []
    for item in list(notes.get("not_verified", [])) + B_NOT_VERIFIED:
        if item not in not_verified:
            not_verified.append(item)
    threats = notes.get("threats", "?")
    controls = notes.get("controls", "?")
    meta = {
        "h1": "SlotSense AI Phase 2 security architecture: every threat to a tenant's patients is named, "
              "controlled, tested and owned",
        "lead": (
            f"The threat model and control set for the multi-tenant Phase 2 product: {threats} threats rated with "
            f"STRIDE and LINDDUN, {controls} controls with tests and owning stories, mappings to OWASP Top 10:2025, "
            "API Security 2023, LLM 2025, Agentic 2026 and ASVS 5.0.0, the India compliance matrix (DPDP, CERT-In, "
            "Aadhaar, ABDM, NABH, NMC, TRAI, RBI, IRDAI, Meta), incident handling, the testing plan and the residual "
            "risks that need decisions. Hospital security teams, auditors and engineers use it with the backlog, "
            "HLD and LLD."
        ),
        "owner": "Security lead (principal application and cloud security architect)",
        "sections": ["s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12", "s13", "s14"],
        "sources": sources,
        "not_verified": not_verified,
    }
    (OUT / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"meta.json: {len(sources)} sources, {len(not_verified)} not-verified items, "
          f"notes-a.json {'merged' if notes else 'absent'}")


if __name__ == "__main__":
    main()
