"""E09-S03-AC2 and E09-S06-AC2, AC3: nothing a doctor or the hospital pays for, and no rating, can move a
doctor in the directory or appear on a profile. The test fails as soon as such a field is added to the
doctors table, the directory's answers or the ranking facts."""

import dataclasses
import re

from clinic.db.models import Doctor
from clinic.org.api.profiles import ProfileOut
from clinic.org.app.directory import BranchPlace, DirectoryDoctor, DirectoryPage, NextSlot
from clinic.org.domain.ranking import RankFacts, directory_key
from clinic.org.infra.models import DoctorBranch

# Matched on the words of a snake_case name, so "start" is not "star".
FORBIDDEN = re.compile(
    r"^(paid|sponsor\w*|boost\w*|promot\w*|featured|placement|weight|priority|rating\w*|stars?|reviews?|score)$"
)


def test_no_table_column_or_answer_field_can_buy_or_rate_a_place() -> None:
    names = {
        "doctors": {column.name for column in Doctor.__table__.columns},
        "doctor_branches": {column.name for column in DoctorBranch.__table__.columns},
        **{
            shape.__name__: {field.name for field in dataclasses.fields(shape)}
            for shape in (DirectoryDoctor, DirectoryPage, BranchPlace, NextSlot, RankFacts, ProfileOut)
        },
    }
    found = {
        f"{where}.{name}"
        for where, fields in names.items()
        for name in fields
        if any(FORBIDDEN.match(word) for word in name.split("_"))
    }
    assert found == set()


def test_the_order_uses_slot_distance_and_language_only() -> None:
    assert [field.name for field in dataclasses.fields(RankFacts)] == [
        "doctor_id",
        "name",
        "next_free",
        "distance_km",
        "language_match",
    ]
    assert directory_key.__code__.co_varnames[: directory_key.__code__.co_argcount] == ("facts",)
