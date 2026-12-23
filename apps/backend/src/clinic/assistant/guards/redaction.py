"""Identifiers become typed placeholders before any text reaches a model or a trace (P6-S03; backend LLD 9.8).

`apply_findings` turns the analyzer's findings into text such as "my phone is <PHONE_1>" and a vault that
maps each placeholder to its value. The vault stays on the server (in the conversation's state), so a tool
that needs the real value resolves the placeholder there and never takes a value from model output. An
Aadhaar number gets no vault entry: it becomes [AADHAAR] and is gone (NFR-PRIV-7).

`Redactor` fails closed. If the analyzer is missing, raises, or takes longer than 300 ms, or the text is
longer than the configured cap, it raises `RedactionFailedError`; the caller then makes no model call and
sends its fallback, and `redaction_failed` is counted per tenant (P6-S03-AC3). Its log lines carry entity
counts, error types and ids only, never text.

A thread running the analyzer cannot be stopped from outside: the await gives up after 300 ms, the thread
does not. So each tenant has at most PER_TENANT calls on the pool at once, and a call keeps its tenant's slot
until its thread really ends; one tenant's slow or hostile input can then only delay that tenant.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal, Protocol

import structlog
from opentelemetry import metrics

from clinic.shared.aadhaar import MARK
from clinic.shared.observability import safe_exception_fields

log = structlog.get_logger(__name__)

AADHAAR_MARK: Final = MARK
AADHAAR: Final = "IN_AADHAAR"
PERSON: Final = "PERSON"
# Short labels where Presidio's entity name is long; the others keep their name (<IN_PAN_1>, <ABHA_NUMBER_1>).
_LABELS: Final = MappingProxyType({"PHONE_NUMBER": "PHONE", "EMAIL_ADDRESS": "EMAIL"})
_PLACEHOLDER: Final = re.compile(r"<([A-Z][A-Z0-9_]{0,40})_([1-9][0-9]{0,3})>")

TIMEOUT_S: Final = 0.3  # backend LLD 9.8; the input guard's hard cap
# The default of REDACTION_MAX_CHARS: about what the analyzer finishes within the limit here (2,000
# characters took 0.1 to 0.4 s on this PC); longer text is refused unread and goes to a person.
MAX_CHARS: Final = 2_000
# The analyzer is CPU-bound and cannot be cancelled. Its own pool keeps a stuck call from taking threads that
# the rest of the process needs, and PER_TENANT keeps one tenant from taking the whole pool.
_THREADS: Final = 8
PER_TENANT: Final = 2

type FailureReason = Literal["unavailable", "too_long", "error", "timeout"]
type _Slots = dict[uuid.UUID, asyncio.Semaphore]


@dataclass(frozen=True, slots=True)
class Finding:
    """One identifier the analyzer found: its entity type, its span [start, end) in the text and its score."""

    entity: str
    start: int
    end: int
    score: float = 1.0


@dataclass(frozen=True, slots=True)
class IdentifierPattern:
    """A tenant's own identifier format, such as its UHID (tenant_identifier_patterns, status 'active').

    `pattern_id` is the row's id, for logs only: it takes no part in equality or the recogniser cache.
    """

    label: str
    regex: str
    context: tuple[str, ...] = ()
    pattern_id: uuid.UUID | None = field(default=None, compare=False)


class Analyzer(Protocol):
    """Finds identifiers in one text. Runs on a worker thread; must not touch the event loop."""

    def analyze(
        self, text: str, *, allow_names: bool, patterns: Sequence[IdentifierPattern] = ()
    ) -> Sequence[Finding]: ...


class TenantPatternTimeoutError(Exception):
    """A tenant pattern ran past its match budget; the analysis is abandoned, never finished without it."""

    def __init__(self, pattern_id: uuid.UUID | None) -> None:
        super().__init__("tenant identifier pattern ran past its budget")
        self.pattern_id = pattern_id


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
        max_chars: int = MAX_CHARS,
        failures: metrics.Counter | None = None,
    ) -> None:
        self._analyzer = analyzer
        self._timeout_s = timeout_s
        self._max_chars = max_chars
        self._pool = ThreadPoolExecutor(max_workers=_THREADS, thread_name_prefix="redaction")
        self._slots: _Slots = {}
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
        if len(text) > self._max_chars:
            raise self._failed("too_long", tenant_id)
        slots = self._slots.setdefault(tenant_id, asyncio.Semaphore(PER_TENANT))
        call: Future[Sequence[Finding]] | None = None
        try:
            async with asyncio.timeout(self._timeout_s):
                await slots.acquire()
                # No await between taking the slot and handing it to the call: the call gives it back.
                call = self._submit(slots, analyzer, text, allow_names, patterns)
                findings = await asyncio.wrap_future(call)
        except TimeoutError:
            if call is not None:
                call.cancel()  # still queued: it never runs; running: it keeps the slot until it ends
            self._timed_out(tenant_id, patterns, stage="analysis" if call is not None else "queued")
            raise self._failed("timeout", tenant_id) from None
        except TenantPatternTimeoutError as exc:
            self._timed_out(tenant_id, patterns, stage="tenant_pattern", pattern_id=exc.pattern_id)
            raise self._failed("timeout", tenant_id) from None
        except Exception as exc:
            raise self._failed("error", tenant_id, exc) from None
        redacted = apply_findings(text, findings, vault=vault)
        if redacted.counts:
            log.debug("text_redacted", entities=dict(redacted.counts))
        return redacted

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _submit(
        self,
        slots: asyncio.Semaphore,
        analyzer: Analyzer,
        text: str,
        allow_names: bool,
        patterns: Sequence[IdentifierPattern],
    ) -> Future[Sequence[Finding]]:
        loop = asyncio.get_running_loop()

        def give_back(_: Future[Sequence[Finding]]) -> None:
            if not loop.is_closed():
                loop.call_soon_threadsafe(slots.release)

        try:
            call = self._pool.submit(analyzer.analyze, text, allow_names=allow_names, patterns=patterns)
        except BaseException:
            slots.release()
            raise
        call.add_done_callback(give_back)
        return call

    def _timed_out(
        self,
        tenant_id: uuid.UUID,
        patterns: Sequence[IdentifierPattern],
        *,
        stage: str,
        pattern_id: uuid.UUID | None = None,
    ) -> None:
        ids = [pattern_id] if pattern_id is not None else [each.pattern_id for each in patterns]
        log.warning(
            "redaction.timeout",
            tenant_id=str(tenant_id),
            stage=stage,
            pattern_ids=[str(each) for each in ids if each is not None],
        )

    def _failed(
        self, reason: FailureReason, tenant_id: uuid.UUID, exc: Exception | None = None
    ) -> RedactionFailedError:
        self._failures.add(1, {"tenant_id": str(tenant_id), "reason": reason})
        details = safe_exception_fields(exc) if exc is not None else {}
        log.warning("redaction_failed", reason=reason, **details)
        return RedactionFailedError(reason)
