"""The desk's person search names its branch as a JSON string (E01-S07-AC5): the body must take it."""

import uuid

from clinic.patients.api.staff import MobileSearch


def test_a_branch_id_string_is_taken_as_the_branch_to_search() -> None:
    branch = uuid.uuid7()

    body = MobileSearch.model_validate({"mobile": "98765 43210", "branch_id": str(branch)})

    assert body.branch_id == branch
