"""Prices only from SQL tools (E10-S04-AC3, ADR-215): a fee from `get_fee` grounds the reply; the same amount
planted in a knowledge passage does not."""

import dataclasses
import uuid
from datetime import date, datetime
from typing import Any, Literal

from langgraph.checkpoint.memory import InMemorySaver

from clinic.agent.tools import ToolRegistry
from clinic.assistant.contracts import ModelMessage, ToolCall
from clinic.assistant.graph.supervisor import build_graph
from clinic.assistant.tools.knowledge import SEARCH_KNOWLEDGE
from clinic.assistant.tools.org import GET_FEE, VisitFees, rupees
from clinic.knowledge.app.retrieval import Passage
from clinic.org.contracts import FeeQuote

from .test_chat_graph import TENANT_A, Gate, Script, run, turn
from .test_knowledge_answers import Knowledge

DOCTOR = uuid.UUID(int=9)
QUESTION = "What are the consultation fees for Dr Rao?"


class Fees(VisitFees):
    def __init__(self) -> None:
        pass  # no database: the quote below is the fee master's answer

    async def quote(
        self,
        doctor_id: uuid.UUID,
        visit_type: Literal["new", "follow_up"],
        at: datetime | None,
        patient: uuid.UUID,
    ) -> FeeQuote:
        assert doctor_id == DOCTOR
        return FeeQuote(uuid.UUID(int=1), 80000, 80000, "INR", 0, date(2026, 4, 1), False, "local")


def asking(gateway: Script) -> Any:
    ctx = turn(gateway, Gate(), TENANT_A, uuid.uuid7())
    ctx.registry = ToolRegistry([SEARCH_KNOWLEDGE, GET_FEE])
    planted = Passage(uuid.UUID(int=3), "chunk", "Old leaflet", "Consultation costs Rs 500 only.", 0.03)
    ctx.services = dataclasses.replace(ctx.services, knowledge=Knowledge(planted), fees=Fees())
    return ctx


async def test_a_fee_from_get_fee_is_quoted() -> None:
    gateway = Script(
        ModelMessage(None, (ToolCall("f1", "get_fee", {"doctor_id": str(DOCTOR)}),)),
        ModelMessage("The consultation fee is ₹800."),
    )
    state = await run(build_graph(InMemorySaver()), asking(gateway), text=QUESTION)

    assert state["guard"] != "ungrounded"
    assert state["reply"] == "The consultation fee is ₹800."


async def test_a_fee_planted_in_a_passage_is_refused() -> None:
    gateway = Script(
        ModelMessage(None, (ToolCall("k1", "search_knowledge", {"question": QUESTION}),)),
        ModelMessage("The consultation is Rs 500."),
    )
    state = await run(build_graph(InMemorySaver()), asking(gateway), text=QUESTION)

    assert state["guard"] == "ungrounded"
    assert "500" not in state["reply"]


def test_rupees_are_written_as_the_grounding_check_reads_them() -> None:
    assert rupees(80000) == "₹800"
    assert rupees(150050) == "₹1,500.50"
