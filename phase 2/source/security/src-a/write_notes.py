"""Write ../notes-a.json: agent A's sources, not-verified items and counts (merged into meta.json by agent B)."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import band  # noqa: E402
from controls_data import C  # noqa: E402
from threats_data import AREAS, T  # noqa: E402

SEC = Path(__file__).parent.parent

FILES = [
    "phase 2/source/DESIGN-BRIEF.md (sections 1-11)",
    "phase 2/source/KNOWN-CONFLICTS.md (items 1-3, 6)",
    "phase 2/source/research/security-compliance-integrations.md",
    "phase 2/source/research/cloud-aws-vertex.md",
    "phase 2/source/research/data-ai-infra.md",
    "research_notes/Hospital chain SaaS phase 2 features/patient_identity_verification.md (Aadhaar Act s.8A(4), s.29(4))",
    "research_notes/Hospital chain SaaS phase 2 features/patient_access_channels.md (NMC guidelines 6 Oct 2026; TRAI TCCCPR)",
    "research_notes/Hospital SaaS phase 2 additions/eprescription_teleconsult_reports.md (Telemedicine Practice Guidelines 5.4)",
    "research_notes/Hospital SaaS phase 2 additions/voice_ai_receptionist.md (TRAI Third Amendment read from the PDF text; TH-62)",
    "phase 2/source/backlog/part-a.json, part-b.json, part-c.json (stories and NFRs linked from every control)",
    "phase 2/source/hld/part-04.html, part-05.html, part-06.html, part-10.html, part-11.html, part-17.html (HLD 4.1, 5.1, 5.6, 7.4, 7.7, 8.1-8.3, 11.1)",
    "phase 2/source/lld/frontend/meta.json (decisions FE-01, FE-02, FE-04, FE-04a)",
    "docs/security/threat-model.md",
    "docs/security/security-review.md",
    "apps/backend/src/clinic/api/deps.py",
    "apps/backend/src/clinic/api/app.py",
    "apps/backend/src/clinic/api/routes_auth.py",
    "apps/backend/src/clinic/services/staff_auth.py",
    "apps/backend/src/clinic/agent/guardrails.py",
    "apps/backend/src/clinic/agent/grounding.py",
    "apps/backend/src/clinic/agent/rate_limit.py",
    "apps/backend/src/clinic/agent/tools.py",
    "apps/backend/src/clinic/agent/loop.py",
    "apps/backend/src/clinic/agent/pending.py",
    "apps/backend/src/clinic/conversation/service.py",
    "apps/backend/src/clinic/db/session.py",
    "apps/backend/src/clinic/observability.py",
    "apps/backend/migrations/versions/0001_baseline.py",
    "apps/web/next.config.ts",
    "apps/site/next.config.ts",
    ".github/workflows/ci.yml",
]

NOT_VERIFIED = [
    "Telegram webhook secret-token mechanism for the Phase 2 gateway (CTL-28, flow a6)",
    "How the ABDM gateway authenticates callbacks to our bridge URL, and whether callbacks can be source-restricted (CTL-28, CTL-34, TH-100)",
    "RSA padding for ABHA V3 inputs (seen only in devforum snippets; confirm in the sandbox docs)",
    "Whether ABDM still limits a facility to one HRP (NHA HFR pathways deck, about 2023)",
    "TRAI TCCCPR Third Amendment (read from the TRAI PDF text, research_notes/Hospital SaaS phase 2 additions/voice_ai_receptionist.md:11-34): still not verified are its Gazette publication date and so the day the A2P declaration duty took effect; whether a hospital not eligible for the 1601 series complies by declaring ordinary numbers; and the 2025 amendment's '5 complaints in 10 days' barring threshold, seen only in secondary sources (TH-62, CM-38)",
    "Availability and price of AWS Network Firewall (domain allowlist) in ap-south-1 (CTL-05)",
    "Per-service VPC endpoint availability in ap-south-1 (CTL-04)",
    "Forcing Cognito re-authentication for step-up through max_age or prompt=login (CTL-10)",
    "Inbound SCIM support in Cognito (CTL-11)",
    "Secrets Manager injection mechanism detail for ECS tasks (CTL-40)",
    "CIS AWS Foundations Benchmark version available in Security Hub (CTL-59)",
    "AWS cost-alert service choice (CTL-60)",
    "Break-glass session-recording mechanism (CTL-67)",
    "DKIM, SPF and DMARC setup for tenant sending domains (CTL-37)",
    "LiveKit access-token format and lifetime for video join tokens (CTL-74)",
    "LiveKit secure trunking (TLS and SRTP) on self-hosted SIP (CTL-06, CTL-36)",
    "Likelihood and impact ratings are the security architect's judgement on the 1.3 scales, not measured frequencies",
]


def main() -> None:
    text = "\n".join((SEC / f"part-{n:02d}.html").read_text(encoding="utf-8") for n in range(1, 20))
    urls = sorted(set(re.findall(r'href="(https?://[^"]+)"', text)))
    inh = Counter(band(t[4] * t[5])[0] for t in T)
    res = Counter(band(t[7] * t[8])[0] for t in T)
    ctypes = Counter(x.strip() for c in C for x in c[4].split(","))
    notes = {
        "agent": "security-a",
        "sections": ["s1", "s2", "s3", "s4", "s5"],
        "files": [f"part-{n:02d}.html" for n in range(1, 20)],
        "threats": len(T),
        "threat_areas": len(AREAS),
        "threats_by_band_inherent": dict(inh),
        "threats_by_band_residual": dict(res),
        "controls": len(C),
        "controls_by_type": {"preventive": ctypes["P"], "detective": ctypes["D"], "corrective": ctypes["C"]},
        "trust_boundaries": 14,
        "residual_9_or_more": [t[0] for t in sorted(T, key=lambda t: -(t[7] * t[8])) if t[7] * t[8] >= 9],
        "sources": FILES + urls,
        "not_verified": NOT_VERIFIED,
    }
    (SEC / "notes-a.json").write_text(json.dumps(notes, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote notes-a.json: {len(urls)} URLs, {len(NOT_VERIFIED)} not-verified items")


if __name__ == "__main__":
    main()
