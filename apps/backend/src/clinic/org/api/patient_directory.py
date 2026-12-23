"""The doctor directory for patients (E09-S03-T02; backend LLD 7.4): no sign-in, the tenant from the host,
published profiles only."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import Field, model_validator

from clinic.org.app.directory import Directory, DirectoryDoctor, DirectoryPage, DirectoryQuery
from clinic.platform.api.patient import Tenant
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import PlainText, QueryParams
from clinic.shared.geo import GeoPoint

router = APIRouter(route_class=StrictRoute)

LANGUAGE: str = r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}$"
SLUG = Annotated[str, Path(min_length=3, max_length=80, pattern=r"^[a-z0-9-]{3,80}$")]


class DirectoryParams(QueryParams):
    q: PlainText | None = Field(default=None, max_length=60)
    language: str | None = Field(default=None, max_length=35, pattern=LANGUAGE)
    city: PlainText | None = Field(default=None, max_length=80)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    branch: PlainText | None = Field(default=None, max_length=120)
    within_days: int | None = Field(default=None, ge=1, le=14)
    cursor: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _both_or_neither(self) -> DirectoryParams:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("give latitude and longitude together")
        return self


def directory(request: Request) -> Directory:
    found: Directory = request.app.state.directory
    return found


DirectoryDep = Annotated[Directory, Depends(directory)]


@router.get("/doctors")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="P")
async def list_doctors(
    query: Annotated[DirectoryParams, Query()], tenant: Tenant, doctors: DirectoryDep
) -> DirectoryPage:
    near = GeoPoint.of(query.latitude, query.longitude)
    return await doctors.search(
        DirectoryQuery(
            query.q, query.language, query.city, near, query.branch, query.within_days, query.cursor
        )
    )


@router.get("/doctors/{slug}")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="P")
async def doctor_profile(slug: SLUG, tenant: Tenant, doctors: DirectoryDep) -> DirectoryDoctor:
    return await doctors.profile(slug)
