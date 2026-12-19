"""What other contexts may read of the tenant's settings (backend LLD 6.1; P2-S06-T02, E09-S08-T02)."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from clinic.services.clinic_settings import ClinicSettingsView


@dataclass(frozen=True, slots=True)
class ProfileVisibility:
    """Which doctor-profile fields patients see (E09-S08): every patient surface filters by this."""

    visible_fields: frozenset[str]
    rating_summaries_public: bool


class EffectiveSettings(Protocol):
    """Settings as a branch works with them: the branch's override where it has one, else the hospital's.

    `ClinicSettingsView.sources` says where each value came from. A change made in this process is seen at
    once; other processes see it within 30 seconds (P2-S06-AC5).
    """

    async def effective_settings(self, branch_id: UUID | None = None) -> ClinicSettingsView:
        """The hospital's values without a branch. An id of no branch of the tenant raises
        `UnknownBranchError`."""
        ...

    async def profile_visibility(self) -> ProfileVisibility: ...
