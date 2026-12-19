"""Family rules without a database (E06-S02-AC2, AC3; E06-S10-AC1, AC2, AC4)."""

from datetime import date

import pytest

from clinic.patients.domain.family import (
    DEFAULT_POLICY,
    RELATIONSHIPS,
    NewMember,
    RelationshipChange,
    age_on,
    changed_policy,
    member_problems,
    name_key,
    picker_label,
    picker_language,
    policy_from_doc,
    relationship_label,
)
from clinic.shared.errors import FieldProblem

TODAY = date(2026, 12, 20)


def codes(problems: NewMember | list[FieldProblem]) -> list[tuple[str, str]]:
    assert isinstance(problems, list), problems
    return [(problem.pointer, problem.code) for problem in problems]


def test_a_tenant_that_never_chose_offers_the_seven_fixed_codes_and_six_members() -> None:
    for doc in (None, {}, {"family": "not a section"}, {"family": {"max_members": 9, "relationships": []}}):
        policy = policy_from_doc(doc)
        assert [s.code for s in policy.relationships] == list(RELATIONSHIPS)
        assert RELATIONSHIPS == ("self", "spouse", "child", "parent", "sibling", "grandparent", "other")
        assert all(s.offered and s.label_en is None for s in policy.relationships)
        assert policy.max_members == 6


def test_a_stored_policy_round_trips_through_the_settings_document() -> None:
    changes = [
        RelationshipChange("sibling", offered=False, label_en="Brother or sister", label_hi="भाई या बहन")
    ]
    policy, problems = changed_policy(DEFAULT_POLICY, changes, 3)
    assert problems == []
    assert policy_from_doc({"family": policy.to_doc()}) == policy
    assert not policy.offers("sibling")
    assert policy.offers("parent")


@pytest.mark.parametrize("limit", [0, 7, 8])
def test_a_limit_outside_one_to_six_is_refused_with_the_abdm_reason(limit: int) -> None:
    policy, problems = changed_policy(DEFAULT_POLICY, None, limit)
    assert codes(problems) == [("/max_members", "out_of_range")]
    assert "ABDM-1124" in problems[0].message
    assert policy.max_members == 6


def test_codes_cannot_be_added_renamed_repeated_or_labelled_in_one_language() -> None:
    _, problems = changed_policy(
        DEFAULT_POLICY,
        [
            RelationshipChange("cousin", offered=True),
            RelationshipChange("Parent", offered=True),
            RelationshipChange("child", offered=True, label_en="Kid"),
            RelationshipChange("spouse", offered=True),
            RelationshipChange("spouse", offered=False),
        ],
        None,
    )
    assert codes(problems) == [
        ("/relationships/0/code", "unknown_code"),
        ("/relationships/1/code", "unknown_code"),
        ("/relationships/2/label_hi", "label_needs_both_languages"),
        ("/relationships/4/code", "duplicate"),
    ]


def test_a_hospital_must_offer_at_least_one_relationship() -> None:
    _, problems = changed_policy(
        DEFAULT_POLICY, [RelationshipChange(code, offered=False) for code in RELATIONSHIPS], None
    )
    assert codes(problems) == [("/relationships", "none_offered")]


@pytest.mark.parametrize(
    ("full_name", "born", "problem"),
    [
        ("Kamla Devi", date(2026, 12, 21), ("/date_of_birth", "in_future")),
        ("Kamla Devi", date(1906, 12, 19), ("/date_of_birth", "too_old")),
        ("K", date(1956, 1, 12), ("/full_name", "invalid_name")),
        ("K" * 101, date(1956, 1, 12), ("/full_name", "invalid_name")),
        ("Kamla 2", date(1956, 1, 12), ("/full_name", "invalid_name")),
    ],
)
def test_each_boundary_of_a_member_is_refused_per_field(
    full_name: str, born: date, problem: tuple[str, str]
) -> None:
    refused = member_problems(full_name, born, "female", "parent", today=TODAY, policy=DEFAULT_POLICY)
    assert codes(refused) == [problem]


def test_the_edges_themselves_are_accepted() -> None:
    for full_name, born in (("Ka", TODAY), ("K" * 100, date(1906, 12, 20))):
        member = member_problems(full_name, born, "female", "parent", today=TODAY, policy=DEFAULT_POLICY)
        assert isinstance(member, NewMember), member


def test_sex_and_relationship_must_be_known_and_offered() -> None:
    policy, _ = changed_policy(DEFAULT_POLICY, [RelationshipChange("sibling", offered=False)], None)
    refused = member_problems(
        "Gopal Iyer", date(1996, 5, 1), "unknown", "sibling", today=TODAY, policy=policy
    )
    assert codes(refused) == [("/sex", "invalid_choice"), ("/relationship", "invalid_choice")]
    me = member_problems("  Meera   Iyer ", date(1991, 5, 1), "female", "self", today=TODAY, policy=policy)
    assert me == NewMember("Meera Iyer", date(1991, 5, 1), "female", "self")


def test_one_person_spelled_two_ways_has_one_key() -> None:
    assert name_key("  kamla   DEVI ") == name_key("Kamla Devi")
    full_width = "".join(chr(ord(ch) + 0xFEE0) for ch in "KAMLA")  # NFKC folds full-width letters
    assert name_key(f"{full_width} Devi") == name_key("Kamla Devi")
    assert name_key("Kamla Devi") != name_key("Kamla Dev")


def test_age_turns_on_the_birthday() -> None:
    assert age_on(date(2008, 12, 20), TODAY) == 18
    assert age_on(date(2008, 12, 21), TODAY) == 17
    assert age_on(date(2008, 2, 29), date(2026, 2, 28)) == 17


def test_a_picker_row_reads_name_relationship_and_birth_date_in_the_conversation_language() -> None:
    born = date(2015, 7, 3)
    assert picker_label("Rohan Verma", "son", born, "en") == "Rohan Verma (son, 03 Jul 2015)"
    assert picker_label("Rohan Verma", "बेटा", born, "hi") == "Rohan Verma (बेटा, 03 जुलाई 2015)"
    assert picker_label("Rohan Verma", "son", None, "en") == "Rohan Verma (son)"
    assert [picker_language(tag) for tag in ("hi-IN", "HI", "en-IN", "ta-IN")] == ["hi", "hi", "en", "en"]


def test_a_hospitals_own_label_wins_and_the_standard_one_fills_in() -> None:
    policy, problems = changed_policy(
        DEFAULT_POLICY,
        [RelationshipChange("child", offered=True, label_en="son or daughter", label_hi="बेटा/बेटी")],
        None,
    )
    assert problems == []
    assert relationship_label(policy, "child", "en") == "son or daughter"
    assert relationship_label(policy, "child", "hi") == "बेटा/बेटी"
    assert relationship_label(policy, "parent", "en") == "parent"
    assert relationship_label(DEFAULT_POLICY, "child", "hi") == "संतान"
