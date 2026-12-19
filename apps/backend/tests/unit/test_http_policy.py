"""P4-S05-T01 (P4-S05-AC1 and AC4; backend LLD 6.7, 10.12; CTL-05): the one policy for outbound HTTP.

The provider is httpx's own MockTransport, or a real server on 127.0.0.1 where the behaviour under test is in
the connection: a response that never ends, a certificate nobody signed. Every provider, code and value here
is made up.
"""

import asyncio
import ssl
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from clinic.observability import configure_logging
from clinic.shared.db import UnitOfWork
from clinic.shared.http import (
    BREAKER_PROBE_S,
    BREAKER_WINDOW_S,
    DEFAULT_POLICY,
    MAX_RETRY_AFTER_S,
    BreakerPolicy,
    CallPolicy,
    CircuitOpenError,
    ProviderCallError,
    ProviderHttp,
    retry_after_s,
)
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.consumer import FIFO_MARGIN_S, QueueConsumer, retry_ceiling_s
from clinic.shared.messaging.envelope import Envelope, outbox_message
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.queue_table import QUEUES

from .messaging_doubles import FakeClock, log_events, offline_sessions, outbox_row

ADDRESS = "https://provider.example.test/v1"
SECRET = "made-up-access-token"

type Answer = httpx.Response | Exception


class Provider:
    """Answers each request with the next of `answers`, the last one again and again."""

    def __init__(self, *answers: Answer) -> None:
        self._answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer.status_code, headers=answer.headers, content=answer.content)

    def recover(self, *answers: Answer) -> None:
        """From now on, answer with `answers` instead."""
        self._answers = list(answers)


class Waits:
    """Stands in for `asyncio.sleep`: moves the clock and remembers each wait."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.seconds: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)
        self._clock.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def waits(clock: FakeClock) -> Waits:
    return Waits(clock)


@pytest.fixture
async def client(clock: FakeClock, waits: Waits) -> AsyncIterator[Callable[..., ProviderHttp]]:
    opened: list[ProviderHttp] = []

    def build(provider: Callable[[httpx.Request], Any], **options: Any) -> ProviderHttp:
        transport = httpx.MockTransport(provider)
        opened.append(
            ProviderHttp("acme", base_url=ADDRESS, transport=transport, sleep=waits, clock=clock, **options)
        )
        return opened[-1]

    yield build
    for http in opened:
        await http.aclose()


async def failed(call: Awaitable[httpx.Response]) -> ProviderCallError:
    with pytest.raises(ProviderCallError) as raised:
        await call
    return raised.value


# --- retries (P4-S05-AC1) ---


@pytest.mark.parametrize(
    "broken",
    [
        httpx.Response(500),
        httpx.Response(503),
        httpx.Response(429),
        httpx.Response(408),
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.RemoteProtocolError("closed"),
    ],
    ids=["500", "503", "429", "408", "connect", "read-timeout", "closed"],
)
async def test_ac1_an_idempotent_call_is_retried_three_times_with_full_jitter(
    broken: Answer, client: Callable[..., ProviderHttp], waits: Waits
) -> None:
    provider = Provider(broken)
    error = await failed(client(provider).request("GET", "/templates", operation="acme.templates"))
    assert len(provider.requests) == 4
    assert error.temporary
    assert len(waits.seconds) == 3
    assert all(0 <= wait <= ceiling for wait, ceiling in zip(waits.seconds, (1, 2, 4), strict=True))


async def test_the_waits_spread_over_the_whole_range(
    client: Callable[..., ProviderHttp], waits: Waits
) -> None:
    # 240 failed attempts would open the breaker; this test is about the retries' jitter only.
    http = client(Provider(httpx.Response(500)), breaker=BreakerPolicy(min_calls=1_000))
    for _ in range(60):
        await failed(http.request("GET", "/", operation="acme.templates"))
    for retry, ceiling in enumerate((1, 2, 4)):
        seen = waits.seconds[retry::3]
        assert min(seen) < ceiling * 0.25
        assert max(seen) > ceiling * 0.75


async def test_a_call_that_works_on_a_later_attempt_returns_its_response(
    client: Callable[..., ProviderHttp],
) -> None:
    provider = Provider(
        httpx.Response(500),
        httpx.ConnectError("refused"),
        httpx.Response(200, json={"a": 1}),
    )
    response = await client(provider).request("GET", "/", operation="acme.templates")
    assert (response.status_code, response.json()) == (200, {"a": 1})
    assert len(provider.requests) == 3


@pytest.mark.parametrize("status", [301, 302, 307, 400, 401, 403, 404, 409, 410, 422])
async def test_an_answer_that_will_not_change_is_never_asked_for_again(
    status: int, client: Callable[..., ProviderHttp], waits: Waits
) -> None:
    provider = Provider(httpx.Response(status, headers={"Location": "https://elsewhere.example.test/"}))
    error = await failed(client(provider).request("GET", "/", operation="acme.templates"))
    assert (len(provider.requests), waits.seconds) == (1, [])
    assert (error.status, error.temporary) == (status, False)


@pytest.mark.parametrize("broken", [httpx.Response(500), httpx.Response(429), httpx.ReadTimeout("slow")])
@pytest.mark.parametrize("method", ["POST", "PATCH"])
async def test_a_write_is_sent_once_unless_the_provider_makes_a_repeat_harmless(
    method: str, broken: Answer, client: Callable[..., ProviderHttp]
) -> None:
    once, repeated = Provider(broken), Provider(broken)
    error = await failed(client(once).request(method, "/messages", operation="acme.send"))
    assert (len(once.requests), error.temporary) == (1, True)
    await failed(
        client(repeated).request(
            method,
            "/refunds",
            operation="acme.refund",
            provider_idempotent=True,
            headers={"Idempotency-Key": "refund-1"},
            json={"amount": 1},
        )
    )
    assert [r.headers["Idempotency-Key"] for r in repeated.requests] == ["refund-1"] * 4
    assert {r.content for r in repeated.requests} == {b'{"amount":1}'}


@pytest.mark.parametrize("method", ["PUT", "DELETE", "HEAD", "get"])
async def test_the_other_idempotent_methods_are_retried_too(
    method: str, client: Callable[..., ProviderHttp]
) -> None:
    provider = Provider(httpx.Response(500))
    await failed(client(provider).request(method, "/", operation="acme.templates"))
    assert len(provider.requests) == 4


async def test_ac1_a_job_whose_calls_keep_failing_returns_to_its_queue_with_backoff(
    client: Callable[..., ProviderHttp], clock: FakeClock, tmp_path: Path
) -> None:
    provider = Provider(httpx.Response(503))
    http = client(provider)

    async def handler(_envelope: Envelope, _uow: UnitOfWork) -> None:
        await http.request("GET", "/templates", operation="acme.templates")

    queue = LocalQueue(clock=clock)
    consumer = QueueConsumer(
        name="tests.provider",
        queue="jobs",
        port=queue,
        sessions=offline_sessions(),
        objects=LocalObjectStore(tmp_path),
        handler=handler,
    )
    await queue.send("jobs", outbox_message(outbox_row()))
    assert await consumer.poll_once() == ["failed"]
    assert len(provider.requests) == 4
    assert queue.dead_letters("jobs") == []
    clock.now += retry_ceiling_s(1, QUEUES["jobs"].retry_cap_s)
    [again] = await queue.receive("jobs", max_messages=1, wait_seconds=0)
    assert again.receive_count == 2


# --- Retry-After ---


def http_date(seconds: float) -> str:
    return format_datetime(datetime.now(UTC) + timedelta(seconds=seconds), usegmt=True)


@pytest.mark.parametrize("form", [str, http_date], ids=["seconds", "date"])
async def test_retry_after_is_kept_in_both_forms(
    form: Callable[[float], str], client: Callable[..., ProviderHttp], waits: Waits
) -> None:
    provider = Provider(httpx.Response(429, headers={"Retry-After": form(20)}), httpx.Response(200))
    await client(provider).request("GET", "/", operation="acme.templates")
    assert len(waits.seconds) == 1
    assert 18 <= waits.seconds[0] <= 20


async def test_a_longer_retry_after_goes_to_the_caller_instead_of_a_call_that_comes_too_early(
    client: Callable[..., ProviderHttp], waits: Waits
) -> None:
    provider = Provider(httpx.Response(429, headers={"Retry-After": str(int(MAX_RETRY_AFTER_S) + 1)}))
    error = await failed(client(provider).request("GET", "/", operation="acme.templates"))
    assert (len(provider.requests), waits.seconds) == (1, [])
    assert (error.status, error.temporary, error.retry_after_s) == (429, True, MAX_RETRY_AFTER_S + 1)


async def test_waits_the_provider_asks_for_never_pass_the_deadline_of_the_call(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    started = clock.now
    provider = Provider(httpx.Response(503, headers={"Retry-After": "30"}))
    error = await failed(client(provider).request("GET", "/", operation="acme.templates"))
    assert len(provider.requests) == 2
    assert clock.now - started + DEFAULT_POLICY.attempt_s <= DEFAULT_POLICY.deadline_s
    assert error.retry_after_s == 30


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        (None, None),
        ("7", 7),
        (" 7 ", 7),
        ("0", 0),
        ("-3", None),
        ("1.5", None),
        ("soon", None),
        ("", None),
        ("\u0667", None),  # a seven, but not an ASCII one
        ("Wed, 21 Oct 2015 07:28:00 GMT", 0),
        ("Wed, 21 Oct 2015 07:28:00", 0),
        ("Wed, 99 Oct 2015 07:28:00 GMT", None),
    ],
)
def test_retry_after_is_read_or_ignored(value: str | None, seconds: float | None) -> None:
    assert retry_after_s(value) == seconds


# --- time limits ---


async def test_every_request_has_its_connect_read_write_and_pool_timeout(
    client: Callable[..., ProviderHttp],
) -> None:
    provider = Provider(httpx.Response(200))
    http = client(provider)
    await http.request("GET", "/", operation="acme.templates")
    policy = CallPolicy(connect_s=1, read_s=3, write_s=4, pool_s=0.5)
    await http.request("GET", "/", operation="acme.templates", policy=policy)
    assert [r.extensions["timeout"] for r in provider.requests] == [
        {"connect": 2.0, "read": 10.0, "write": 10.0, "pool": 2.0},
        {"connect": 1, "read": 3, "write": 4, "pool": 0.5},
    ]


def test_the_default_call_ends_before_a_fifo_handler_is_stopped() -> None:
    assert DEFAULT_POLICY.deadline_s == 4 * 10 + 1 + 2 + 4 + 1
    assert DEFAULT_POLICY.deadline_s < QUEUES["events-ordered"].visibility_timeout_s - FIFO_MARGIN_S


@pytest.mark.parametrize(
    "limits",
    [
        {"connect_s": 0},
        {"attempt_s": -1},
        {"retries": -1},
        {"retries": 6},
        {"max_response_bytes": 0},
    ],
)
def test_a_policy_without_limits_is_refused(limits: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="must be"):
        CallPolicy(**limits)


type Serve = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


@asynccontextmanager
async def server(serve: Serve, tls: ssl.SSLContext | None = None) -> AsyncIterator[int]:
    """A real server on 127.0.0.1 that answers every connection with `serve`."""

    async def connected(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            await serve(reader, writer)
        except OSError, asyncio.IncompleteReadError:
            pass  # the client went away, as these tests want
        finally:
            writer.close()

    listening = await asyncio.start_server(connected, "127.0.0.1", 0, ssl=tls)
    try:
        yield listening.sockets[0].getsockname()[1]
    finally:
        listening.close()


@asynccontextmanager
async def local_client(port: int, scheme: str = "http") -> AsyncIterator[ProviderHttp]:
    http = ProviderHttp("acme", base_url=f"{scheme}://127.0.0.1:{port}")
    try:
        yield http
    finally:
        await http.aclose()


async def test_a_response_that_never_ends_is_cut_off_though_no_single_read_is_slow() -> None:
    async def drip(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        while True:
            writer.write(b"1\r\nx\r\n")
            await writer.drain()
            await asyncio.sleep(0.02)

    policy = CallPolicy(read_s=5, attempt_s=0.3, retries=0)
    async with server(drip) as port, local_client(port) as http:
        call = http.request("GET", "/", operation="acme.report", policy=policy)
        error = await failed(asyncio.wait_for(call, 5))
    assert (error.error, error.status, error.temporary) == ("TimeoutError", 200, True)


async def test_the_callers_own_cancellation_passes_through() -> None:
    reached = asyncio.Event()

    async def silent(_reader: asyncio.StreamReader, _writer: asyncio.StreamWriter) -> None:
        reached.set()
        await asyncio.sleep(5)

    async with server(silent) as port, local_client(port) as http:
        call = asyncio.create_task(http.request("GET", "/", operation="acme.report"))
        await asyncio.wait_for(reached.wait(), 5)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(call, 5)


# --- the response ---


async def test_a_response_over_the_limit_is_not_read_to_its_end() -> None:
    sent = 0

    async def endless(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal sent
        writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        while True:
            writer.write(b"10000\r\n" + b"x" * 65536 + b"\r\n")
            await writer.drain()
            sent += 65536

    policy = CallPolicy(max_response_bytes=100_000)
    async with server(endless) as port, local_client(port) as http:
        call = http.request("GET", "/", operation="acme.report", policy=policy)
        error = await failed(asyncio.wait_for(call, 10))
    assert (error.error, error.status, error.temporary) == ("response_too_large", 200, False)
    assert sent < 20_000_000  # what the sockets' buffers took, not what the server had to give


async def test_a_response_of_exactly_the_limit_is_accepted(client: Callable[..., ProviderHttp]) -> None:
    policy = CallPolicy(max_response_bytes=10)
    http = client(Provider(httpx.Response(200, content=b"x" * 10), httpx.Response(200, content=b"x" * 11)))
    accepted = await http.request("GET", "/", operation="acme.report", policy=policy)
    assert accepted.content == b"x" * 10
    error = await failed(http.request("GET", "/", operation="acme.report", policy=policy))
    assert error.error == "response_too_large"


async def test_a_compressed_response_is_refused() -> None:
    async def compressed(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 3\r\n\r\nabc")
        await writer.drain()

    async with server(compressed) as port, local_client(port) as http:
        error = await failed(http.request("GET", "/", operation="acme.report"))
    assert (error.error, error.temporary) == ("response_encoded", False)


async def test_the_client_asks_for_an_uncompressed_response(client: Callable[..., ProviderHttp]) -> None:
    provider = Provider(httpx.Response(200))
    await client(provider).request("GET", "/", operation="acme.report")
    assert provider.requests[0].headers["Accept-Encoding"] == "identity"


async def test_an_error_whose_body_is_too_large_keeps_its_status(client: Callable[..., ProviderHttp]) -> None:
    http = client(Provider(httpx.Response(422, content=b"x" * 100)))
    policy = CallPolicy(max_response_bytes=10)
    error = await failed(http.request("GET", "/", operation="acme.report", policy=policy))
    assert (error.error, error.status, error.temporary) == ("http_status", 422, False)


async def test_one_tenants_cookie_never_travels_with_the_next_call(
    client: Callable[..., ProviderHttp],
) -> None:
    provider = Provider(httpx.Response(200, headers={"Set-Cookie": "session=hospital-a; Path=/"}))
    http = client(provider)
    await http.request("GET", "/", operation="acme.report")
    await http.request("GET", "/", operation="acme.report")
    assert all("Cookie" not in request.headers for request in provider.requests)


# --- where a call may go ---


@pytest.mark.parametrize(
    "address", ["http://provider.example.test", "http://127.0.0.1.example.test", "ftp://localhost", "", "//x"]
)
def test_a_provider_is_called_over_https_only(address: str) -> None:
    with pytest.raises(ValueError, match="https"):
        ProviderHttp("acme", base_url=address)


@pytest.mark.parametrize("path", ["https://elsewhere.example.test/", "//elsewhere.example.test/x"])
async def test_a_path_cannot_send_the_credentials_elsewhere(
    path: str, client: Callable[..., ProviderHttp]
) -> None:
    provider = Provider(httpx.Response(200))
    with pytest.raises(ValueError, match="relative"):
        await client(provider).request("GET", path, operation="acme.report")
    assert provider.requests == []


def self_signed(folder: Path) -> ssl.SSLContext:
    """A server identity made for this run; nothing signs it but itself."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(IPv4Address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = folder / "server.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    return context


async def test_a_certificate_nobody_vouches_for_is_refused_and_the_environment_cannot_change_that(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answered = False

    async def answer(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal answered
        answered = True
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()

    tls = self_signed(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "server.pem"))
    policy = CallPolicy(retries=0)
    async with server(answer, tls) as port, local_client(port, "https") as http:
        error = await failed(http.request("GET", "/", operation="acme.report", policy=policy))
    assert error.error == "ConnectError"
    assert not answered


async def test_a_proxy_in_the_environment_never_sees_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    async def answer(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
        await writer.drain()

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    async with server(answer) as port, local_client(port) as http:
        response = await http.request("GET", "/", operation="acme.report")
    assert response.content == b"ok"


# --- what is logged and what an error carries (P4-S05-AC4) ---


def provider_code(response: httpx.Response) -> object:
    return response.json()["error"]["code"]


async def test_ac4_a_failed_call_logs_its_codes_and_never_a_body_url_or_credential(
    client: Callable[..., ProviderHttp], capsys: pytest.CaptureFixture[str]
) -> None:
    """At DEBUG too, where httpx would log the URL with the token in it."""
    configure_logging("DEBUG")
    body = {"error": {"code": 131026, "message": "Asha 9876543210 is not reachable"}}
    provider = Provider(
        httpx.Response(429, json=body, headers={"X-Trace": "AbC-1"}),
        httpx.Response(400, json=body, headers={"X-Trace": "AbC-2"}),
        httpx.Response(200, json={"to": "9876543210"}, headers={"X-Trace": "AbC-3"}),
    )
    http = client(provider, error_code=provider_code, request_id_header="X-Trace")

    async def send() -> httpx.Response:
        return await http.request(
            "POST",
            f"/bot{SECRET}/send",
            operation="acme.send",
            provider_idempotent=True,
            params={"access_token": SECRET},
            headers={"Authorization": f"Bearer {SECRET}"},
            json={"to": "9876543210"},
        )

    error = await failed(send())
    await send()
    output = "".join(capsys.readouterr())
    for private in (SECRET, "9876543210", "Asha", "provider.example.test", "Bearer"):
        assert private not in output
        assert private not in f"{error} {error!r} {vars(error)}"
    retried, refused, worked = log_events(output)
    assert [e["event"] for e in (retried, refused, worked)] == [
        "provider_call_retried",
        "provider_call_failed",
        "provider_call",
    ]
    assert [e["status"] for e in (retried, refused, worked)] == [429, 400, 200]
    assert [e["attempt"] for e in (retried, refused, worked)] == [1, 2, 1]
    assert [e["provider_request_id"] for e in (retried, refused, worked)] == ["AbC-1", "AbC-2", "AbC-3"]
    assert (refused["provider"], refused["operation"], refused["provider_code"]) == (
        "acme",
        "acme.send",
        "131026",
    )
    assert all(isinstance(e["latency_ms"], int) for e in (retried, refused, worked))
    assert (error.provider_code, error.request_id) == ("131026", "AbC-2")


@pytest.mark.parametrize(
    "code", ["Asha is away", "9876543210", "+91-9876543210", "", "x" * 65, None, {"a": 1}, 1.5]
)
async def test_text_in_place_of_a_code_or_request_id_is_left_out(
    code: object, client: Callable[..., ProviderHttp]
) -> None:
    provider = Provider(httpx.Response(400, json={"error": {"code": code}}, headers={"X-Trace": "Asha away"}))
    http = client(provider, error_code=provider_code, request_id_header="X-Trace")
    error = await failed(http.request("GET", "/", operation="acme.send"))
    assert (error.status, error.provider_code, error.request_id) == (400, None, None)


async def test_an_error_page_that_is_not_the_providers_json_still_gives_its_status(
    client: Callable[..., ProviderHttp],
) -> None:
    page = httpx.Response(502, content=b"<html>bad gateway</html>")
    http = client(Provider(page), error_code=provider_code)
    error = await failed(http.request("POST", "/", operation="acme.send"))
    assert (error.status, error.provider_code, error.temporary) == (502, None, True)


async def test_an_exception_that_quotes_a_credential_is_not_behind_the_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """h11 refuses this header and quotes it; a traceback prints every exception in the chain."""
    configure_logging("INFO")

    async def unused(_reader: asyncio.StreamReader, _writer: asyncio.StreamWriter) -> None:
        return

    async with server(unused) as port, local_client(port) as http:
        headers = {"Authorization": f"Bearer {SECRET}\n"}
        error = await failed(http.request("GET", "/", operation="acme.send", headers=headers))
    assert (error.error, error.temporary) == ("LocalProtocolError", False)
    assert (error.__cause__, error.__context__) == (None, None)
    assert SECRET not in "".join(capsys.readouterr())


async def test_a_response_does_not_carry_its_request(client: Callable[..., ProviderHttp]) -> None:
    """Its repr and `raise_for_status` would put the URL into an error."""
    response = await client(Provider(httpx.Response(200))).request(
        "GET", "/", operation="acme.report", params={"token": SECRET}
    )
    with pytest.raises(RuntimeError):
        _ = response.request


@pytest.mark.parametrize("name", ["", "Acme", "https://provider.example.test/x", "acme send", "a" * 65])
async def test_names_for_the_log_are_names(name: str, client: Callable[..., ProviderHttp]) -> None:
    with pytest.raises(ValueError, match="lower case"):
        ProviderHttp(name, base_url=ADDRESS)
    with pytest.raises(ValueError, match="lower case"):
        await client(Provider(httpx.Response(200))).request("GET", "/", operation=name)


# --- circuit breakers (P4-S05-T02: P4-S05-AC2, AC3 and AC5) ---


class Answering(Provider):
    """Answers by the request, for tests where the path decides the outcome."""

    def __init__(self, answer: Callable[[httpx.Request], httpx.Response]) -> None:
        super().__init__(httpx.Response(200))
        self._answer = answer

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._answer(request)


class Transitions:
    """Stands in for the OpenTelemetry counter."""

    def __init__(self) -> None:
        self.points: list[dict[str, str]] = []

    def add(self, amount: int, attributes: dict[str, str]) -> None:
        assert amount == 1
        self.points.append(dict(attributes))


ONCE = CallPolicy(retries=0)


async def refused(call: Awaitable[httpx.Response]) -> CircuitOpenError:
    with pytest.raises(CircuitOpenError) as raised:
        await call
    return raised.value


async def test_ac2_half_the_calls_failing_in_a_minute_opens_the_breaker_and_calls_fail_fast(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    provider = Provider(httpx.Response(200), httpx.Response(503))
    http = client(provider, transitions=Transitions())
    await http.request("GET", "/", operation="acme.templates", policy=ONCE)
    for _ in range(4):
        await failed(http.request("GET", "/", operation="acme.templates", policy=ONCE))
    assert http.breaker().state == "open"  # 4 of 5 failed
    sent = len(provider.requests)

    error = await refused(http.request("GET", "/", operation="acme.templates", policy=ONCE))

    assert len(provider.requests) == sent  # nothing went out
    assert (error.code, error.status, error.provider, error.account) == (
        "PROVIDER_UNAVAILABLE",
        503,
        "acme",
        None,
    )


async def test_failures_older_than_the_window_do_not_count(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    http = client(Provider(httpx.Response(503)), transitions=Transitions())
    for _ in range(4):
        await failed(http.request("GET", "/", operation="acme.templates", policy=ONCE))
    clock.now += BREAKER_WINDOW_S + 1
    await failed(http.request("GET", "/", operation="acme.templates", policy=ONCE))
    assert http.breaker().state == "closed"


async def test_client_errors_are_the_provider_working_and_never_open_it(
    client: Callable[..., ProviderHttp],
) -> None:
    http = client(Provider(httpx.Response(400), httpx.Response(429)), transitions=Transitions())
    for _ in range(10):
        await failed(http.request("POST", "/", operation="acme.templates", policy=ONCE))
    assert http.breaker().state == "closed"


async def test_ac2_one_probe_every_30_seconds_and_a_success_closes_it(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    provider = Provider(httpx.Response(503))
    http = client(provider, transitions=Transitions())
    for _ in range(5):
        await failed(http.request("GET", "/", operation="acme.templates", policy=ONCE))
    clock.now += BREAKER_PROBE_S - 1
    await refused(http.request("GET", "/", operation="acme.templates", policy=ONCE))

    clock.now += 1
    await failed(http.request("GET", "/", operation="acme.templates", policy=ONCE))  # the probe fails
    assert http.breaker().state == "open"
    await refused(http.request("GET", "/", operation="acme.templates", policy=ONCE))

    clock.now += BREAKER_PROBE_S
    provider.recover(httpx.Response(200))
    await http.request("GET", "/", operation="acme.templates", policy=ONCE)
    assert http.breaker().state == "closed"
    await http.request("GET", "/", operation="acme.templates", policy=ONCE)


class Held:
    """Holds the probe in flight until released: 503 before the breaker opens, then the probe's own answer."""

    def __init__(self, probe: Answer) -> None:
        self._probe = probe
        self.failing = True
        self.requests: list[httpx.Request] = []
        self.arrived = asyncio.Event()
        self.release = asyncio.Event()

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failing:
            return httpx.Response(503)
        self.arrived.set()
        await self.release.wait()
        if isinstance(self._probe, Exception):
            raise self._probe
        return httpx.Response(self._probe.status_code)


async def half_open(http: ProviderHttp, clock: FakeClock, provider: Held) -> None:
    for _ in range(5):
        await failed(http.request("GET", "/", operation="acme.templates", policy=ONCE))
    assert http.breaker().state == "open"
    provider.failing = False
    clock.now += BREAKER_PROBE_S


async def test_two_concurrent_callers_in_half_open_let_exactly_one_probe_through(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    provider = Held(httpx.Response(200))
    http = client(provider, transitions=Transitions())
    await half_open(http, clock, provider)

    calls = [
        asyncio.create_task(http.request("GET", "/", operation="acme.templates", policy=ONCE))
        for _ in range(2)
    ]
    async with asyncio.timeout(5):
        await provider.arrived.wait()
    provider.release.set()
    outcomes = await asyncio.gather(*calls, return_exceptions=True)

    assert sorted(type(each).__name__ for each in outcomes) == ["CircuitOpenError", "Response"]
    assert len(provider.requests) == 6  # five that opened it, one probe
    assert http.breaker().state == "closed"


async def cancelled_probe(http: ProviderHttp, provider: Held) -> None:
    provider.arrived.clear()
    probe = asyncio.create_task(http.request("GET", "/", operation="acme.templates", policy=ONCE))
    async with asyncio.timeout(5):  # a refused probe never arrives: fail, do not hang
        await provider.arrived.wait()
    probe.cancel()
    with pytest.raises(asyncio.CancelledError):
        await probe


async def test_a_cancelled_probe_frees_the_slot_and_the_next_call_is_the_probe(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    provider = Held(httpx.Response(200))
    http = client(provider, transitions=Transitions())
    await half_open(http, clock, provider)

    await cancelled_probe(http, provider)

    assert http.breaker().state == "half_open"
    provider.release.set()
    response = await http.request("GET", "/", operation="acme.templates", policy=ONCE)  # no wait for it
    assert response.status_code == 200
    assert http.breaker().state == "closed"


async def test_callers_that_keep_cancelling_their_probe_never_reopen_the_breaker(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    transitions = Transitions()
    provider = Held(httpx.Response(200))
    http = client(provider, transitions=transitions)
    await half_open(http, clock, provider)

    for _ in range(50):
        await cancelled_probe(http, provider)

    assert http.breaker().state == "half_open"
    assert [point["state"] for point in transitions.points] == ["open", "half_open"]
    assert len(provider.requests) == 5 + 50


async def test_a_probe_broken_by_an_error_of_ours_frees_the_slot_without_reopening(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    provider = Held(RuntimeError("made-up bug in a transport"))
    provider.release.set()
    http = client(provider, transitions=Transitions())
    await half_open(http, clock, provider)

    with pytest.raises(RuntimeError):
        await http.request("GET", "/", operation="acme.templates", policy=ONCE)

    assert http.breaker().state == "half_open"
    assert http.breaker().admit(ONCE.attempt_s) is not None


@pytest.mark.parametrize(
    "down", [httpx.ReadTimeout("made-up"), httpx.ConnectError("made-up"), httpx.Response(503)], ids=str
)
async def test_a_probe_that_finds_the_provider_down_reopens_the_breaker(
    down: Answer, client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    provider = Held(down)
    provider.release.set()
    http = client(provider, transitions=Transitions())
    await half_open(http, clock, provider)

    await failed(http.request("GET", "/", operation="acme.templates", policy=ONCE))

    assert http.breaker().state == "open"
    await refused(http.request("GET", "/", operation="acme.templates", policy=ONCE))
    clock.now += BREAKER_PROBE_S
    assert http.breaker().admit(ONCE.attempt_s) is not None


async def test_a_hung_probe_frees_the_slot_after_its_attempt_limit_and_its_late_outcome_is_ignored(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    provider = Held(httpx.Response(200))
    http = client(provider, transitions=Transitions())
    await half_open(http, clock, provider)
    breaker = http.breaker()

    hung = breaker.admit(10.0)
    assert hung is not None
    assert breaker.admit(10.0) is None  # still in flight
    clock.now += 10.0
    second = breaker.admit(10.0)
    assert second is not None

    breaker.record(hung, failed=False)  # the lost probe answers at last: too late to decide
    assert http.breaker().state == "half_open"
    breaker.record(second, failed=False)
    assert http.breaker().state == "closed"


async def test_an_attempt_cancelled_while_closed_is_not_counted_against_the_provider(
    client: Callable[..., ProviderHttp], clock: FakeClock
) -> None:
    http = client(Provider(httpx.Response(503)), transitions=Transitions())
    breaker = http.breaker()
    for _ in range(4):
        await failed(http.request("GET", "/", operation="acme.templates", policy=ONCE))
    admission = breaker.admit(ONCE.attempt_s)
    assert admission is not None
    breaker.record(admission, failed=None)
    assert breaker.state == "closed"


async def test_ac3_an_open_breaker_for_tenant_a_leaves_tenant_b_unaffected(
    client: Callable[..., ProviderHttp],
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503 if request.url.path.endswith("/a") else 200)

    http = client(Answering(answer), transitions=Transitions())
    for _ in range(5):
        await failed(http.request("GET", "/a", operation="acme.sync", policy=ONCE, account="tenant-a-his"))
    await refused(http.request("GET", "/a", operation="acme.sync", policy=ONCE, account="tenant-a-his"))

    response = await http.request("GET", "/b", operation="acme.sync", policy=ONCE, account="tenant-b-his")

    assert response.status_code == 200
    assert http.breaker("tenant-b-his").state == "closed"
    assert http.breaker().state == "closed"


async def test_ac5_every_change_of_state_is_counted_and_logged_with_provider_account_and_state(
    client: Callable[..., ProviderHttp], clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    transitions = Transitions()
    answers = [httpx.Response(503)] * 5 + [httpx.Response(200)]
    http = client(Provider(*answers), transitions=transitions)
    configure_logging("INFO")
    for _ in range(5):
        await failed(http.request("GET", "/", operation="acme.sync", policy=ONCE, account="acct-1"))
    clock.now += BREAKER_PROBE_S
    await http.request("GET", "/", operation="acme.sync", policy=ONCE, account="acct-1")

    states = ["open", "half_open", "closed"]
    assert transitions.points == [{"provider": "acme", "account": "acct-1", "state": s} for s in states]
    logged = [e for e in log_events("".join(capsys.readouterr())) if e["event"] == "circuit_breaker_state"]
    expected = [("acme", "acct-1", state) for state in states]
    assert [(e["provider"], e["account"], e["state"]) for e in logged] == expected


async def test_a_retried_call_stops_when_the_breaker_opens_on_the_way(
    client: Callable[..., ProviderHttp],
) -> None:
    provider = Provider(httpx.Response(503))
    http = client(provider, transitions=Transitions())

    await refused(http.request("GET", "/", operation="acme.templates", policy=CallPolicy(retries=5)))

    assert len(provider.requests) == 5  # the fifth failure opened it; the sixth attempt never went out


def test_a_breaker_account_key_is_short() -> None:
    http = ProviderHttp("acme", base_url=ADDRESS, transitions=Transitions())
    with pytest.raises(ValueError, match="account"):
        http.breaker("x" * 121)
