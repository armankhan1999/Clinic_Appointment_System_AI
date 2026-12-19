"""Problem codes of the organisation context (backend LLD 11.1)."""

from clinic.shared.errors import ProblemError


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
