"""Output guard step 3 (LLD 9.8, point 3; P6-S03-T06): the chat model sees placeholders only, so a redacted
value of the patient's in its own words blocks the reply, as AI tasks already do."""

import uuid

from langgraph.checkpoint.memory import InMemorySaver

from clinic.assistant.contracts import ModelMessage
from clinic.assistant.graph.nodes import _leaked, text_for
from clinic.assistant.graph.supervisor import build_graph
from clinic.assistant.guards.redaction import Redacted

from .test_chat_graph import TENANT_A, Gate, PhoneFinder, Script, run, turn


async def test_a_reply_carrying_the_patients_redacted_number_is_blocked() -> None:
    model = Script(ModelMessage("We will call 9876543210 back."))
    ctx = turn(model, Gate(), TENANT_A, uuid.uuid7(), PhoneFinder())
    state = await run(build_graph(InMemorySaver()), ctx, text="Call me on 9876543210")

    assert "9876543210" not in repr(model.requests[0].messages)  # the model was sent the placeholder
    assert state["reply"] == text_for("fallback", "en")
    assert state["guard"] == "leak"
    assert ctx.handoff_reason == "agent_failed"


def test_a_value_a_tool_result_carries_is_not_a_leak_and_part_of_a_word_is_not_the_value() -> None:
    redacted = Redacted("Book for <PERSON_1>", {"<PERSON_1>": "Ravi"}, {"PERSON": 1})
    assert _leaked(redacted, "Booked for Ravi at 10:30.", [])
    assert not _leaked(redacted, "Booked for Ravi at 10:30.", ['{"patient": "Ravi", "time": "10:30"}'])
    assert not _leaked(redacted, "Dr. Ravindra is free at 10:30.", [])
