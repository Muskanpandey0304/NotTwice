"""The LangGraph node: a step that LangGraph runs again sends nothing twice."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, RetryPolicy, interrupt

from nottwice import Keyed
from nottwice.adapters.functions import GuardedTools
from nottwice.adapters.langgraph_node import guarded_tool_node, tool_schemas

REFUND = {"order_id": "1042", "amount": 10}
ASK = {"messages": [("user", "Refund 10 on order 1042.")]}


def _call(name: str = "refund", args: dict[str, Any] = REFUND, id: str = "call_0") -> Any:
    return {"name": name, "args": args, "id": id}


def _tools(journal: Path, refunds: list[int]) -> GuardedTools:
    """A new process, as far as the journal can tell."""
    tools = GuardedTools(journal)

    @tools.guarded(Keyed(identify=("order_id", "amount")))
    def refund(order_id: str, amount: int, idempotency_key: str) -> dict[str, str]:
        """Refund part of an order."""
        refunds.append(amount)
        return {"refund": f"R{len(refunds)}"}

    @tools.read
    def find_order(order_id: str) -> str:
        """Look an order up."""
        if order_id != "1042":
            raise KeyError(order_id)
        return "delivered"

    tools.recover()
    return tools


def _app(
    node: Runnable[Any, Any],
    turns: list[list[Any]],
    saver: InMemorySaver,
    *,
    faults: dict[str, int] | None = None,
    retry: RetryPolicy | None = None,
) -> Any:
    """A graph whose model asks for turns[0], then turns[1] and so on, then stops. `faults`
    break the tools step after the tools have run and before LangGraph has saved the step."""
    faults = {} if faults is None else faults

    def agent(state: MessagesState) -> dict[str, Any]:
        turn = sum(isinstance(message, AIMessage) for message in state["messages"])
        asked = turns[turn] if turn < len(turns) else []
        return {"messages": [AIMessage(content="" if asked else "done", tool_calls=asked)]}

    def step(state: MessagesState, config: RunnableConfig) -> Any:
        update = node.invoke(state, config)
        if faults.get("fail"):
            faults["fail"] -= 1
            raise ConnectionError("the step stops here")
        if faults.get("pause"):
            interrupt("look first")
        return update

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent)
    graph.add_node("tools", step, retry_policy=retry)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", lambda s: "tools" if s["messages"][-1].tool_calls else END)
    graph.add_edge("tools", "agent")
    return graph.compile(checkpointer=saver)


def _thread() -> RunnableConfig:
    return {"configurable": {"thread_id": "t1"}}


Make = Callable[[], Runnable[Any, Any]]  # a tools node, as a new process would build it


def _after_an_interrupt(make: Make, saver: InMemorySaver) -> None:
    app = _app(make(), [[_call()]], saver, faults={"pause": 1})
    app.invoke(ASK, _thread())
    app.invoke(Command(resume=True), _thread())


def _after_a_retry(make: Make, saver: InMemorySaver) -> None:
    retry = RetryPolicy(max_attempts=2, initial_interval=0.01)
    _app(make(), [[_call()]], saver, faults={"fail": 1}, retry=retry).invoke(ASK, _thread())


def _after_a_crash(make: Make, saver: InMemorySaver) -> None:
    app = _app(make(), [[_call()]], saver, faults={"fail": 1})
    with pytest.raises(ConnectionError):
        app.invoke(ASK, _thread())
    app.invoke(None, _thread())


def _after_a_restart(make: Make, saver: InMemorySaver) -> None:
    with pytest.raises(ConnectionError):
        _app(make(), [[_call()]], saver, faults={"fail": 1}).invoke(ASK, _thread())
    _app(make(), [[_call()]], saver).invoke(None, _thread())


def _from_an_earlier_checkpoint(make: Make, saver: InMemorySaver) -> None:
    app = _app(make(), [[_call()]], saver)
    app.invoke(ASK, _thread())
    before_tools = next(s for s in app.get_state_history(_thread()) if s.next == ("tools",))
    app.invoke(None, before_tools.config)


RERUNS = [
    _after_an_interrupt,
    _after_a_retry,
    _after_a_crash,
    _after_a_restart,
    _from_an_earlier_checkpoint,
]


@pytest.mark.parametrize("rerun", RERUNS)
def test_a_plain_tool_node_refunds_twice_when_the_step_runs_again(
    rerun: Callable[[Make, InMemorySaver], None],
) -> None:
    refunds: list[int] = []

    def refund(order_id: str, amount: int) -> str:
        """Refund part of an order."""
        refunds.append(amount)
        return "ok"

    rerun(lambda: ToolNode([refund]), InMemorySaver())
    assert refunds == [10, 10]


@pytest.mark.parametrize("rerun", RERUNS)
def test_the_guarded_node_refunds_once_when_the_step_runs_again(
    rerun: Callable[[Make, InMemorySaver], None], tmp_path: Path
) -> None:
    refunds: list[int] = []
    rerun(lambda: guarded_tool_node(_tools(tmp_path / "j.db", refunds)), InMemorySaver())
    assert refunds == [10]


def test_the_model_reads_the_receipt(tmp_path: Path) -> None:
    node = guarded_tool_node(_tools(tmp_path / "j.db", []))
    state = _app(node, [[_call()]], InMemorySaver()).invoke(ASK, _thread())
    answer = next(m for m in state["messages"] if isinstance(m, ToolMessage))
    assert (answer.status, answer.tool_call_id) == ("success", "call_0")
    receipt = json.loads(str(answer.content))
    assert (receipt["status"], receipt["result"]) == ("done", {"refund": "R1"})


def test_asking_for_it_again_is_a_new_request(tmp_path: Path) -> None:
    refunds: list[int] = []
    node = guarded_tool_node(_tools(tmp_path / "j.db", refunds))
    _app(node, [[_call()], [_call()]], InMemorySaver()).invoke(ASK, _thread())
    assert refunds == [10, 10]


def _only_the_tools_step(
    step: Any, saver: InMemorySaver | None = None, retry: RetryPolicy | None = None
) -> Any:
    """For a reply that is already there."""
    graph = StateGraph(MessagesState)
    graph.add_node("tools", step, retry_policy=retry)
    graph.add_edge(START, "tools")
    graph.add_edge("tools", END)
    return graph.compile(checkpointer=saver)


@pytest.mark.parametrize("threads", [("t1", "t2"), (None, None)])
def test_two_conversations_given_the_same_reply_are_two_requests(
    threads: tuple[str | None, str | None], tmp_path: Path
) -> None:
    refunds: list[int] = []
    node = guarded_tool_node(_tools(tmp_path / "j.db", refunds))
    app = _only_the_tools_step(node, InMemorySaver() if threads[0] else None)
    # LangChain's response cache hands out a reply again, message ID and all.
    reply = AIMessage(content="", tool_calls=[_call()], id="from-the-cache")
    for thread in threads:
        app.invoke({"messages": [reply]}, {"configurable": {"thread_id": thread} if thread else {}})
    assert refunds == [10, 10]


def test_a_retry_in_a_graph_without_a_thread_is_still_one_call(tmp_path: Path) -> None:
    refunds: list[int] = []
    node = guarded_tool_node(_tools(tmp_path / "j.db", refunds))
    failures = [1]

    def step(state: MessagesState, config: RunnableConfig) -> Any:
        update = node.invoke(state, config)
        if failures and failures.pop():
            raise ConnectionError("the step stops here")
        return update

    app = _only_the_tools_step(step, retry=RetryPolicy(max_attempts=2, initial_interval=0.01))
    app.invoke({"messages": [AIMessage(content="", tool_calls=[_call()])]})
    assert (refunds, failures) == ([10], [])


def test_going_back_to_before_the_model_asks_it_again(tmp_path: Path) -> None:
    refunds: list[int] = []
    app = _app(guarded_tool_node(_tools(tmp_path / "j.db", refunds)), [[_call()]], InMemorySaver())
    app.invoke(ASK, _thread())
    history = list(app.get_state_history(_thread()))
    before_model = [s for s in history if s.next == ("agent",)][-1]  # the first one
    app.invoke(None, before_model.config)
    assert refunds == [10, 10]  # the model's new reply is a new request: a documented limit


@pytest.mark.parametrize("ids", [("a", "b"), ("call_0", "call_0"), (None, None)])
def test_two_identical_calls_in_one_reply_are_both_made_and_neither_twice(
    ids: tuple[str | None, str | None], tmp_path: Path
) -> None:
    refunds: list[int] = []
    turns = [[_call(id=ids[0] or ""), _call(id=ids[1] or "")]]
    app = _app(
        guarded_tool_node(_tools(tmp_path / "j.db", refunds)),
        turns,
        InMemorySaver(),
        faults={"fail": 1},
    )
    with pytest.raises(ConnectionError):
        app.invoke(ASK, _thread())
    app.invoke(None, _thread())
    assert refunds == [10, 10]


def test_an_async_graph_refunds_once_when_the_step_runs_again(tmp_path: Path) -> None:
    refunds: list[int] = []
    tools = GuardedTools(tmp_path / "j.db")

    @tools.guarded(Keyed(identify=("order_id", "amount")))
    async def refund(order_id: str, amount: int, idempotency_key: str) -> str:
        refunds.append(amount)
        return "ok"

    @tools.read
    async def find_order(order_id: str) -> str:
        return "delivered"

    node, failures = guarded_tool_node(tools), [1]

    async def step(state: MessagesState, config: RunnableConfig) -> Any:
        update = await node.ainvoke(state, config)
        if failures and failures.pop():
            raise ConnectionError("the step stops here")
        return update

    def agent(state: MessagesState) -> dict[str, Any]:
        if isinstance(state["messages"][-1], ToolMessage):
            return {"messages": [AIMessage(content="done")]}
        calls = [_call("find_order", {"order_id": "1042"}, "a"), _call(id="b")]
        return {"messages": [AIMessage(content="", tool_calls=calls)]}

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent)
    graph.add_node("tools", step)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", lambda s: "tools" if s["messages"][-1].tool_calls else END)
    graph.add_edge("tools", "agent")
    app: Any = graph.compile(checkpointer=InMemorySaver())

    async def run() -> Any:
        with pytest.raises(ConnectionError):
            await app.ainvoke(ASK, _thread())
        return await app.ainvoke(None, _thread())

    state = asyncio.run(run())
    assert refunds == [10]
    answers = [m for m in state["messages"] if isinstance(m, ToolMessage)]
    assert [m.status for m in answers] == ["success", "success"]
    assert answers[0].content == "delivered"


def test_read_tools_and_mistakes_come_back_as_messages(tmp_path: Path) -> None:
    node = guarded_tool_node(_tools(tmp_path / "j.db", []))
    calls = [
        _call("find_order", {"order_id": "1042"}, "a"),
        _call("find_order", {"order_id": "7"}, "b"),
        _call("delete_order", {}, "c"),
    ]
    state = _app(node, [calls], InMemorySaver()).invoke(ASK, _thread())
    found, missing, unknown = (m for m in state["messages"] if isinstance(m, ToolMessage))
    assert (found.content, found.status) == ("delivered", "success")
    assert (missing.status, unknown.status) == ("error", "error")
    assert "KeyError" in str(missing.content)
    assert "delete_order" in str(unknown.content)


@pytest.mark.parametrize("is_async", [False, True])
def test_a_pause_inside_a_guarded_tool_is_reported_loudly(is_async: bool, tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")

    @tools.guarded(Keyed(identify=("order_id",)))
    def refund(order_id: str, idempotency_key: str) -> str:
        interrupt("approve?")
        return "ok"

    app = _app_without_a_step(guarded_tool_node(tools), [_call(args={"order_id": "1042"})])

    def run() -> None:
        if is_async:
            asyncio.run(app.ainvoke(ASK, _thread()))
        else:
            app.invoke(ASK, _thread())

    with pytest.raises(RuntimeError, match=r"interrupt\(\) was called inside .*refund"):
        run()


def _app_without_a_step(node: Runnable[Any, Any], calls: list[Any]) -> Any:
    """The node added to the graph directly, as a user would."""

    def agent(state: MessagesState) -> dict[str, Any]:
        if isinstance(state["messages"][-1], ToolMessage):
            return {"messages": [AIMessage(content="done")]}
        return {"messages": [AIMessage(content="", tool_calls=calls)]}

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent)
    graph.add_node("tools", node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", lambda s: "tools" if s["messages"][-1].tool_calls else END)
    graph.add_edge("tools", "agent")
    return graph.compile(checkpointer=InMemorySaver())


def test_a_message_without_an_id_is_refused(tmp_path: Path) -> None:
    node = guarded_tool_node(_tools(tmp_path / "j.db", []))
    message = AIMessage(content="", tool_calls=[_call()])
    message.id = None  # LangChain gives one by itself; only code that removes it gets here
    with pytest.raises(ValueError, match="no ID"):
        node.invoke({"messages": [message]})


def test_the_model_is_not_shown_what_the_guard_fills_in(tmp_path: Path) -> None:
    tools = _tools(tmp_path / "j.db", [])
    schemas = {s["function"]["name"]: s["function"] for s in tool_schemas(tools)}
    refund = schemas["refund"]
    assert refund["description"] == "Refund part of an order."
    assert sorted(refund["parameters"]["properties"]) == ["amount", "order_id"]
    assert sorted(refund["parameters"]["required"]) == ["amount", "order_id"]
    assert list(schemas["find_order"]["parameters"]["properties"]) == ["order_id"]


def test_the_example_shows_the_difference() -> None:
    example = Path(__file__).resolve().parents[1] / "examples" / "langgraph_refund.py"
    shown = subprocess.run(
        [sys.executable, str(example)], capture_output=True, text=True, check=True
    ).stdout
    assert [line.split()[-1] for line in shown.splitlines()] == ["2", "1"]
