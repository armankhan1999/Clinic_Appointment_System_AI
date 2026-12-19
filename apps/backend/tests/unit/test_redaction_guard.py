"""P6-S03: placeholders from findings, the server-side vault, and failing closed (P6-S03-T01, T02; LLD 9.8).

The analyzer is the external boundary here: these tests give the wrapper findings, an error or a delay,
never a double of the wrapper itself. The Presidio recognisers are tested in test_presidio_recognisers.py.
"""

import asyncio
import threading
import uuid
from collections.abc import Sequence

import pytest
from opentelemetry.context import Context
from opentelemetry.metrics import Counter
from opentelemetry.util.types import Attributes
from structlog.testing import capture_logs

from clinic.assistant.guards.redaction import (
    AADHAAR_MARK,
    PER_TENANT,
    Finding,
    IdentifierPattern,
    RedactionFailedError,
    Redactor,
    TenantPatternTimeoutError,
    apply_findings,
)

TENANT = uuid.UUID("0190a5f2-0000-7000-8000-00000000000a")
MESSAGE = "My ABHA is 12-3456-7890-1234 and my phone is 9876543210"


class FixedAnalyzer:
    def __init__(self, *findings: Finding) -> None:
        self.findings = findings
        self.calls: list[tuple[str, bool]] = []
        self.patterns: tuple[IdentifierPattern, ...] = ()

    def analyze(
        self, text: str, *, allow_names: bool, patterns: Sequence[IdentifierPattern] = ()
    ) -> Sequence[Finding]:
        self.calls.append((text, allow_names))
        self.patterns = tuple(patterns)
        return self.findings


class BrokenAnalyzer:
    def analyze(
        self, text: str, *, allow_names: bool, patterns: Sequence[IdentifierPattern] = ()
    ) -> Sequence[Finding]:
        raise RuntimeError("model file missing: 9876543210")


class SlowAnalyzer:
    def __init__(self) -> None:
        self.release = threading.Event()

    def analyze(
        self, text: str, *, allow_names: bool, patterns: Sequence[IdentifierPattern] = ()
    ) -> Sequence[Finding]:
        self.release.wait(2)
        return ()


def _span(text: str, entity: str, value: str) -> Finding:
    start = text.index(value)
    return Finding(entity, start, start + len(value))


class RecordingCounter(Counter):
    """The instrument the metrics SDK would give; keeps what was added."""

    def __init__(self) -> None:
        self.added: list[tuple[dict[str, object], int]] = []

    def add(self, amount: int | float, attributes: Attributes = None, context: Context | None = None) -> None:
        self.added.append((dict(attributes or {}), int(amount)))


def test_typed_placeholders_replace_identifiers_and_the_vault_keeps_the_values() -> None:
    """P6-S03-AC1: the model receives <ABHA_NUMBER_1> and <PHONE_1>; the values stay on the server."""
    redacted = apply_findings(
        MESSAGE,
        [_span(MESSAGE, "ABHA_NUMBER", "12-3456-7890-1234"), _span(MESSAGE, "PHONE_NUMBER", "9876543210")],
    )

    assert redacted.text == "My ABHA is <ABHA_NUMBER_1> and my phone is <PHONE_1>"
    assert redacted.resolve("<PHONE_1>") == "9876543210"
    assert redacted.resolve("<ABHA_NUMBER_1>") == "12-3456-7890-1234"
    assert redacted.counts == {"ABHA_NUMBER": 1, "PHONE_NUMBER": 1}


def test_a_placeholder_the_model_made_up_resolves_to_nothing() -> None:
    redacted = apply_findings(MESSAGE, [_span(MESSAGE, "PHONE_NUMBER", "9876543210")])

    assert redacted.resolve("<PHONE_2>") is None
    assert redacted.resolve("9876543210") is None


def test_the_same_value_keeps_one_placeholder_and_a_second_value_gets_the_next_number() -> None:
    text = "call 9876543210 or 9876543210, else 9123456780"
    first = text.index("9876543210")
    second = text.index("9876543210", first + 1)
    third = text.index("9123456780")
    redacted = apply_findings(
        text,
        [
            Finding("PHONE_NUMBER", first, first + 10),
            Finding("PHONE_NUMBER", second, second + 10),
            Finding("PHONE_NUMBER", third, third + 10),
        ],
    )

    assert redacted.text == "call <PHONE_1> or <PHONE_1>, else <PHONE_2>"


def test_an_aadhaar_number_is_scrubbed_with_no_vault_entry() -> None:
    """P6-S03-AC5: an Aadhaar number is never kept, not even server side."""
    text = "aadhaar 2345 6789 0124 please"
    redacted = apply_findings(text, [_span(text, "IN_AADHAAR", "2345 6789 0124")])

    assert redacted.text == f"aadhaar {AADHAAR_MARK} please"
    assert "2345 6789 0124" not in repr(redacted)
    assert dict(redacted.vault) == {}


def test_overlapping_findings_keep_the_longest_span() -> None:
    """An ABHA number contains a 12-digit run that the weak Aadhaar pattern can also match."""
    inner = MESSAGE.index("3456-7890-1234")
    redacted = apply_findings(
        MESSAGE,
        [Finding("IN_AADHAAR", inner, inner + 14), _span(MESSAGE, "ABHA_NUMBER", "12-3456-7890-1234")],
    )

    assert redacted.text.startswith("My ABHA is <ABHA_NUMBER_1> and")


def test_restore_puts_values_back_only_for_placeholders_in_the_vault() -> None:
    redacted = apply_findings(MESSAGE, [_span(MESSAGE, "PHONE_NUMBER", "9876543210")])

    assert (
        redacted.restore("We will call <PHONE_1>, not <PHONE_9>.")
        == "We will call 9876543210, not <PHONE_9>."
    )


def test_a_reply_that_carries_a_vault_value_is_a_leak() -> None:
    redacted = apply_findings(MESSAGE, [_span(MESSAGE, "PHONE_NUMBER", "9876543210")])

    assert redacted.leaks("Your number 9876543210 is saved")
    assert not redacted.leaks("Your number <PHONE_1> is saved")


def test_the_vault_never_shows_its_values_in_a_repr() -> None:
    redacted = apply_findings(MESSAGE, [_span(MESSAGE, "PHONE_NUMBER", "9876543210")])

    assert "9876543210" not in repr(redacted)


async def test_the_wrapper_returns_the_redacted_text() -> None:
    analyzer = FixedAnalyzer(_span(MESSAGE, "PHONE_NUMBER", "9876543210"))
    redactor = Redactor(analyzer)

    redacted = await redactor.redact(MESSAGE, tenant_id=TENANT)

    assert "<PHONE_1>" in redacted.text
    assert analyzer.calls == [(MESSAGE, False)]


async def test_an_analyzer_error_fails_closed_and_is_counted_without_its_text() -> None:
    """P6-S03-AC3: no model call can follow, and `redaction_failed` is counted per tenant."""
    failed = RecordingCounter()
    redactor = Redactor(BrokenAnalyzer(), failures=failed)

    with pytest.raises(RedactionFailedError) as raised:
        await redactor.redact(MESSAGE, tenant_id=TENANT)

    assert "9876543210" not in str(raised.value)
    assert raised.value.__cause__ is None
    assert failed.added == [({"tenant_id": str(TENANT), "reason": "error"}, 1)]


async def test_an_analyzer_slower_than_300_ms_fails_closed() -> None:
    failed = RecordingCounter()
    slow = SlowAnalyzer()
    redactor = Redactor(slow, failures=failed)
    started = asyncio.get_running_loop().time()

    try:
        with pytest.raises(RedactionFailedError):
            await redactor.redact(MESSAGE, tenant_id=TENANT)
    finally:
        slow.release.set()

    assert asyncio.get_running_loop().time() - started < 1.0
    assert failed.added == [({"tenant_id": str(TENANT), "reason": "timeout"}, 1)]


async def test_without_an_analyzer_every_call_fails_closed() -> None:
    """Until the spaCy model loads, the new AI paths make no model call at all."""
    failed = RecordingCounter()
    redactor = Redactor(None, failures=failed)

    with pytest.raises(RedactionFailedError):
        await redactor.redact(MESSAGE, tenant_id=TENANT)

    assert not redactor.available
    assert failed.added == [({"tenant_id": str(TENANT), "reason": "unavailable"}, 1)]


async def test_names_are_kept_only_when_the_flow_allows_them() -> None:
    analyzer = FixedAnalyzer()
    redactor = Redactor(analyzer)

    await redactor.redact("Asha", tenant_id=TENANT, allow_names=True)

    assert analyzer.calls == [("Asha", True)]


async def test_the_tenant_patterns_reach_the_analyzer() -> None:
    analyzer = FixedAnalyzer()
    uhid = IdentifierPattern("UHID", r"\bAPL\d{8}\b")

    await Redactor(analyzer).redact("APL12345678", tenant_id=TENANT, patterns=[uhid])

    assert analyzer.patterns == (uhid,)


async def test_text_longer_than_the_limit_is_refused_before_analysis() -> None:
    """The cap comes from settings (REDACTION_MAX_CHARS): longer text would hold a thread for seconds."""
    analyzer = FixedAnalyzer()
    failed = RecordingCounter()
    redactor = Redactor(analyzer, max_chars=500, failures=failed)

    await redactor.redact("x" * 500, tenant_id=TENANT)
    with pytest.raises(RedactionFailedError) as raised:
        await redactor.redact("x" * 501, tenant_id=TENANT)

    assert raised.value.reason == "too_long"
    assert analyzer.calls == [("x" * 500, False)]


class HangingAnalyzer:
    """Hangs on texts that start with "hang" until released; answers anything else at once."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.hung = 0
        self._lock = threading.Lock()

    def analyze(
        self, text: str, *, allow_names: bool, patterns: Sequence[IdentifierPattern] = ()
    ) -> Sequence[Finding]:
        if text.startswith("hang"):
            with self._lock:
                self.hung += 1
            self.release.wait(5)
        return ()


async def test_one_tenants_hung_analysis_does_not_delay_another_tenants_redaction() -> None:
    """Security review, 20 Dec: tenant A's stuck calls hold at most its own slots, never the whole pool."""
    other = uuid.UUID("0190a5f2-0000-7000-8000-00000000000b")
    analyzer = HangingAnalyzer()
    failed = RecordingCounter()
    redactor = Redactor(analyzer, failures=failed)
    try:
        stuck = await asyncio.gather(
            *(redactor.redact(f"hang {n}", tenant_id=TENANT) for n in range(12)), return_exceptions=True
        )
        started = asyncio.get_running_loop().time()

        redacted = await redactor.redact("my phone is 9876543210", tenant_id=other)

        assert asyncio.get_running_loop().time() - started < 0.2
        assert redacted.text == "my phone is 9876543210"
        assert all(isinstance(each, RedactionFailedError) and each.reason == "timeout" for each in stuck)
        assert analyzer.hung == PER_TENANT  # a call that timed out keeps its slot until its thread ends
        assert {str(attributes["tenant_id"]) for attributes, _ in failed.added} == {str(TENANT)}
    finally:
        analyzer.release.set()
        redactor.close()


class TimingOutPatternAnalyzer:
    def analyze(
        self, text: str, *, allow_names: bool, patterns: Sequence[IdentifierPattern] = ()
    ) -> Sequence[Finding]:
        raise TenantPatternTimeoutError(patterns[0].pattern_id)


async def test_a_tenant_pattern_that_runs_too_long_fails_closed_and_names_the_pattern() -> None:
    failed = RecordingCounter()
    pattern_id = uuid.UUID("0190a5f2-0000-7000-8000-0000000000ee")
    evil = IdentifierPattern("EVIL", r"(a|aa)+$", pattern_id=pattern_id)
    redactor = Redactor(TimingOutPatternAnalyzer(), failures=failed)

    with capture_logs() as logs, pytest.raises(RedactionFailedError) as raised:
        await redactor.redact("a" * 400 + "!", tenant_id=TENANT, patterns=[evil])

    assert raised.value.reason == "timeout"
    assert failed.added == [({"tenant_id": str(TENANT), "reason": "timeout"}, 1)]
    timeout = next(each for each in logs if each["event"] == "redaction.timeout")
    assert timeout["tenant_id"] == str(TENANT)
    assert timeout["pattern_ids"] == [str(pattern_id)]
    assert "aaaa" not in str(logs)


def test_a_pattern_id_does_not_change_which_pattern_it_is() -> None:
    """The id is for logs; two loads of one pattern compare equal and share the compiled recogniser."""
    first = IdentifierPattern("UHID", r"\bAPL\d{8}\b", pattern_id=uuid.uuid4())

    assert first == IdentifierPattern("UHID", r"\bAPL\d{8}\b")


def test_a_later_turn_keeps_the_conversation_placeholders() -> None:
    """The vault lives in the conversation's state, so a value keeps its placeholder from turn to turn."""
    first = apply_findings(MESSAGE, [_span(MESSAGE, "PHONE_NUMBER", "9876543210")])
    text = "also 9876543210 and 9123456780"
    later = apply_findings(
        text,
        [_span(text, "PHONE_NUMBER", "9876543210"), _span(text, "PHONE_NUMBER", "9123456780")],
        vault=first.vault,
    )

    assert later.text == "also <PHONE_1> and <PHONE_2>"
    assert later.resolve("<PHONE_2>") == "9123456780"
