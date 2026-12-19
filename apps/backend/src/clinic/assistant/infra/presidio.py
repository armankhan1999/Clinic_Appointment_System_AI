"""The Presidio analyzer behind the redaction guard (P6-S03-T01; backend LLD 9.8 "Recognisers").

Presidio 2.2.366's India recognisers are off by default; this registry enables them. It ships no ABHA, UHID or
date-of-birth recogniser, so those are ours. Names come from the spaCy model named by REDACTION_SPACY_MODEL,
which must be installed as a package: the analyzer never downloads one at run time.

The patterns cover English, Hindi and romanised Hindi messages; the labelled set in
tests/unit/test_presidio_recognisers.py holds each entity type to recall 0.95 and precision 0.90 (NFR-PRIV-6).

Tenant patterns are not Presidio PatternRecognizers. Presidio runs its patterns with the `regex` module and a
timeout of REGEX_TIMEOUT_SECONDS (60 s unless set), and on a timeout it logs and skips the pattern, so the
identifier would reach the model. Ours run under TENANT_MATCH_BUDGET_S, and a timeout fails the analysis.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Final

import spacy.util
import structlog
from presidio_analyzer import (
    AnalysisExplanation,
    AnalyzerEngine,
    EntityRecognizer,
    LocalRecognizer,
    Pattern,
    PatternRecognizer,
    RecognizerRegistry,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NerModelConfiguration, SpacyNlpEngine
from presidio_analyzer.predefined_recognizers import (
    EmailRecognizer,
    InAadhaarRecognizer,
    InGstinRecognizer,
    InPanRecognizer,
    InPassportRecognizer,
    InVehicleRegistrationRecognizer,
    InVoterRecognizer,
    PhoneRecognizer,
    SpacyRecognizer,
)
from sqlalchemy import select

from clinic.assistant.guards.pattern_safety import usable_at_load
from clinic.assistant.guards.redaction import (
    AADHAAR,
    MAX_CHARS,
    PERSON,
    Finding,
    IdentifierPattern,
    Redactor,
    TenantPatternTimeoutError,
)
from clinic.assistant.guards.regex_engine import CompiledPattern, PatternError, compile_pattern
from clinic.compliance.infra.models import TenantIdentifierPattern
from clinic.shared.db import UnitOfWork
from clinic.shared.observability import safe_exception_fields

log = structlog.get_logger(__name__)

LANGUAGE: Final = "en"
ABHA_NUMBER: Final = "ABHA_NUMBER"
ABHA_ADDRESS: Final = "ABHA_ADDRESS"
DOB: Final = "DOB"
PHONE: Final = "PHONE_NUMBER"
EMAIL: Final = "EMAIL_ADDRESS"

# Context words in English, Hindi and romanised Hindi; Presidio raises a match's score when one is near it.
_AADHAAR_WORDS: Final = ["aadhaar", "aadhar", "adhaar", "uidai", "आधार"]
_PHONE_WORDS: Final = ["phone", "mobile", "number", "call", "whatsapp", "contact", "नंबर", "मोबाइल", "फोन"]
_ABHA_WORDS: Final = ["abha", "health id", "ayushman", "abdm", "आभा"]
# Context is matched against lemmas, and spaCy lemmatises "born" in "I was born on" to "bear".
_DOB_WORDS: Final = ["born", "bear", "dob", "birth", "birthday", "janm", "janam", "जन्म", "paida"]

# An Indian mobile number: +91, 91 or 0 before ten digits starting 6 to 9, whole or split 5-5 (LLD 9.8).
_INDIAN_MOBILE: Final = r"(?<![\w+])(?:\+91[\s-]?|91[\s-]|0)?[6-9]\d{4}[\s-]?\d{5}(?!\w)"
# ABHA number: 14 digits, alone or in 2-4-4-4 groups. ABHA address: name@abdm (sbx in the ABDM sandbox).
_ABHA_NUMBER: Final = r"(?<![\w-])\d{2}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}(?![\w-])"
_ABHA_ADDRESS: Final = r"(?<![\w.@])[a-z0-9][a-z0-9._]{2,31}@(?:abdm|sbx)(?![\w.])"
_MONTHS: Final = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DATES: Final = (
    r"\b(?:0?[1-9]|[12]\d|3[01])[/.-](?:0?[1-9]|1[0-2])[/.-](?:19|20)\d{2}\b",
    rf"\b(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\s+{_MONTHS}\.?,?\s+(?:19|20)\d{{2}}\b",
    rf"\b{_MONTHS}\.?\s+(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?,?\s+(?:19|20)\d{{2}}\b",
    r"\b(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b",
)

# Scores below these are dropped. A date counts as a date of birth only with a context word (base 0.05, which
# Presidio's context enhancer lifts to 0.4); every other pattern stands on its own score or checksum.
_MIN_SCORE: Final = {DOB: 0.4, PERSON: 0.85}
_DEFAULT_MIN_SCORE: Final = 0.3
_TENANT_SCORE: Final = 0.6
# Per tenant pattern and text. Patterns that pass pattern_safety take microseconds on 2,000 characters; the
# budget is wall-clock time, so it leaves room for other threads holding the interpreter meanwhile.
TENANT_MATCH_BUDGET_S: Final = 0.1


class AnalyzerUnavailableError(Exception):
    """The spaCy model is not installed, so no analyzer can be built; the redactor then fails closed."""


_LABEL: Final = re.compile(r"[A-Z][A-Z0-9_]{0,40}")


def placeholder_label(entity_label: str) -> str:
    """The label a tenant pattern's placeholders carry: <UHID_1>. Falls back to HOSPITAL_ID when unusable."""
    label = re.sub(r"[^A-Z0-9]+", "_", entity_label.upper()).strip("_")[:41]
    return label if _LABEL.fullmatch(label) else "HOSPITAL_ID"


class PresidioAnalyzer:
    """Implements the redaction guard's Analyzer with Presidio and one loaded spaCy model."""

    def __init__(self, engine: AnalyzerEngine) -> None:
        self._engine = engine

    @classmethod
    def load(cls, model_name: str) -> PresidioAnalyzer:
        """Loads the model (seconds; at start-up). Raises AnalyzerUnavailableError if it is not installed."""
        if not spacy.util.is_package(model_name):
            raise AnalyzerUnavailableError(f"spaCy model {model_name} is not installed")
        nlp = SpacyNlpEngine(
            models=[{"lang_code": LANGUAGE, "model_name": model_name}],
            ner_model_configuration=NerModelConfiguration(
                model_to_presidio_entity_mapping={"PERSON": PERSON, "PER": PERSON},
                labels_to_ignore=[],
            ),
        )
        nlp.load()
        registry = RecognizerRegistry(recognizers=_recognizers(), supported_languages=[LANGUAGE])
        return cls(AnalyzerEngine(registry=registry, nlp_engine=nlp, supported_languages=[LANGUAGE]))

    def analyze(
        self, text: str, *, allow_names: bool, patterns: Sequence[IdentifierPattern] = ()
    ) -> list[Finding]:
        """Raises TenantPatternTimeoutError, naming the pattern, if a tenant pattern runs past its budget."""
        tenant = _tenant_recognizers(tuple(patterns))
        entities = [*_ENTITIES, *(each.supported_entities[0] for each in tenant)]
        if not allow_names:
            entities.append(PERSON)
        try:
            results = self._engine.analyze(
                text=text, language=LANGUAGE, entities=entities, ad_hoc_recognizers=list(tenant) or None
            )
        except _PatternTimedOutError as exc:
            # The recogniser is cached across tenants with the same pattern, so the id comes from this call.
            pattern_id = next((each.pattern_id for each in patterns if each.regex == exc.regex), None)
            raise TenantPatternTimeoutError(pattern_id) from None
        kept = [
            Finding(result.entity_type, result.start, result.end, result.score)
            for result in results
            if result.score >= _MIN_SCORE.get(result.entity_type, _DEFAULT_MIN_SCORE)
        ]
        # The name model sometimes takes an identifier and the word before it ("UHID APL12345678") for a name;
        # the identifier's own type wins, so a tool can still resolve it.
        identifiers = [each for each in kept if each.entity != PERSON]
        return [
            each
            for each in kept
            if each.entity != PERSON
            or not any(each.start < other.end and other.start < each.end for other in identifiers)
        ]


_ENTITIES: Final = (
    AADHAAR, "IN_PAN", "IN_VOTER", "IN_PASSPORT", "IN_VEHICLE_REGISTRATION", "IN_GSTIN",
    PHONE, EMAIL, ABHA_NUMBER, ABHA_ADDRESS, DOB,
)  # fmt: skip


def _recognizers() -> list[EntityRecognizer]:
    return [
        InAadhaarRecognizer(context=_AADHAAR_WORDS),
        InPanRecognizer(),
        InVoterRecognizer(),
        InPassportRecognizer(),
        InVehicleRegistrationRecognizer(),
        InGstinRecognizer(),
        PhoneRecognizer(context=_PHONE_WORDS, supported_regions=("IN",)),
        PatternRecognizer(
            supported_entity=PHONE,
            name="IndianMobileRecognizer",
            patterns=[Pattern("Indian mobile", _INDIAN_MOBILE, 0.6)],
            context=_PHONE_WORDS,
        ),
        EmailRecognizer(),
        PatternRecognizer(
            supported_entity=ABHA_NUMBER,
            patterns=[Pattern("ABHA number", _ABHA_NUMBER, 0.5)],
            context=_ABHA_WORDS,
        ),
        PatternRecognizer(
            supported_entity=ABHA_ADDRESS,
            patterns=[Pattern("ABHA address", _ABHA_ADDRESS, 0.85)],
            context=_ABHA_WORDS,
        ),
        PatternRecognizer(
            supported_entity=DOB,
            patterns=[Pattern(f"date {n}", regex, 0.05) for n, regex in enumerate(_DATES)],
            context=_DOB_WORDS,
        ),
        SpacyRecognizer(supported_entities=[PERSON]),
    ]


class _PatternTimedOutError(Exception):
    def __init__(self, regex: str) -> None:
        super().__init__("tenant pattern ran past its budget")
        self.regex = regex


class _TenantRecognizer(LocalRecognizer):
    """One tenant pattern, matched under TENANT_MATCH_BUDGET_S; Presidio's context words still raise its
    score. Past the budget it raises, so the analysis fails closed instead of skipping the pattern."""

    def __init__(self, pattern: IdentifierPattern, compiled: CompiledPattern) -> None:
        label = placeholder_label(pattern.label)
        self._name = f"Tenant{label}"
        super().__init__(
            supported_entities=[label],
            name=self._name,
            supported_language=LANGUAGE,
            context=list(pattern.context),
        )
        self._label = label
        self._regex = pattern.regex
        self._compiled = compiled

    def load(self) -> None:
        """Nothing to load: the pattern is compiled when the recogniser is built."""

    def analyze(self, text: str, entities: list[str], nlp_artifacts: object = None) -> list[RecognizerResult]:
        results: list[RecognizerResult] = []
        try:
            for match in self._compiled.finditer(text, timeout=TENANT_MATCH_BUDGET_S):
                start, end = match.span()
                if start == end:
                    continue
                results.append(
                    RecognizerResult(
                        self._label,
                        start,
                        end,
                        _TENANT_SCORE,
                        analysis_explanation=AnalysisExplanation(self._name, _TENANT_SCORE, self._label),
                        recognition_metadata={
                            RecognizerResult.RECOGNIZER_NAME_KEY: self._name,
                            RecognizerResult.RECOGNIZER_IDENTIFIER_KEY: self.id,
                        },
                    )
                )
        except TimeoutError:
            raise _PatternTimedOutError(self._regex) from None
        return results


@lru_cache(maxsize=256)
def _tenant_recognizers(patterns: tuple[IdentifierPattern, ...]) -> tuple[_TenantRecognizer, ...]:
    """One recogniser per tenant pattern, cached; a regex that does not compile is left out."""
    recognizers: list[_TenantRecognizer] = []
    for each in patterns:
        try:
            compiled = compile_pattern(each.regex)
        except PatternError:
            continue
        recognizers.append(_TenantRecognizer(each, compiled))
    return tuple(recognizers)


def build_redactor(model_name: str, *, max_chars: int = MAX_CHARS) -> Redactor:
    """The process's redactor, built at start-up. Without the model it fails every call closed, never open."""
    try:
        analyzer = PresidioAnalyzer.load(model_name)
    except (AnalyzerUnavailableError, OSError) as exc:
        log.error("redaction_unavailable", model=model_name, **safe_exception_fields(exc))
        return Redactor(None, max_chars=max_chars)
    return Redactor(analyzer, max_chars=max_chars)


class TenantPatterns:
    """A tenant's active identifier patterns (tenant_identifier_patterns), read again after 60 s so that a
    newly approved pattern applies without a deploy (P6-S03-AC4).

    Each pattern is checked again here (pattern_safety.usable_at_load): one that bypassed the save check is
    left out and logged with its id, so it never runs on a patient's message.
    """

    TTL_S: Final = 60.0

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._cache: dict[uuid.UUID, tuple[float, tuple[IdentifierPattern, ...]]] = {}

    async def active(self, uow: UnitOfWork) -> tuple[IdentifierPattern, ...]:
        """The unit of work's tenant's patterns; row-level security limits the read to that tenant."""
        tenant_id = uow.context.tenant_id
        now = self._clock()
        cached = self._cache.get(tenant_id)
        if cached is not None and cached[0] > now:
            return cached[1]
        rows = await uow.session.execute(
            select(
                TenantIdentifierPattern.id,
                TenantIdentifierPattern.entity_label,
                TenantIdentifierPattern.regex,
                TenantIdentifierPattern.context_words,
            )
            .where(TenantIdentifierPattern.status == "active")
            .order_by(TenantIdentifierPattern.entity_label)
        )
        loaded = tuple(
            IdentifierPattern(label, regex, tuple(words), pattern_id=pattern_id)
            for pattern_id, label, regex, words in rows
        )
        # The check runs each pattern on long strings (bounded by the regex module's timeout): off the loop.
        patterns = await asyncio.to_thread(_usable, loaded)
        if refused := [str(each.pattern_id) for each in loaded if each not in patterns]:
            log.error("redaction.pattern_refused", tenant_id=str(tenant_id), pattern_ids=refused)
        self._cache[tenant_id] = (now + self.TTL_S, patterns)
        return patterns


def _usable(patterns: tuple[IdentifierPattern, ...]) -> tuple[IdentifierPattern, ...]:
    return tuple(each for each in patterns if usable_at_load(each.regex))
