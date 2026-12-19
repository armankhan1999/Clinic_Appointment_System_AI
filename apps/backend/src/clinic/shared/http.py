"""The one policy for outbound HTTP calls (P4-S05-T01, P4-S05-AC1 and AC4; backend LLD 6.7, 10.12; CTL-05).

An adapter keeps one `ProviderHttp` per provider and gives each operation its `CallPolicy`. A call returns a
2xx response or raises `ProviderCallError`, which says in codes what happened and whether the same call may
succeed later; a queue handler lets a temporary one out, and its message returns to the queue with backoff.

- Timeouts for connecting, for each read and write, and for a free connection, plus one for a whole attempt: a
  server that sends a byte now and then passes every read timeout. The whole call has a deadline too.
- Retries after a transport error, a timeout, 408, 429 or 5xx, with full jitter, and only when a repeat is
  harmless: an idempotent method, or `provider_idempotent=True` for a write whose idempotency key the provider
  honours. Anything else, 400, 401, 403 and 422 among them, is never repeated.
- `Retry-After` is kept: never sooner, and when it asks for more than MAX_RETRY_AFTER_S the call gives up and
  hands the figure to the caller, instead of holding a worker's slot.
- Certificates are verified, redirects are not followed, and the environment has no say in either (no proxy
  or CA file from there). Cookies are dropped: one client serves every tenant, and a session cookie from one
  hospital's call must not travel with the next one's.
- The size of a response is limited, and a compressed one is refused: the client asks for none, and httpx
  decodes a whole network read at once, so a small body could expand past any limit before it is counted.
- Log lines and errors hold provider, operation, status, codes and times: no URL, header, body or exception
  text. httpx logs each URL at INFO and httpcore more at DEBUG; `clinic.shared.observability` keeps both
  loggers at WARNING (QUIET_LOGGERS).

Not here yet: the circuit breaker (P4-S05-T02), and the check that a hostname entered by a tenant does not
resolve to a private address (CTL-05, with the first tenant-entered URL in E04).
"""

import asyncio
import random
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Final

import httpx
import structlog

log = structlog.get_logger(__name__)

# About 1, 2 and 4 s before the first three retries (P4-S05-AC1).
RETRY_BASE_S: Final = 1.0
MAX_RETRIES: Final = 5
MAX_RETRY_AFTER_S: Final = 30.0
# What the deadline allows for the work between attempts, so that it never takes away the last one.
DEADLINE_SLACK_S: Final = 1.0
# RFC 9110 9.2.2.
IDEMPOTENT_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS", "TRACE", "PUT", "DELETE"})
# With every 5xx: the same request may succeed later. 408 Request Timeout, 429 Too Many Requests.
_TEMPORARY_STATUSES: Final = frozenset({408, 429})
_LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "::1", "localhost"})
_NAME: Final = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
# A provider's error code or request id, not text: no spaces, and no digits as long as a phone number.
_PROVIDER_CODE: Final = re.compile(r"(?!.*\d{10})[A-Za-z0-9_.:-]{1,64}")
_PROVIDER_REQUEST_ID: Final = re.compile(r"[A-Za-z0-9_.:/+=-]{1,128}")
_jitter: Final = random.SystemRandom()

# Reads the provider's error code out of an error response.
type ErrorCode = Callable[[httpx.Response], object]


@dataclass(frozen=True, slots=True)
class CallPolicy:
    """The limits of one provider operation; the defaults are P4-S05's (backend LLD 10.12)."""

    connect_s: float = 2.0
    read_s: float = 10.0  # until the next bytes arrive
    write_s: float = 10.0
    pool_s: float = 2.0  # for a free connection
    attempt_s: float = 10.0  # one attempt from start to end, the response's body included
    retries: int = 3
    max_response_bytes: int = 1024 * 1024

    def __post_init__(self) -> None:
        limits = (self.connect_s, self.read_s, self.write_s, self.pool_s, self.attempt_s)
        if min(limits) <= 0 or self.max_response_bytes < 1:
            raise ValueError("every timeout and the response limit must be more than 0")
        if not 0 <= self.retries <= MAX_RETRIES:
            raise ValueError(f"retries must be 0 to {MAX_RETRIES}")

    @property
    def deadline_s(self) -> float:
        """The longest a call can take. Each attempt has its own `attempt_s` in it (LLD 10.12), so only a
        `Retry-After` can be too long to fit. A queue handler's calls must end within its queue's visibility
        timeout, which is 30 s for some queues (LLD 8.4)."""
        backoff = RETRY_BASE_S * (2.0**self.retries - 1)
        return (self.retries + 1) * self.attempt_s + backoff + DEADLINE_SLACK_S


DEFAULT_POLICY: Final = CallPolicy()


class ProviderCallError(Exception):
    """A call without a usable answer.

    `error` is `http_status`, `response_too_large`, `response_encoded`, `TimeoutError` (the attempt's own
    limit) or an httpx exception's class name. ConnectError, ConnectTimeout and PoolTimeout mean that nothing
    was sent. After any other error without a status, the provider may have done what was asked.
    """

    def __init__(
        self,
        provider: str,
        operation: str,
        error: str,
        *,
        temporary: bool,
        status: int | None = None,
        provider_code: str | None = None,
        request_id: str | None = None,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(f"{provider} {operation}: {error} status={status} code={provider_code}")
        self.provider = provider
        self.operation = operation
        self.error = error
        self.temporary = temporary
        self.status = status
        self.provider_code = provider_code
        self.request_id = request_id
        self.retry_after_s = retry_after_s


class _UnusableResponseError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ProviderHttp:
    """Calls to one provider over one connection pool. Close it with `aclose` when the process stops.

    `error_code` reads the provider's own code from an error response, for the log and the error;
    `request_id_header` names the response header with the provider's request id, for its support desk.
    """

    def __init__(
        self,
        provider: str,
        *,
        base_url: str,
        error_code: ErrorCode | None = None,
        request_id_header: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._provider = _checked_name(provider)
        url = httpx.URL(base_url)
        if url.scheme != "https" and not (url.scheme == "http" and url.host in _LOOPBACK_HOSTS):
            raise ValueError("the provider's address must be https, or http on this machine")
        self._error_code = error_code
        self._request_id_header = request_id_header
        self._sleep = sleep
        self._clock = clock
        self._client = httpx.AsyncClient(
            base_url=url,
            headers={"Accept-Encoding": "identity"},
            cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        operation: str,
        policy: CallPolicy = DEFAULT_POLICY,
        provider_idempotent: bool = False,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        """The provider's 2xx response, or ProviderCallError. `path` is relative to the provider's address."""
        _checked_name(operation)
        target = httpx.URL(path)
        if target.scheme or target.host:
            raise ValueError("the path must be relative: these calls may carry the provider's credentials")
        request = self._client.build_request(
            method,
            path,
            params=params,
            headers=headers,
            json=json,
            content=content,
            timeout=httpx.Timeout(
                connect=policy.connect_s, read=policy.read_s, write=policy.write_s, pool=policy.pool_s
            ),
        )
        retries = policy.retries if provider_idempotent or request.method in IDEMPOTENT_METHODS else 0
        deadline = self._clock() + policy.deadline_s
        attempt = 1
        while True:
            started = self._clock()
            result = await self._attempt(request, operation, policy)
            fields: dict[str, str | int | None] = {
                "provider": self._provider,
                "operation": operation,
                "attempt": attempt,
                "latency_ms": int((self._clock() - started) * 1000),
            }
            if isinstance(result, httpx.Response):
                request_id = self._request_id(result)
                log.info("provider_call", status=result.status_code, provider_request_id=request_id, **fields)
                return result
            fields |= {
                "error": result.error,
                "status": result.status,
                "provider_code": result.provider_code,
                "provider_request_id": result.request_id,
            }
            wait = self._wait(result, attempt, deadline - policy.attempt_s) if attempt <= retries else None
            if wait is None:
                log.warning("provider_call_failed", **fields)
                raise result
            log.warning("provider_call_retried", wait_s=round(wait, 3), **fields)
            await self._sleep(wait)
            attempt += 1

    def _wait(self, error: ProviderCallError, attempt: int, start_by: float) -> float | None:
        """Seconds until the next attempt; None when there must not be one."""
        if not error.temporary:
            return None
        asked = error.retry_after_s or 0.0
        if asked > MAX_RETRY_AFTER_S:
            return None
        wait = max(asked, _jitter.uniform(0, RETRY_BASE_S * 2.0 ** (attempt - 1)))
        return wait if self._clock() + wait <= start_by else None

    async def _attempt(
        self, request: httpx.Request, operation: str, policy: CallPolicy
    ) -> httpx.Response | ProviderCallError:
        """The 2xx response, or the error as a value: raised from here it would carry the exception behind it,
        and httpx and h11 messages can quote a header."""
        response: httpx.Response | None = None
        failure: str | None = None
        temporary = False
        body = b""
        try:
            async with asyncio.timeout(policy.attempt_s):
                response = await self._client.send(request, stream=True)
                try:
                    body = await _read(response, policy.max_response_bytes)
                finally:
                    await response.aclose()
        except _UnusableResponseError as exc:
            failure = exc.code
        except (httpx.TransportError, OSError) as exc:  # OSError: our own timeout, and TLS while reading
            failure = type(exc).__name__
            temporary = not isinstance(exc, (httpx.LocalProtocolError, httpx.UnsupportedProtocol))
        if response is None or (response.is_success and failure is not None):
            return ProviderCallError(
                self._provider,
                operation,
                failure or "no_response",
                temporary=temporary,
                status=response.status_code if response is not None else None,
                request_id=self._request_id(response),
            )
        answer = _complete(response, body)
        if answer.is_success:
            return answer
        return ProviderCallError(
            self._provider,
            operation,
            "http_status",
            temporary=answer.status_code in _TEMPORARY_STATUSES or answer.is_server_error,
            status=answer.status_code,
            provider_code=self._code_of(answer),
            request_id=self._request_id(answer),
            retry_after_s=retry_after_s(answer.headers.get("Retry-After")),
        )

    def _code_of(self, answer: httpx.Response) -> str | None:
        if self._error_code is None:
            return None
        try:
            code = self._error_code(answer)
        except Exception:  # the body is not what the adapter expects; the status still tells the outcome
            return None
        return _matching(_PROVIDER_CODE, code)

    def _request_id(self, response: httpx.Response | None) -> str | None:
        if response is None or self._request_id_header is None:
            return None
        return _matching(_PROVIDER_REQUEST_ID, response.headers.get(self._request_id_header))


async def _read(response: httpx.Response, limit: int) -> bytes:
    if response.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
        raise _UnusableResponseError("response_encoded")
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > limit:
            raise _UnusableResponseError("response_too_large")
    return bytes(body)


def _complete(response: httpx.Response, body: bytes) -> httpx.Response:
    """A response that holds its whole body and, unlike the client's own, no request with its URL."""
    headers = response.headers.copy()
    headers.pop("Content-Encoding", None)
    return httpx.Response(response.status_code, headers=headers, content=body)


def retry_after_s(value: str | None) -> float | None:
    """`Retry-After` in seconds, from either form (RFC 9110 10.2.3): a number, or an HTTP date."""
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return max(0.0, (when - datetime.now(UTC)).total_seconds())
    except ValueError, OverflowError:
        return None


def _checked_name(value: str) -> str:
    """Provider and operation names go into every log line; a URL or an id given by mistake must not."""
    if not _NAME.fullmatch(value):
        raise ValueError("expected a name in lower case, such as 'meta' or 'meta.send'")
    return value


def _matching(pattern: re.Pattern[str], value: object) -> str | None:
    text = str(value) if isinstance(value, (str, int)) else ""
    return text if pattern.fullmatch(text) else None
