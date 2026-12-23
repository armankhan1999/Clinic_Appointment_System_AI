"""What the model is sent (E10-S01-T06; E10-S01-AC5): prompts take tenant slots only, the patient's
identifiers reach the model as placeholders. That each version runs with the tools it was logged with is
tests/unit/test_prompt_versions.py."""

import uuid

from langgraph.checkpoint.memory import InMemorySaver

from clinic.assistant.contracts import ModelMessage, UserMessage
from clinic.assistant.graph.supervisor import build_graph
from clinic.assistant.prompts.registry import SLOTS, load_prompt
from clinic.assistant.wiring import CHAT_PROMPT, KNOWLEDGE_PROMPT, chat_registry

from .test_chat_graph import TENANT_A, Gate, PhoneFinder, Script, run, turn

PHONE = "9876543210"
CHAT_PROMPTS = (CHAT_PROMPT, KNOWLEDGE_PROMPT)
TENANT_SLOTS = {
    "clinic_name": "Sunrise Hospital",
    "today": "Monday, 2027-01-11",
    "time_zone": "Asia/Kolkata",
    "phone": "+911140000000",
}


def test_ac5_every_chat_prompt_is_filled_from_tenant_settings_only() -> None:
    assert set(TENANT_SLOTS) == SLOTS
    for key, version in CHAT_PROMPTS:
        text = load_prompt(key, version).render(**TENANT_SLOTS)
        assert "$" not in text.replace("$$", "")
        assert TENANT_SLOTS["clinic_name"] in text


async def test_ac5_a_patients_number_reaches_the_model_as_a_placeholder() -> None:
    gateway = Script(ModelMessage("We will call you back."))
    ctx = turn(gateway, Gate(), TENANT_A, uuid.uuid7(), PhoneFinder())
    await run(build_graph(InMemorySaver()), ctx, text=f"Please call me on {PHONE} about my visit")

    [request] = gateway.requests
    sent = [request.system, *(m.text for m in request.messages if isinstance(m, UserMessage))]
    assert all(PHONE not in part for part in sent)
    assert any("<PHONE_1>" in part for part in sent)


IDENTITIES = {
    "patient_id",
    "account_holder_id",
    "tenant_id",
    "branch_id",
    "phone",
    "conversation_id",
    "staff_id",
}


def test_no_chat_tool_takes_a_patient_or_tenant_identity_from_the_model() -> None:
    """E10-S02-AC4: tools run only with the session's ids; an injected id has no argument to land in."""
    taken = {
        spec.name: sorted(IDENTITIES & set(spec.args_model.model_fields)) for spec in chat_registry().specs
    }
    assert {name: fields for name, fields in taken.items() if fields} == {}
    assert all(spec.args_model.model_config.get("extra") == "forbid" for spec in chat_registry().specs)
