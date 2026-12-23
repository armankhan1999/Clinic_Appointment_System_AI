"""The payments context's problem codes (backend LLD 11.1)."""

from clinic.shared.errors import ProblemError


class GatewayNotConnected(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """No gateway account is active, or the merchant revoked our access (E19-S01-AC5)."""

    code = "GATEWAY_NOT_CONNECTED"
    status = 409
    title = "Payment gateway not connected"


class OauthStateInvalid(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The gateway's OAuth callback came with a missing, reused or foreign state (E19-S01-AC3)."""

    code = "OAUTH_STATE_INVALID"
    status = 400
    title = "Connection failed"


class EmergencyNotGated(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """Pay-to-confirm cannot be switched on for an emergency department (E19-S02-AC6)."""

    code = "EMERGENCY_NOT_GATED"
    status = 422
    title = "Emergency care is never held for payment"


class RefundExceedsCaptured(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The refunds of a payment would add up to more than it captured (E19-S07-AC3)."""

    code = "REFUND_EXCEEDS_CAPTURED"
    status = 422
    title = "Refund is more than was paid"


class PaymentRejected(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The gateway refused the request as invalid; its own text stays in the logs."""

    code = "PAYMENT_REJECTED"
    status = 422
    title = "The payment gateway refused this"


class PaymentUnavailable(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The tenant's gateway is failing and its fallback is Pause (E19-S10-AC3)."""

    code = "PAYMENT_UNAVAILABLE"
    status = 503
    title = "Payments are paused"
    retryable = True


class UpstreamTimeout(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The gateway did not answer in time; repeat with the same Idempotency-Key."""

    code = "UPSTREAM_TIMEOUT"
    status = 504
    title = "The payment gateway did not answer"
    retryable = True
