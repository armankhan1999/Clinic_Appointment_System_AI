"""Shared helpers and persona names for backlog part a."""

PAT = "Patient"
CG = "Caregiver (account holder booking for family)"
FD = "Front-desk executive"
REG = "Registration desk"
CC = "Call-centre agent"
CCS = "Call-centre supervisor"
DOC = "Doctor"
NUR = "Nurse"
LAB = "Lab and radiology staff"
CASH = "Cashier"
FIN = "Finance manager"
TPA = "TPA desk executive"
QUAL = "Quality and NABH coordinator"
DPO = "Data protection officer (DPO)"
BA = "Branch admin"
CA = "Chain admin"
LEAD = "Chain leadership (COO, CFO)"
IT = "Hospital IT and integration admin"
OPS = "SlotSense operations (support and billing)"
IE = "SlotSense implementation engineer"
PO = "Platform operator (SlotSense engineer with audited break-glass access)"

INTERNAL = "Internal (platform capability, every plan)"
ALL = "All plans"
HOSP = "Hospital and Hospital chain"
CHAIN = "Hospital chain"


def ac(given: str, when: str, then: str) -> dict:
    return {"given": given, "when": when, "then": then}


def story(
    sid: str,
    title: str,
    as_a: str,
    i_want: str,
    so_that: str,
    priority: str,
    release: str,
    points: int,
    layers: str,
    acceptance: list,
    depends_on: tuple = (),
    plan_gate: str = ALL,
    notes: str = "",
) -> dict:
    return {
        "id": sid,
        "title": title,
        "as_a": as_a,
        "i_want": i_want,
        "so_that": so_that,
        "priority": priority,
        "release": release,
        "points": points,
        "layers": layers.split(),
        "depends_on": list(depends_on),
        "plan_gate": plan_gate,
        "acceptance": acceptance,
        "notes": notes,
    }


def epic(
    eid: str,
    feature: str,
    title: str,
    group: str,
    goal: str,
    pain: str,
    in_scope: list,
    out_of_scope: list,
    plans: str,
    metered: str,
    tenant_settings: str,
    release: str,
    priority: str,
    depends_on: list,
    compliance: list,
    nfrs: list,
    success_metrics: list,
    risks: list,
    stories: list,
) -> dict:
    return {
        "id": eid,
        "feature": feature,
        "title": title,
        "group": group,
        "goal": goal,
        "pain": pain,
        "in_scope": in_scope,
        "out_of_scope": out_of_scope,
        "plans": plans,
        "metered": metered,
        "tenant_settings": tenant_settings,
        "release": release,
        "priority": priority,
        "depends_on": depends_on,
        "compliance": compliance,
        "nfrs": nfrs,
        "success_metrics": success_metrics,
        "risks": risks,
        "stories": stories,
    }


PLATFORM_FEATURE = "None (platform enabler)"
PLATFORM_GROUP = "Platform enablers"
FOUNDATION_GROUP = "SaaS platform foundations"
