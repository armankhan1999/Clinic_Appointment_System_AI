"""Department names per language with the English fallback (E01-S03-AC7, E01-S03-T04), against Postgres with
row-level security on. North Hospital (tests/integration/hospitals.py) is on the Hospital plan here.
"""

import uuid

from clinic.identity.app.staff_auth import staff_context
from clinic.shared.tenancy import tenant_scope

from ..hospitals import Hospitals
from ..test_staff_sign_in_api import world
from .test_departments import DEPARTMENTS, add, hospital, one

__all__ = ["hospital", "world"]

TENANT = "/api/v1/tenant/settings"
HINDI_CARDIOLOGY = "हृदय रोग विभाग"


async def test_ac7_an_untranslated_department_shows_in_english_and_is_marked(hospital: Hospitals) -> None:
    hospitals, north = hospital, hospital.world.north
    languages = await hospitals.patch(TENANT, {"enabled_languages": ["en", "hi"]}, '"1"')
    assert languages.status_code == 200, languages.text
    cardiology = await add(hospitals, {"specialty_code": "cardiology"})
    ent = await add(hospitals, {"specialty_code": "ent"})

    named = await hospitals.patch(
        one(cardiology.json()["id"]),
        {"names": [{"locale": "hi", "name": HINDI_CARDIOLOGY}]},
        cardiology.headers["ETag"],
    )
    assert named.status_code == 200, named.text
    assert (named.json()["names"], named.json()["missing_languages"]) == ({"hi": HINDI_CARDIOLOGY}, [])
    listed = {each["code"]: each for each in (await hospitals.world.client.get(DEPARTMENTS)).json()["items"]}
    assert listed["ent"]["missing_languages"] == ["hi"], "the console marks the missing Hindi name"
    [stored] = await hospitals.run(
        north,
        "select status, approved_by from translation_strings where message_key = :key and locale = 'hi'",
        key=f"department.{cardiology.json()['id']}.name",
    )
    assert (stored.status, stored.approved_by) == ("approved", hospitals.world.staff[north])

    service = hospitals.departments()
    with tenant_scope(staff_context(north, uuid.uuid7())):
        in_hindi = await service.display_names("hi")
    assert in_hindi == {
        uuid.UUID(cardiology.json()["id"]): HINDI_CARDIOLOGY,
        uuid.UUID(ent.json()["id"]): "ENT",
    }, "a Hindi chat sees the English name where no Hindi one is approved"

    tamil = await hospitals.patch(
        one(ent.json()["id"]), {"names": [{"locale": "ta", "name": "காது"}]}, ent.headers["ETag"]
    )
    assert (tamil.status_code, tamil.json()["errors"][0]["code"]) == (422, "not_enabled"), tamil.text

    cleared = await hospitals.patch(
        one(cardiology.json()["id"]), {"names": [{"locale": "hi", "name": ""}]}, named.headers["ETag"]
    )
    assert cleared.status_code == 200, cleared.text
    assert (cleared.json()["names"], cleared.json()["missing_languages"]) == ({}, ["hi"])
