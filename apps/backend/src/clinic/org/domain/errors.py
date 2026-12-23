"""Problem codes of the organisation context (backend LLD 11.1), among them the rows roster_overlap,
travel_buffer_too_short and managed_by_his that a roster or fee change can end in. Extensions hold ids, codes
and times only."""

from clinic.shared.errors import Conflict, ProblemError


class GoLiveChecklistIncomplete(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """Activation while go-live checklist items are open; `open_items` lists their codes (E01-S02-AC2)."""

    code = "GOLIVE_CHECKLIST_INCOMPLETE"
    status = 409
    title = "Go-live checklist incomplete"


class BranchHasFutureAppointments(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """Deactivation while booked future appointments exist; `count` says how many (E01-S02-AC4)."""

    code = "BRANCH_HAS_FUTURE_APPOINTMENTS"
    status = 409
    title = "Branch has future appointments"


class DepartmentInUse(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """Deleting a department doctors are linked to; deactivating it is the alternative (E01-S03-AC3)."""

    code = "DEPARTMENT_IN_USE"
    status = 409
    title = "Department in use"


class RosterOverlapError(Conflict):
    """The doctor already has a session then, at this or another branch; `session` names it."""

    code = "ROSTER_OVERLAP"
    title = "Sessions overlap"


class TravelBufferTooShortError(Conflict):
    """Two sessions at different branches leave less than the hospital's travel buffer between them."""

    code = "TRAVEL_BUFFER_TOO_SHORT"
    title = "Not enough time to travel"


class ManagedByHisError(Conflict):
    """The branch's hospital system is the master of this data; change it there."""

    code = "MANAGED_BY_HIS"
    title = "Managed by the hospital system"


class AffectedBookingsError(Conflict):
    """The change leaves booked appointments outside the doctor's hours; `affected` lists them."""

    title = "Booked appointments affected"


class HolidayExistsError(Conflict):
    """The branch, or every branch, already has a holiday on that day (uq_holidays_day)."""

    code = "HOLIDAY_EXISTS"
    title = "Holiday already recorded"


class SegregationOfDutiesError(ProblemError):
    """The person who last edited a doctor profile, or its registration number, cannot also approve it
    (E09-S01-AC1, AC3; backend LLD 7.3)."""

    code = "SEGREGATION_OF_DUTIES"
    status = 403
    title = "Someone else must approve this"
