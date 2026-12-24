"""The patients context's services, shared by the staff app and the mounted patient app."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from clinic.patients.app.chain_record import PersonRecord
from clinic.patients.app.change_requests import ChangeRequests
from clinic.patients.app.children_report import ChildrenConsents
from clinic.patients.app.claim_review import ClaimReview
from clinic.patients.app.claims import ProfileClaims
from clinic.patients.app.family import FamilyLinks
from clinic.patients.app.family_edits import FamilyEdits
from clinic.patients.app.family_settings import FamilySettings
from clinic.patients.app.registry import PersonDirectory


@dataclass(frozen=True)
class PatientsServices:
    family: FamilyLinks
    edits: FamilyEdits
    change_requests: ChangeRequests
    family_settings: FamilySettings
    directory: PersonDirectory
    record: PersonRecord
    children_consents: ChildrenConsents
    claims: ProfileClaims
    claim_review: ClaimReview


def patients_services(request: Request) -> PatientsServices:
    services: PatientsServices = request.app.state.patients
    return services


Patients = Annotated[PatientsServices, Depends(patients_services)]
