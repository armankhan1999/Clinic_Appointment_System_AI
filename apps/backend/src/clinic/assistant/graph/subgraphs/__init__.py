"""The six specialist subgraphs of the patient assistant (E10-S01-T03; backend LLD 9.3).

Each subgraph is Phase 1's tool loop (`agent/loop.py`) in graph form, `call_model` and `run_tools`, with
its own tool set. A subgraph whose plan entitlement is missing is left out of the tenant's routing: the
router never picks it and the booking subgraph, the fallback, answers instead. The router picks by rules
on the redacted text, never by asking a model, so routing adds no model call and no latency.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Final, Literal

type Route = Literal[
    "booking", "knowledge", "family_identity", "payments_estimates", "care_followup", "handoff"
]

FALLBACK: Final[Route] = "booking"


@dataclass(frozen=True, slots=True)
class SubgraphSpec:
    name: Route
    tools: frozenset[str]
    # Any one of these plan switches opens the subgraph; empty means every plan (backend LLD 9.3 table).
    features: frozenset[str] = frozenset()


SUBGRAPHS: Final[dict[Route, SubgraphSpec]] = {
    spec.name: spec
    for spec in (
        SubgraphSpec(
            "booking",
            frozenset(
                {
                    "list_doctors",
                    "check_availability",
                    "book_appointment",
                    "list_my_appointments",
                    "reschedule_appointment",
                    "cancel_appointment",
                    "get_clinic_info",
                    "handoff_to_staff",
                }
            ),
        ),
        SubgraphSpec(
            "knowledge",
            frozenset({"get_clinic_info", "search_knowledge", "list_doctors", "get_fee", "handoff_to_staff"}),
        ),
        # The person picker and the Flows are code (E06-S03); the model only recognises the intent.
        SubgraphSpec("family_identity", frozenset({"list_my_appointments", "handoff_to_staff"})),
        SubgraphSpec(
            "payments_estimates",
            frozenset({"get_clinic_info", "handoff_to_staff"}),
            frozenset({"F19", "F20"}),
        ),
        SubgraphSpec("care_followup", frozenset({"handoff_to_staff"}), frozenset({"F15", "F17"})),
        SubgraphSpec("handoff", frozenset({"handoff_to_staff"})),
    )
}

ROUTES: Final[tuple[Route, ...]] = tuple(SUBGRAPHS)


def entitled_routes(enabled_features: Collection[str]) -> frozenset[Route]:
    """The subgraphs compiled into a tenant's routing for the plan switches it has."""
    return frozenset(
        name
        for name, spec in SUBGRAPHS.items()
        if not spec.features or any(feature in enabled_features for feature in spec.features)
    )


def _words(*phrases: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)(?:" + "|".join(phrases) + r")(?!\w)", re.IGNORECASE)


# A diagnostic test or a health-check package: answered from knowledge and handed to staff, never booked by
# chat in R1 (E10-S04-AC6), so it is checked before the booking verbs.
TEST_BOOKING: Final = _words(
    r"(?:blood|lab|lipid|thyroid|sugar|diabetes|liver|kidney|urine)(?: profile)? tests?",
    r"lipid profile",
    r"health[- ]?check(?:[- ]?up)?(?: package)?",
    r"package",
    r"x[- ]?ray",
    r"mri",
    r"ct scan",
    r"ultrasound",
    r"sonography",
    r"ecg",
    r"टेस्ट",
    r"जांच",
    r"जाँच",
)

# English, Hindi in Devanagari and romanised Hindi. Order matters: the first rule that matches wins, and the
# booking verbs come before the rest so "book and pay" stays a booking.
RULES: Final[tuple[tuple[Route, re.Pattern[str]], ...]] = (
    ("knowledge", TEST_BOOKING),
    # A fee question names a doctor too; the knowledge subgraph has get_fee (E10-S04-T04).
    ("knowledge", _words(r"fees?", r"charges?", r"how much", r"consultation cost", r"फीस", r"kitni fees?")),
    (
        "handoff",
        _words(
            r"talk to (?:a )?(?:human|person|staff|someone)",
            r"speak to (?:a )?(?:human|person|staff|someone)",
            r"call me( back)?",
            r"callback",
            r"complaint",
            r"complain",
            r"शिकायत",
            r"insaan se baat",
            r"staff se baat",
            r"कर्मचारी से बात",
        ),
    ),
    (
        "booking",
        _words(
            r"book",
            r"booking",
            r"appointment",
            r"appointments",
            r"reschedule",
            r"cancel",
            r"slot",
            r"slots",
            r"available",
            r"availability",
            r"doctor",
            r"doctors",
            r"dr",
            r"अपॉइंटमेंट",
            r"बुक",
            r"रद्द",
            r"डॉक्टर",
            r"milna hai",
            r"dikhana hai",
        ),
    ),
    (
        "family_identity",
        _words(
            r"my (?:mother|father|son|daughter|wife|husband|child|parents?)",
            r"family member",
            r"add (?:a )?(?:family|member|dependant|dependent)",
            r"abha",
            r"for someone else",
            r"परिवार",
        ),
    ),
    (
        "payments_estimates",
        _words(
            r"pay",
            r"paid",
            r"payment",
            r"refund",
            r"payment link",
            r"estimate",
            r"cashless",
            r"insurance",
            r"bill",
            r"भुगतान",
            r"पैसे",
        ),
    ),
    (
        "care_followup",
        _words(
            r"report",
            r"reports",
            r"prescription",
            r"discharge",
            r"follow[- ]?up",
            r"check[- ]?in",
            r"रिपोर्ट",
            r"पर्चा",
        ),
    ),
    (
        "knowledge",
        _words(
            r"parking",
            r"park",
            r"timings?",
            r"hours",
            r"open",
            r"address",
            r"where is",
            r"location",
            r"directions?",
            r"fees?",
            r"charges?",
            r"price",
            r"cost",
            r"prepare",
            r"preparation",
            r"fasting",
            r"before (?:the|my|a) test",
            r"visiting",
            r"canteen",
            r"pharmacy",
            r"facilit(?:y|ies)",
            r"wheelchair",
            r"do you have",
            r"is there",
            r"पार्किंग",
            r"पता",
            r"समय",
            r"फीस",
        ),
    ),
)


def route_for(text: str, available: Iterable[Route], previous: str | None = None) -> Route:
    """The first rule that matches and is in the tenant's routing. A message no rule matches ("tomorrow at
    10", "yes") continues the previous turn's subgraph; with none, the booking fallback answers."""
    allowed = frozenset(available)
    for route, pattern in RULES:
        if route in allowed and pattern.search(text):
            return route
    for route in ROUTES:
        if route == previous and route in allowed:
            return route
    return FALLBACK
