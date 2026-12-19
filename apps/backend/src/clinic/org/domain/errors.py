"""Problems a roster or fee change can end in (backend LLD 11.1 rows roster_overlap, travel_buffer_too_short,
managed_by_his). Extensions hold ids, codes and times only."""

from clinic.shared.errors import Conflict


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
