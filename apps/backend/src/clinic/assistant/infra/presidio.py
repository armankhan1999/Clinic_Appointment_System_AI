"""The Presidio analyzer behind the redaction guard (P6-S03-T01; backend LLD 9.8 "Recognisers").

Presidio 2.2.366's India recognisers are off by default; this registry enables them. It ships no ABHA, UHID or
date-of-birth recogniser, so those are ours. Names come from the spaCy model named by REDACTION_SPACY_MODEL,
which must be installed as a package: the analyzer never downloads one at run time.

The patterns cover English, Hindi and romanised Hindi messages; the labelled set in
tests/unit/test_presidio_recognisers.py holds each entity type to recall 0.95 and precision 0.90 (NFR-PRIV-6).
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Final

import spacy.util
import structlog
from presidio_analyzer import AnalyzerEngine, EntityRecognizer, Pattern, PatternRecognizer, RecognizerRegistry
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

from clinic.assistant.guards.redaction import AADHAAR, PERSON, Finding, IdentifierPattern, Redactor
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
        tenant = _tenant_recognizers(tuple(patterns))
        entities = [*_ENTITIES, *(each.supported_entities[0] for each in tenant)]
        if not allow_names:
            entities.append(PERSON)
        results = self._engine.analyze(
            text=text, language=LANGUAGE, entities=entities, ad_hoc_recognizers=list(tenant) or None
        )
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


@lru_cache(maxsize=256)
def _tenant_recognizers(patterns: tuple[IdentifierPattern, ...]) -> tuple[PatternRecognizer, ...]:
    """One recogniser per tenant pattern, cached; a regex that does not compile is left out."""
    recognizers: list[PatternRecognizer] = []
    for each in patterns:
        try:
            re.compile(each.regex)
        except re.error:
            continue
        label = placeholder_label(each.label)
        recognizers.append(
            PatternRecognizer(
                supported_entity=label,
                name=f"Tenant{label}",
                patterns=[Pattern(label, each.regex, _TENANT_SCORE)],
                context=list(each.context),
            )
        )
    return tuple(recognizers)


def build_redactor(model_name: str) -> Redactor:
    """The process's redactor, built at start-up. Without the model it fails every call closed, never open."""
    try:
        analyzer = PresidioAnalyzer.load(model_name)
    except (AnalyzerUnavailableError, OSError) as exc:
        log.error("redaction_unavailable", model=model_name, **safe_exception_fields(exc))
        return Redactor(None)
    return Redactor(analyzer)


class TenantPatterns:
    """A tenant's active identifier patterns (tenant_identifier_patterns), read again after 60 s so that a
    newly approved pattern applies without a deploy (P6-S03-AC4)."""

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
                TenantIdentifierPattern.entity_label,
                TenantIdentifierPattern.regex,
                TenantIdentifierPattern.context_words,
            )
            .where(TenantIdentifierPattern.status == "active")
            .order_by(TenantIdentifierPattern.entity_label)
        )
        patterns = tuple(IdentifierPattern(label, regex, tuple(words)) for label, regex, words in rows)
        self._cache[tenant_id] = (now + self.TTL_S, patterns)
        return patterns
