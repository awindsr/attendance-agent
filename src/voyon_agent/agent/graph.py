"""LangGraph assembly — wire nodes, conditional edges, compile with checkpointer.

The graph shape:

  START
    → detect_intent
    → [unknown? → clarify → detect_intent]
    → extract_parameters
    → [missing_params? → clarify → extract_parameters]
    → select_tool
    → [requires_confirmation? → confirm_write → [rejected? → generate_response]]
    → execute_tool
    → [error? → handle_error → generate_response]
    → generate_response
    → END

The provider is injected at build time — the graph never imports an adapter.
"""

from __future__ import annotations

import logging

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph

from voyon_agent.agent import nodes
from voyon_agent.agent.state import AgentState
from voyon_agent.providers.base import AttendanceProvider

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Routing functions (deterministic)
# ---------------------------------------------------------------------------

def _route_after_intent(state: dict) -> str:
    """After intent detection: unknown → clarify, else → extract."""
    if state.get("intent") == "unknown":
        return "clarify"
    return "extract_parameters"


def _route_after_params(state: dict) -> str:
    """After parameter extraction: missing params → clarify, else → select."""
    if state.get("missing_params"):
        return "clarify"
    return "select_tool"


def _route_after_select(state: dict) -> str:
    """After tool selection: write intent → confirm, else → execute."""
    if state.get("requires_confirmation"):
        return "confirm_write"
    return "execute_tool"


def _route_after_confirm(state: dict) -> str:
    """After write confirmation: approved → execute, rejected → respond."""
    if state.get("confirmed"):
        return "execute_tool"
    return "generate_response"


def _route_after_execute(state: dict) -> str:
    """After tool execution: error → handle_error, else → respond."""
    error = state.get("error")
    if error and error.get("retryable") and error.get("attempts", 0) <= 2:
        return "handle_error"
    if error:
        return "handle_error"
    return "generate_response"


def _route_after_error(state: dict) -> str:
    """After error handling: retryable → re-execute, else → respond."""
    error = state.get("error")
    if error and error.get("retryable") and error.get("attempts", 0) <= 2:
        return "execute_tool"
    return "generate_response"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def build_graph(
    provider: AttendanceProvider,
    checkpointer: AsyncSqliteSaver | None = None,
) -> StateGraph:
    """Assemble and compile the attendance agent graph.

    Parameters
    ----------
    provider:
        The ``AttendanceProvider`` implementation (real or fake).
    checkpointer:
        Required for interrupt/resume (HITL).  ``AsyncSqliteSaver`` for dev,
        Postgres for production.

    Returns
    -------
    Compiled LangGraph ``StateGraph`` ready for ``.ainvoke()``.
    """
    graph = StateGraph(AgentState)

    # --- Register nodes ---
    graph.add_node("detect_intent", nodes.detect_intent)
    graph.add_node("extract_parameters", nodes.extract_parameters)
    graph.add_node("clarify", nodes.clarify)
    graph.add_node("select_tool", nodes.select_tool)
    graph.add_node("confirm_write", nodes.confirm_write)
    graph.add_node("execute_tool", nodes.make_execute_tool(provider))  # DI here
    graph.add_node("handle_error", nodes.handle_error)
    graph.add_node("generate_response", nodes.generate_response)

    # --- Wire edges ---
    graph.add_edge(START, "detect_intent")

    graph.add_conditional_edges("detect_intent", _route_after_intent, {
        "clarify": "clarify",
        "extract_parameters": "extract_parameters",
    })

    # After clarification, re-run detection to re-evaluate the enriched query
    graph.add_edge("clarify", "detect_intent")

    graph.add_conditional_edges("extract_parameters", _route_after_params, {
        "clarify": "clarify",
        "select_tool": "select_tool",
    })

    graph.add_conditional_edges("select_tool", _route_after_select, {
        "confirm_write": "confirm_write",
        "execute_tool": "execute_tool",
    })

    graph.add_conditional_edges("confirm_write", _route_after_confirm, {
        "execute_tool": "execute_tool",
        "generate_response": "generate_response",
    })

    graph.add_conditional_edges("execute_tool", _route_after_execute, {
        "handle_error": "handle_error",
        "generate_response": "generate_response",
    })

    graph.add_conditional_edges("handle_error", _route_after_error, {
        "execute_tool": "execute_tool",
        "generate_response": "generate_response",
    })

    graph.add_edge("generate_response", END)

    # --- Compile ---
    logger.info("Compiling attendance agent graph (checkpointer=%s)", type(checkpointer).__name__)
    compiled = graph.compile(checkpointer=checkpointer)
    return compiled
