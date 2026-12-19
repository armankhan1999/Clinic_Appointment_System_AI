"""Identifiers become typed placeholders before any text reaches a model or a trace (P6-S03; backend LLD 9.8).

`apply_findings` turns the analyzer's findings into text such as "my phone is <PHONE_1>" and a vault that
maps each placeholder to its value. The vault stays on the server (in the conversation's state), so a tool
that needs the real value resolves the placeholder there and never takes a value from model output. An
Aadhaar number gets no vault entry: it becomes [AADHAAR] and is gone (NFR-PRIV-7).

`Redactor` fails closed. If the analyzer is missing, raises, or takes longer than 300 ms, it raises
`RedactionFailedError`; the caller then makes no model call and sends its fallback, and `redaction_failed` is
counted per tenant (P6-S03-AC3). Its log lines carry entity counts and error types only, never text.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal, Protocol

import structlog
from opentelemetry import metrics

from clinic.shared.observability import safe_exception_fields

log = structlog.get_logger(__name__)

AADHAAR_MARK: Final = "[AADHAAR]"
AADHAAR: Final = "IN_AADHAAR"
PERSON: Final = "PERSON"
# Short labels where Presidio's entity name is long; the others keep their name (<IN_PAN_1>, <ABHA_NUMBER_1>).
_LABELS: Final = MappingProxyType({"PHONE_NUMBER": "PHONE", "EMAIL_ADDRESS": "EMAIL"})
_PLACEHOLDER: Final = re.compile(r"<([A-Z][A-Z0-9_]{0,40})_([1-9][0-9]{0,3})>")

TIMEOUT_S: Final = 0.3  # backend LLD 9.8; the input guard's hard cap
# Longer than any one message a channel delivers (WhatsApp: 4,096 characters); longer text is refused unread.
MAX_CHARS: Final = 20_000
# The analyzer is CPU-bound and cannot be cancelled. Its own small pool keeps a stuck call from taking threads
# that the rest of the process needs; a call that waits for a free thread past the limit fails closed.
_THREADS: Final = 4

type FailureReason = Literal["unavailable", "too_long", "error", "timeout"]


@dataclass(frozen=True, slots=True)
class Finding:
    """One identifier the analyzer found: its entity type, its span [start, end) in the text and its score."""

    entity: str
    start: int
    end: int
    score: float = 1.0


@dataclass(frozen=True, slots=True)
class IdentifierPattern:
    """A tenant's own identifier format, such as its UHID (tenant_identifier_patterns, status 'active')."""

    label: str
    regex: str
    context: tuple[str, ...] = ()


class Analyzer(Protocol):
    """Finds identifiers in one text. Runs on a worker thread; must not touch the event loop."""

    def analyze(
        self, text: str, *, allow_names: bool, patterns: Sequence[IdentifierPattern] = ()
    ) -> Sequence[Finding]: ...


class RedactionFailedError(Exception):
    """Redaction did not finish: no model call may follow. Carries the reason, never the text."""

    def __init__(self, reason: FailureReason) -> None:
        super().__init__(f"redaction failed: {reason}")
        self.reason: FailureReason = reason


@dataclass(frozen=True, slots=True)
class Redacted:
    """Redacted text and the vault that turns its placeholders back into values, server side only."""

    text: str
    vault: Mapping[str, str] = field(repr=False)
    counts: Mapping[str, int]

    def resolve(self, placeholder: str) -> str | None:
        """The value behind a placeholder this redaction made, or None for anything else."""
        return self.vault.get(placeholder)

    def restore(self, text: str) -> str:
        """Puts values back for the vault's placeholders, for targets allowed to show them (LLD 9.8, 4)."""
        return _PLACEHOLDER.sub(lambda match: self.vault.get(match[0], match[0]), text)

    def leaks(self, text: str) -> bool:
        """Whether `text` carries a value from the vault, which a model's output must never do."""
        return any(value in text for value in self.vault.values())


def apply_findings(
    text: str, findings: Iterable[Finding], *, vault: Mapping[str, str] | None = None
) -> Redacted:
    """Replaces each finding with a typed placeholder, continuing the numbering of an earlier turn's vault.

    Overlapping findings keep the longest span (an ABHA number holds a 12-digit run that also looks like an
    Aadhaar number). The same value always gets the same placeholder.
    """
    chosen = resolve_overlaps(findings, len(text))
    entries = dict(vault or {})
    by_value = {value: placeholder for placeholder, value in entries.items()}
    counts: dict[str, int] = {}
    parts: list[str] = []
    cursor = 0
    for finding in chosen:
        value = text[finding.start : finding.end]
        parts.append(text[cursor : finding.start])
        counts[finding.entity] = counts.get(finding.entity, 0) + 1
        if finding.entity == AADHAAR:
            parts.append(AADHAAR_MARK)
        else:
            placeholder = by_value.get(value) or _next_placeholder(entries, _label(finding.entity))
            entries[placeholder] = value
            by_value[value] = placeholder
            parts.append(placeholder)
        cursor = finding.end
    parts.append(text[cursor:])
    return Redacted("".join(parts), MappingProxyType(entries), MappingProxyType(counts))


def resolve_overlaps(findings: Iterable[Finding], length: int) -> list[Finding]:
    """The findings to replace, in text order: the longest of overlapping spans, then the higher score."""
    valid = [each for each in findings if 0 <= each.start < each.end <= length]
    kept: list[Finding] = []
    for each in sorted(valid, key=lambda f: (-(f.end - f.start), -f.score, f.start)):
        if all(each.end <= other.start or each.start >= other.end for other in kept):
            kept.append(each)
    return sorted(kept, key=lambda f: f.start)


def _label(entity: str) -> str:
    return _LABELS.get(entity, entity)


def _next_placeholder(entries: Mapping[str, str], label: str) -> str:
    used = [int(match[2]) for key in entries if (match := _PLACEHOLDER.fullmatch(key)) and match[1] == label]
    return f"<{label}_{max(used, default=0) + 1}>"


class Redactor:
    """The fail-closed wrapper every new AI path calls before a model sees any text (P6-S03-T02).

    `analyzer=None` means the analyzer could not be built (no spaCy model installed): every call then fails
    closed, so a missing model can never let raw text through.
    """

    def __init__(
        self,
        analyzer: Analyzer | None,
        *,
        timeout_s: float = TIMEOUT_S,
        failures: metrics.Counter | None = None,
    ) -> None:
        self._analyzer = analyzer
        self._timeout_s = timeout_s
        self._pool = ThreadPoolExecutor(max_workers=_THREADS, thread_name_prefix="redaction")
        # Exported once an OpenTelemetry SDK is configured (P5-S01-T02); until then adding does nothing.
        self._failures = failures or metrics.get_meter(__name__).create_counter(
            "redaction_failed", unit="{call}", description="Texts that no model call could follow"
        )

    @property
    def available(self) -> bool:
        return self._analyzer is not None

    async def redact(
        self,
        text: str,
        *,
        tenant_id: uuid.UUID,
        allow_names: bool = False,
        patterns: Sequence[IdentifierPattern] = (),
        vault: Mapping[str, str] | None = None,
    ) -> Redacted:
        """Redacts `text`, or raises RedactionFailedError.

        `allow_names` only for the flows LLD 9.8 lists; `patterns` are the tenant's active identifier formats.
        """
        analyzer = self._analyzer
        if analyzer is None:
            raise self._failed("unavailable", tenant_id)
        if len(text) > MAX_CHARS:
            raise self._failed("too_long", tenant_id)
        loop = asyncio.get_running_loop()
        call = loop.run_in_executor(
            self._pool, lambda: analyzer.analyze(text, allow_names=allow_names, patterns=patterns)
        )
        try:
            async with asyncio.timeout(self._timeout_s):
                findings = await call
        except TimeoutError:
            raise self._failed("timeout", tenant_id) from None
        except Exception as exc:
            raise self._failed("error", tenant_id, exc) from None
        redacted = apply_findings(text, findings, vault=vault)
        if redacted.counts:
            log.debug("text_redacted", entities=dict(redacted.counts))
        return redacted

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _failed(
        self, reason: FailureReason, tenant_id: uuid.UUID, exc: Exception | None = None
    ) -> RedactionFailedError:
        self._failures.add(1, {"tenant_id": str(tenant_id), "reason": reason})
        details = safe_exception_fields(exc) if exc is not None else {}
        log.warning("redaction_failed", reason=reason, **details)
        return RedactionFailedError(reason)
