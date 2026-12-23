"""The chat graph (E10-S01-T02; backend LLD 9.2): input_guard, deterministic, agent, output_guard.

Every model-calling node sits between both guards; `MODEL_NODES` names them and the topology test checks
it (E10-S02-T04). One graph serves every tenant; the checkpointer keeps each conversation's state under
its thread id `<tenant_id>:<conversation_id>`.
"""

from typing import Any, Final

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from clinic.assistant.graph.nodes import after_input_guard, agent, deterministic, input_guard, output_guard
from clinic.assistant.graph.state import AssistantState

MODEL_NODES: Final = frozenset({"agent"})
INPUT_GUARD, OUTPUT_GUARD = "input_guard", "output_guard"


def build_graph(checkpointer: BaseCheckpointSaver[Any] | None) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(AssistantState)
    graph.add_node(INPUT_GUARD, input_guard)
    graph.add_node("deterministic", deterministic)
    graph.add_node("agent", agent)
    graph.add_node(OUTPUT_GUARD, output_guard)
    graph.add_edge(START, INPUT_GUARD)
    graph.add_conditional_edges(
        INPUT_GUARD, after_input_guard, {"deterministic": "deterministic", "agent": "agent", "done": END}
    )
    graph.add_edge("deterministic", END)
    graph.add_conditional_edges(
        "agent",
        lambda state: "check" if state.get("outcome") == "answer" else "done",
        {"check": OUTPUT_GUARD, "done": END},
    )
    graph.add_edge(OUTPUT_GUARD, END)
    return graph.compile(checkpointer=checkpointer)
