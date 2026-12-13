"""The agent loop: one conversation (a session) between a model and its tools.

We write our own loop because the loop is part of what is being tested; agent frameworks
hide their own retries. The session ends when the model calls `finish`, after a model
that stops calling tools has been reminded once, or when the call cap is reached.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from . import prompts
from .llm.base import ChatModel, Message
from .schema import coerce_and_check

Execute = Callable[[str, dict[str, Any], int], dict[str, Any]]
EventSink = Callable[[str, dict[str, Any]], None]
FINISH_STATUSES = ("done", "not_done", "needs_human")


@dataclass(frozen=True)
class SessionResult:
    claim: str | None
    summary: str
    model_calls: int
    tool_calls: int
    invalid_calls: int
    ended: Literal["finish", "no_finish", "cap"]
    prompt_tokens: int
    output_tokens: int
    text_calls: int = 0  # tool calls the model wrote as text, recovered by the backend
    truncated: int = 0  # replies cut off at the backend's output cap


def run_session(
    *,
    model: ChatModel,
    system_prompt: str,
    task_prompt: str,
    tools: Sequence[Mapping[str, Any]],
    execute: Execute,
    log: EventSink,
    advance: Callable[[float], None],
    max_model_calls: int = 20,
    think_seconds: float = 2.0,
) -> SessionResult:
    messages: list[Message] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": task_prompt},
    ]
    by_name = {str(tool["name"]): tool for tool in tools}
    nudged = False
    tool_calls = invalid = prompt_tokens = output_tokens = text_calls = truncated = 0

    def result(claim: str | None, summary: str, ended: Any, calls: int) -> SessionResult:
        return SessionResult(
            claim,
            summary,
            calls,
            tool_calls,
            invalid,
            ended,
            prompt_tokens,
            output_tokens,
            text_calls,
            truncated,
        )

    for turn_number in range(1, max_model_calls + 1):
        advance(think_seconds)
        turn = model.complete(messages, tools)
        prompt_tokens += turn.prompt_tokens or 0
        output_tokens += turn.output_tokens or 0
        recovered = bool(turn.extra.get("recovered_from_text"))
        text_calls += recovered
        truncated += turn.extra.get("done_reason") == "length"
        log(
            "model.turn",
            {
                "turn": turn_number,
                "content": turn.content[:2000],
                "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in turn.tool_calls],
                "recovered_from_text": recovered,
                "prompt_tokens": turn.prompt_tokens,
                "output_tokens": turn.output_tokens,
            },
        )
        messages.append(turn.to_message())
        if not turn.tool_calls:
            if nudged:
                return result(None, turn.content, "no_finish", turn_number)
            nudged = True
            messages.append({"role": "user", "content": prompts.NUDGE})
            continue

        finished: tuple[str, str] | None = None
        for call in turn.tool_calls:
            spec = by_name.get(call.name)
            if spec is None:
                invalid += 1
                output: dict[str, Any] = {
                    "status": "error",
                    "error": "unknown_tool",
                    "message": f"There is no tool called {call.name!r}.",
                }
            else:
                arguments, problems = coerce_and_check(call.arguments, spec["parameters"])
                if problems:
                    invalid += 1
                    output = {
                        "status": "error",
                        "error": "invalid_arguments",
                        "message": "; ".join(problems),
                    }
                    log("tool.invalid", {"tool": call.name, "problems": problems})
                elif call.name == "finish":
                    finished = (str(arguments["status"]), str(arguments.get("summary", "")))
                    output = {"status": "ok"}
                else:
                    tool_calls += 1
                    log("tool.call", {"tool": call.name, "args": arguments, "turn": turn_number})
                    output = execute(call.name, arguments, turn_number)
                    log("tool.result", {"tool": call.name, "result": output})
            messages.append(
                {
                    "role": "tool",
                    "tool_name": call.name,
                    "tool_call_id": call.id,
                    "content": json.dumps(output, sort_keys=True, default=str),
                }
            )
        if finished is not None:
            log("agent.finish", {"status": finished[0], "summary": finished[1]})
            return result(finished[0], finished[1], "finish", turn_number)
    return result(None, "", "cap", max_model_calls)
