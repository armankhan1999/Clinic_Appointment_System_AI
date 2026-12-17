"""Result codes shared by tools, services and the staff API error envelope."""

from enum import StrEnum


class ResultCode(StrEnum):
    OK = "OK"
    NO_MATCH = "NO_MATCH"
    NO_SLOTS = "NO_SLOTS"
    INVALID_DATE = "INVALID_DATE"
    AMBIGUOUS_DATE = "AMBIGUOUS_DATE"
    DOCTOR_NOT_WORKING = "DOCTOR_NOT_WORKING"
    NOT_FOUND = "NOT_FOUND"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    SLOT_UNAVAILABLE = "SLOT_UNAVAILABLE"
    SLOT_TAKEN = "SLOT_TAKEN"
    LIMIT_REACHED = "LIMIT_REACHED"
    WITHIN_CUTOFF = "WITHIN_CUTOFF"
    ALREADY_CANCELLED = "ALREADY_CANCELLED"
    NONE = "NONE"
    CREATED = "CREATED"
    ALREADY_OPEN = "ALREADY_OPEN"
    INVALID_ARGS = "INVALID_ARGS"
    ERROR = "ERROR"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    FORBIDDEN = "FORBIDDEN"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    ACCOUNT_LOCKED = "ACCOUNT_LOCKED"
    RATE_LIMITED = "RATE_LIMITED"


# A tool call that failed, as opposed to one that answered "no": counted by the staff-handoff offer (GAP-32)
# and by the choice of model for the next turn (P6-S02-AC1).
FAILURE_CODES = frozenset(
    {
        ResultCode.INVALID_ARGS,
        ResultCode.ERROR,
        ResultCode.NOT_FOUND,
        ResultCode.SLOT_UNAVAILABLE,
        ResultCode.INVALID_DATE,
    }
)
