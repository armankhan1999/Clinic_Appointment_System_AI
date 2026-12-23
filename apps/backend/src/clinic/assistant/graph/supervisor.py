"""The chat graph (E10-S01-T02, T03; backend LLD 9.2): input_guard, deterministic, router, the six
subgraphs, output_guard.

Every model-calling node sits between both guards; `MODEL_NODES` names them and the topology test checks
it (E10-S02-T04). A subgraph ends with model text for output_guard, or with a reply code rendered or a fixed
text, which goes straight to the end. One graph serves every tenant: the router never picks a subgraph the
tenant's plan lacks. The checkpointer keeps each conversation's state under `<tenant_id>:<conversation_id>`.
"""

from typing import Any, Final

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from clinic.assistant.graph.nodes import after_input_guard, deterministic, input_guard, output_guard, router
from clinic.assistant.graph.state import AssistantState
from clinic.assistant.graph.subgraphs import ROUTES
from clinic.assistant.graph.subgraphs.loop import build_subgraph

MODEL_NODES: Final = frozenset(ROUTES)
INPUT_GUARD, OUTPUT_GUARD, ROUTER = "input_guard", "output_guard", "router"


def build_graph(checkpointer: BaseCheckpointSaver[Any] | None) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(AssistantState)
    graph.add_node(INPUT_GUARD, input_guard)
    graph.add_node("deterministic", deterministic)
    graph.add_node(ROUTER, router)
    graph.add_node(OUTPUT_GUARD, output_guard)
    graph.add_edge(START, INPUT_GUARD)
    graph.add_conditional_edges(
        INPUT_GUARD, after_input_guard, {"deterministic": "deterministic", ROUTER: ROUTER, "done": END}
    )
    graph.add_edge("deterministic", END)
    graph.add_conditional_edges(ROUTER, lambda state: state["route"], {name: name for name in ROUTES})
    for name in ROUTES:
        graph.add_node(name, build_subgraph(name))
        graph.add_conditional_edges(
            name,
            lambda state: "check" if state.get("outcome") == "answer" else "done",
            {"check": OUTPUT_GUARD, "done": END},
        )
    graph.add_edge(OUTPUT_GUARD, END)
    return graph.compile(checkpointer=checkpointer)
