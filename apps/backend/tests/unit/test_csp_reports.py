"""POST /api/patient/v1/csp-reports (P8-S01-T02; P8-S01-AC2; backend LLD 7.4).

Anyone on the internet can post here, so a report is hostile text: it may only pick a label from two fixed
sets. The browser payloads below were captured on 16 Dec 2026 from Chromium 156, Firefox 146 and WebKit 27.2
on a page that broke the patient app's policy (frontend LLD 12.2); only hosts and the policy are shortened.
"""

import asyncio
import html
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from clinic.platform.api import csp_reports
from clinic.platform.api.csp_reports import (
    DIRECTIVES,
    MAX_BODY_BYTES,
    MAX_REPORTS,
    PAGES,
    CspViolations,
    directive_label,
    page_label,
)
from clinic.shared.observability import bind_request_id, configure_logging

from .test_patient_api import events, full_app, patient_app

FE_LLD_12_6 = Path(__file__).resolve().parents[4] / "phase 2/source/lld/frontend/part-03.html"
URL = "/api/patient/v1/csp-reports"
PAGE = "https://book.sunrise.example/d/Sup3rSecretToken?phone=9876543210"
LEGACY = "application/csp-report"
REPORTS = "application/reports+json"


def chromium_legacy(page: str = PAGE, directive: str = "img-src") -> dict[str, Any]:
    return {
        "csp-report": {
            "document-uri": page, "referrer": "", "violated-directive": directive,
            "effective-directive": directive, "original-policy": "default-src 'self'; report-uri /r",
            "disposition": "enforce", "blocked-uri": "https://evil0.example/x.png", "line-number": 1,
            "column-number": 527, "source-file": "https://book.sunrise.example/d/Sup3rSecretToken",
            "status-code": 200, "script-sample": "",
        }
    }  # fmt: skip


WEBKIT = {
    "type": "csp-violation",
    "url": PAGE,
    "csp-report": {
        "document-uri": PAGE, "referrer": "", "violated-directive": "img-src",
        "effective-directive": "img-src", "original-policy": "default-src 'self'; report-uri /r",
        "blocked-uri": "https://evil0.example/x.png", "status-code": 0,
    },
}  # fmt: skip
# WebKit's answer to `report-to`: one Reporting API report, but with the content type of the older format.
WEBKIT_REPORT_TO = {
    "type": "csp-violation",
    "url": PAGE,
    "body": {
        "documentURL": PAGE, "disposition": "enforce", "referrer": "", "effectiveDirective": "img-src",
        "blockedURL": "https://evil0.example:443/x.png", "statusCode": 200, "sample": "",
        "originalPolicy": "default-src 'self'; report-to csp",
    },
}  # fmt: skip
FIREFOX = {
    "csp-report": {
        "blocked-uri": "https://frame.example", "column-number": 1, "disposition": "enforce",
        "document-uri": PAGE, "effective-directive": "frame-src",
        "original-policy": "default-src 'self'; report-uri https://book.sunrise.example/r", "referrer": "",
        "status-code": 0, "violated-directive": "frame-src",
    }
}  # fmt: skip


def chromium_report(page: str = PAGE, directive: str = "img-src") -> dict[str, Any]:
    return {
        "age": 3,
        "body": {
            "blockedURL": "https://evil0.example/x.png", "columnNumber": 527, "disposition": "enforce",
            "documentURL": page, "effectiveDirective": directive, "lineNumber": 1,
            "originalPolicy": "default-src 'self'; report-to csp", "referrer": "", "sample": "",
            "sourceFile": "https://book.sunrise.example/d/Sup3rSecretToken", "statusCode": 200,
        },
        "type": "csp-violation",
        "url": page,
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/156.0.0.0",
    }  # fmt: skip


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    app = full_app()  # fails the test when a database session is opened
    yield app
    violations_of(app).flush()  # stops the timer of a test that did not


def violations_of(app: FastAPI) -> CspViolations:
    violations: CspViolations = patient_app(app).state.services.violations
    return violations


async def post(
    app: FastAPI,
    body: Any,
    media_type: str | None = LEGACY,
    *,
    host: str = "book.sunrise.example",
    **options: Any,
) -> httpx.Response:
    content = body if isinstance(body, bytes) or hasattr(body, "__aiter__") else json.dumps(body).encode()
    headers = {"Host": host} | ({"Content-Type": media_type} if media_type is not None else {})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        return await client.post(URL, content=content, headers=headers, **options)


def counted(app: FastAPI, capsys: pytest.CaptureFixture[str]) -> list[tuple[str, str, int]]:
    """What the one log line of this minute says: (directive, page, count)."""
    violations_of(app).flush()
    lines = events(capsys.readouterr().out, "csp_violations")
    return [(v["directive"], v["page"], v["count"]) for line in lines for v in line["violations"]]


@pytest.fixture(autouse=True)
def _json_logs(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")


# --- the two formats ---


@pytest.mark.parametrize(
    ("media_type", "body", "expected"),
    [
        (LEGACY, chromium_legacy(), [("img-src", "/d/[token]", 1)]),
        (LEGACY, WEBKIT, [("img-src", "/d/[token]", 1)]),
        (LEGACY, WEBKIT_REPORT_TO, [("img-src", "/d/[token]", 1)]),
        (LEGACY, FIREFOX, [("frame-src", "/d/[token]", 1)]),
        ("Application/CSP-Report; charset=utf-8", chromium_legacy(), [("img-src", "/d/[token]", 1)]),
        (
            LEGACY,
            {
                "csp-report": {
                    "document-uri": PAGE,
                    "violated-directive": "script-src 'self' https://cdn.example",
                }
            },
            [("script-src", "/d/[token]", 1)],
        ),
        (
            REPORTS,
            [
                chromium_report(),
                chromium_report(directive="script-src-elem"),
                chromium_report(),
                {"age": 1, "type": "deprecation", "url": PAGE, "user_agent": "x", "body": {"id": "unload"}},
                {"age": 1, "type": "csp-hash", "url": PAGE, "user_agent": "x", "body": None},
            ],
            [("img-src", "/d/[token]", 2), ("script-src-elem", "/d/[token]", 1)],
        ),
        (REPORTS, [], []),
    ],
)
async def test_ac2_every_browser_format_is_counted_by_directive_and_page(
    app: FastAPI, capsys: pytest.CaptureFixture[str], media_type: str, body: Any, expected: list[Any]
) -> None:
    response = await post(app, body, media_type)
    assert (response.status_code, response.content) == (204, b"")
    assert counted(app, capsys) == expected


async def test_every_host_gets_the_same_answer_and_no_database_is_read(
    app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    """The answer says nothing about which hosts are tenants, and `full_app()` fails on a session."""
    for host in ("book.sunrise.example", "evil.example", "not_a_host"):
        assert (await post(app, chromium_legacy(), host=host)).status_code == 204
    assert counted(app, capsys) == [("img-src", "/d/[token]", 3)]


# --- what is refused, before anything is counted ---


async def chunks(size: int) -> AsyncIterator[bytes]:
    for _ in range(size // 1024):
        yield b" " * 1024


@pytest.mark.parametrize(
    ("media_type", "body", "status", "code", "errors"),
    [
        (None, chromium_legacy(), 415, "UNSUPPORTED_MEDIA_TYPE", None),
        ("application/json", chromium_legacy(), 415, "UNSUPPORTED_MEDIA_TYPE", None),
        ("text/html", b"<script>", 415, "UNSUPPORTED_MEDIA_TYPE", None),
        ("application/csp-report-x", chromium_legacy(), 415, "UNSUPPORTED_MEDIA_TYPE", None),
        (LEGACY, b" " * (MAX_BODY_BYTES + 1), 413, "PAYLOAD_TOO_LARGE", None),
        (LEGACY, b"", 422, "VALIDATION_ERROR", [("", "invalid_json")]),
        (LEGACY, b"{", 422, "VALIDATION_ERROR", [("", "invalid_json")]),
        (LEGACY, b"\xff\xfe", 422, "VALIDATION_ERROR", [("", "invalid_json")]),
        (REPORTS, b"[" * MAX_BODY_BYTES, 422, "VALIDATION_ERROR", [("", "invalid_json")]),
        (LEGACY, [chromium_report()], 422, "VALIDATION_ERROR", [("", "wrong_type")]),
        (REPORTS, chromium_legacy(), 422, "VALIDATION_ERROR", [("", "wrong_type")]),
        (LEGACY, {}, 422, "VALIDATION_ERROR", [("/csp-report", "required")]),
        (
            LEGACY,
            {"csp-report": {"blocked-uri": "x"}},
            422,
            "VALIDATION_ERROR",
            [("/csp-report/document-uri", "required"), ("/csp-report/effective-directive", "required")],
        ),
        (
            LEGACY,
            {"csp-report": {"document-uri": 5, "effective-directive": ["img-src"]}},
            422,
            "VALIDATION_ERROR",
            [("/csp-report/document-uri", "wrong_type"), ("/csp-report/effective-directive", "wrong_type")],
        ),
        (
            REPORTS,
            [chromium_report(), {"type": "csp-violation", "body": None}],
            422,
            "VALIDATION_ERROR",
            [("/1/body", "wrong_type")],
        ),
        (REPORTS, [{"body": {}}], 422, "VALIDATION_ERROR", [("/0/type", "required")]),
        (REPORTS, [chromium_report()] * 2 + ["x"], 422, "VALIDATION_ERROR", [("/2", "wrong_type")]),
        (
            REPORTS,
            [{"type": "deprecation"}] * (MAX_REPORTS + 1),
            422,
            "VALIDATION_ERROR",
            [("", "too_long")],
        ),
    ],
)
async def test_a_request_outside_the_format_is_refused_whole(
    app: FastAPI,
    capsys: pytest.CaptureFixture[str],
    media_type: str | None,
    body: Any,
    status: int,
    code: str,
    errors: list[tuple[str, str]] | None,
) -> None:
    response = await post(app, body, media_type)
    assert (response.status_code, response.headers["content-type"]) == (status, "application/problem+json")
    problem = response.json()
    assert problem["code"] == code
    found = [(e["pointer"], e["code"]) for e in problem["errors"]] if "errors" in problem else None
    assert found == errors
    assert counted(app, capsys) == []


async def test_a_body_without_a_length_is_read_only_up_to_the_cap(app: FastAPI) -> None:
    read = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal read
        while True:
            read += 1024
            yield b" " * 1024

    assert (await post(app, endless())).status_code == 413
    assert read <= MAX_BODY_BYTES + 2 * 1024
    assert (await post(app, chunks(MAX_BODY_BYTES))).status_code == 422  # at the cap: read, then not JSON


async def test_a_real_batch_fits_and_unknown_query_parameters_do_not_pass(app: FastAPI) -> None:
    """Chromium 156 sent the 16 violations of one page as one batch of 13.4 KB, so 8 KB would lose it."""
    report = chromium_report()
    report["body"]["originalPolicy"] = "x" * 350
    batch = [report] * 40
    assert 13_400 < len(json.dumps(batch)) < MAX_BODY_BYTES
    assert (await post(app, batch, REPORTS)).status_code == 204
    refused = await post(app, batch, REPORTS, params={"token": "Sup3rSecretToken"})
    assert (refused.status_code, refused.json()["errors"][0]["pointer"]) == (422, "/token")


# --- labels: a report can only pick from the two sets ---


@pytest.mark.parametrize(
    ("url", "label"),
    [
        ("https://book.sunrise.example", "/"),
        ("https://book.sunrise.example/", "/"),
        ("https://book.sunrise.example/hi", "/"),
        ("https://book.sunrise.example/hi/", "/"),
        ("https://book.sunrise.example/doctors", "/doctors"),
        ("https://book.sunrise.example/doctors/", "/doctors"),
        ("https://book.sunrise.example/hi/doctors/dr-asha-rao?utm=1#top", "/doctors/[slug]"),
        ("https://book.sunrise.example/family/claim", "/family/claim"),
        ("https://book.sunrise.example/mr/q/T0K3N", "/q/[token]"),
        ("https://book.sunrise.example/pay/0193f6c2-7b1e-7c4a-9d0e-2f5a1c3b8e47", "/pay/[id]"),
        ("https://book.sunrise.example/embed/chat?key=abc", "/embed/chat"),
        ("https://book.sunrise.example/q/T0K3N/more", "other"),
        ("https://book.sunrise.example/q", "other"),
        ("https://book.sunrise.example/Doctors", "other"),
        ("https://book.sunrise.example/patients/9876543210", "other"),
        ("https://book.sunrise.example/hi/hi/doctors", "other"),
        ("about", "other"),
        ("", "other"),
        ("https://[not-an-address/doctors", "other"),
        ("data:text/html,<script>", "other"),
    ],
)
def test_a_page_label_is_a_route_never_a_path(url: str, label: str) -> None:
    assert page_label(url) == label


@pytest.mark.parametrize(
    ("value", "label"),
    [
        ("script-src-elem", "script-src-elem"),
        ("SCRIPT-SRC 'self' 'nonce-abc'", "script-src"),
        ("img-src\thttps://x.example", "img-src"),
        ("report-uri", "other"),
        ("x" * 50_000, "other"),
        ("", "other"),
        (" ", "other"),
        ("img-src\nforged log line", "img-src"),
    ],
)
def test_a_directive_label_is_one_the_csp_standard_names(value: str, label: str) -> None:
    assert directive_label(value) == label


def test_the_pages_are_the_patient_routes_of_the_frontend_lld() -> None:
    section = (
        FE_LLD_12_6.read_text(encoding="utf-8").partition("Patient app routes")[2].partition("</table>")[0]
    )
    listed = [html.unescape(path) for path in re.findall(r"<tr><td><code>(/[^<]*)</code>", section)]
    assert len(listed) == 27
    assert set(PAGES) == set(listed)


async def test_hostile_reports_cannot_add_labels_or_log_lines(
    app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "Sup3rSecretToken"
    for number in range(30):
        reports = [
            chromium_report(f"https://book.sunrise.example/{secret}{number}/{each}", f"x-{number}-{each}")
            for each in range(20)
        ]
        assert (await post(app, reports, REPORTS)).status_code == 204
    out = capsys.readouterr().out
    assert events(out, "csp_violations") == [], "nothing is logged per report"
    assert secret not in out
    violations_of(app).flush()
    flushed = capsys.readouterr().out
    [line] = events(flushed, "csp_violations")
    assert line["violations"] == [{"directive": "other", "page": "other", "count": 600}]
    assert secret not in flushed


def test_the_log_line_has_a_bound_even_when_every_label_is_used(capsys: pytest.CaptureFixture[str]) -> None:
    async def fill() -> None:
        violations = CspViolations()
        pairs = [(directive, page) for directive in (*DIRECTIVES, "other") for page in (*PAGES, "other")]
        violations.add([*pairs, pairs[-1]])
        violations.flush()

    asyncio.run(fill())
    [line] = events(capsys.readouterr().out, "csp_violations")
    labels = (len(DIRECTIVES) + 1) * (len(PAGES) + 1)
    assert line["total"] == labels + 1
    assert line["violations"][0] == {"directive": "other", "page": "other", "count": 2}, "most frequent first"
    assert (len(line["violations"]), line["more_labels"]) == (50, labels - 50)
    assert len(json.dumps(line)) < 8 * 1024


# --- one line a minute ---


async def test_counts_are_written_once_per_interval_without_a_request_id(
    app: FastAPI, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(csp_reports, "LOG_INTERVAL_SECONDS", 0.05)
    with bind_request_id("the-first-browser"):
        for _ in range(3):
            await post(app, chromium_legacy())
    assert events(capsys.readouterr().out, "csp_violations") == []
    await asyncio.sleep(0.15)
    [line] = events(capsys.readouterr().out, "csp_violations")
    assert (line["level"], line["total"]) == ("warning", 3)
    assert "request_id" not in line, "the line is about many requests, not about the first one"
    await asyncio.sleep(0.1)
    assert events(capsys.readouterr().out, "csp_violations") == [], "silent when there is nothing to count"
    await post(app, chromium_legacy())
    await asyncio.sleep(0.15)
    [again] = events(capsys.readouterr().out, "csp_violations")
    assert again["total"] == 1


async def test_counts_of_the_last_minute_are_written_at_shutdown(
    app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    async with app.router.lifespan_context(app):
        await post(app, chromium_legacy())
        assert events(capsys.readouterr().out, "csp_violations") == []
    [line] = events(capsys.readouterr().out, "csp_violations")
    assert line["total"] == 1
