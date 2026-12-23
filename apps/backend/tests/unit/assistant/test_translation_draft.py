"""A machine draft keeps the English text's placeholders, numbers and times (E10-S05-AC3; E10-S05-T03)."""

import pytest

from clinic.assistant.app.translation import same_facts, translation_draft_task

ENGLISH = "This sounds like an emergency. Please call {number} now, or call 108 or 112 before 10:30."


@pytest.mark.parametrize(
    ("draft", "kept"),
    [
        ("यह आपातकाल लगता है। कृपया अभी {number} पर कॉल करें, या 10:30 से पहले 108 या 112 पर कॉल करें।", True),
        ("यह आपातकाल लगता है। कृपया अभी {number} पर कॉल करें, या १०:३० से पहले १०८ या ११२ पर कॉल करें।", True),
        ("यह आपातकाल लगता है। कृपया अभी पर कॉल करें, या 10:30 से पहले 108 या 112 पर कॉल करें।", False),
        ("यह आपातकाल लगता है। कृपया अभी {number} {number} पर कॉल करें, या 10:30 से पहले 108 या 112।", False),
        ("यह आपातकाल लगता है। कृपया अभी {phone} पर कॉल करें, या 10:30 से पहले 108 या 112 पर कॉल करें।", False),
        ("यह आपातकाल लगता है। कृपया अभी {number} पर कॉल करें, या 11:30 से पहले 108 या 112 पर कॉल करें।", False),
        ("यह आपातकाल लगता है। कृपया अभी {number} पर कॉल करें, या 10:30 से पहले 108 पर कॉल करें।", False),
        ("यह आपातकाल लगता है। कृपया अभी {number} पर कॉल करें, या 10:30 से पहले 108, 112 या 100 पर।", False),
    ],
)
def test_a_draft_that_changes_a_placeholder_number_or_time_is_refused(draft: str, kept: bool) -> None:
    assert same_facts(draft, [ENGLISH]) is kept


def test_grouping_commas_are_not_a_different_number() -> None:
    assert same_facts("कृपया 2000 अक्षरों से कम लिखें।", ["Please keep it under 2,000 characters."])


def test_the_task_reads_the_hospitals_text_only_through_the_translation_route() -> None:
    task = translation_draft_task()
    assert (task.name, task.purpose, task.route, task.patient_text) == (
        "translation_draft",
        "translation",
        "summary",
        False,
    )
    assert "placeholder" in task.system
