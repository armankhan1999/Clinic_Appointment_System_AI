"""Typed errors rendered as RFC 9457 problem details (backend LLD 6.5; codes in catalogue 11.1).

Pure Python on purpose: domain code may import this module (LLD 6.2), so the HTTP rendering lives in
`clinic.shared.problems` and nothing here pulls in a web framework.
"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, ClassVar, Literal

type MissingContextSource = Literal["process", "database"]


class ProblemError(Exception):
    """A failure with a stable, upper snake case wire code.

    `detail` is plain English for staff; it never holds personal data, SQL, stack traces or provider bodies.
    The same holds for `extensions`, the extra members of the problem body the code's catalogue row names.
    """

    code: ClassVar[str]
    status: ClassVar[int]
    title: ClassVar[str]
    retryable: ClassVar[bool] = False

    def __init__(self, detail: str | None = None, **extensions: Any) -> None:
        super().__init__(detail or self.title)
        self.detail = detail
        self.extensions = extensions


@dataclass(frozen=True)
class FieldProblem:
    """One entry of `errors[]`: never the rejected value, which can be personal data or a password."""

    pointer: str  # JSON Pointer into the body, /name for a query or path parameter, "" for the whole body
    code: str  # stable, lower snake case
    message: str


class ValidationProblem(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """A request that breaks its declared rules; nothing was written (P7-S10-AC1)."""

    code = "VALIDATION_ERROR"
    status = 422
    title = "Invalid request"

    def __init__(self, detail: str, errors: Sequence[FieldProblem]) -> None:
        super().__init__(detail, errors=[asdict(error) for error in errors])


class NotFound(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """Does not exist, or is not the caller's to see; the answer never says which."""

    code = "NOT_FOUND"
    status = 404
    title = "Not found"


class MethodNotAllowedError(ProblemError):
    code = "METHOD_NOT_ALLOWED"
    status = 405
    title = "Method not allowed"


class PayloadTooLargeError(ProblemError):
    code = "PAYLOAD_TOO_LARGE"
    status = 413
    title = "Request too large"


class UnsupportedMediaTypeError(ProblemError):
    code = "UNSUPPORTED_MEDIA_TYPE"
    status = 415
    title = "Unsupported media type"


class InternalServerError(ProblemError):
    """An unexpected failure: the cause is in the log under the same request id, never in the answer."""

    code = "INTERNAL"
    status = 500
    title = "Request could not be completed"
    retryable = True


class ServiceUnavailableError(ProblemError):
    """Our own database or a required internal service does not answer."""

    code = "SERVICE_UNAVAILABLE"
    status = 503
    title = "Service unavailable"
    retryable = True


class MissingTenantContext(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.3 and P2-S02-T01
    """Tenant data was reached without a tenant context (P2-S02-AC3).

    A code bug, never a permission answer: found in process by `current_tenant()` or by the database, whose
    `clinic.current_tenant_id()` refuses the statement with SQLSTATE 42501 (data LLD 2.4).
    """

    code = "TENANT_CONTEXT_MISSING"
    status = 500
    title = "Request could not be completed"

    def __init__(self, *, source: MissingContextSource = "process") -> None:
        super().__init__("Something went wrong. Please try again.")
        self.source: MissingContextSource = source


class Unauthenticated(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """No live session, or a sign-in that failed; never says whether an account exists."""

    code = "UNAUTHENTICATED"
    status = 401
    title = "Sign in"


class StepUpRequired(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """The action needs a second factor proven within the last five minutes (P3-S09-AC1)."""

    code = "STEP_UP_REQUIRED"
    status = 401
    title = "Confirm it is you"


class LoginStateInvalid(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """An unknown, used, replaced or expired sign-in attempt; one answer for all of them (P3-S01-AC4)."""

    code = "LOGIN_STATE_INVALID"
    status = 400
    title = "Start again"


class InvitationInvalid(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """An unknown, used, replaced or expired invitation link; one answer for all of them (P3-S03-AC2)."""

    code = "INVITATION_INVALID"
    status = 400
    title = "This invitation has ended"


class OtpInvalid(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    code = "OTP_INVALID"
    status = 400
    title = "Wrong code"


class OtpExpired(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The code is older than 5 minutes, was used, was replaced, or was never sent: one answer for all."""

    code = "OTP_EXPIRED"
    status = 400
    title = "Code expired"


class OtpLocked(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """Three wrong codes: no new code for 15 minutes (P8-S03-AC2). `retry_after_seconds` says how long."""

    code = "OTP_LOCKED"
    status = 429
    title = "Too many wrong codes"
    retryable = True


class LegacyLoginDisabled(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """The Phase 1 sign-in is switched off (P3-S03-AC3)."""

    code = "LEGACY_LOGIN_DISABLED"
    status = 410
    title = "This sign-in has moved"


class AccountLocked(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    code = "ACCOUNT_LOCKED"
    status = 423
    title = "Sign-in is locked"


class RateLimited(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    code = "RATE_LIMITED"
    status = 429
    title = "Too many requests"
    retryable = True


class ProviderUnavailable(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """A service outside ours does not answer, for example the mail server."""

    code = "PROVIDER_UNAVAILABLE"
    status = 503
    title = "Temporarily unavailable"
    retryable = True


class Forbidden(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """The caller may see the object but lacks the permission. Another tenant's or branch's object is
    `NotFound`."""

    code = "FORBIDDEN"
    status = 403
    title = "Not allowed"


class Conflict(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    code = "CONFLICT"
    status = 409
    title = "Conflict"


class MemberExists(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The account already has this person (E06-S02-AC3); `member_id` names the existing member."""

    code = "MEMBER_EXISTS"
    status = 409
    title = "Already in your family"


class PlanLimitReached(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """A counted limit is used up; `reason` names it, for example `family_members` (E06-S02-AC4)."""

    code = "PLAN_LIMIT_REACHED"
    status = 409
    title = "Limit reached"


class ClaimAgeRestricted(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """A dependant under 18 tries to claim their own record (E06-S06-AC3)."""

    code = "CLAIM_AGE_RESTRICTED"
    status = 422
    title = "Not old enough to claim"


class IdempotencyKeyRequired(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    code = "IDEMPOTENCY_KEY_REQUIRED"
    status = 428
    title = "Idempotency-Key is required"


class IdempotencyConflict(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """`reason` is `in_progress` (the same key is still running) or `key_reused` (same key, other body)."""

    code = "IDEMPOTENCY_CONFLICT"
    status = 409
    title = "Request already used"


class PreconditionFailed(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """Somebody changed the object after the caller read it."""

    code = "PRECONDITION_FAILED"
    status = 412
    title = "Changed by someone else"


class PreconditionRequired(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    code = "PRECONDITION_REQUIRED"
    status = 428
    title = "If-Match is required"


class FeatureNotInPlan(ProblemError):  # noqa: N818  # name fixed by backend LLD 6.5
    """The tenant does not have a plan feature (P2-S07-AC1); says nothing about other plans or tenants.

    `confirmed` is False when an outage decided it: the hospital may well be paying for the feature, so the
    detail does not claim otherwise. The body carries it, so a screen shows "Not in your plan" only for the
    plan's own answer and keeps its retry for an outage (E05-S06-AC1).
    """

    code = "FEATURE_NOT_IN_PLAN"
    status = 403
    title = "Not in plan"

    def __init__(self, feature: str, *, name: str | None = None, confirmed: bool = True) -> None:
        label = name or "This feature"
        if confirmed:
            detail = f"{label} is not included in your hospital's plan."
        else:
            detail = (
                f"We can't confirm right now that your hospital's plan includes {name or 'this feature'}. "
                "Please try again in a few minutes."
            )
        super().__init__(detail, feature=feature, confirmed=confirmed)
        self.feature = feature
