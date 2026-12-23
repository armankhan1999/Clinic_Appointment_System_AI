"""Knowledge answers (E10-S04-AC1, AC3, AC6): sources rendered by code, passages never evidence for a time or
an amount, and a test booking answered with its preparation item and handed to staff without a model call."""

import dataclasses
import uuid
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from clinic.agent.tools import ToolRegistry
from clinic.assistant.contracts import ModelMessage, ToolCall
from clinic.assistant.graph.nodes import text_for
from clinic.assistant.graph.supervisor import build_graph
from clinic.assistant.tools.knowledge import SEARCH_KNOWLEDGE
from clinic.knowledge.app.retrieval import Passage, query_terms

from .test_chat_graph import TENANT_A, Gate, Script, run, turn

FASTING = "Fast for 10 to 12 hours before a lipid profile. Water is fine."


class Knowledge:
    def __init__(self, *passages: Passage) -> None:
        self.passages = passages
        self.gaps: list[str] = []

    async def search(self, question: str, *, locale: str) -> tuple[Passage, ...]:
        return self.passages

    async def record_gap(self, question: str, *, locale: str, channel: str) -> None:
        self.gaps.append(question)


def asking(gateway: Script, knowledge: Knowledge) -> Any:
    ctx = turn(gateway, Gate(), TENANT_A, uuid.uuid7())
    ctx.registry = ToolRegistry([SEARCH_KNOWLEDGE])
    ctx.services = dataclasses.replace(ctx.services, knowledge=knowledge)
    return ctx


def search(question: str) -> ModelMessage:
    return ModelMessage(None, (ToolCall("k1", "search_knowledge", {"question": question}),))


PASSAGE = Passage(uuid.UUID(int=1), "chunk", "Lab preparation guide", FASTING, 0.03)


async def test_a_passage_answer_carries_its_source_added_by_code() -> None:
    question = "What should I know about visiting hours?"
    gateway = Script(search(question), ModelMessage("Fast for 10 to 12 hours."))
    ctx = asking(gateway, Knowledge(PASSAGE))

    state = await run(build_graph(InMemorySaver()), ctx, text=question)

    source = text_for("source", "en") + "Lab preparation guide"
    assert state["reply"] == "Fast for 10 to 12 hours.\n\n" + source


async def test_a_clock_time_or_amount_from_a_passage_is_never_grounded() -> None:
    rule = "Visiting hours are 4:00 PM to 6:00 PM."
    timed = Passage(uuid.UUID(int=2), "chunk", "Visiting rules", rule, 0.03)
    gateway = Script(search("When are visiting hours?"), ModelMessage("Visiting hours start at 4:00 PM."))
    ctx = asking(gateway, Knowledge(timed))

    state = await run(build_graph(InMemorySaver()), ctx, text="When are visiting hours?")

    assert state["guard"] == "ungrounded"
    assert "4:00" not in state["reply"]


async def test_nothing_relevant_records_a_gap_and_the_model_is_told_not_to_guess() -> None:
    gateway = Script(search("Do you have a helipad?"), ModelMessage("I do not have that information."))
    knowledge = Knowledge()
    ctx = asking(gateway, knowledge)

    await run(build_graph(InMemorySaver()), ctx, text="Do you have a helipad?")

    assert knowledge.gaps == ["Do you have a helipad?"]
    told = str(gateway.requests[1].messages[-1])
    assert "NOT_FOUND" in told
    assert "Never guess" in told


async def test_a_test_booking_quotes_the_preparation_item_and_hands_off_without_a_model_call() -> None:
    gateway = Script()
    ctx = asking(gateway, Knowledge(PASSAGE))

    state = await run(build_graph(InMemorySaver()), ctx, text="I want to book a lipid profile test tomorrow")

    assert gateway.requests == []
    assert state["guard"] == "test_handoff"
    assert state.get("pending") is None
    assert ctx.handoff_reason == "patient_requested"
    assert state["reply"].startswith(FASTING + "\n\n" + text_for("source", "en") + "Lab preparation guide")
    assert state["reply"].endswith(text_for("test_handoff", "en"))


def test_query_terms_keep_only_words_safe_for_to_tsquery() -> None:
    assert query_terms("What's the PREP for lipid-profile? '); DROP TABLE x;--") == (
        "prep | lipid | profile | drop | table"
    )
    assert query_terms("लिपिड टेस्ट की तैयारी") == "लिपिड | टेस्ट | की | तैयारी"
    assert query_terms("?? !!") == ""
