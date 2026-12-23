"""The six subgraphs (E10-S01-T03; E10-S01-AC1, AC3, AC4): routing by rules and plan, the five-call
limit, and slot lists rendered by code whose buttons stage the booking through its own checks."""

import uuid
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from pydantic import AwareDatetime, BaseModel

from clinic.agent.tools import ToolContext, ToolRegistry, ToolResult, ToolSpec
from clinic.assistant.contracts import ModelMessage, ToolCall
from clinic.assistant.graph.nodes import CONFIRM, PICK, text_for
from clinic.assistant.graph.subgraphs import entitled_routes, route_for
from clinic.assistant.graph.subgraphs.loop import list_text
from clinic.assistant.graph.supervisor import build_graph
from clinic.domain.results import ResultCode

from .test_chat_graph import SLOT, TENANT_A, Gate, Script, run, turn

DOCTOR = str(uuid.UUID(int=7))
ALL = entitled_routes({"F15", "F17", "F19", "F20"})


def test_each_message_goes_to_its_subgraph_and_a_missing_plan_feature_falls_back_to_booking() -> None:
    assert route_for("I want to book Dr Rao tomorrow", ALL) == "booking"
    assert route_for("Is there parking near the hospital?", ALL) == "knowledge"
    assert route_for("Please cancel my appointment", ALL) == "booking"
    assert route_for("I want to talk to a human", ALL) == "handoff"
    assert route_for("Has my payment gone through?", ALL) == "payments_estimates"
    assert route_for("पार्किंग कहाँ है", ALL) == "knowledge"
    # Without F19 or F20 the payments subgraph is not compiled into the tenant's routing.
    basic = entitled_routes(set())
    assert "payments_estimates" not in basic
    assert "care_followup" not in basic
    assert route_for("Has my payment gone through?", basic) == "booking"
    # A message no rule matches continues the last turn's subgraph.
    assert route_for("and on Sunday?", ALL, "knowledge") == "knowledge"
    assert route_for("and on Sunday?", ALL, None) == "booking"


class Free(BaseModel):
    doctor_id: str
    date: str


class Book(BaseModel):
    doctor_id: uuid.UUID
    slot_start: AwareDatetime


async def free(ctx: ToolContext, args: Free) -> ToolResult:
    return ToolResult(
        ResultCode.OK,
        {
            "doctor": "Dr. Rao",
            "date": "Tuesday, 12 January",
            "slots": [{"slot_start": SLOT, "time": "10:30 AM"}, {"slot_start": SLOT, "time": "11:00 AM"}],
        },
    )


async def book(ctx: ToolContext, args: Book) -> ToolResult:
    assert ctx.stage is not None
    ctx.stage(
        "book",
        {"doctor_id": str(args.doctor_id), "slot_start": args.slot_start.isoformat(), "doctor": "Dr. Rao"},
    )
    return ToolResult(ResultCode.PENDING_CONFIRMATION, {"doctor": "Dr. Rao"})


REGISTRY = ToolRegistry(
    [
        ToolSpec("check_availability", "Free slots.", Free, free),
        ToolSpec("book_appointment", "Stage a booking.", Book, book),
    ]
)


def with_registry(gateway: Script, conversation: uuid.UUID) -> Any:
    ctx = turn(gateway, Gate(), TENANT_A, conversation)
    ctx.registry = REGISTRY
    return ctx


async def test_free_slots_are_rendered_by_code_and_a_tapped_slot_stages_the_booking() -> None:
    graph, conversation = build_graph(InMemorySaver()), uuid.uuid7()
    gateway = Script(
        ModelMessage(None, (ToolCall("c1", "check_availability", {"doctor_id": DOCTOR, "date": "tomorrow"}),))
    )

    listed = await run(graph, with_registry(gateway, conversation), text="Book Dr Rao tomorrow")

    assert len(gateway.requests) == 1  # no second model call to word the list
    assert listed["reply"].startswith(
        "Free times with Dr. Rao on Tuesday, 12 January:\n• 10:30 AM\n• 11:00 AM"
    )
    assert [b["label"] for b in listed["buttons"][0]] == ["10:30 AM", "11:00 AM"]
    tap = listed["buttons"][0][0]["payload"]
    assert tap.startswith(PICK)

    picked = await run(graph, with_registry(Script(), conversation), action=tap)

    assert picked["pending"]["kind"] == "book"
    assert picked["pending"]["params"]["slot_start"] == SLOT
    assert picked["buttons"][0][0]["payload"] == CONFIRM + picked["pending"]["token"]
    # A second tap of the same button finds no offer: nothing is staged twice.
    again = await run(graph, with_registry(Script(), conversation), action=tap)
    assert again["reply"] == text_for("expired", "en")


async def test_a_turn_stops_when_the_fifth_tool_call_completes_and_offers_staff() -> None:
    ask = ModelMessage(None, (ToolCall("c", "check_availability", {"doctor_id": "not-an-id", "time": "x"}),))
    gateway = Script(*[ask] * 6)
    ctx = turn(gateway, Gate(), TENANT_A, uuid.uuid7())

    state = await run(build_graph(InMemorySaver()), ctx, text="Book Dr Rao")

    assert ctx.calls == 5
    assert len(gateway.requests) == 5
    assert state["guard"] == "tool_limit"
    assert state["reply"] == list_text("limit", "en")
    assert state["buttons"][0][0]["label"] == text_for("staff", "en")
