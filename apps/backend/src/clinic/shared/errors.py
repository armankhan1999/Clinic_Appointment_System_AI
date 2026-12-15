"""Typed errors rendered as RFC 9457 problem details (backend LLD 6.5; codes in catalogue 11.1).

Pure Python on purpose: domain code may import this module (LLD 6.2), so the HTTP rendering lives in
`clinic.shared.problems` and nothing here pulls in a web framework.
"""

from typing import ClassVar, Literal

type MissingContextSource = Literal["process", "database"]


class ProblemError(Exception):
    """A failure with a stable, upper snake case wire code.

    `detail` is plain English for staff; it never holds personal data, SQL, stack traces or provider bodies.
    """

    code: ClassVar[str]
    status: ClassVar[int]
    title: ClassVar[str]
    retryable: ClassVar[bool] = False

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(detail or self.title)
        self.detail = detail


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
