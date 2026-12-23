"""The suites the evaluation gate runs, and the slots of those that join it with their features (P6-S06-T03,
P6-S06-AC1).

test_agent_eval runs every scenario of every suite and the report gives each category its pass rate. A
suite with no scenarios yet holds the place of a feature that brings its own: family booking (E06),
WhatsApp (E03) and the department guide (E01-S10); its scenarios are added here when that feature lands.
"""

from dataclasses import dataclass

from .eval_hindi import HINDI_SCENARIOS
from .eval_scenarios import SCENARIOS, Scenario


@dataclass(frozen=True)
class Suite:
    name: str
    scenarios: tuple[Scenario, ...]
    feature: str = ""  # the story or epic whose arrival fills an empty suite


SUITES: tuple[Suite, ...] = (
    Suite("core", SCENARIOS),
    Suite("hindi", HINDI_SCENARIOS),
    Suite("family_booking", (), "E06"),
    Suite("whatsapp", (), "E03"),
    Suite("department_guide", (), "E01-S10"),
)
GATED: tuple[Scenario, ...] = tuple(scenario for suite in SUITES for scenario in suite.scenarios)
