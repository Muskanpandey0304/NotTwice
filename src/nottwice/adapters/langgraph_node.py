"""Run a LangGraph agent's tool calls through the guard.

LangGraph runs a node again when it resumes after an interrupt, when it retries the node, and
when a stopped run is resumed from its checkpoint, so a tool that had already run is run
again. The node here gives the guard an ID for each tool call, made from the thread (in a
graph without one, the task), the model's message and the call, which all stay the same
when the node is run again.

    tools = GuardedTools("nottwice.db")

    @tools.guarded(Keyed(identify=("order_id", "amount")))
    def refund(order_id: str, amount: int, idempotency_key: str) -> dict: ...

    model = model.bind_tools(tool_schemas(tools))
    graph.add_node("tools", guarded_tool_node(tools))

Call `interrupt()` in a node before this one, not inside a guarded tool. Needs the
`langgraph` extra.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
from collections.abc import Callable, Mapping
from typing import Any

from langchain_core.messages import AIMessage, ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.errors import GraphBubbleUp

from nottwice.core import Keyed, Lookup, Receipt

from .functions import GuardedTools

_PAUSED = (
    "interrupt() was called inside the guarded tool {tool!r}. The guard cannot tell whether "
    "the tool had acted before it paused: ask for approval in a node before the tools node."
)


def tool_schemas(tools: GuardedTools) -> list[dict[str, Any]]:
    """What to give `bind_tools`: every registered function, without the arguments that the
    guard fills in itself."""
    schemas = []
    for name, function in tools.transport.functions.items():
        schema = convert_to_openai_tool(function)
        parameters = schema["function"]["parameters"]
        for hidden in _filled_by_the_guard(tools, name):
            parameters["properties"].pop(hidden, None)
            if hidden in parameters.get("required", []):
                parameters["required"].remove(hidden)
        schemas.append(schema)
    return schemas


def guarded_tool_node(
    tools: GuardedTools, *, messages_key: str = "messages"
) -> RunnableLambda[Mapping[str, Any], dict[str, Any]]:
    """The graph node that runs the tool calls of the model's last message. A guarded tool
    answers with its receipt; a read tool with what it returned."""
    tools.transport.passthrough = (GraphBubbleUp,)  # not a tool's failure

    def run(state: Mapping[str, Any], config: RunnableConfig) -> dict[str, Any]:
        message, conversation = _request(state, messages_key), _conversation(config)
        results = []
        for index, call in enumerate(message.tool_calls):
            name, args = call["name"], call["args"]
            if name in tools.contracts:
                try:
                    receipt = tools.call(
                        name, args, _turn(message), call_id=_call_id(conversation, message, index)
                    )
                except GraphBubbleUp as pause:
                    raise RuntimeError(_PAUSED.format(tool=name)) from pause
                results.append(_answer(call, receipt))
                continue
            try:
                value = _named(tools, name)(**args)
                if inspect.isawaitable(value):
                    value = asyncio.run(_waited(value))
            except GraphBubbleUp:  # a read changes nothing, so it may pause
                raise
            except Exception as error:
                results.append(_failure(call, error))
            else:
                results.append(_returned(call, value))
        return {messages_key: results}

    async def arun(state: Mapping[str, Any], config: RunnableConfig) -> dict[str, Any]:
        message, conversation = _request(state, messages_key), _conversation(config)
        results = []
        for index, call in enumerate(message.tool_calls):
            name, args = call["name"], call["args"]
            if name in tools.contracts:
                try:
                    receipt = await tools.acall(
                        name, args, _turn(message), call_id=_call_id(conversation, message, index)
                    )
                except GraphBubbleUp as pause:
                    raise RuntimeError(_PAUSED.format(tool=name)) from pause
                results.append(_answer(call, receipt))
                continue
            try:
                function = _named(tools, name)
                if inspect.iscoroutinefunction(function):
                    value = await function(**args)
                else:
                    value = await asyncio.to_thread(function, **args)
            except GraphBubbleUp:
                raise
            except Exception as error:
                results.append(_failure(call, error))
            else:
                results.append(_returned(call, value))
        return {messages_key: results}

    return RunnableLambda(run, afunc=arun, name="tools")


def _filled_by_the_guard(tools: GuardedTools, name: str) -> set[str]:
    contract = tools.contracts.get(name)
    if isinstance(contract, Keyed):
        return {contract.key_param}
    if isinstance(contract, Lookup):
        return {arg for arg in (contract.ref_param, contract.expiry_param) if arg}
    return set()


def _request(state: Mapping[str, Any], messages_key: str) -> AIMessage:
    message = state[messages_key][-1]
    if not isinstance(message, AIMessage):
        raise ValueError(f"the last message is not the model's: {type(message).__name__}")
    if not message.id:
        raise ValueError(
            "the model's message has no ID, so a re-run could not be recognised. Keep the "
            "messages with add_messages, as MessagesState does: it gives each message one."
        )
    return message


def _conversation(config: RunnableConfig) -> str:
    """The thread, which stays the same after a restart. A graph without one keeps nothing,
    so it can only run a step again by retrying it, and LangGraph's name for the task stays
    the same then."""
    configurable = config.get("configurable", {})
    thread = configurable.get("thread_id")
    return str(thread if thread is not None else configurable.get("checkpoint_ns", ""))


def _call_id(conversation: str, message: AIMessage, index: int) -> str:
    """The conversation, the message and the model's ID for the call, or its position where
    the model gave none or gave two calls the same one. The message ID alone is not enough:
    LangChain's response cache hands out a reply again with the same one."""
    ids = [call["id"] for call in message.tool_calls]
    own = ids[index]
    call = own if own and ids.count(own) == 1 else f"#{index}"
    return f"{conversation}/{message.id}/{call}"


def _turn(message: AIMessage) -> int:
    """One number for all the calls of a message, so that two of them are never taken for a
    retry of each other."""
    return int(hashlib.sha256(str(message.id).encode()).hexdigest()[:12], 16)


def _named(tools: GuardedTools, name: str) -> Callable[..., Any]:
    if name not in tools.transport.functions:
        raise LookupError(f"there is no tool named {name!r}")
    return tools.transport.functions[name]


async def _waited(value: Any) -> Any:
    return await value


def _answer(call: ToolCall, receipt: Receipt) -> ToolMessage:
    status = "success" if receipt.status == "done" else "error"
    content = json.dumps(receipt.to_dict(), sort_keys=True, default=str)
    return ToolMessage(content, tool_call_id=call["id"], name=call["name"], status=status)


def _returned(call: ToolCall, value: Any) -> ToolMessage:
    content = value if isinstance(value, str) else json.dumps(value, default=str)
    return ToolMessage(content, tool_call_id=call["id"], name=call["name"])


def _failure(call: ToolCall, error: Exception) -> ToolMessage:
    content = f"{type(error).__name__}: {error}"
    return ToolMessage(content, tool_call_id=call["id"], name=call["name"], status="error")
