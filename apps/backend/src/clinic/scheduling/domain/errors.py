"""Problems a booking can end in (backend LLD 11.1 catalogue rows slot_taken, slot_unavailable, limit_reached,
his_unavailable). Details are plain English for staff; extensions hold ids, codes and times only."""

from clinic.shared.errors import Conflict, ProblemError


class SlotTaken(Conflict):
    """Someone else booked or holds the slot. `alternatives` lists the next free slots of the same search."""

    code = "SLOT_TAKEN"
    title = "Slot taken"


class HoldExpired(Conflict):  # name fixed by backend LLD 11.1 err-hold_expired
    """The booking hold ran out (or was let go) before Confirm."""

    code = "HOLD_EXPIRED"
    title = "Hold expired"


class SlotUnavailableError(Conflict):
    """Outside working hours, on leave, on a holiday, in the past or outside the booking window."""

    code = "SLOT_UNAVAILABLE"
    title = "Slot not available"


class LimitReachedError(Conflict):
    """A per-person booking limit; `reason` is max_upcoming or same_doctor_same_day."""

    code = "LIMIT_REACHED"
    title = "Booking limit reached"


class HisUnavailableError(ProblemError):
    """The branch's HIS does not answer, so its availability is unconfirmed and cannot be booked instantly."""

    code = "HIS_UNAVAILABLE"
    status = 503
    title = "Hospital system unavailable"
    retryable = True
