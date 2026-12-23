"""Problem codes of the knowledge context (backend LLD 11.1)."""

from clinic.shared.errors import ProblemError


class SegregationOfDuties(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The author of an answer's new text cannot also approve it (E10-S12-AC4)."""

    code = "SEGREGATION_OF_DUTIES"
    status = 403
    title = "Someone else must approve this"


class AnswerApprovalRequired(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """An approved answer's text changes only through a draft that a second staff member approves."""

    code = "ANSWER_APPROVAL_REQUIRED"
    status = 409
    title = "This change needs a second approval"
