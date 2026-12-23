"""Problem codes of the assistant (backend LLD 11.1 err-ai_disabled)."""

from clinic.shared.errors import ProblemError


class LanguageNotCertified(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """A regional language whose evaluation subset has not passed cannot be turned on (E10-S06-AC2)."""

    code = "LANGUAGE_NOT_CERTIFIED"
    status = 409
    title = "This language is not certified yet"


class AiDisabled(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The tenant's AI switch is off: staff AI actions are unavailable until it is on again (P6-S08)."""

    code = "AI_DISABLED"
    status = 409
    title = "AI is switched off"
