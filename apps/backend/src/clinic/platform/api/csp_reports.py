"""Counts Content-Security-Policy violation reports by directive and page (P8-S01-AC2; backend LLD 7.4).

Anyone can post here, so a report is untrusted text. It picks a directive and a page from the two fixed lists
below and is then dropped: its URLs can hold link tokens and phone numbers, and free text would let a caller
create any number of labels and log lines.

Browsers send one of two formats (CSP Level 3, 5.3 and 5.5; Reporting API): `application/csp-report`, one
violation per request, for `report-uri`; and `application/reports+json`, a list of reports of any type, for
`report-to`.
"""

import asyncio
from collections import Counter
from collections.abc import Iterable
from contextvars import Context
from typing import Annotated, Any, Final, Literal
from urllib.parse import urlsplit

import structlog
from fastapi import APIRouter, Query, Request
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    TypeAdapter,
    ValidationError,
)

from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import NoQuery
from clinic.shared.api.validation import rejected_fields, union_tag
from clinic.shared.errors import PayloadTooLargeError, UnsupportedMediaTypeError, ValidationProblem

log = structlog.get_logger(__name__)

# Chromium 156 sent the 16 violations of one page as one batch of 13.4 KB (measured 16 Dec 2026).
MAX_BODY_BYTES: Final = 64 * 1024
MAX_REPORTS: Final = 100
LOG_INTERVAL_SECONDS: Final = 60.0
MAX_LOGGED_LABELS: Final = 50

OTHER: Final = "other"
# CSP Level 3 (W3C working draft, 8 Dec 2026), without the two that only say where reports go.
DIRECTIVES: Final = frozenset(
    {
        "base-uri", "child-src", "connect-src", "default-src", "font-src", "form-action", "frame-ancestors",
        "frame-src", "img-src", "manifest-src", "media-src", "object-src", "sandbox", "script-src",
        "script-src-attr", "script-src-elem", "style-src", "style-src-attr", "style-src-elem", "webrtc",
        "worker-src",
    }
)  # fmt: skip
# The patient app's routes (frontend LLD 12.6), which also exist under a language, for example /hi/doctors.
PAGES: Final = (
    "/", "/doctors", "/doctors/[slug]", "/book", "/appointments", "/chat", "/login", "/family",
    "/family/claim", "/abha", "/scan/[facility]", "/q/[token]", "/d/[token]", "/pay/[id]", "/visit/[id]",
    "/upload/[token]", "/check-in/[token]", "/feedback/[token]", "/complaints/new", "/complaints/procedure",
    "/referral/[partnerToken]", "/consent", "/rights", "/verify/[code]", "/embed/book", "/embed/chat",
    "/privacy",
)  # fmt: skip


def _segments(path: str) -> tuple[str, ...]:
    return tuple(part for part in path.split("/") if part)


_ROUTES: Final = {page: _segments(page) for page in PAGES}


def _page_of(segments: tuple[str, ...]) -> str | None:
    for page, route in _ROUTES.items():
        if len(route) == len(segments) and all(
            own.startswith("[") or own == given for own, given in zip(route, segments, strict=True)
        ):
            return page
    return None


def page_label(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:  # for example a broken IPv6 address
        return OTHER
    if parts.scheme not in ("http", "https"):
        return OTHER
    segments = _segments(parts.path)
    page = _page_of(segments)
    if page is None and segments and len(segments[0]) == 2:
        page = _page_of(segments[1:])
    return page or OTHER


def directive_label(value: str) -> str:
    """Browsers before CSP Level 3 send the directive with its sources: `script-src 'self'`."""
    name, *_ = value.lower().split(maxsplit=1) or [""]
    return name if name in DIRECTIVES else OTHER


class CspViolations:
    """Counts in memory and writes one log line per interval, however many reports arrive.

    P5-S01-T02 brings the metrics pipeline; until then the line is the only trace of a violation. Each
    process counts for itself.
    """

    def __init__(self) -> None:
        self._counts: Counter[tuple[str, str]] = Counter()
        self._timer: asyncio.TimerHandle | None = None

    def add(self, violations: Iterable[tuple[str, str]]) -> None:
        """`violations` are (directive label, page label) pairs."""
        self._counts.update(violations)
        if self._counts and self._timer is None:
            # An empty context: the line would otherwise carry the request id of the first report.
            self._timer = asyncio.get_running_loop().call_later(
                LOG_INTERVAL_SECONDS, self.flush, context=Context()
            )

    def flush(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self._counts:
            return
        counts, self._counts = self._counts, Counter()
        log.warning(
            "csp_violations",
            total=counts.total(),
            violations=[
                {"directive": directive, "page": page, "count": count}
                for (directive, page), count in counts.most_common(MAX_LOGGED_LABELS)
            ],
            more_labels=max(0, len(counts) - MAX_LOGGED_LABELS),
        )


class _BrowserModel(BaseModel):
    """Members we do not read are ignored: each browser adds its own."""

    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class _Violation(_BrowserModel):
    page_url: str = Field(validation_alias=AliasChoices("document-uri", "documentURL"))
    directive: str = Field(
        validation_alias=AliasChoices("effective-directive", "violated-directive", "effectiveDirective")
    )

    @property
    def labels(self) -> tuple[str, str]:
        return directive_label(self.directive), page_label(self.page_url)


class _SingleReport(_BrowserModel):
    # WebKit 27 sends a `report-to` report alone and with this content type, so in `body` (measured).
    report: _Violation = Field(validation_alias=AliasChoices("csp-report", "body"))


class _ViolationReport(_BrowserModel):
    type: Literal["csp-violation"]
    body: _Violation


class _OtherReport(_BrowserModel):
    """Another type of report, such as a deprecation: accepted, so the browser does not retry; not counted."""

    type: str


def _report_tag(value: Any) -> str:
    violation = isinstance(value, dict) and value.get("type") == "csp-violation"
    return union_tag("violation") if violation else union_tag("other")


type _Report = Annotated[
    Annotated[_ViolationReport, Tag(union_tag("violation"))]
    | Annotated[_OtherReport, Tag(union_tag("other"))],
    Discriminator(_report_tag),
]
_SINGLE: Final = TypeAdapter(_SingleReport)
_BATCH: Final[TypeAdapter[list[_Report]]] = TypeAdapter(
    Annotated[list[_Report], Field(max_length=MAX_REPORTS)]
)


def _violations(media_type: str, body: bytes) -> list[_Violation]:
    if media_type == "application/csp-report":
        return [_SINGLE.validate_json(body).report]
    return [each.body for each in _BATCH.validate_json(body) if isinstance(each, _ViolationReport)]


async def _read_capped(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise PayloadTooLargeError(f"A report can have at most {MAX_BODY_BYTES} bytes.")
    return bytes(body)


# Not a StrictRoute: the body is the browser's format, not our contract (NOT_STRICT_ROUTES in
# tests/unit/test_request_route_table.py).
router = APIRouter()


@router.post("/csp-reports", status_code=204)
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="P")
async def receive_csp_reports(request: Request, _query: Annotated[NoQuery, Query()]) -> None:
    """The same answer on every host: the tenant is not looked up, so it cannot be learned here."""
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type not in ("application/csp-report", "application/reports+json"):
        raise UnsupportedMediaTypeError("Send application/csp-report or application/reports+json.")
    body = await _read_capped(request)
    try:
        violations = _violations(media_type, body)
    except ValidationError as exc:
        found = exc.errors(include_url=False, include_input=False)
        rejected = rejected_fields([{**error, "loc": ("body", *error["loc"])} for error in found])
        raise ValidationProblem(
            "This is not a Content-Security-Policy report.", [field.problem for field in rejected]
        ) from None
    request.app.state.services.violations.add(violation.labels for violation in violations)
