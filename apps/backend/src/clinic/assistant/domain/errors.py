"""Problem codes of the assistant (backend LLD 11.1 err-ai_disabled)."""

from clinic.shared.errors import ProblemError


class AiDisabled(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The tenant's AI switch is off: staff AI actions are unavailable until it is on again (P6-S08)."""

    code = "AI_DISABLED"
    status = 409
    title = "AI is switched off"
