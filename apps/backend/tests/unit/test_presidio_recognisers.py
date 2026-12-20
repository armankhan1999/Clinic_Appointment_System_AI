"""P6-S03-AC1, AC2: the Presidio recognisers on a labelled set of 500+ Indian messages.

Loads the real spaCy model (REDACTION_SPACY_MODEL, en_core_web_lg by default; seconds, once per module).
Recall must be at least 0.95 and precision at least 0.90 for every identifier type in the set, or the build
fails (NFR-PRIV-6).
Names (PERSON) are not in the gate, which lists identifiers only (backend LLD 9.8); the name tests below check
that names become placeholders unless the flow allows them.
"""

import time
import uuid
from collections import Counter

import pytest

from clinic.assistant.guards.redaction import (
    AADHAAR_MARK,
    Finding,
    IdentifierPattern,
    RedactionFailedError,
    Redactor,
    TenantPatternTimeoutError,
    resolve_overlaps,
)
from clinic.assistant.infra.presidio import PresidioAnalyzer, build_redactor
from clinic.config import AppRoleSettings
from tests.unit.redaction_corpus import UHID_PATTERN, Message, Seeded, aadhaar, build_corpus

RECALL: float = 0.95
PRECISION: float = 0.90
TENANT = uuid.UUID("0190a5f2-0000-7000-8000-00000000000b")


@pytest.fixture(scope="module")
def analyzer() -> PresidioAnalyzer:
    model = AppRoleSettings.model_fields["redaction_spacy_model"].default
    return PresidioAnalyzer.load(model)


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def _score(analyzer: PresidioAnalyzer, corpus: list[Message]) -> dict[str, tuple[int, int, int]]:
    """Per entity: (true positives, labelled, predicted), after overlapping findings are resolved."""
    hits: Counter[str] = Counter()
    labelled: Counter[str] = Counter()
    predicted: Counter[str] = Counter()
    for message in corpus:
        found = analyzer.analyze(message.text, allow_names=True, patterns=[UHID_PATTERN])
        chosen = resolve_overlaps(found, len(message.text))
        for span in message.spans:
            labelled[span.entity] += 1
        for finding in chosen:
            predicted[finding.entity] += 1
            if any(
                span.entity == finding.entity and _overlaps(span.start, span.end, finding.start, finding.end)
                for span in message.spans
            ):
                hits[finding.entity] += 1
    return {entity: (hits[entity], labelled[entity], predicted[entity]) for entity in labelled | predicted}


def test_the_labelled_set_has_at_least_500_messages_in_three_languages() -> None:
    corpus = build_corpus()

    assert len(corpus) >= 500
    assert {message.language for message in corpus} == {"en", "hi", "hi-Latn"}


def test_every_identifier_type_meets_recall_and_precision(analyzer: PresidioAnalyzer) -> None:
    """P6-S03-AC2: recall >= 0.95 and precision >= 0.90 per entity type; a drop fails the build."""
    scores = _score(analyzer, build_corpus())
    report = {
        entity: (round(hit / total, 3) if total else None, round(hit / found, 3) if found else None)
        for entity, (hit, total, found) in sorted(scores.items())
    }
    failing = {
        entity: values
        for entity, values in report.items()
        if scores[entity][1] and ((values[0] or 0) < RECALL or (values[1] or 0) < PRECISION)
    }
    assert failing == {}, f"(recall, precision) per entity: {report}"
    unlabelled = {entity for entity, (_, total, found) in scores.items() if found and not total}
    assert unlabelled == set(), f"found in text that holds none: {unlabelled}"


async def test_the_story_message_reaches_the_model_as_typed_placeholders(analyzer: PresidioAnalyzer) -> None:
    """P6-S03-AC1, real analyzer: the model sees <ABHA_NUMBER_1> and <PHONE_1>; the vault keeps both."""
    redactor = Redactor(analyzer, timeout_s=2.0)

    redacted = await redactor.redact(
        "My ABHA is 12-3456-7890-1234 and my phone is 9876543210", tenant_id=TENANT
    )

    assert redacted.text == "My ABHA is <ABHA_NUMBER_1> and my phone is <PHONE_1>"
    assert redacted.resolve("<ABHA_NUMBER_1>") == "12-3456-7890-1234"
    assert redacted.resolve("<PHONE_1>") == "9876543210"


async def test_an_aadhaar_number_never_reaches_the_vault(analyzer: PresidioAnalyzer) -> None:
    redactor = Redactor(analyzer, timeout_s=2.0)
    number = aadhaar(Seeded(1))

    redacted = await redactor.redact(f"aadhaar {number} please", tenant_id=TENANT)

    assert redacted.text == f"aadhaar {AADHAAR_MARK} please"
    assert redacted.vault == {}


async def test_names_become_placeholders_unless_the_flow_allows_them(analyzer: PresidioAnalyzer) -> None:
    redactor = Redactor(analyzer, timeout_s=2.0)
    text = "Please book for Priya Sharma tomorrow"

    hidden = await redactor.redact(text, tenant_id=TENANT)
    allowed = await redactor.redact(text, tenant_id=TENANT, allow_names=True)

    assert "<PERSON_1>" in hidden.text
    assert "Priya" not in hidden.text
    assert allowed.text == text


def test_a_tenant_pattern_finds_the_tenants_own_identifier(analyzer: PresidioAnalyzer) -> None:
    text = "UHID APL12345678 for my father"

    with_pattern = analyzer.analyze(text, allow_names=False, patterns=[UHID_PATTERN])
    without = analyzer.analyze(text, allow_names=False)

    assert [(f.entity, text[f.start : f.end]) for f in with_pattern] == [("UHID", "APL12345678")]
    assert not any(f.entity == "UHID" for f in without)


def test_a_tenant_regex_that_does_not_compile_is_left_out(analyzer: PresidioAnalyzer) -> None:
    broken = IdentifierPattern("MRN", r"MRN(\d+")

    assert analyzer.analyze("MRN12345", allow_names=False, patterns=[broken]) == []


def test_a_tenant_pattern_that_backtracks_stops_within_its_budget_and_names_itself(
    analyzer: PresidioAnalyzer,
) -> None:
    """A pattern that slipped past the save and load checks still cannot hold the thread: the regex
    module's match timeout stops it, and the analysis fails rather than skipping the pattern."""
    pattern_id = uuid.uuid4()
    evil = IdentifierPattern("EVIL", r"(a|aa)+$", pattern_id=pattern_id)
    started = time.perf_counter()

    with pytest.raises(TenantPatternTimeoutError) as raised:
        analyzer.analyze("a" * 400 + "!", allow_names=False, patterns=[evil])

    assert raised.value.pattern_id == pattern_id
    assert time.perf_counter() - started < 1.0


def test_dates_without_a_birth_word_stay(analyzer: PresidioAnalyzer) -> None:
    """Dates and times are booking inputs; only a date next to a birth word is redacted (LLD 9.8)."""
    found: list[Finding] = analyzer.analyze("Please book 12/03/2027 at 10:30", allow_names=False)

    assert found == []


async def test_without_the_model_installed_every_call_fails_closed() -> None:
    redactor = build_redactor("xx_core_web_sm")

    assert not redactor.available
    with pytest.raises(RedactionFailedError):
        await redactor.redact("call 9876543210", tenant_id=TENANT)
