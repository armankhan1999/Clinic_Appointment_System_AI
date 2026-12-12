"""Helpers shared by the part-c backlog data modules (E13-E22)."""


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
    layers: list[str],
    depends_on: list[str],
    plan_gate: str,
    acceptance: list[tuple[str, str, str]],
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
        "layers": layers,
        "depends_on": depends_on,
        "plan_gate": plan_gate,
        "acceptance": [ac(*a) for a in acceptance],
        "notes": notes,
    }


HOSP = "Hospital and Hospital chain"
ALL = "All plans"
CHAIN = "Hospital chain"

A11Y = (
    "operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and "
    "TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues "
    "(keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for "
    "each release)"
)
LANG = (
    "staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages "
    "exist in English, Hindi and each regional language the tenant's plan enables"
)
