"""Shared helpers for the part-b backlog modules (SlotSense AI Phase 2, epics E03-E12 minus E05)."""


def ac(given, when, then):
    return {"given": given, "when": when, "then": then}


def story(sid, title, as_a, i_want, so_that, priority, release, points, layers, depends_on, plan_gate, acceptance, notes=""):
    s = {
        "id": sid,
        "title": title,
        "as_a": as_a,
        "i_want": i_want,
        "so_that": so_that,
        "priority": priority,
        "release": release,
        "points": points,
        "layers": layers,
        "depends_on": depends_on,
        "plan_gate": plan_gate,
        "acceptance": [a if isinstance(a, dict) else ac(*a) for a in acceptance],
    }
    if notes:
        s["notes"] = notes
    return s


def iso(who, what):
    """Tenant isolation criterion (RLS plus service-layer check)."""
    return (
        f"a {who} signed in to tenant A",
        f"they read or change {what} of tenant B by ID",
        "the API returns 404 problem+json with code `not_found`, nothing changes, the cross-tenant suite shows RLS "
        "returns zero tenant B rows even with the service-layer filter removed, and `security.cross_tenant_denied` "
        "is audited with actor, tenant, request ID and IP",
    )


def a11y(page, extra=""):
    tail = f"; {extra}" if extra else ""
    return (
        f"the {page}",
        "it is used with a keyboard only and with the NVDA and TalkBack screen readers",
        "every control is reachable in logical order with a visible focus ring, every field and status has an "
        "accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan "
        "reports zero serious or critical issues, and every label renders in English, and also in Hindi on "
        "patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and "
        "axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release"
        + tail,
    )


def audit(event, extra=""):
    tail = f", {extra}" if extra else ""
    return (
        f"the audit entry `{event}` records actor, tenant, entity, before and after hashes, request ID, IP and user "
        f"agent{tail}, and contains no full phone number, OTP, token or clinical text"
    )


PLAN_ALL = "All plans"
PLAN_HOSP = "Hospital and Hospital chain"
PLAN_CHAIN = "Hospital chain"

PERSONAS = {
    "Patient",
    "Caregiver (account holder booking for family)",
    "Front-desk executive",
    "Registration desk",
    "Call-centre agent",
    "Call-centre supervisor",
    "Doctor",
    "Nurse",
    "Lab and radiology staff",
    "Cashier",
    "Finance manager",
    "TPA desk executive",
    "Quality and NABH coordinator",
    "Data protection officer (DPO)",
    "Branch admin",
    "Chain admin",
    "Chain leadership (COO, CFO)",
    "Hospital IT and integration admin",
    "SlotSense operations (support and billing)",
    "SlotSense implementation engineer",
    "Platform operator (SlotSense engineer with audited break-glass access)",
}

CAREGIVER = "Caregiver (account holder booking for family)"
OPS = "SlotSense operations (support and billing)"
IMPL = "SlotSense implementation engineer"
PLATFORM = "Platform operator (SlotSense engineer with audited break-glass access)"
IT_ADMIN = "Hospital IT and integration admin"
LEADERSHIP = "Chain leadership (COO, CFO)"
DPO = "Data protection officer (DPO)"
