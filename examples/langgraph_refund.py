"""LangGraph runs a step again: with and without the guard.

    uv sync --extra langgraph
    uv run python examples/langgraph_refund.py

No model is needed: the "model" here asks for one refund. The network drops after the refund
is made and before LangGraph has saved the step, so LangGraph retries the step.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import RetryPolicy

from nottwice import Blind
from nottwice.adapters.functions import GuardedTools
from nottwice.adapters.langgraph_node import guarded_tool_node

refunds: list[int] = []


def refund(order_id: str, amount: int) -> str:
    """Refund part of an order. This service has no protection against a repeat."""
    refunds.append(amount)
    return "refunded"


def model(state: MessagesState) -> dict[str, Any]:
    if isinstance(state["messages"][-1], ToolMessage):
        return {"messages": [AIMessage("The refund is made.")]}
    call = {"name": "refund", "args": {"order_id": "1042", "amount": 10}, "id": "call_1"}
    return {"messages": [AIMessage("", tool_calls=[call])]}


def run(tools_node: Runnable[Any, Any]) -> None:
    drops = [True]

    def tools_step(state: MessagesState, config: RunnableConfig) -> Any:
        update = tools_node.invoke(state, config)
        if drops:
            drops.pop()
            raise ConnectionError("the network dropped")
        return update

    graph = StateGraph(MessagesState)
    graph.add_node("model", model)
    graph.add_node("tools", tools_step, retry_policy=RetryPolicy(max_attempts=2))
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", lambda s: "tools" if s["messages"][-1].tool_calls else END)
    graph.add_edge("tools", "model")
    graph.compile().invoke({"messages": [("user", "Refund 10 on order 1042.")]})


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        tools = GuardedTools(Path(folder) / "journal.db")
        tools.guarded(Blind(identify=("order_id", "amount")))(refund)
        for name, node in [
            ("ToolNode", ToolNode([refund])),
            ("guarded_tool_node", guarded_tool_node(tools)),
        ]:
            refunds.clear()
            run(node)
            print(f"{name:18} refunds made: {len(refunds)}")
        tools.guard.journal.close()


if __name__ == "__main__":
    main()
